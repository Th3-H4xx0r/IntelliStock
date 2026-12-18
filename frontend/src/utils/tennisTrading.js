// Display helpers for tennis instances (paper trading). Pure: no fetch, no DOM.
import { pct } from './tennis.js'

export const SKIP_LABELS = {
  no_edge: 'the price was too close to the model',
  outside_strategy: "outside this strategy's rules",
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

function tone(cents) {
  return cents > 0 ? 'text-gain' : cents < 0 ? 'text-loss' : 'text-slate-400'
}

export function instanceRow(inst, presets = []) {
  const s = inst.summary || {}
  const lost = (s.settled || 0) - (s.won || 0)
  const preset = presets.find((p) => p.id === inst.preset)
  return {
    id: inst.id,
    name: inst.name,
    strategy: preset ? preset.name : 'Custom',
    status: inst.crashed ? 'Crashed' : inst.running ? 'Running' : 'Stopped',
    dot: inst.crashed ? 'ui-dot-error' : inst.running ? 'ui-dot-live' : 'ui-dot-off',
    account: inst.account ? inst.account.name : 'Paper only',
    equity: dollars(s.equity_cents),
    pnl: dollars(s.pnl_cents, true),
    pnlTone: tone(s.pnl_cents || 0),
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

export function tradeRow(trade) {
  const base = {
    id: trade.id,
    match: `${trade.a_name || 'Player A'} v ${trade.b_name || 'Player B'}`,
    where: trade.tournament || '',
    at: trade.decided_at,
    edge: pct(trade.edge),
  }
  if (trade.action !== 'buy') {
    return { ...base, what: 'No bet: ' + (SKIP_LABELS[trade.reason] || trade.reason), stake: '—', demo: '—',
      result: '—', tone: 'text-slate-500', bet: false }
  }
  const player = trade.side === 'a' ? trade.a_name : trade.b_name
  let result = 'Open'
  let colour = 'text-slate-400'
  if (trade.status === 'settled') {
    result = `${trade.won ? 'Won' : 'Lost'} ${dollars(trade.pnl_cents, true)}`
    colour = trade.won ? 'text-gain' : 'text-loss'
  } else if (trade.status === 'void') {
    result = 'Void, stake returned'
  }
  return { ...base, what: `Bought ${player}: ${trade.contracts} at ${trade.price_cents}¢`,
    stake: dollars(trade.stake_cents), demo: demoLabel(trade), result, tone: colour, bet: true }
}

const round = (n, places) => Number(Number(n).toFixed(places))

export function configToForm(c) {
  return {
    bankroll: c.bankroll_dollars, minEdge: round(c.min_edge * 100, 2), kelly: round(c.kelly_fraction * 100, 2),
    maxStake: round(c.max_stake_frac * 100, 2), minPrice: c.min_price_cents, maxPrice: c.max_price_cents,
    side: c.side, minConfidence: round(c.min_confidence * 100, 2),
    atp: c.tours.includes('atp'), wta: c.tours.includes('wta'),
  }
}

export function formToConfig(f) {
  return {
    bankroll_dollars: Number(f.bankroll), min_edge: round(Number(f.minEdge) / 100, 6),
    kelly_fraction: round(Number(f.kelly) / 100, 6), max_stake_frac: round(Number(f.maxStake) / 100, 6),
    min_price_cents: Number(f.minPrice), max_price_cents: Number(f.maxPrice), side: f.side,
    min_confidence: round(Number(f.minConfidence) / 100, 6),
    tours: [f.atp && 'atp', f.wta && 'wta'].filter(Boolean),
  }
}

export function demoAccounts(accounts) {
  return (accounts || [])
    .filter((a) => a.brokerage_type === 'kalshi' && (a.kalshi_environment || a.environment) === 'demo')
    .map((a) => ({ id: a.id, name: a.account_name || a.name || a.id }))
}
