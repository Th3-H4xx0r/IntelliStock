// Display helpers for tennis instances (paper trading). Pure: no fetch, no DOM.
import { edgeChip, pct, signedPct, toneOf, whenLocal } from './tennis.js'

export const SKIP_LABELS = {
  no_edge: 'the price was too close to the model',
  outside_strategy: "outside this strategy's rules",
  no_kalshi_market: 'Kalshi has no market for this match',
  no_quote: 'no Kalshi price yet',
  stale_quote: 'the Kalshi price was too old to trust',
  started: 'the match had already started',
  no_price: 'no usable Kalshi price before the start',
  too_small: 'the stake would not buy one contract',
  no_forecast: 'no forecast was issued',
}

const DEMO_LABELS = {
  no_account: 'Paper only', unsent: 'Sending', pending: 'Sending', rejected: 'Order refused', resting: 'Order resting',
  executed: 'Order filled', filled: 'Order filled', canceled: 'Order cancelled',
}

export function dollars(cents, signed = false) {
  if (cents == null || Number.isNaN(Number(cents))) return '—'
  const n = Number(cents)
  const body = '$' + (Math.abs(n) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (n < 0) return '−' + body
  return signed && n > 0 ? '+' + body : body
}

const num = (v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v))

/** The account value to headline: open bets at the live price when the server sends it. */
function markedCents(s) {
  return num(s?.marked_equity_cents) ?? num(s?.equity_cents)
}

export function instanceRow(inst, presets = []) {
  const s = inst.summary || {}
  const lost = (s.settled || 0) - (s.won || 0)
  const preset = presets.find((p) => p.id === inst.preset)
  const start = num(s.start_cents) ?? (num(inst.config?.bankroll_dollars) == null ? null : inst.config.bankroll_dollars * 100)
  const value = markedCents(s)
  const profit = start != null && value != null ? value - start : num(s.pnl_cents)
  return {
    id: inst.id,
    name: inst.name,
    strategy: preset ? preset.name : 'Custom',
    status: inst.crashed ? 'Crashed' : inst.running ? 'Running' : 'Stopped',
    dot: inst.crashed ? 'ui-dot-error' : inst.running ? 'ui-dot-live' : 'ui-dot-off',
    account: inst.account ? inst.account.name : 'Paper only',
    equity: dollars(value),
    pnl: dollars(profit, true),
    pnlPct: start ? signedPct(profit / start) : '—',
    pnlTone: toneOf(profit, 'text-slate-400'),
    record: s.bets ? `${s.won} won, ${lost} lost, ${s.open} open` : 'No bets yet',
    roi: pct(s.roi),
    running: Boolean(inst.running),
  }
}

function demoLabel(trade) {
  const demo = trade.demo || {}
  if (demo.closed && demo.status !== 'rejected') return `Filled ${demo.filled || 0} of ${trade.contracts}`
  return DEMO_LABELS[demo.status] || (demo.status ? `Order ${demo.status}` : '—')
}

/** A contract price as Kalshi shows it: "73¢", "58.5¢". */
export function cents(value) {
  const n = num(value)
  if (n == null) return '—'
  const r = Math.round(n * 10) / 10
  return `${Number.isInteger(r) ? r.toFixed(0) : r.toFixed(1)}¢`
}

/** The live price against the price paid, in cents per contract. */
export function priceChange(entry, mark) {
  if (num(entry) == null || num(mark) == null) return { label: '—', tone: 'text-slate-400' }
  const d = Math.round((mark - entry) * 10) / 10
  if (d === 0) return { label: '0¢', tone: 'text-slate-400' }
  return { label: `${d > 0 ? '+' : '−'}${cents(Math.abs(d))}`, tone: toneOf(d) }
}

/** Whether a match has started, from the venue's state and the clock. */
export function matchChip(state, start, now = new Date().toISOString()) {
  if (state === 'live') return { label: 'Live', dot: 'ui-dot-live' }
  if (state === 'closed') return { label: 'Finished', dot: 'ui-dot-off' }
  if (!start) return null
  if (Date.parse(start) > Date.parse(now)) return { label: 'Not started', dot: '' }
  if (state === 'open') return { label: 'Start time passed', dot: 'ui-dot-warn' }
  return { label: 'Started', dot: 'ui-dot-off' }
}

const backed = (t) => (t.side === 'b' ? t.b_name : t.a_name) || 'Player'
const other = (t) => (t.side === 'b' ? t.a_name : t.b_name) || 'Player'
const whereOf = (t) => [(t.tour || '').toUpperCase(), t.tournament].filter(Boolean).join(' · ')
const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s)

/**
 * The news check's one line for a bet or a pass: what it read and how far it moved the model for the
 * player backed, or why it failed. Empty when there was no check or nothing to say.
 */
export function newsLine(trade) {
  const news = trade?.news
  if (!news) return ''
  const summary = String(news.assessment?.summary || '').trim()
  if (!summary) return news.error ? `News check failed: ${news.error}` : ''
  const shift = num(news.shift) || 0
  if (!shift) return `News: ${summary}`
  const points = Math.round((trade.side === 'b' ? -shift : shift) * 1000) / 10
  return `News: ${summary} Model moved ${points > 0 ? '+' : '−'}${Math.abs(points)} pts for ${backed(trade)}`
}

/** One bet, as its card shows it: the price paid and now, model against market, edge and P/L. */
export function betView(trade, now = new Date().toISOString(), timeZone) {
  const contracts = num(trade.contracts) || 0
  const stake = num(trade.stake_cents) || 0
  const fee = num(trade.fee_cents) || 0
  const cost = stake + fee
  const settled = trade.status === 'settled'
  const voided = trade.status === 'void'
  const mark = settled ? (trade.won ? 100 : 0) : num(trade.mark_cents)
  const value = num(trade.value_cents) ?? (mark == null ? null : contracts * mark)
  let pnl = null
  if (settled) pnl = num(trade.pnl_cents)
  else if (voided) pnl = 0
  else pnl = num(trade.unrealized_cents) ?? (value == null ? null : value - cost)
  const p = num(trade.p) ?? (num(trade.p_a) == null ? null : trade.side === 'b' ? 1 - trade.p_a : trade.p_a)
  let outcome = { label: 'Open', tone: 'neutral' }
  if (settled) outcome = trade.won ? { label: 'Won', tone: 'gain' } : { label: 'Lost', tone: 'loss' }
  else if (voided) outcome = { label: 'Void, stake returned', tone: 'neutral' }
  return {
    id: trade.id,
    player: backed(trade),
    opponent: other(trade),
    where: whereOf(trade),
    start: whenLocal(trade.scheduled_start, timeZone),
    match: settled || voided ? { label: 'Finished', dot: 'ui-dot-off' } : matchChip(trade.state, trade.scheduled_start, now),
    bought: `${contracts} @ ${cents(trade.price_cents)}`,
    nowLabel: settled ? 'Settled at' : 'Price now',
    now: voided ? '—' : cents(mark),
    change: voided ? priceChange(null, null) : priceChange(trade.price_cents, mark),
    model: pct(p),
    market: pct(num(trade.price_cents) == null ? null : trade.price_cents / 100),
    edge: edgeChip(trade.edge),
    stake: dollars(stake),
    fee: dollars(fee),
    value: settled || voided ? '—' : dollars(value),
    toWin: dollars(num(trade.to_win_cents) ?? contracts * 100 - cost),
    pnl: dollars(pnl, true),
    pnlTone: toneOf(pnl, 'text-slate-400'),
    pnlPct: pnl == null || !cost ? '' : signedPct(pnl / cost),
    outcome,
    demo: trade.demo ? { label: demoLabel(trade), tone: 'neutral' } : null,
    demoError: trade.demo?.error || '',
    news: newsLine(trade),
    open: !settled && !voided,
    startAt: trade.scheduled_start || '',
    settledAt: trade.settled_at || trade.decided_at || '',
  }
}

const EDGE_TONES = { gain: 'text-gain', loss: 'text-loss', neutral: 'text-slate-400' }

/** A match the instance passed on: why, and the edge it saw. */
export function passView(trade, timeZone) {
  const price = num(trade.price_cents)
  return {
    id: trade.id,
    title: `${trade.a_name || 'Player A'} v ${trade.b_name || 'Player B'}`,
    where: whereOf(trade),
    start: whenLocal(trade.scheduled_start, timeZone),
    reason: capital(SKIP_LABELS[trade.reason] || String(trade.reason || 'no reason given').replace(/_/g, ' ')),
    backing: price == null ? backed(trade) : `${backed(trade)} at ${cents(price)}`,
    edge: edgeChip(trade.edge),
    edgeTone: EDGE_TONES[edgeChip(trade.edge).tone],
    news: newsLine(trade),
  }
}

/** The book split for the page: open bets by start time, settled bets newest first, passes apart. */
export function bookView(trades, now = new Date().toISOString(), timeZone) {
  const list = trades || []
  const bets = list.filter((t) => t.action === 'buy').map((t) => betView(t, now, timeZone))
  return {
    open: bets.filter((b) => b.open).sort((x, y) => x.startAt.localeCompare(y.startAt)),
    settled: bets.filter((b) => !b.open).sort((x, y) => y.settledAt.localeCompare(x.settledAt)),
    passed: list.filter((t) => t.action !== 'buy').map((t) => passView(t, timeZone)),
  }
}

/** fixture_key -> the player backed, for the matches this instance has bet on. */
export function betFixtures(trades) {
  return new Map((trades || []).filter((t) => t.action === 'buy' && t.fixture_key).map((t) => [t.fixture_key, backed(t)]))
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

/** The stat tiles beside the value chart. Every field the server has not sent shows a dash. */
export function summaryTiles(summary) {
  const s = summary || {}
  const settled = num(s.settled)
  const won = num(s.won)
  const winRate = num(s.win_rate) ?? (settled ? won / settled : null)
  const plain = 'text-slate-100'
  return [
    { key: 'cash', label: 'Cash', value: dollars(s.cash_cents), sub: 'Free to bet', tone: plain },
    { key: 'risk', label: 'At risk', value: dollars(s.at_risk_cents),
      sub: num(s.open) == null ? 'In open bets' : plural(s.open, 'open bet', 'open bets'), tone: plain },
    { key: 'open', label: 'Open bets P/L', value: dollars(s.unrealized_cents, true), sub: 'At the live Kalshi price',
      tone: toneOf(s.unrealized_cents) },
    { key: 'settled', label: 'Settled P/L', value: dollars(s.pnl_cents, true),
      sub: settled == null ? 'Bets that have finished' : `${settled} settled`, tone: toneOf(s.pnl_cents) },
    { key: 'record', label: 'Record', value: settled ? `${won}–${settled - won}` : '—',
      sub: winRate == null ? 'No results yet' : `${pct(winRate)} won`, tone: plain },
    { key: 'roi', label: 'Return on stakes', value: signedPct(s.roi), sub: 'Per dollar staked, settled bets',
      tone: toneOf(s.roi) },
    { key: 'edge', label: 'Average edge', value: signedPct(s.avg_edge), sub: 'Model over the price paid', tone: toneOf(s.avg_edge) },
    { key: 'expected', label: 'Model expects', value: dollars(s.expected_cents, true), sub: 'Expected profit on open bets',
      tone: toneOf(s.expected_cents) },
  ]
}

/**
 * GET /tennis/instances/{id}/equity and the summary, in the shape PortfolioChart draws:
 * dollars, oldest first, ending at the live value. One point is drawn as a flat line to now.
 */
export function equityHistory(equity, summary, now = new Date().toISOString()) {
  const points = (equity?.points || [])
    .map((p) => [Date.parse(p.t), num(p.equity_cents)])
    .filter(([t, v]) => Number.isFinite(t) && v != null)
    .sort((x, y) => x[0] - y[0])
  const live = markedCents(summary)
  const at = Date.parse(now)
  if (points.length && Number.isFinite(at) && at > points[points.length - 1][0]) {
    points.push([at, live ?? points[points.length - 1][1]])
  }
  const startCents = num(equity?.start_cents) ?? num(summary?.start_cents) ?? (points.length ? points[0][1] : null)
  const currentCents = live ?? (points.length ? points[points.length - 1][1] : null)
  const change = startCents != null && currentCents != null ? (currentCents - startCents) / 100 : null
  return {
    timestamps: points.map(([t]) => t),
    values: points.map(([, v]) => v / 100),
    current_value: currentCents == null ? null : currentCents / 100,
    open_value: startCents == null ? null : startCents / 100,
    change_abs: change,
    change_pct: change != null && startCents ? (change / (startCents / 100)) * 100 : null,
  }
}

// Some routes answer [status, body]; take the body either way.
const bodyOf = (b) => (Array.isArray(b) && b.length === 2 && typeof b[0] === 'number' ? b[1] : b)

/** The linked Kalshi demo account: its name, value, cash and how many positions it holds. */
export function demoView(account, portfolio, positions) {
  if (!account) return null
  const pf = bodyOf(portfolio)
  const pos = bodyOf(positions)
  const count = pos ? num(pos.count) ?? (Array.isArray(pos.positions) ? pos.positions.length : null) : null
  return {
    name: account.name || 'Kalshi demo account',
    value: dollars(num(pf?.value) == null ? null : pf.value * 100),
    cash: dollars(num(pf?.cash) == null ? null : pf.cash * 100),
    positions: count == null ? '—' : String(count),
  }
}

const round = (n, places) => Number(Number(n).toFixed(places))

export function configToForm(c) {
  return {
    bankroll: c.bankroll_dollars, minEdge: round(c.min_edge * 100, 2), kelly: round(c.kelly_fraction * 100, 2),
    maxStake: round(c.max_stake_frac * 100, 2), minPrice: c.min_price_cents, maxPrice: c.max_price_cents,
    side: c.side, minConfidence: round(c.min_confidence * 100, 2),
    atp: c.tours.includes('atp'), wta: c.tours.includes('wta'),
    newsMode: c.news_mode === 'adjust' ? 'adjust' : 'off', newsModel: c.news_model || '',
  }
}

export function formToConfig(f) {
  return {
    bankroll_dollars: Number(f.bankroll), min_edge: round(Number(f.minEdge) / 100, 6),
    kelly_fraction: round(Number(f.kelly) / 100, 6), max_stake_frac: round(Number(f.maxStake) / 100, 6),
    min_price_cents: Number(f.minPrice), max_price_cents: Number(f.maxPrice), side: f.side,
    min_confidence: round(Number(f.minConfidence) / 100, 6),
    tours: [f.atp && 'atp', f.wta && 'wta'].filter(Boolean),
    news_mode: f.newsMode === 'adjust' ? 'adjust' : 'off', news_model: String(f.newsModel || '').trim(),
  }
}

export function demoAccounts(accounts) {
  return (accounts || [])
    .filter((a) => a.brokerage_type === 'kalshi' && (a.kalshi_environment || a.environment) === 'demo')
    .map((a) => ({ id: a.id, name: a.account_name || a.name || a.id }))
}
