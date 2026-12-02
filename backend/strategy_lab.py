"""Strategy Lab: the research hunt's rule-based strategies as one config-driven
pure module. No broker, no I/O, no clock reads.

One run-once lane (strategies/strategy_lab.py) expresses four rule families,
chosen by config key "mode". Every parameter lives in config; the defaults are
the frozen rules of the hunt-3 research reports (2026-11-30):

  noise_momentum   Zarattini-Aziz-Barbon (2024) noise-area intraday momentum on
                   QQQ (a1_intraday variant A3), in the red team's frozen
                   engine form (b2_redteam "FROZEN-LS 15m bars, 30m grid"):
                   15-minute bars, decisions every 30 minutes 10:00-15:30 ET,
                   band = max/min(open, previous close) x (1 +- mean |move
                   from open| at the same time of day over the last 14
                   sessions), long above max(upper band, VWAP), short below
                   min(lower band, VWAP), otherwise flat, flat by the close;
                   exposure = min(3, 2% / 14-session daily vol) -- b2's frozen
                   cap (the paper's is 4). The engine has no margin and no
                   shorting, so the exposure is held as a leveraged long ETF
                   (TQQQ) and an inverse ETF (SQQQ) at exposure / 3, each
                   capped at the overlay weight -- b2's "long TQQQ / buy SQQQ
                   (lev/3 notional)" no-margin route.
  ibs_overlay      a7_meanrev engine rule: hold SPY; on the bar ending 15:45 ET,
                   IBS = (close - low) / (high - low) of the session so far; if
                   IBS < 0.2 swap 25% of NAV from SPY into UPRO, held overnight
                   and re-checked at the next session's signal bar (or undone
                   at its first bar).
  calendar_overlay a8_sweep: a base book (SPY), switched to an overlay book over
                   calendar windows -- the last N sessions of each month
                   (Treasury month-end) or the sessions up to listed dates
                   (pre-FOMC). The overlay is entered at the decision bar of
                   the session BEFORE the window and left at the decision bar
                   of its last session (or at the window's exit_time).
  trend_sleeve     a6_crypto: a base book plus sleeves (IBIT, ETHA) each held
                   only while its close is above its N-session SMA.
  blend            several of the four as fixed-weight sleeves of one account:
                   each sleeve runs its own mode's slots and decisions
                   unchanged, its book is scaled by its weight and summed per
                   symbol, and only the legs a sleeve changed are traded, so
                   sleeves drift between their own trades (blend_step).

The engine facts this is built on (docs/superpowers/specs/2026-11-30-strategy-
lab-lane.md): at granularity 900 the lane is called every 15 minutes from 08:00
to 23:00 ET on weekdays (holidays included) with 15-minute Alpaca bars stamped
at their OPEN, extended hours included, only bars that have closed; an order
decided at step T fills at the close of the bar that completes at T + 15m. So
a decision on the bar ending 15:45 fills at the 16:00 close.

Sessions come from the bars themselves: a NY date is a session when it has a
regular-hours bar. What the bars cannot tell -- whether TOMORROW trades, or
closes at 13:00 -- comes from the NYSE rules below (pure, no calendar library),
needed to know "the last 3 sessions of the month" before they happen and to be
flat before an early close.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
Q = 10  # rounding places for byte-stable weights

SLEEVE_MODES = ("noise_momentum", "ibs_overlay", "calendar_overlay", "trend_sleeve")
MODES = SLEEVE_MODES + ("blend",)

#: Scheduled FOMC statement days (the last day of each scheduled meeting), from
#: federalreserve.gov/monetarypolicy/fomccalendars.htm (2021-2026) and
#: fomchistorical2020.htm, read 2026-11-30. Unscheduled actions are left out:
#: 2020-03-03 (a 10:00 cut) and 2020-03-15 (a Sunday); the scheduled March
#: 17-18 2020 meeting was cancelled. 2020-11-05 and 2024-11-07 are Thursdays
#: (election weeks). Statements are released at 14:00 ET.
FOMC_STATEMENT_DATES = (
    "2020-01-29", "2020-04-29", "2020-06-10", "2020-07-29", "2020-09-16", "2020-11-05", "2020-12-16",
    "2021-01-27", "2021-03-17", "2021-04-28", "2021-06-16", "2021-07-28", "2021-09-22", "2021-11-03",
    "2021-12-15",
    "2022-01-26", "2022-03-16", "2022-05-04", "2022-06-15", "2022-07-27", "2022-09-21", "2022-11-02",
    "2022-12-14",
    "2023-02-01", "2023-03-22", "2023-05-03", "2023-06-14", "2023-07-26", "2023-09-20", "2023-11-01",
    "2023-12-13",
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07",
    "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29",
    "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28",
    "2026-12-09",
)

DEFAULTS = {
    "strategy_lab_enabled": False,
    "mode": "noise_momentum",
    # ── session clock, America/New_York ──
    "rth_open": "09:30",
    "rth_close": "16:00",
    "early_close": "13:00",
    # NYSE holiday and early-close rules for what the bars cannot know yet
    # (tomorrow). Off = weekdays only, which misplaces month-end windows
    # around Memorial Day, Thanksgiving and Good Friday.
    "use_nyse_rules": True,
    # Whose bars define the session calendar in calendar/trend modes.
    "calendar_symbol": "SPY",
    # ── noise_momentum (a1 A3 on QQQ, b2 red-team frozen 15-minute form) ──
    "noise_signal_symbol": "QQQ",
    "noise_lookback_sessions": 14,
    "noise_band_mult": 1.0,
    "noise_gap_adjust": True,
    "noise_vwap_stop": True,
    "noise_vwap_price": "typical",     # "typical" (h+l+c)/3 per bar, or "bar_vwap" (Alpaca vw)
    "noise_first_decision": "10:00",
    "noise_last_decision": "15:30",
    "noise_step_minutes": 30,
    # Decided at 15:45, filled at the 16:00 bar close: the engine's MOC.
    "noise_flatten_time": "15:45",
    "noise_vol_target": 0.02,
    "noise_vol_lookback_sessions": 14,
    # b2_redteam FROZEN-LS: L = min(3, 0.02 / sd14). The paper's cap is 4; b2
    # froze 3 for margin mechanics (1 bp result unchanged, maxDD -29.6 -> -25.8).
    "noise_max_leverage": 3.0,
    "noise_long_symbol": "TQQQ",
    "noise_long_leverage": 3.0,
    "noise_short_symbol": "SQQQ",      # "" = long-only; "PSQ" with leverage 1 for a 1x short
    "noise_short_leverage": 3.0,
    "noise_overlay_weight": 1.0,
    "noise_core_symbol": "",
    "noise_core_weight": 0.0,
    # ── ibs_overlay (a7 section 7, the exact engine rule) ──
    "ibs_signal_symbol": "SPY",
    "ibs_core_symbol": "SPY",
    "ibs_core_weight": 1.0,
    "ibs_swap_symbol": "UPRO",
    "ibs_swap_fraction": 0.25,         # +0.5x primary; 0.5 = +1.0x secondary
    "ibs_threshold": 0.2,
    "ibs_signal_time": "15:45",
    "ibs_unswap_at": "signal",         # "signal" = re-check at the next signal bar; "first_bar"
    "ibs_unswap_time": "09:45",
    # ── calendar_overlay (a8 tests B and C) ──
    "cal_decision_time": "15:45",
    "cal_base_book": {"SPY": 1.0},
    "cal_windows": [
        {"name": "treasury_month_end", "type": "month_end", "enabled": True, "last_n_sessions": 3,
         "book": {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}},
        {"name": "pre_fomc", "type": "dates", "enabled": False, "dates": "fomc", "lead_sessions": 1,
         "book": {"SSO": 1.0}},
    ],
    # ── trend_sleeve (a6 frozen CANDIDATE shape, ETF route) ──
    "trend_decision_time": "15:45",
    "trend_base_book": {"SPY": 0.9},
    "trend_sleeves": [
        {"symbol": "IBIT", "weight": 0.05, "sma_sessions": 50},
        {"symbol": "ETHA", "weight": 0.05, "sma_sessions": 50},
    ],
    "trend_off_symbol": "",            # "" = cash
    "trend_use_intraday_price": True,  # today's decision-bar price counts as today's close
    # ── blend (several modes as fixed-weight sleeves of one account) ──
    # Each sleeve runs on this config + its overrides + its mode, exactly as
    # the standalone mode would. Weights sum to <= 1; the rest is cash.
    "blend_sleeves": [
        {"mode": "ibs_overlay", "weight": 0.5, "overrides": {}},
        {"mode": "noise_momentum", "weight": 0.5, "overrides": {}},
    ],
    # Swaps the weights by whether the PRIOR session's close of symbol is
    # above its SMA. At granularity 900 a backtest starts with ~62 sessions of
    # history, so an SMA200 stays unarmed (static weights) for its first ~140
    # sessions; 50 fits inside the warm-up.
    "blend_regime": {"enabled": False, "symbol": "SPY", "sma_sessions": 50,
                     "above": [0.5, 0.5], "below": [0.5, 0.5]},
    # ── order plumbing (read by strategy_x.targets_to_orders) ──
    "core_band_pct": 0.05,
    "min_order_usd": 50.0,
    "cost_haircut_pct": 0.006,
    # The broker's 15% single-position failsafe would trim a 100% TQQQ buy;
    # the backtest engine honours a wider cap for a lane that sets BOTH keys.
    "broker_max_single_position_pct": 1.0,
    "honour_single_position_cap": True,
    # Same-tick funding: a swap's buy is paid for by its own sell, which only
    # fills at the next quote. Both flags are needed, as on the swing lab
    # (scripts/swing_lab_setup.py): the first lets the emulator count the
    # submitted sell (0.95 haircut), the second lets the broker's backtest buy
    # gate count it (broker.py _scp_bt); without it the gate clamps the buy to
    # raw cash. The wrapper sizes the buy off 0.95 x the sell's proceeds.
    "backtest_credit_pending_sell_proceeds": True,
    "backtest_credit_sell_proceeds_enabled": True,
    # ── live, on an Alpaca PAPER account only (strategy_lab_live.py) ──
    # Off by default: every live tick is refused, as before. On, a live tick
    # trades only when the instance's brokerage is verified as Alpaca paper.
    # A backtest reads none of these keys.
    "strategy_lab_paper_live_enabled": False,
    # The live tick grid the broker runs for this lane: every live_tick_minutes
    # (1, 3 or 5), live_tick_offset_minutes after each 15-minute bar close, so
    # a 15:45 decision is sent at 15:46 and a held buy is retried at 15:51.
    "live_tick_minutes": 5,
    "live_tick_offset_minutes": 1,
    # Calendar days of 15-minute bars fetched on each live tick (the noise band
    # needs 16 sessions; 45 days is about 30).
    "live_bar_lookback_days": 45,
    # No decisions below this equity. FINRA retired the pattern-day-trader rule
    # (the $25k minimum and the 3-day-trades-in-5 limit) on 2026-06-04 and
    # Alpaca moved to intraday margin that day; what is left is the Reg T
    # $2,000 minimum for a margin account. Raise it to stop a shrinking account.
    "live_min_equity_usd": 2000.0,
    # Orders Alpaca accepted per intraday leg (TQQQ, SQQQ) per NY day, both
    # sides. The broker sends one order per side per symbol per day for every
    # other lane; this lane's legs may buy while the buy and its exit still
    # fit under this many. Sells are never capped. The noise grid makes at
    # most 13 decisions a session (10:00-15:30 every 30 minutes, then 15:45),
    # so 16 leaves room for held-buy retries and stops a runaway buy loop.
    "live_max_orders_per_symbol_day": 16,
    # A buy whose funding sell is in the same tick is sent only if the cash on
    # hand covers this share of it; otherwise it is held and retried.
    "live_min_buy_fill_fraction": 0.9,
    # The broker's live risk envelope for this document (live_risk_state):
    # every rung stops new buys, kill also cancels open buys; sells still go.
    "live_max_order_fraction": 1.0,
    "live_max_symbol_fraction": 1.0,
    "live_max_leveraged_fraction": 1.0,
    "live_soft_drawdown": 0.25,
    "live_hard_drawdown": 0.35,
    "live_kill_drawdown": 0.45,
}


# ── config readers ────────────────────────────────────────────────────────

def _f(cfg, key, default=None):
    fallback = DEFAULTS.get(key) if default is None else default
    try:
        value = float((cfg or {}).get(key, fallback))
    except (TypeError, ValueError):
        return float(fallback)
    return value if math.isfinite(value) else float(fallback)


def _i(cfg, key, default=None):
    return int(_f(cfg, key, default))


def _s(cfg, key, default=None):
    fallback = DEFAULTS.get(key, "") if default is None else default
    raw = (cfg or {}).get(key, fallback)
    return str(raw if raw is not None else "").strip().upper()


def _b(cfg, key):
    value = (cfg or {}).get(key, DEFAULTS.get(key))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def parse_hhmm(value, default=None) -> int:
    """'15:45' -> 945 minutes after midnight; an int passes through."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return int(value)
    try:
        hh, mm = str(value).strip().split(":")
        h, m = int(hh), int(mm)
        if 0 <= h < 24 and 0 <= m < 60:
            return h * 60 + m
    except (TypeError, ValueError):
        pass
    if default is None:
        raise ValueError("unparseable time of day: %r" % (value,))
    return parse_hhmm(default)


def _t(cfg, key) -> int:
    return parse_hhmm((cfg or {}).get(key, DEFAULTS[key]), DEFAULTS[key])


def fmt_hhmm(minute: int) -> str:
    return "%02d:%02d" % divmod(int(minute), 60)


def parse_book(raw) -> dict:
    """{SYMBOL: weight}: positive finite weights, each <= 1, the whole book
    scaled down to 1.0 if it sums above it. Anything malformed -> {}."""
    book: dict = {}
    if not isinstance(raw, dict):
        return book
    for sym, w in raw.items():
        try:
            weight = float(w)
        except (TypeError, ValueError):
            continue
        key = str(sym or "").strip().upper()
        if not key or not math.isfinite(weight) or weight <= 0:
            continue
        book[key] = round(book.get(key, 0.0) + min(1.0, weight), Q)
    total = sum(book.values())
    if total > 1.0:
        book = {s: round(w / total, Q) for s, w in book.items()}
    return book


def mode_of(cfg):
    value = str((cfg or {}).get("mode", DEFAULTS["mode"]) or "").strip().lower()
    return value if value in MODES else None


# ── clock ─────────────────────────────────────────────────────────────────

def as_utc(value):
    """Aware UTC datetime, or None. Naive input is UTC (the engine's convention)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def ny_clock(value):
    """(New York date, minutes after midnight) of a moment; DST-aware."""
    ts = as_utc(value)
    if ts is None:
        return None, None
    local = ts.astimezone(NY)
    return local.date(), local.hour * 60 + local.minute


# ── NYSE rules (for dates the bars have not reached yet) ──────────────────

def easter_sunday(year: int) -> date:
    """Gregorian Easter (anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _nth_weekday(year, month, weekday, n):
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d):
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


_HOLIDAYS: dict = {}


def nyse_holidays(year: int) -> frozenset:
    """Full-day NYSE closures by rule. Unscheduled closures (2018-12-05,
    2025-01-09) cannot be projected; the bars show them after the fact."""
    if year in _HOLIDAYS:
        return _HOLIDAYS[year]
    days = set()
    new_year = date(year, 1, 1)
    if new_year.weekday() == 6:
        days.add(date(year, 1, 2))
    elif new_year.weekday() < 5:
        days.add(new_year)              # a Saturday New Year is not observed
    days.add(_nth_weekday(year, 1, 0, 3))          # Martin Luther King Jr.
    days.add(_nth_weekday(year, 2, 0, 3))          # Washington's Birthday
    days.add(easter_sunday(year) - timedelta(days=2))  # Good Friday
    days.add(_nth_weekday(year, 5, 0, -1))         # Memorial Day
    if year >= 2022:
        days.add(_observed(date(year, 6, 19)))     # Juneteenth
    days.add(_observed(date(year, 7, 4)))
    days.add(_nth_weekday(year, 9, 0, 1))          # Labor Day
    days.add(_nth_weekday(year, 11, 3, 4))         # Thanksgiving
    days.add(_observed(date(year, 12, 25)))
    _HOLIDAYS[year] = frozenset(d for d in days if d.year == year)
    return _HOLIDAYS[year]


def nyse_early_close(d: date) -> bool:
    """13:00 closes: the day after Thanksgiving, and July 3 / December 24 when
    they fall Monday-Thursday (on a Friday they are the observed holiday)."""
    if d.weekday() >= 5:
        return False
    if d.month == 11 and d == _nth_weekday(d.year, 11, 3, 4) + timedelta(days=1):
        return True
    if (d.month, d.day) in ((7, 3), (12, 24)) and d.weekday() <= 3:
        return True
    return False


def is_projected_session(d: date, use_rules: bool = True) -> bool:
    return d.weekday() < 5 and (not use_rules or d not in nyse_holidays(d.year))


def session_close_minute(d: date, cfg) -> int:
    if _b(cfg, "use_nyse_rules") and nyse_early_close(d):
        return _t(cfg, "early_close")
    return _t(cfg, "rth_close")


def next_projected_session(d: date, use_rules: bool = True) -> date:
    nxt = d + timedelta(days=1)
    for _ in range(14):
        if is_projected_session(nxt, use_rules):
            return nxt
        nxt += timedelta(days=1)
    return nxt


def projected_sessions_between(a: date, b: date, use_rules: bool = True) -> int:
    """Projected sessions in (a, b]."""
    count, d = 0, a + timedelta(days=1)
    while d <= b:
        count += is_projected_session(d, use_rules)
        d += timedelta(days=1)
    return count


def _month_last_day(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)


def month_end_contains(d: date, n: int, use_rules: bool = True) -> bool:
    """True when session d is one of the last n sessions of its month."""
    if n < 1 or not is_projected_session(d, use_rules):
        return False
    return projected_sessions_between(d, _month_last_day(d), use_rules) <= n - 1


def event_window_event(d: date, events, lead: int, use_rules: bool = True):
    """The event whose window (the lead sessions ending on the event day)
    contains session d, or None."""
    if lead < 1 or not is_projected_session(d, use_rules):
        return None
    for e in events:
        if e < d:
            continue
        if (e - d).days > 7 * lead + 7:
            break
        if is_projected_session(e, use_rules) and projected_sessions_between(d, e, use_rules) <= lead - 1:
            return e
    return None


# ── bars -> regular-hours sessions ────────────────────────────────────────

@dataclass(frozen=True)
class Bar:
    end_min: int          # New York minute-of-day at which the bar CLOSED
    o: float
    h: float
    l: float              # noqa: E741
    c: float
    v: float
    vw: float = 0.0


@dataclass(frozen=True)
class Session:
    day: date
    bars: tuple

    @property
    def open(self) -> float:
        return self.bars[0].o

    @property
    def close(self) -> float:
        return self.bars[-1].c

    def upto(self, minute: int) -> tuple:
        return tuple(b for b in self.bars if b.end_min <= minute)

    def bar_ending(self, minute: int):
        for b in self.bars:
            if b.end_min == minute:
                return b
        return None


def bars_for(data, symbol):
    """The engine hands bars as {sym: [...]} (or {sym: {"bars": [...]}})."""
    if not isinstance(data, dict):
        return []
    entry = data.get(symbol)
    if entry is None:
        entry = data.get(str(symbol).upper())
    if isinstance(entry, dict):
        return entry.get("bars") or []
    return entry if isinstance(entry, list) else []


def _stamp(bar):
    if not isinstance(bar, dict):
        return None
    return as_utc(bar.get("t") or bar.get("timestamp") or bar.get("date"))


def bar_interval_seconds(bars, as_of=None, sample=64):
    """Bar cadence: the smallest positive gap between the last sample stamps
    at or before as_of. Smallest, not median, so session gaps do not count."""
    cutoff = as_utc(as_of) if as_of is not None else None
    stamps = []
    for raw in reversed(bars or []):
        ts = _stamp(raw)
        if ts is None or (cutoff is not None and ts > cutoff):
            continue
        stamps.append(ts)
        if len(stamps) >= sample:
            break
    stamps.sort()
    gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:]) if b > a]
    return min(gaps) if gaps else None


def _price(bar, *keys):
    for key in keys:
        try:
            value = float(bar.get(key))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            return value
    return None


def rth_sessions(bars, as_of, config, max_sessions=None, interval_s=None) -> list:
    """Regular-hours bars grouped by New York session date, oldest first.

    THE point-in-time boundary of this lane: a bar is visible only once it has
    CLOSED (open stamp + interval <= as_of). Extended-hours bars are dropped,
    and on an NYSE early-close day so is everything after 13:00. With
    max_sessions, only the most recent sessions are parsed (the engine hands
    the whole warm-up history on every step).
    """
    cfg = config or {}
    cutoff = as_utc(as_of)
    if cutoff is None or not bars:
        return []
    interval_s = interval_s or bar_interval_seconds(bars, cutoff)
    if not interval_s or interval_s >= 23 * 3600:
        return []
    step = timedelta(seconds=interval_s)
    imin = int(round(interval_s / 60.0))
    open_min = _t(cfg, "rth_open")
    days: dict = {}

    def add(raw, ts):
        local = ts.astimezone(NY)
        d = local.date()
        start = local.hour * 60 + local.minute
        if start < open_min or start + imin > session_close_minute(d, cfg):
            return None
        c = _price(raw, "c", "close")
        if c is None:
            return None
        o = _price(raw, "o", "open") or c
        h = max(_price(raw, "h", "high") or c, o, c)
        lo = min(_price(raw, "l", "low") or c, o, c)
        try:
            v = max(0.0, float(raw.get("v", raw.get("volume", 0.0)) or 0.0))
        except (TypeError, ValueError):
            v = 0.0
        days.setdefault(d, {})[ts] = Bar(start + imin, o, h, lo, c, v, _price(raw, "vw") or 0.0)
        return d

    chronological = True
    if max_sessions:
        prev = None
        for raw in reversed(bars):
            ts = _stamp(raw)
            if ts is None:
                continue
            if prev is not None and ts > prev:
                chronological = False
                break
            prev = ts
            if ts + step > cutoff:
                continue
            local_day = ts.astimezone(NY).date()
            if local_day not in days and len(days) >= max_sessions:
                break
            add(raw, ts)
    if not max_sessions or not chronological:
        days.clear()
        stamped = [(ts, raw) for raw in bars for ts in [_stamp(raw)] if ts is not None]
        stamped.sort(key=lambda pair: pair[0])
        for ts, raw in stamped:
            if ts + step <= cutoff:
                add(raw, ts)
    out = [Session(d, tuple(days[d][ts] for ts in sorted(days[d]))) for d in sorted(days) if days[d]]
    return out[-max_sessions:] if max_sessions else out


def last_price(bars, as_of):
    """Close of the latest bar (any session) that has closed by as_of."""
    cutoff = as_utc(as_of)
    interval = bar_interval_seconds(bars, cutoff)
    if cutoff is None or not interval:
        return None
    step = timedelta(seconds=interval)
    for raw in reversed(bars or []):
        ts = _stamp(raw)
        if ts is not None and ts + step <= cutoff:
            return _price(raw, "c", "close")
    return None


# ── noise_momentum ────────────────────────────────────────────────────────

def noise_sigma(prior_sessions, slot_min: int, lookback: int):
    """Mean |close at slot_min / session open - 1| over the last lookback
    prior sessions that have a bar ending at slot_min (New York time)."""
    moves = []
    for s in list(prior_sessions)[-max(1, lookback):]:
        bar = s.bar_ending(slot_min)
        if bar is not None and s.open > 0:
            moves.append(abs(bar.c / s.open - 1.0))
    return sum(moves) / len(moves) if moves else None


def noise_bands(open_px, prev_close, sigma, mult=1.0, gap_adjust=True):
    """(upper, lower). With the gap adjustment the bands hang off
    max/min(open, previous close), as in the paper."""
    hi = max(open_px, prev_close) if gap_adjust and prev_close else open_px
    lo = min(open_px, prev_close) if gap_adjust and prev_close else open_px
    return hi * (1.0 + mult * sigma), lo * (1.0 - mult * sigma)


def session_vwap(bars, price="typical"):
    pv = vol = 0.0
    for b in bars or ():
        px = b.vw if price == "bar_vwap" and b.vw > 0 else (b.h + b.l + b.c) / 3.0
        pv += px * b.v
        vol += b.v
    return pv / vol if vol > 0 else None


def noise_direction(price, upper, lower, vwap, use_vwap=True, allow_short=True) -> int:
    """+1 above max(upper, VWAP), -1 below min(lower, VWAP), else 0. With the
    VWAP in the threshold a position is dropped as soon as price crosses back
    through max(band, VWAP): the paper's trailing stop, evaluated on the grid."""
    up = max(upper, vwap) if use_vwap and vwap else upper
    dn = min(lower, vwap) if use_vwap and vwap else lower
    if price > up:
        return 1
    if allow_short and price < dn:
        return -1
    return 0


def noise_exposure(closes, lookback: int, vol_target: float, max_leverage: float):
    """min(max_leverage, vol_target / stdev of the last lookback daily
    returns), or None with too little history."""
    if lookback < 2 or len(closes) < lookback + 1:
        return None
    px = [float(c) for c in closes[-(lookback + 1):]]
    if any(not math.isfinite(p) or p <= 0 for p in px):
        return None
    rets = [px[i] / px[i - 1] - 1.0 for i in range(1, len(px))]
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
    if sd <= 0:
        return float(max_leverage)
    return float(min(max_leverage, vol_target / sd))


def overlay_targets(direction: int, exposure: float, cfg) -> dict:
    """Core weight plus the intraday overlay. Exposure is in units of the
    signal symbol; it is held as exposure / fund_leverage of the long (or
    inverse) fund, capped at the overlay budget = min(overlay, 1 - core)."""
    core_sym = _s(cfg, "noise_core_symbol")
    core_w = max(0.0, min(1.0, _f(cfg, "noise_core_weight")))
    budget = max(0.0, min(_f(cfg, "noise_overlay_weight"), 1.0 - core_w))
    targets: dict = {}
    if core_sym and core_w > 0:
        targets[core_sym] = round(core_w, Q)
    if direction > 0:
        sym, lev = _s(cfg, "noise_long_symbol"), _f(cfg, "noise_long_leverage")
    elif direction < 0:
        sym, lev = _s(cfg, "noise_short_symbol"), _f(cfg, "noise_short_leverage")
    else:
        sym, lev = "", 1.0
    if sym and lev > 0 and exposure and exposure > 0:
        weight = round(min(budget, float(exposure) / lev), Q)
        if weight > 0:
            targets[sym] = round(targets.get(sym, 0.0) + weight, Q)
    return targets


def hold_overlay_units(targets: dict, held_weights: dict, cfg) -> dict:
    """While the overlay keeps its direction, keep the units bought at entry.

    The paper (and the red-team loop) trades only when the signal changes:
    a long stays the same number of shares until it is stopped or flattened.
    Re-targeting the drifted weight at every 30-minute slot would add trades
    the rule does not make. Applies only when the overlay leg wanted is the
    leg held; a flip, an exit or a fresh entry is traded to target. The core
    is never frozen.
    """
    core = _s(cfg, "noise_core_symbol")
    legs = {_s(cfg, "noise_long_symbol"), _s(cfg, "noise_short_symbol")} - {"", core}
    want = {s for s, w in (targets or {}).items() if s in legs and w > 0}
    have = {s for s, w in (held_weights or {}).items() if s in legs and w > 0}
    if not want or want != have:
        return dict(targets or {})
    out = dict(targets)
    for s in want:
        out[s] = float(held_weights[s])
    return out


# ── ibs_overlay ───────────────────────────────────────────────────────────

def ibs_value(bars) -> float:
    """(last close - session low) / (session high - session low); 0.5 when flat."""
    if not bars:
        return 0.5
    high = max(b.h for b in bars)
    low = min(b.l for b in bars)
    if high <= low:
        return 0.5
    return (bars[-1].c - low) / (high - low)


def ibs_targets(active: bool, cfg) -> dict:
    core = _s(cfg, "ibs_core_symbol")
    swap = _s(cfg, "ibs_swap_symbol")
    core_w = max(0.0, min(1.0, _f(cfg, "ibs_core_weight")))
    frac = max(0.0, min(core_w, _f(cfg, "ibs_swap_fraction")))
    targets: dict = {}
    if active and swap and frac > 0:
        targets[core] = round(core_w - frac, Q)
        targets[swap] = round(targets.get(swap, 0.0) + frac, Q)
    else:
        targets[core] = round(core_w, Q)
    return {s: w for s, w in targets.items() if s and w > 0}


# ── calendar_overlay ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class Window:
    name: str
    kind: str              # "month_end" | "dates"
    book: dict
    last_n: int = 0
    events: tuple = ()
    lead: int = 1
    exit_min: int | None = None


def calendar_windows(cfg) -> list:
    """Enabled, well-formed windows in config order (first match wins)."""
    raw = (cfg or {}).get("cal_windows", DEFAULTS["cal_windows"])
    out = []
    for i, w in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(w, dict) or not _b({"x": w.get("enabled", True)}, "x"):
            continue
        book = parse_book(w.get("book"))
        if not book:
            continue
        name = str(w.get("name") or "window_%d" % i)
        exit_min = None
        if w.get("exit_time") not in (None, ""):
            try:
                exit_min = parse_hhmm(w.get("exit_time"))
            except ValueError:
                continue
        kind = str(w.get("type") or "").strip().lower()
        if kind == "month_end":
            n = _i(w, "last_n_sessions", 3)
            if n >= 1:
                out.append(Window(name, kind, book, last_n=n, exit_min=exit_min))
        elif kind == "dates":
            spec = w.get("dates")
            if isinstance(spec, str) and spec.strip().lower() == "fomc":
                spec = FOMC_STATEMENT_DATES
            events = set()
            for item in spec if isinstance(spec, (list, tuple)) else []:
                try:
                    events.add(date.fromisoformat(str(item).strip()))
                except ValueError:
                    continue
            lead = _i(w, "lead_sessions", 1)
            if events and lead >= 1:
                out.append(Window(name, kind, book, events=tuple(sorted(events)), lead=lead,
                                  exit_min=exit_min))
    return out


def _window_contains(w: Window, d: date, use_rules: bool) -> bool:
    if w.kind == "month_end":
        return month_end_contains(d, w.last_n, use_rules)
    return event_window_event(d, w.events, w.lead, use_rules) is not None


def _window_last_session(w: Window, d: date, use_rules: bool) -> bool:
    if w.kind == "month_end":
        return projected_sessions_between(d, _month_last_day(d), use_rules) == 0
    return d in w.events


def calendar_book(today: date, now_min: int, cfg, decision_min: int, close_min: int | None = None,
                  interval_min: int = 15) -> tuple:
    """(target book, why) at now_min on session today.

    From the decision bar on, the book is the one for the NEXT session (held
    overnight into it). Before it, the book decided at the previous session's
    decision bar is still held -- unless today is the window's last session
    and its exit_time has passed.
    """
    use_rules = _b(cfg, "use_nyse_rules")
    base = parse_book((cfg or {}).get("cal_base_book", DEFAULTS["cal_base_book"])) or dict(
        DEFAULTS["cal_base_book"])
    windows = calendar_windows(cfg)
    last_ok = (close_min if close_min is not None else session_close_minute(today, cfg)) - interval_min
    if now_min >= decision_min:
        nxt = next_projected_session(today, use_rules)
        for w in windows:
            if _window_contains(w, nxt, use_rules):
                return dict(w.book), "%s: hold into %s" % (w.name, nxt.isoformat())
        return dict(base), "base: %s is in no window" % nxt.isoformat()
    for w in windows:
        if not _window_contains(w, today, use_rules):
            continue
        if (w.exit_min is not None and _window_last_session(w, today, use_rules)
                and now_min >= min(w.exit_min, last_ok)):
            continue
        return dict(w.book), "%s: inside the window on %s" % (w.name, today.isoformat())
    return dict(base), "base"


# ── trend_sleeve ──────────────────────────────────────────────────────────

def sma_signal(closes, n: int):
    """(close > SMA(n) including that close, SMA) or None if too short."""
    if n < 1 or len(closes) < n:
        return None
    sma = sum(closes[-n:]) / n
    return closes[-1] > sma, sma


def trend_sleeves(cfg) -> list:
    raw = (cfg or {}).get("trend_sleeves", DEFAULTS["trend_sleeves"])
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        sym = str(s.get("symbol") or "").strip().upper()
        weight = max(0.0, min(1.0, _f(s, "weight", 0.0)))
        n = _i(s, "sma_sessions", 50)
        signal = str(s.get("signal_symbol") or sym).strip().upper()
        if sym and weight > 0 and n >= 1:
            out.append((sym, weight, n, signal))
    return out


# ── universe ──────────────────────────────────────────────────────────────

def strategy_lab_universe(cfg) -> list:
    """Every symbol the active mode needs bars and prices for, sorted. The
    instance must carry them as stocks: there is no broker-side universe hook
    for this lane."""
    mode = mode_of(cfg)
    syms: set = set()
    if mode == "noise_momentum":
        syms = {_s(cfg, k) for k in ("noise_signal_symbol", "noise_long_symbol", "noise_short_symbol")}
        if _f(cfg, "noise_core_weight") > 0:
            syms.add(_s(cfg, "noise_core_symbol"))
    elif mode == "ibs_overlay":
        syms = {_s(cfg, k) for k in ("ibs_signal_symbol", "ibs_core_symbol", "ibs_swap_symbol")}
    elif mode == "calendar_overlay":
        syms = {_s(cfg, "calendar_symbol")} | set(parse_book(
            (cfg or {}).get("cal_base_book", DEFAULTS["cal_base_book"])))
        for w in calendar_windows(cfg):
            syms |= set(w.book)
    elif mode == "trend_sleeve":
        syms = {_s(cfg, "calendar_symbol"), _s(cfg, "trend_off_symbol")} | set(parse_book(
            (cfg or {}).get("trend_base_book", DEFAULTS["trend_base_book"])))
        for sym, _, _, signal in trend_sleeves(cfg):
            syms |= {sym, signal}
    elif mode == "blend":
        blend = blend_config(cfg)
        for sleeve in blend.sleeves:
            syms |= set(strategy_lab_universe(sleeve.cfg))
        if blend.regime is not None:
            syms.add(blend.regime.symbol)
    return sorted(s for s in syms if s)


# ── the decision clock ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Slot:
    key: str | None
    day: date | None = None
    minute: int | None = None
    interval_min: int | None = None
    reason: str = ""


@dataclass
class LabDecision:
    slot: str | None
    targets: dict | None          # None = no trade this step; {} = hold nothing
    notes: list = field(default_factory=list)
    refused: str = ""


def _primary_symbol(cfg, mode) -> str:
    if mode == "noise_momentum":
        return _s(cfg, "noise_signal_symbol")
    if mode == "ibs_overlay":
        return _s(cfg, "ibs_signal_symbol")
    return _s(cfg, "calendar_symbol")


def mode_slots(cfg, mode, day: date, interval_min: int) -> list:
    """Decision minutes for day, each clamped to the session's last bar."""
    close = session_close_minute(day, cfg)
    first_ok = _t(cfg, "rth_open") + interval_min
    last_ok = close - interval_min
    slots = set()
    if mode == "noise_momentum":
        flat = min(_t(cfg, "noise_flatten_time"), last_ok)
        step = max(1, _i(cfg, "noise_step_minutes"))
        m = _t(cfg, "noise_first_decision")
        while m <= _t(cfg, "noise_last_decision"):
            if m < flat:
                slots.add(m)
            m += step
        slots.add(flat)
    elif mode == "ibs_overlay":
        sig = min(_t(cfg, "ibs_signal_time"), last_ok)
        slots.add(sig)
        if str(cfg.get("ibs_unswap_at", "signal")).strip().lower() == "first_bar":
            un = _t(cfg, "ibs_unswap_time")
            if un < sig:
                slots.add(un)
    elif mode == "calendar_overlay":
        slots.add(min(_t(cfg, "cal_decision_time"), last_ok))
        use_rules = _b(cfg, "use_nyse_rules")
        for w in calendar_windows(cfg):
            if w.exit_min is not None and _window_last_session(w, day, use_rules):
                slots.add(min(w.exit_min, last_ok))
    elif mode == "trend_sleeve":
        slots.add(min(_t(cfg, "trend_decision_time"), last_ok))
    return sorted(s for s in slots if first_ok <= s <= last_ok)


def decision_slot(config, data, as_of) -> Slot:
    """Which decision (if any) is due at as_of. Cheap: no session parsing.

    A slot is due from its minute until one bar later, so a step that lands on
    it acts once; the wrapper dedupes by key.
    """
    cfg = config or {}
    mode = mode_of(cfg)
    if mode is None:
        return Slot(None, reason="unknown mode %r" % (cfg.get("mode"),))
    if mode == "blend":
        return Slot(None, reason="a blend runs each sleeve's own clock (blend_step)")
    day, now_min = ny_clock(as_of)
    if day is None:
        return Slot(None, reason="unreadable clock %r" % (as_of,))
    if day.weekday() >= 5:
        return Slot(None, day, reason="weekend")
    primary = _primary_symbol(cfg, mode)
    interval_s = bar_interval_seconds(bars_for(data, primary), as_of)
    if not interval_s:
        return Slot(None, day, reason="no bars for %s" % primary)
    if interval_s >= 23 * 3600:
        return Slot(None, day, reason="%s bars are daily; this lane needs intraday bars "
                                      "(granularity 900)" % primary)
    imin = int(round(interval_s / 60.0))
    if imin < 1 or imin > 30 or 30 % imin:
        return Slot(None, day, reason="%d-minute bars are not supported (use 5 or 15)" % imin)
    if now_min >= session_close_minute(day, cfg):
        return Slot(None, day, interval_min=imin, reason="after the close")
    due = [m for m in mode_slots(cfg, mode, day, imin) if m <= now_min < m + imin]
    if not due:
        return Slot(None, day, interval_min=imin, reason="no decision due")
    m = max(due)
    return Slot("%s|%s|%s" % (mode, day.isoformat(), fmt_hhmm(m)), day, m, imin)


def _today(data, symbol, as_of, cfg, slot, max_sessions):
    sessions = rth_sessions(bars_for(data, symbol), as_of, cfg, max_sessions=max_sessions,
                            interval_s=slot.interval_min * 60)
    if not sessions or sessions[-1].day != slot.day:
        return None
    return sessions


def _decide_noise(cfg, data, as_of, slot) -> LabDecision:
    sym = _s(cfg, "noise_signal_symbol")
    lookback = max(1, _i(cfg, "noise_lookback_sessions"))
    vol_lb = max(2, _i(cfg, "noise_vol_lookback_sessions"))
    sessions = _today(data, sym, as_of, cfg, slot, max(lookback, vol_lb + 1) + 1)
    if sessions is None:
        return LabDecision(slot.key, None, [], "no regular-session bars for %s on %s" % (sym, slot.day))
    today, prior = sessions[-1], sessions[:-1]
    flat_min = min(_t(cfg, "noise_flatten_time"), session_close_minute(slot.day, cfg) - slot.interval_min)
    if slot.minute >= flat_min:
        return LabDecision(slot.key, overlay_targets(0, 0.0, cfg), ["flatten at %s" % fmt_hhmm(slot.minute)])
    upto = today.upto(slot.minute)
    exposure = noise_exposure([s.close for s in prior], vol_lb, _f(cfg, "noise_vol_target"),
                              _f(cfg, "noise_max_leverage"))
    sigma = noise_sigma(prior, slot.minute, lookback) if len(prior) >= lookback else None
    if not upto or exposure is None or sigma is None:
        why = ("overlay not armed: %d prior sessions (need %d for the band, %d for the vol)"
               % (len(prior), lookback, vol_lb + 1))
        return LabDecision(slot.key, overlay_targets(0, 0.0, cfg), [why])
    price = upto[-1].c
    upper, lower = noise_bands(today.open, prior[-1].close, sigma, _f(cfg, "noise_band_mult"),
                               _b(cfg, "noise_gap_adjust"))
    vwap = session_vwap(upto, str(cfg.get("noise_vwap_price", "typical")).strip().lower())
    direction = noise_direction(price, upper, lower, vwap, _b(cfg, "noise_vwap_stop"),
                                allow_short=bool(_s(cfg, "noise_short_symbol")))
    word = {1: "LONG", -1: "SHORT", 0: "FLAT"}[direction]
    note = ("%s %s px %.4f band [%.4f, %.4f] vwap %s sigma %.5f exposure %.2fx"
            % (word, sym, price, lower, upper, "%.4f" % vwap if vwap else "n/a", sigma, exposure))
    return LabDecision(slot.key, overlay_targets(direction, exposure, cfg), [note])


def _decide_ibs(cfg, data, as_of, slot) -> LabDecision:
    sym = _s(cfg, "ibs_signal_symbol")
    sessions = _today(data, sym, as_of, cfg, slot, 2)
    if sessions is None:
        return LabDecision(slot.key, None, [], "no regular-session bars for %s on %s" % (sym, slot.day))
    thr = _f(cfg, "ibs_threshold")

    def signal_min(d):
        return min(_t(cfg, "ibs_signal_time"), session_close_minute(d, cfg) - slot.interval_min)

    today = sessions[-1]
    sig = signal_min(today.day)
    if slot.minute >= sig:
        value = ibs_value(today.upto(sig))
        active, why = value < thr, "IBS %.3f at %s on %s" % (value, fmt_hhmm(sig), today.day)
    elif (str(cfg.get("ibs_unswap_at", "signal")).strip().lower() == "first_bar"
          and slot.minute >= _t(cfg, "ibs_unswap_time")):
        active, why = False, "unswap at the first bar of %s" % today.day
    elif len(sessions) >= 2:
        prev = sessions[-2]
        value = ibs_value(prev.upto(signal_min(prev.day)))
        active, why = value < thr, "IBS %.3f on %s (held overnight)" % (value, prev.day)
    else:
        active, why = False, "no previous session"
    return LabDecision(slot.key, ibs_targets(active, cfg),
                       ["%s -> %s" % (why, "SWAPPED" if active else "core")])


def _decide_calendar(cfg, data, as_of, slot) -> LabDecision:
    sym = _s(cfg, "calendar_symbol")
    if _today(data, sym, as_of, cfg, slot, 1) is None:
        return LabDecision(slot.key, None, [], "no regular-session bars for %s on %s" % (sym, slot.day))
    decision_min = min(_t(cfg, "cal_decision_time"),
                       session_close_minute(slot.day, cfg) - slot.interval_min)
    book, why = calendar_book(slot.day, slot.minute, cfg, decision_min,
                              interval_min=slot.interval_min)
    return LabDecision(slot.key, book, [why])


def _decide_trend(cfg, data, as_of, slot) -> LabDecision:
    cal = _s(cfg, "calendar_symbol")
    if _today(data, cal, as_of, cfg, slot, 1) is None:
        return LabDecision(slot.key, None, [], "no regular-session bars for %s on %s" % (cal, slot.day))
    base = parse_book((cfg or {}).get("trend_base_book", DEFAULTS["trend_base_book"]))
    off = _s(cfg, "trend_off_symbol")
    intraday = _b(cfg, "trend_use_intraday_price")
    targets = dict(base)
    notes = []
    for sym, weight, n, signal in trend_sleeves(cfg):
        sessions = rth_sessions(bars_for(data, signal), as_of, cfg, max_sessions=n + 1,
                                interval_s=slot.interval_min * 60)
        closes = [s.close for s in sessions if s.day < slot.day]
        if intraday and sessions and sessions[-1].day == slot.day:
            upto = sessions[-1].upto(slot.minute)
            if upto:
                closes.append(upto[-1].c)
        result = sma_signal(closes, n)
        if result is None:
            on = False
            notes.append("%s off: insufficient history, %d closes < %d" % (sym, len(closes), n))
        else:
            on, sma = result
            notes.append("%s %s: %s %.4f vs SMA%d %.4f" % (sym, "ON" if on else "off", signal,
                                                          closes[-1], n, sma))
        hold = sym if on else off
        if hold:
            targets[hold] = round(targets.get(hold, 0.0) + weight, Q)
    total = sum(targets.values())
    if total > 1.0:
        targets = {s: round(w / total, Q) for s, w in targets.items()}
    return LabDecision(slot.key, {s: w for s, w in targets.items() if w > 0}, notes)


_DECIDERS = {
    "noise_momentum": _decide_noise,
    "ibs_overlay": _decide_ibs,
    "calendar_overlay": _decide_calendar,
    "trend_sleeve": _decide_trend,
}


def decide(config, data, as_of, slot: Slot | None = None) -> LabDecision:
    """The target book at as_of, or None targets when no decision is due or
    the bars do not support one. Pure: the same inputs give the same output,
    and bars that have not closed by as_of are never read."""
    cfg = config or {}
    slot = slot or decision_slot(cfg, data, as_of)
    if slot.key is None:
        return LabDecision(None, None, [], slot.reason)
    decider = _DECIDERS.get(mode_of(cfg))
    if decider is None:
        return LabDecision(slot.key, None, [], "mode %r has no single decision" % (cfg.get("mode"),))
    return decider(cfg, data, as_of, slot)


# ── blend: several modes as fixed-weight sleeves of one account ───────────

_BLEND_KEYS = ("blend_sleeves", "blend_regime")
_EPS = 1e-9


@dataclass(frozen=True)
class Sleeve:
    key: str              # "<index>:<mode>": where the sleeve's state lives in the cache
    mode: str
    weight: float
    cfg: dict             # the lane config + the sleeve's overrides + its mode


@dataclass(frozen=True)
class Regime:
    symbol: str
    sma_sessions: int
    above: tuple
    below: tuple


@dataclass(frozen=True)
class BlendConfig:
    sleeves: list
    regime: Regime | None = None
    error: str = ""


def _blend_weights_list(raw, n, what):
    """n non-negative finite weights summing to <= 1, or (None, why)."""
    if not isinstance(raw, (list, tuple)) or len(raw) != n:
        return None, "%s must list %d weights, one per sleeve" % (what, n)
    out = []
    for w in raw:
        try:
            x = float(w)
        except (TypeError, ValueError):
            return None, "%s: %r is not a weight" % (what, w)
        if isinstance(w, bool) or not math.isfinite(x):
            return None, "%s: %r is not a weight" % (what, w)
        if x < 0:
            return None, "%s: %r is negative" % (what, w)
        out.append(x)
    if sum(out) > 1.0 + _EPS:
        return None, "%s sum to %.4f > 1: the engine has no margin" % (what, sum(out))
    return out, ""


def _blend_regime(cfg, n):
    raw = (cfg or {}).get("blend_regime", DEFAULTS["blend_regime"])
    if raw is None or raw == {}:
        return None, ""
    if not isinstance(raw, dict):
        return None, "blend_regime must be an object"
    if not _b({"x": raw.get("enabled", False)}, "x"):
        return None, ""
    symbol = str(raw.get("symbol") or "").strip().upper()
    if not symbol:
        return None, "blend_regime.symbol is empty"
    sma = raw.get("sma_sessions")
    try:
        sma_n = int(sma) if not isinstance(sma, bool) and float(sma) == int(sma) else 0
    except (TypeError, ValueError, OverflowError):
        sma_n = 0
    if sma_n < 1:
        return None, "blend_regime.sma_sessions must be a whole number >= 1, not %r" % (sma,)
    above, why = _blend_weights_list(raw.get("above"), n, "blend_regime.above")
    if why:
        return None, why
    below, why = _blend_weights_list(raw.get("below"), n, "blend_regime.below")
    if why:
        return None, why
    return Regime(symbol, sma_n, tuple(above), tuple(below)), ""


def blend_config(cfg) -> BlendConfig:
    """The validated blend: its sleeves in config order and the optional regime.

    A sleeve's config is the lane config (DEFAULTS + the document's keys),
    then the sleeve's overrides, then its mode, so the default pair runs each
    mode on that mode's own DEFAULTS. Order-plumbing keys (drift band, minimum
    order, haircut, credit flags) are read once, for the whole account, from
    the lane config. Anything malformed refuses the whole blend: guessing
    which sleeve was meant would trade a book nobody asked for.
    """
    cfg = cfg or {}
    raw = cfg.get("blend_sleeves", DEFAULTS["blend_sleeves"])
    if not isinstance(raw, list) or not raw:
        return BlendConfig([], None, "blend_sleeves must be a non-empty list of sleeves")
    base = {k: v for k, v in cfg.items() if k not in _BLEND_KEYS}
    specs = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            return BlendConfig([], None, "sleeve %d is not an object" % i)
        mode = str(s.get("mode") or "").strip().lower()
        if mode == "blend":
            return BlendConfig([], None, "sleeve %d: a blend cannot nest a blend" % i)
        if mode not in SLEEVE_MODES:
            return BlendConfig([], None, "sleeve %d: mode %r is not one of %s"
                               % (i, s.get("mode"), ", ".join(SLEEVE_MODES)))
        overrides = s.get("overrides") if s.get("overrides") is not None else {}
        if not isinstance(overrides, dict):
            return BlendConfig([], None, "sleeve %d: overrides must be an object" % i)
        reserved = sorted(set(overrides) & ({"mode"} | set(_BLEND_KEYS)))
        if reserved:
            return BlendConfig([], None, "sleeve %d: overrides may not set %s" % (i, ", ".join(reserved)))
        specs.append((mode, overrides, s.get("weight")))
    weights, why = _blend_weights_list([w for _, _, w in specs], len(specs), "blend_sleeves weights")
    if why:
        return BlendConfig([], None, why)
    sleeves = [Sleeve("%d:%s" % (i, mode), mode, weights[i], {**base, **overrides, "mode": mode})
               for i, (mode, overrides, _) in enumerate(specs)]
    regime, why = _blend_regime(cfg, len(sleeves))
    if why:
        return BlendConfig([], None, why)
    return BlendConfig(sleeves, regime)


def blend_weights(cfg, data, as_of, sleeves, regime) -> tuple:
    """(weights, note). The static sleeve weights, unless the regime is on and
    armed: then its above or below list, by whether the PRIOR session's
    regular-hours close of the symbol is above its SMA over the last
    sma_sessions prior closes (that close included). Today's bars are never
    read, so the weights are fixed for the whole session. Too little history
    (the engine's 15-minute warm-up is ~62 sessions) -> the static weights."""
    static = [s.weight for s in sleeves]
    if regime is None:
        return static, "static weights"
    day, _ = ny_clock(as_of)
    n = regime.sma_sessions
    sessions = rth_sessions(bars_for(data, regime.symbol), as_of, cfg, max_sessions=n + 1)
    closes = [s.close for s in sessions if day is None or s.day < day]
    result = sma_signal(closes, n)
    if result is None:
        return static, ("blend_regime unarmed: %s has %d prior sessions, SMA%d needs %d; static weights"
                        % (regime.symbol, len(closes), n, n))
    above, sma = result
    return list(regime.above if above else regime.below), (
        "blend_regime: %s prior close %.4f %s SMA%d %.4f -> %s weights"
        % (regime.symbol, closes[-1], "above" if above else "at/below", n, sma, "above" if above else "below"))


@dataclass
class BlendStep:
    acted: list = field(default_factory=list)       # "<index>:<slot key>" of every sleeve whose slot ran
    decided: list = field(default_factory=list)     # sleeve keys whose slot produced a book
    targets: dict | None = None                     # account weights of the legs to trade; None = no trade
    book: dict = field(default_factory=dict)        # sum over sleeves of weight x book
    weights: list = field(default_factory=list)
    state: dict = field(default_factory=dict)       # the cache entry to store once orders are built
    notes: list = field(default_factory=list)
    refused: str = ""


def _scaled(book, weight):
    return {s: weight * float(x) for s, x in (book or {}).items() if float(x) > 0}


def _within_band(book, prev, band):
    """The drift band, per sleeve leg and in the sleeve's own units: a re-size
    of a leg the sleeve already holds by no more than band keeps the last
    traded weight (no trade), as targets_to_orders' band keeps a standalone
    position. Measured from the last TRADED weight, so small steps cannot
    creep past it. Entries and exits are never banded."""
    if not prev:
        return book
    out = dict(book)
    for sym, w in book.items():
        p = float(prev.get(sym, 0.0) or 0.0)
        if p > 0 and float(w) > 0 and round(abs(float(w) - p), Q) <= band:
            out[sym] = p
    return out


def blend_step(config, data, as_of, state=None, held=None) -> BlendStep:
    """One engine step of a blend.

    Every sleeve's slot is evaluated with decision_slot / decide on its own
    config, exactly as the standalone mode would, and deduped against that
    sleeve's own last slot key; a sleeve with no slot keeps its last book.
    When at least one sleeve produced a book, the account book is the sum over
    sleeves of weight x book, and the legs to trade are:

      * every symbol whose weighted contribution from some sleeve changed (a
        new entry, exit, flip or swap, or a new regime weight);
      * a book leg the account does not hold at all (a buy that never filled);
      * a lane symbol the account holds that no sleeve wants.

    Everything else is left alone, so sleeves drift between their own trades:
    no daily rebalance. The drift band (core_band_pct, per sleeve) applies to
    a sleeve's own leg re-sizes in the sleeve's units, never to entries,
    exits or the weight-scaled account order. On a traded symbol, the sleeves that changed it get
    weight x their new book; the sleeves that did not keep their share of what
    the account actually holds, split by their previous contributions. So
    two sleeves on one symbol net into one target, and a held noise leg keeps
    its units while another sleeve trades the same symbol.

    held: {symbol: weight of NAV held}, or a zero-argument callable returning
    it (read only when a sleeve decided). Pure otherwise.
    """
    cfg = config or {}
    state = state if isinstance(state, dict) else {}
    blend = blend_config(cfg)
    if blend.error:
        return BlendStep(state=state, refused=blend.error)
    old = state.get("sleeves") if isinstance(state.get("sleeves"), dict) else {}
    recs, prev_books, new_books = {}, {}, {}
    acted, decided, notes = [], [], []
    for i, sleeve in enumerate(blend.sleeves):
        rec = dict(old[sleeve.key]) if isinstance(old.get(sleeve.key), dict) else {}
        prev = dict(rec["targets"]) if isinstance(rec.get("targets"), dict) else None
        book = prev
        slot = decision_slot(sleeve.cfg, data, as_of)
        if slot.key is not None and slot.key != rec.get("slot"):
            rec["slot"] = slot.key
            acted.append("%d:%s" % (i, slot.key))
            out = decide(sleeve.cfg, data, as_of, slot)
            if out.targets is None:
                notes.append("%s: no trade - %s" % (sleeve.key, out.refused))
            else:
                book = dict(out.targets)
                if sleeve.mode == "noise_momentum" and prev:
                    # Keep the entry units while the direction holds: this
                    # sleeve's legs only, judged against this sleeve's own book.
                    book = hold_overlay_units(book, prev, sleeve.cfg)
                book = _within_band(book, prev, max(0.0, _f(sleeve.cfg, "core_band_pct")))
                decided.append(sleeve.key)
                notes.append("%s: %s" % (sleeve.key, " | ".join(out.notes)))
        if book is not None:
            rec["targets"] = book
        recs[sleeve.key] = rec
        prev_books[sleeve.key] = prev or {}
        new_books[sleeve.key] = book or {}
    new_state = {**state, "sleeves": recs}
    if not decided:
        return BlendStep(acted, decided, None, {}, [], new_state, notes)

    day, _ = ny_clock(as_of)
    stamp = day.isoformat() if day else None
    static = [s.weight for s in blend.sleeves]
    cached = state.get("weights") if isinstance(state.get("weights"), dict) else {}
    if (cached.get("day") == stamp and cached.get("static") == static
            and isinstance(cached.get("weights"), list) and len(cached["weights"]) == len(static)):
        weights, weight_note = [float(w) for w in cached["weights"]], str(cached.get("note") or "")
    else:
        weights, weight_note = blend_weights(cfg, data, as_of, blend.sleeves, blend.regime)
    new_state["weights"] = {"day": stamp, "static": static, "weights": weights, "note": weight_note}
    notes.append(weight_note)

    held_raw = held() if callable(held) else held
    held_w = {str(s).strip().upper(): float(w or 0.0) for s, w in (held_raw or {}).items()}
    keys = [s.key for s in blend.sleeves]
    prev_c, new_c = {}, {}
    for sleeve, weight in zip(blend.sleeves, weights):
        try:
            applied = float(recs[sleeve.key].get("weight"))
        except (TypeError, ValueError):
            applied = weight
        prev_c[sleeve.key] = _scaled(prev_books[sleeve.key], applied)
        new_c[sleeve.key] = _scaled(new_books[sleeve.key], weight)
        recs[sleeve.key]["weight"] = weight
    book: dict = {}
    for k in keys:
        for sym, x in new_c[k].items():
            book[sym] = book.get(sym, 0.0) + x
    book = {s: round(x, Q) for s, x in book.items() if x > _EPS}
    movers: dict = {}
    for k in keys:
        for sym in set(prev_c[k]) | set(new_c[k]):
            if abs(new_c[k].get(sym, 0.0) - prev_c[k].get(sym, 0.0)) > _EPS:
                movers.setdefault(sym, set()).add(k)
    universe = set(strategy_lab_universe(cfg))
    trade = set(movers)
    trade |= {s for s in book if held_w.get(s, 0.0) <= 0}
    trade |= {s for s, w in held_w.items() if w > 0 and s in universe and s not in book}
    targets = {}
    for sym in sorted(trade):
        moved = movers.get(sym, set())
        changed_part = sum(new_c[k].get(sym, 0.0) for k in moved)
        kept_before = sum(prev_c[k].get(sym, 0.0) for k in keys if k not in moved)
        all_before = sum(prev_c[k].get(sym, 0.0) for k in keys)
        kept = kept_before
        if kept_before > 0 and all_before > 0 and held_w.get(sym, 0.0) > 0:
            kept = held_w[sym] * kept_before / all_before
        targets[sym] = round(changed_part + kept, Q)
    return BlendStep(acted, decided, targets, book, weights, new_state, notes)
