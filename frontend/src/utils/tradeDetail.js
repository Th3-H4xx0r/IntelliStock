// View model for the trade detail modal (components/trade/TradeDetailModal.vue).
// The server pairs the orders, does the maths and draws nothing:
// GET /brokerages/{id}/trades/{order_id} returns
//   { brokerage_id, supported, kind: 'trade' | 'unfilled_order', trade }
// (backend/trade_detail.py). This file only turns that into labels, rows and
// chart geometry. Rows whose value is null are left out, never guessed.

import { fmtUsd, fmtPrice, fmtSignedUsd, fmtPct, signClass } from './dashboardAnalytics.js'
import { isOpenOrder, orderSideType, orderStatusLabel } from './orderBook.js'

function num(v) {
  const n = Number(v)
  return v == null || v === '' || !Number.isFinite(n) ? null : n
}

function ms(iso) {
  const t = Date.parse(iso || '')
  return Number.isFinite(t) ? t : null
}

function sentence(s) {
  const t = String(s || '').replace(/_/g, ' ').trim()
  return t ? t[0].toUpperCase() + t.slice(1) : ''
}

/** `3`, `0.5`, `1.25` — trims trailing zeros. */
function qtyNumber(q) {
  const n = Number(q) || 0
  const s = Math.abs(n) >= 100 ? n.toFixed(0) : n.toFixed(Math.abs(n) >= 10 ? 2 : 4)
  return s.includes('.') ? s.replace(/\.?0+$/, '') : s
}

/**
 * A price as a trader reads it: cents always, more only when it has them —
 * `$0.50`, `$0.475`, `$130.00`. (fmtPrice pads every sub-dollar price to four places.)
 */
export function fmtTradePrice(v) {
  const n = num(v)
  if (n == null) return '—'
  if (Math.abs(n) >= 1 || n === 0) return fmtPrice(n)
  const s = Math.abs(n).toFixed(4).replace(/0{1,2}$/, '')
  return `${n < 0 ? '\u2212' : ''}$${s}`
}

function unitOf(trade) {
  return trade?.asset_class === 'us_option' ? 'ct' : 'sh'
}

/** `1 ct`, `25 sh` */
export function qtyText(q, unit) {
  const n = num(q)
  return n == null ? null : `${qtyNumber(Math.abs(n))} ${unit}`
}

// ── Loading ──────────────────────────────────────────────────────────────────

export function tradeDetailPath(brokerageId, orderId) {
  return `/brokerages/${encodeURIComponent(brokerageId)}/trades/${encodeURIComponent(orderId)}`
}

/** apiGet throws `HTTP <status>`; say what that means here. */
export function tradeLoadError(err) {
  const m = /HTTP (\d{3})/.exec(String(err?.message || ''))
  const status = m ? Number(m[1]) : null
  if (status === 404) return "This order wasn't found on the account"
  if (status === 502) return "Couldn't load the trade from Alpaca"
  if (status === 401 || status === 403) return 'Sign in again to see this trade'
  return "Couldn't load this trade"
}

// ── Dates and durations ──────────────────────────────────────────────────────

const DAY_FMT = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' })
const DAY_YEAR_FMT = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
const STAMP_FMT = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const STAMP_YEAR_FMT = new Intl.DateTimeFormat('en-US', {
  month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit',
})
const CLOCK_FMT = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit' })

/** `Dec 3`, with the year when it isn't this year. */
export function dayText(iso, now = Date.now()) {
  const t = ms(iso)
  if (t == null) return null
  const d = new Date(t)
  return (d.getFullYear() === new Date(now).getFullYear() ? DAY_FMT : DAY_YEAR_FMT).format(d)
}

/** `Dec 3, 10:14 AM`, with the year when it isn't this year. */
export function stampText(iso, now = Date.now()) {
  const t = ms(iso)
  if (t == null) return null
  const d = new Date(t)
  return (d.getFullYear() === new Date(now).getFullYear() ? STAMP_FMT : STAMP_YEAR_FMT).format(d)
}

/** `Under a day`, `1 day`, `12 days` */
export function daysText(n) {
  const d = num(n)
  if (d == null || d < 0) return null
  if (d < 1) return 'Under a day'
  const r = Math.round(d)
  return r === 1 ? '1 day' : `${r} days`
}

/** Seconds from submit to fill: `Instant`, `42s`, `3m 5s`, `2h 10m`, `3d 4h` */
export function durationText(seconds) {
  const s = num(seconds)
  if (s == null || s < 0) return null
  if (s < 1) return 'Instant'
  if (s < 60) return `${Math.round(s)}s`
  if (s < 3600) {
    const m = Math.floor(s / 60)
    const r = Math.round(s % 60)
    return r ? `${m}m ${r}s` : `${m}m`
  }
  if (s < 86_400) {
    const h = Math.floor(s / 3600)
    const m = Math.round((s % 3600) / 60)
    return m ? `${h}h ${m}m` : `${h}h`
  }
  const d = Math.floor(s / 86_400)
  const h = Math.round((s % 86_400) / 3600)
  return h ? `${d}d ${h}h` : `${d}d`
}

function daysBetween(fromIso, toIso) {
  const a = ms(fromIso)
  const b = ms(toIso)
  return a == null || b == null || b < a ? null : (b - a) / 86_400_000
}

// ── Header ───────────────────────────────────────────────────────────────────

const CLOSE_WORDS = { expired: 'Expired', assigned: 'Assigned', exercised: 'Exercised', closed: 'Closed' }

/** The tapped order inside `attempts` (an unfilled order is the only one). */
export function tappedAttempt(trade) {
  const list = Array.isArray(trade?.attempts) ? trade.attempts : []
  return list.find(a => a?.tapped) || (trade?.status === 'unfilled' ? list[0] || null : null)
}

/** `Open`, `Closed`, `Expired`, `Assigned`, `Exercised`, `Not filled` */
export function statusWord(trade) {
  if (!trade) return ''
  if (trade.status === 'unfilled') return 'Not filled'
  if (trade.status === 'open') return 'Open'
  return CLOSE_WORDS[trade.close_reason] || 'Closed'
}

/** `Closed · Dec 3 → Dec 7 · 4 days`, `Open · Since Dec 3 · 6 days`, `Not filled · Canceled · Placed Dec 3` */
export function statusLine(trade, now = Date.now()) {
  if (!trade) return ''
  const parts = [statusWord(trade)]
  if (trade.status === 'unfilled') {
    const a = tappedAttempt(trade)
    if (a) parts.push(orderStatusLabel(a))
    const placed = dayText(a?.submitted_at, now)
    if (placed) parts.push(`Placed ${placed}`)
    return parts.join(' · ')
  }
  const opened = dayText(trade.opened_at, now)
  const closed = dayText(trade.closed_at, now)
  if (trade.status === 'open') {
    if (opened) parts.push(`Since ${opened}`)
  } else if (opened && closed) {
    parts.push(opened === closed ? opened : `${opened} → ${closed}`)
  } else if (closed) {
    parts.push(closed)
  }
  const held = num(trade.math?.days_held) ?? daysBetween(trade.opened_at, trade.status === 'open' ? new Date(now).toISOString() : trade.closed_at)
  const days = daysText(held)
  if (days) parts.push(days)
  return parts.join(' · ')
}

/** `Short · 1 ct`, `Long · 25 sh`, `Buy · Limit · 1 ct at $1.20` */
export function positionLine(trade) {
  if (!trade) return ''
  const unit = unitOf(trade)
  if (trade.status === 'unfilled') {
    const a = tappedAttempt(trade)
    const parts = [a ? orderSideType(a) : null, qtyText(a?.qty ?? trade.qty, unit)].filter(Boolean)
    const limit = num(a?.limit_price)
    const line = parts.join(' · ')
    return limit != null ? `${line} at ${fmtTradePrice(limit)}` : line
  }
  return [sentence(trade.direction), qtyText(trade.qty, unit)].filter(Boolean).join(' · ')
}

// ── Profit ───────────────────────────────────────────────────────────────────

/**
 * The headline figure. A null total is never filled in: an incomplete trade
 * says so instead of guessing a profit.
 * Returns { headline, pct, tone, caption }.
 */
export function pnlView(trade) {
  if (!trade) return null
  if (trade.status === 'unfilled') {
    const a = tappedAttempt(trade)
    return {
      headline: 'No fill',
      pct: null,
      tone: 'text-slate-300',
      caption: a && isOpenOrder(a) ? 'Still working at the broker' : 'Nothing traded, so there is no profit or loss',
    }
  }
  const p = trade.pnl || {}
  const total = num(p.total)
  if (total == null) {
    return {
      // Only a trade whose opening is out of reach is "incomplete"; an open
      // trade whose latest price could not be read is not.
      headline: trade.incomplete ? 'Incomplete history' : 'No profit figure',
      pct: null,
      tone: 'text-slate-300',
      caption: trade.incomplete
        ? "The opening order is older than the history we can read, so no profit is shown"
        : "Profit isn't available for this trade",
    }
  }
  const pctVal = num(p.pct)
  const basis = p.pct_basis === 'premium' ? 'of premium' : p.pct_basis === 'cost' ? 'of cost' : ''
  const realized = num(p.realized)
  const unrealized = num(p.unrealized)
  let caption
  if (p.final) caption = 'Realized'
  else if (realized != null && Math.abs(realized) >= 0.005 && unrealized != null) {
    caption = `${fmtSignedUsd(realized)} realized · ${fmtSignedUsd(unrealized)} unrealized`
  } else caption = 'Unrealized, at the latest price'
  return {
    headline: fmtSignedUsd(total),
    pct: pctVal == null ? null : [fmtPct(pctVal), basis].filter(Boolean).join(' '),
    tone: signClass(total),
    caption,
  }
}

/** The chart line's colour follows the trade's result; grey when there is none. */
export function lineColor(trade) {
  const total = num(trade?.pnl?.total)
  if (total == null || Math.abs(total) < 0.005) return '#a1a1aa'
  return total > 0 ? '#4cc38a' : '#e5484d'
}

// ── Sections ─────────────────────────────────────────────────────────────────

/** The fills, oldest first, as the server ordered them. */
export function legRows(trade) {
  const unit = unitOf(trade)
  return (Array.isArray(trade?.legs) ? trade.legs : []).map((l, i) => ({
    key: l.order_id ? `${l.order_id}-${i}` : `leg-${i}`,
    label: l.label || sentence(l.kind),
    qty: qtyText(l.qty, unit) || '—',
    price: fmtTradePrice(l.price),
    when: stampText(l.at) || '—',
    amount: fmtSignedUsd(num(l.amount)),
    tone: signClass(num(l.amount)),
    tapped: !!l.tapped,
  }))
}

function rows(list) {
  return list
    .filter(([, v]) => v != null && v !== '' && v !== '—')
    .map(([label, value, tone]) => (tone ? { label, value, tone } : { label, value }))
}

const pctPlain = v => (num(v) == null ? null : fmtPct(num(v), { signed: false }))
const pctSigned = v => (num(v) == null ? null : fmtPct(num(v)))
const usd = v => (num(v) == null ? null : fmtUsd(num(v)))
const price = v => (num(v) == null ? null : fmtTradePrice(v))

/** The maths: label/value pairs, nulls left out. */
export function mathRows(trade) {
  if (!trade) return []
  const m = trade.math || {}
  const o = trade.option || null
  const assigned = trade.assigned && num(trade.assigned.shares) != null
    ? `${qtyNumber(trade.assigned.shares)} sh at ${fmtTradePrice(trade.assigned.price)}`
    : null
  return rows([
    ['Strike', o ? price(o.strike) : null],
    ['Expiration', o?.expiration ? dayText(`${o.expiration}T12:00:00`) : null],
    ['Assigned', assigned],
    ['Premium collected', usd(m.premium_collected)],
    ['Breakeven', price(m.breakeven)],
    ['Collateral', usd(m.collateral)],
    ['Return on collateral', pctSigned(m.return_on_collateral_pct), num(m.return_on_collateral_pct) == null ? null : signClass(m.return_on_collateral_pct)],
    ['Annualized', pctSigned(m.annualized_pct), num(m.annualized_pct) == null ? null : signClass(m.annualized_pct)],
    ['Max profit captured', pctPlain(m.pct_of_max_profit)],
    ['Average entry', price(m.avg_entry_price)],
    ['Average exit', price(m.avg_exit_price)],
    ['Cost basis', usd(m.cost_basis)],
    ['Proceeds', usd(m.proceeds)],
    ['Latest price', price(m.mark_price)],
    ['Days held', daysText(m.days_held)],
    ['Days to expiry at open', wholeDays(m.dte_at_open)],
    ['Cushion to strike at open', pctPlain(m.cushion_at_open_pct)],
    ['Cushion to strike at close', pctPlain(m.cushion_at_close_pct)],
  ])
}

function wholeDays(v) {
  const n = num(v)
  if (n == null || n < 0) return null
  const r = Math.round(n)
  return r === 1 ? '1 day' : `${r} days`
}

function scoreText(v) {
  const n = num(v)
  if (n == null) return null
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/\.?0+$/, '')
}

/** Why the bot traded: one entry per decision the server matched to a leg. */
export function reasoningRows(trade) {
  return (Array.isArray(trade?.reasoning) ? trade.reasoning : [])
    .filter(r => r && String(r.reason || '').trim())
    .map((r, i) => ({
      key: `r-${i}`,
      side: sentence(r.side),
      when: stampText(r.at),
      strategy: r.strategy || null,
      reason: String(r.reason).trim(),
      score: scoreText(r.score),
      source: r.source || null,
    }))
}

const TIF_LABELS = {
  day: 'Day', gtc: 'Good till canceled', ioc: 'Immediate or cancel', fok: 'Fill or kill', opg: 'Market open', cls: 'Market close',
}
function tifText(v) {
  if (!v) return null
  return TIF_LABELS[String(v).toLowerCase()] || String(v).toUpperCase()
}
function typeText(v) {
  return v ? orderSideType({ type: v }) || null : null
}

/**
 * Order mechanics: one block per filled order (expiries and assignments have
 * no order and are left to the legs), then the orders that never filled.
 */
export function orderBlocks(trade) {
  if (!trade) return []
  const unit = unitOf(trade)
  const fills = (Array.isArray(trade.legs) ? trade.legs : [])
    .filter(l => l?.order_id)
    .map((l, i) => ({
      key: `fill-${l.order_id}-${i}`,
      title: l.label || sentence(l.kind),
      subtitle: 'Filled',
      tapped: !!l.tapped,
      rows: rows([
        ['Order type', typeText(l.type)],
        ['Filled', qtyText(l.qty, unit)],
        ['Fill price', price(l.price)],
        ['Limit price', price(l.limit_price)],
        ['Time in force', tifText(l.time_in_force)],
        ['Submitted', stampText(l.submitted_at)],
        ['Filled at', stampText(l.at)],
        ['Time to fill', durationText(l.seconds_to_fill)],
        ['Order ID', String(l.order_id)],
      ]),
    }))
  const attempts = (Array.isArray(trade.attempts) ? trade.attempts : []).map((a, i) => ({
    key: `att-${a.order_id || i}-${i}`,
    title: orderSideType(a) || 'Order',
    subtitle: orderStatusLabel(a),
    tapped: !!a.tapped,
    rows: rows([
      ['Quantity', qtyText(a.qty, unit)],
      ['Limit price', price(a.limit_price)],
      ['Stop price', price(a.stop_price)],
      ['Time in force', tifText(a.time_in_force)],
      ['Submitted', stampText(a.submitted_at)],
      ['Ended', stampText(a.ended_at)],
      ['Order ID', a.order_id ? String(a.order_id) : null],
    ]),
  }))
  return [...fills, ...attempts]
}

/** The market around the trade. */
export function marketRows(trade) {
  if (!trade) return []
  const c = trade.context || {}
  const u = trade.underlying || trade.symbol || 'Stock'
  const toneOf = v => (num(v) == null ? null : signClass(v))
  return rows([
    [`${u} at open`, price(c.underlying_at_open)],
    [trade.status === 'open' ? `${u} now` : `${u} at close`, price(c.underlying_at_close)],
    [`${u} change`, pctSigned(c.underlying_change_pct), toneOf(c.underlying_change_pct)],
    ['SPY change', pctSigned(c.spy_change_pct), toneOf(c.spy_change_pct)],
    [`${u} high`, price(c.underlying_high)],
    [`${u} low`, price(c.underlying_low)],
    ['Touched the strike', c.touched_strike == null ? null : (c.touched_strike ? 'Yes' : 'No')],
  ])
}

export function noteList(trade) {
  return (Array.isArray(trade?.notes) ? trade.notes : []).map(n => String(n || '').trim()).filter(Boolean)
}

// ── Chart ────────────────────────────────────────────────────────────────────

function usableSeries(s) {
  return !!s && Array.isArray(s.points) && s.points.filter(p => ms(p?.ts) != null && num(p?.value) != null).length >= 2
}

/**
 * The chart views that have data. The Stock | Option switch shows only when
 * both do; the stock view comes first and is the default.
 */
export function chartViews(trade) {
  const s = trade?.series || {}
  const out = []
  if (usableSeries(s.underlying)) out.push({ key: 'underlying', label: trade?.asset_class === 'us_option' ? 'Stock' : 'Price' })
  if (usableSeries(s.contract)) out.push({ key: 'contract', label: 'Option' })
  return out
}

const TF_MS = { '5Min': 5 * 60_000, '30Min': 30 * 60_000, '1Hour': 3_600_000, '1Day': 86_400_000 }
const NY_PARTS = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: 'numeric', day: 'numeric' })

/** The New York calendar day of an instant, as a day number. */
function nyDay(t) {
  const p = Object.fromEntries(NY_PARTS.formatToParts(new Date(t)).map(x => [x.type, x.value]))
  return Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day)) / 86_400_000
}

function weekdaysBetween(d1, d2) {
  if (d2 - d1 > 8) return 2
  let n = 0
  for (let d = d1 + 1; d < d2; d++) {
    const wd = new Date(d * 86_400_000).getUTCDay()
    if (wd !== 0 && wd !== 6) n += 1
  }
  return n
}

/**
 * True when no prints between two bars is more than the market being shut:
 * inside one day, more than three bars missing; across days, a weekday with
 * no bar (two, for daily bars, so a market holiday is not a gap). Overnight
 * and weekends are not gaps.
 */
export function isGap(prevMs, nextMs, timeframe) {
  const a = nyDay(prevMs)
  const b = nyDay(nextMs)
  if (a === b) return timeframe !== '1Day' && nextMs - prevMs > 3 * (TF_MS[timeframe] || TF_MS['1Hour'])
  return weekdaysBetween(a, b) > (timeframe === '1Day' ? 1 : 0)
}

/**
 * Geometry for one series, plotted by bar index (no overnight dead space, as
 * the stock chart does). A gap breaks the line with an empty slot; it is
 * never bridged. Markers sit on the bar nearest their time.
 * Returns { data: [[x, y|null]], ts: [ms|null], markers, levels, bands, bounds }.
 */
export function chartModel(series) {
  const pts = (Array.isArray(series?.points) ? series.points : [])
    .map(p => ({ t: ms(p?.ts), v: num(p?.value) }))
    .filter(p => p.t != null && p.v != null)
    .sort((a, b) => a.t - b.t)
  const tf = series?.timeframe
  const data = []
  const ts = []
  pts.forEach((p, i) => {
    if (i && isGap(pts[i - 1].t, p.t, tf)) {
      data.push([data.length, null])
      ts.push(null)
    }
    data.push([data.length, p.v])
    ts.push(p.t)
  })

  function nearestX(t) {
    let best = null
    let bestD = Infinity
    ts.forEach((v, i) => {
      if (v == null) return
      const d = Math.abs(v - t)
      if (d < bestD) { bestD = d; best = i }
    })
    return best
  }

  const span = Math.max(1, data.length - 1)
  const placed = []
  const markers = []
  for (const m of Array.isArray(series?.markers) ? series.markers : []) {
    const t = ms(m?.ts)
    const y = num(m?.value)
    if (t == null || y == null) continue
    const x = nearestX(t)
    if (x == null) continue
    const below = m.side === 'buy'
    // Labels on the same side that would sit on top of each other step out.
    const stack = placed.filter(p => p.below === below && Math.abs(p.x - x) <= span * 0.12).length
    placed.push({ x, below })
    // A label at either edge grows inward rather than off the chart.
    const frac = x / span
    const anchor = frac < 0.12 ? 'start' : frac > 0.88 ? 'end' : 'middle'
    markers.push({ x, y, label: String(m.label || ''), side: m.side === 'buy' ? 'buy' : 'sell', kind: m.kind || null, below, stack, anchor })
  }

  // A level that cannot share an axis with the prices (an option's limit on
  // the stock chart) would flatten the line; it is left to the order details.
  const lo0 = pts.length ? Math.min(...pts.map(p => p.v)) : null
  const hi0 = pts.length ? Math.max(...pts.map(p => p.v)) : null
  const fits = v => lo0 == null || (v >= lo0 * 0.5 && v <= hi0 * 1.5)
  const levels = (Array.isArray(series?.levels) ? series.levels : [])
    .filter(l => num(l?.value) != null && fits(num(l.value)))
    .map(l => ({ y: num(l.value), label: String(l.label || ''), kind: l.kind || null }))

  const values = [
    ...pts.map(p => p.v),
    ...markers.map(m => m.y),
    ...levels.map(l => l.y),
  ]
  const rawBands = (Array.isArray(series?.bands) ? series.bands : []).filter(b => num(b?.low) != null || num(b?.high) != null)
  for (const b of rawBands) {
    if (num(b.low) != null) values.push(num(b.low))
    if (num(b.high) != null) values.push(num(b.high))
  }
  let bounds = null
  if (values.length) {
    let lo = Math.min(...values)
    let hi = Math.max(...values)
    const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.02 || 1
    lo -= pad
    hi += pad
    if (lo < 0 && Math.min(...values) >= 0) lo = 0
    bounds = { min: lo, max: hi }
  }
  const bands = bounds
    ? rawBands.map(b => ({
      y: Math.max(bounds.min, num(b.low) ?? bounds.min),
      y2: Math.min(bounds.max, num(b.high) ?? bounds.max),
      kind: b.kind || 'risk',
    })).filter(b => b.y2 > b.y)
    : []

  // Level labels go on the side with fewer fills sitting on a level's line.
  const yGap = bounds ? (bounds.max - bounds.min) * 0.12 : 0
  const onALevel = mk => levels.some(l => Math.abs(l.y - mk.y) <= yGap)
  const nearLeft = markers.filter(mk => mk.x / span < 0.3 && onALevel(mk)).length
  const nearRight = markers.filter(mk => mk.x / span > 0.7 && onALevel(mk)).length
  const levelSide = nearLeft > nearRight ? 'right' : 'left'

  return { data, ts, markers, levels, levelSide, bands, bounds, timeframe: tf || null }
}

function sameLocalDay(ts) {
  const real = (ts || []).filter(t => t != null)
  if (!real.length) return true
  const a = new Date(real[0])
  const b = new Date(real[real.length - 1])
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** Axis and tooltip time for a bar index: the nearest real bar's time. */
export function timeAtIndex(model, x, { long = false } = {}) {
  const ts = model?.ts || []
  if (!ts.length) return ''
  const i = Math.min(Math.max(Math.round(Number(x) || 0), 0), ts.length - 1)
  let t = ts[i]
  for (let k = 1; t == null && k < ts.length; k++) t = ts[i - k] ?? ts[i + k] ?? null
  if (t == null) return ''
  const d = new Date(t)
  const daily = model.timeframe === '1Day'
  if (long) return daily ? DAY_FMT.format(d) : STAMP_FMT.format(d)
  // Five-minute bars inside one day are told apart by the clock.
  if (model.timeframe === '5Min' && sameLocalDay(model.ts)) return CLOCK_FMT.format(d)
  return DAY_FMT.format(d)
}

/**
 * The x-axis label for the tick at `x`, blank when the tick before it
 * (`step` bars earlier) reads the same, so a day is named once.
 */
export function axisLabel(model, x, step) {
  const text = timeAtIndex(model, x)
  const s = Number(step)
  if (!(s > 0) || Number(x) - s < -1e-9) return text
  return timeAtIndex(model, Number(x) - s) === text ? '' : text
}

// ── Everything the modal shows ───────────────────────────────────────────────

/**
 * The whole screen from one response. `supported: false` for a non-Alpaca
 * account; `empty: true` when the server sent no trade.
 */
export function tradeView(body, now = Date.now()) {
  if (!body || body.supported === false) return { supported: false }
  const trade = body.trade
  if (!trade) return { supported: true, empty: true }
  const unfilled = body.kind === 'unfilled_order' || trade.status === 'unfilled'
  return {
    supported: true,
    empty: false,
    unfilled,
    title: trade.title || trade.symbol || 'Trade',
    symbol: trade.symbol || null,
    statusLine: statusLine(trade, now),
    positionLine: positionLine(trade),
    incomplete: !!trade.incomplete,
    pnl: pnlView(trade),
    color: lineColor(trade),
    views: chartViews(trade),
    legs: legRows(trade),
    math: mathRows(trade),
    reasoning: reasoningRows(trade),
    orders: orderBlocks(trade),
    market: marketRows(trade),
    notes: noteList(trade),
    // What the option view's tooltip multiplies a premium by.
    positionSize: (num(trade.qty) || 0) * (num(trade.multiplier) || 1),
  }
}
