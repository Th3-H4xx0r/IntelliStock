// Pure logic for the Tennis page (views/TennisView.vue): query strings, labels
// and the rows each table shows. Prediction only: nothing here places a trade.
// Probabilities from the API are for player A; a row is shown for the pick.

export const PAGE_SIZE = 50

/** The 18 model inputs in plain words. */
export const FEATURE_LABELS = {
  rank: 'World ranking',
  elo: 'Overall rating',
  court: 'Rating on this surface',
  serve: 'Serve points won',
  return_pts: 'Return points won',
  first_in: 'First serves in',
  first_won: 'First-serve points won',
  second_won: 'Second-serve points won',
  ace: 'Aces',
  df: 'Double faults',
  bp_save: 'Break points saved',
  form: 'Recent form',
  minutes: 'Recent time on court',
  absence: 'Time since last match',
  age: 'Age',
  experience: 'Matches played',
  h2h: 'Head to head',
  bo5: 'Best of five',
}

const SKIPS = {
  missing_rank: 'a player is outside the ranked top 150',
  ranking_stale: 'no ranking list of the right age',
  surface_unknown: 'the tournament is not recognised',
  history_incomplete: 'a player’s match history could not be matched',
  no_model: 'no model has been promoted',
  started: 'first seen after the match began',
  features_invalid: 'the inputs were not usable',
}

const COHORTS = {
  h6: 'Six hours before the start',
  late_listing: 'Listed late',
  missed_cutoff: 'Forecast late',
  all: 'Every forecast',
}

const EXCLUDED = { incomplete: 'retirement or walkover', void: 'market voided' }

export function pct(value, digits = 1) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return `${(Number(value) * 100).toFixed(digits)}%`
}

/** A change with its sign: "+10.4%", "−3.2%"; a value that rounds to zero has none. */
export function signedPct(value, digits = 1) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  const body = (Math.abs(Number(value)) * 100).toFixed(digits)
  if (Number(body) === 0) return `${body}%`
  return `${Number(value) > 0 ? '+' : '−'}${body}%`
}

/** Gain or loss colour for a number with a direction; a zero or a gap keeps the neutral colour. */
export function toneOf(value, neutral = 'text-slate-100') {
  const n = Number(value)
  if (value == null || !Number.isFinite(n) || n === 0) return neutral
  return n > 0 ? 'text-gain' : 'text-loss'
}

// A small label pill, drawn from the app's own message colours (ui-error, msg-ok).
const CHIP = 'inline-flex items-center gap-1.5 h-6 px-2 rounded-md border text-xs font-medium tabular-nums whitespace-nowrap'
const CHIP_TONES = {
  gain: 'border-gain/20 bg-gain/5 text-gain',
  loss: 'border-loss/20 bg-loss/5 text-loss',
  neutral: 'border-white/[0.06] bg-raised text-slate-300',
}

export function chipClass(tone = 'neutral') {
  return `${CHIP} ${CHIP_TONES[tone] || CHIP_TONES.neutral}`
}

/** An edge as a chip: green above zero, red below, plain at zero or when missing. */
export function edgeChip(edge) {
  const label = signedPct(edge)
  if (label === '—') return { label, tone: 'neutral' }
  const r = Math.round(Number(edge) * 1000)
  return { label, tone: r > 0 ? 'gain' : r < 0 ? 'loss' : 'neutral' }
}

const JUDGE_N = 30          // below this many graded matches, a difference is not coloured

/** How far the model's hit rate is ahead of another's, in points; coloured once the sample can judge it. */
export function leadOver(model, other, n) {
  if (model == null || other == null) return { label: '—', tone: 'text-slate-100' }
  const pts = (Number(model) - Number(other)) * 100
  const body = Math.abs(pts).toFixed(1)
  const label = Number(body) === 0 ? `${body} pts` : `${pts > 0 ? '+' : '−'}${body} pts`
  return { label, tone: n >= JUDGE_N ? toneOf(Number(body) === 0 ? 0 : pts) : 'text-slate-100' }
}

function fixed(value, digits = 3) {
  return value == null || Number.isNaN(Number(value)) ? '—' : Number(value).toFixed(digits)
}

export function interval(ci) {
  return Array.isArray(ci) && ci.length === 2 ? `${pct(ci[0])} to ${pct(ci[1])}` : '—'
}

export function contributorLabel(name) {
  return FEATURE_LABELS[name] || name
}

export function skipLabel(reason) {
  return `Not forecast: ${SKIPS[reason] || reason}`
}

export function cohortLabel(cohort) {
  return COHORTS[cohort] || cohort
}

export function sampleNote(n) {
  if (!n) return 'No graded matches yet'
  return n < 30 ? `${n} graded matches: too few to judge` : `${n} graded matches`
}

function addFilters(parts, f) {
  if (f.tour) parts.push(`tour=${encodeURIComponent(f.tour)}`)
  if (f.tier) parts.push(`tier=${encodeURIComponent(f.tier)}`)
  if (f.surface) parts.push(`surface=${encodeURIComponent(f.surface)}`)
  if (f.tournament && f.tournament.trim()) parts.push(`tournament=${encodeURIComponent(f.tournament.trim())}`)
  if (f.minConfidence) parts.push(`min_confidence=${encodeURIComponent(f.minConfidence)}`)
  if (f.dateFrom) parts.push(`date_from=${encodeURIComponent(f.dateFrom)}`)
  if (f.dateTo) parts.push(`date_to=${encodeURIComponent(f.dateTo)}`)
  return parts
}

/** Query string for GET /tennis/forecasts. */
export function forecastQuery(when, filters = {}) {
  return addFilters([`when=${when}`, `limit=${PAGE_SIZE}`, `offset=${filters.offset || 0}`], filters).join('&')
}

/** Query string for GET /tennis/metrics. */
export function metricsQuery(filters = {}) {
  const parts = addFilters([`cohort=${filters.cohort || 'h6'}`], filters)
  if (filters.finalOnly) parts.push('final_only=true')
  return parts.join('&')
}

export function gradeLabel(grade) {
  if (!grade) return { label: 'Pending', tone: 'off' }
  if (!grade.graded) return { label: `Not graded: ${EXCLUDED[grade.excluded] || grade.excluded}`, tone: 'off' }
  const word = grade.correct ? 'Correct' : 'Wrong'
  if (!grade.final) return { label: `${word} (awaiting the match record)`, tone: 'warn' }
  return { label: word, tone: grade.correct ? 'live' : 'error' }
}

const NOTES = { incomplete: 'Retirement or walkover', void: 'Market voided' }

/** A graded result as a chip: Correct is green, Wrong is red. */
export function gradeChip(grade) {
  if (!grade) return { label: 'Pending', tone: 'neutral', note: '' }
  if (!grade.graded) return { label: 'Not graded', tone: 'neutral', note: NOTES[grade.excluded] || grade.excluded || '' }
  const note = grade.final ? '' : 'Awaiting the match record'
  return grade.correct ? { label: 'Correct', tone: 'gain', note } : { label: 'Wrong', tone: 'loss', note }
}

/** One table row for a forecast; every probability is restated for the picked player. */
export function matchRow(row) {
  const base = {
    id: row.id,
    title: `${row.a_name} v ${row.b_name}`,
    tournament: row.tournament || '—',
    surface: row.surface || '—',
    tour: (row.tour || '').toUpperCase(),
    start: row.scheduled_start || null,
    state: row.state || null,
    cohort: row.cohort ? cohortLabel(row.cohort) : '—',
    fixtureKey: row.fixture_key || null,
  }
  if (row.status !== 'issued') {
    return { ...base, pick: '—', confidence: '—', ranking: '—', elo: '—', kalshi: '—', polymarket: '—',
      kalshiLate: false, polymarketLate: false, edge: edgeChip(null),
      reasons: [], result: { label: skipLabel(row.reason), tone: 'off' },
      resultChip: { label: 'Not forecast', tone: 'neutral', note: SKIPS[row.reason] || row.reason || '' } }
  }
  const forA = row.pick ? row.pick === 'a' : row.p_a > 0.5
  const side = (p) => (p == null ? null : forA ? p : 1 - p)
  const quotes = row.quotes || {}
  const model = side(row.p_a)
  const kalshi = side(quotes.kalshi?.mid_a)
  return {
    ...base,
    pick: forA ? row.a_name : row.b_name,
    confidence: pct(model),
    ranking: pct(side(row.p_rank)),
    elo: pct(side(row.p_elo)),
    kalshi: pct(kalshi),
    polymarket: pct(side(quotes.polymarket?.mid_a)),
    kalshiLate: Boolean(quotes.kalshi?.late),          // the venue listed the match after the forecast
    polymarketLate: Boolean(quotes.polymarket?.late),
    edge: edgeChip(model == null || kalshi == null ? null : model - kalshi),   // model minus Kalshi, for the pick
    reasons: (row.top_contributors || []).slice(0, 3).map(([name]) => contributorLabel(name)),
    result: gradeLabel(row.grade),
    resultChip: gradeChip(row.grade),
  }
}

export function calibrationRows(bands) {
  const list = bands || []
  return list.map((b, i) => {
    const next = list[i + 1]
    const gap = b.n ? (b.hit_rate - b.mean_confidence) * 100 : null
    return {
      band: next ? `${pct(b.min_confidence, 0)} to ${pct(next.min_confidence, 0)}` : `${pct(b.min_confidence, 0)} and above`,
      n: b.n,
      stated: pct(b.mean_confidence),
      actual: pct(b.hit_rate),
      gap: gap == null ? '—' : `${gap >= 0 ? '+' : '−'}${Math.abs(gap).toFixed(1)} pts`,
    }
  })
}

/** The model against each venue, on the matches where that venue had a usable price. */
export function venueRows(block) {
  if (!block) return []
  return [['kalshi', 'Kalshi'], ['polymarket', 'Polymarket']].map(([key, name]) => {
    const v = block[key] || { n: 0, model: {}, venue: {} }
    return {
      venue: name,
      matched: `${v.n} of ${block.graded}`,
      modelAccuracy: pct(v.model?.accuracy),
      venueAccuracy: pct(v.venue?.accuracy),
      modelBrier: fixed(v.model?.brier),
      venueBrier: fixed(v.venue?.brier),
      note: sampleNote(v.n),
      modelTone: leadOver(v.model?.accuracy, v.venue?.accuracy, v.n).tone,             // right more often: green
      brierTone: leadOver(v.venue?.brier, v.model?.brier, v.n).tone,                  // lower error: green
    }
  })
}

/** A dot and a few words for the worker's heartbeat. */
export function healthState(health, nowIso) {
  const worker = health?.worker
  if (!worker || !worker.last_cycle) return { dot: 'ui-dot-off', label: 'Worker has not run' }
  const ageMin = (Date.parse(nowIso) - Date.parse(worker.last_cycle)) / 60000
  if (ageMin > 20) return { dot: 'ui-dot-warn', label: 'Worker is behind' }
  const failing = Object.entries(worker.providers || {}).filter(([, v]) => v && v.ok === false).map(([k]) => k)
  if (failing.length) return { dot: 'ui-dot-error', label: `A source is failing: ${failing.join(', ')}` }
  return { dot: 'ui-dot-live', label: 'Collecting' }
}

const GROUPS = [
  ['all', 'All matches'], ['main', 'Main tour'], ['aux', 'Qualifying and lower tiers'],
  ['atp/main', 'ATP, main tour'], ['wta/main', 'WTA, main tour'],
  ['atp/aux', 'ATP, qualifying and Challengers'], ['wta/aux', 'WTA, qualifying and ITF'],
  ['main_2024_2025', 'Main tour, 2024 to 2025'],
]

/** Rows for a stored historical replay summary. */
export function replayRows(summary) {
  if (!summary) return []
  return GROUPS.filter(([key]) => summary[key]).map(([key, group]) => {
    const g = summary[key]
    const lead = leadOver(g.model?.accuracy, g.ranking?.accuracy, g.model?.n)    // against the higher-ranked rule
    return {
      group,
      n: String(g.model?.n ?? '—'),
      model: pct(g.model?.accuracy),
      ranking: pct(g.ranking?.accuracy),
      elo: pct(g.elo?.accuracy),
      brier: fixed(g.model?.brier),
      lead: lead.label,
      leadTone: lead.tone,
    }
  })
}

// A match time in the viewer's own timezone, with the zone named: "Dec 17, 22:05 CST".
export function whenLocal(iso, timeZone) {
  if (!iso) return '—'
  const parts = new Intl.DateTimeFormat('en-US', {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZoneName: 'short', timeZone,
  }).formatToParts(new Date(iso))
  const get = (type) => parts.find((p) => p.type === type)?.value
  return `${get('month')} ${get('day')}, ${get('hour')}:${get('minute')} ${get('timeZoneName')}`
}

// What a match is doing now, from the venue's state and the clock.
export function matchStatus(state, start, now = new Date().toISOString()) {
  if (state === 'live') return { label: 'Live now', dot: 'ui-dot-live', verb: 'started' }
  if (state === 'closed') return { label: 'Finished', dot: 'ui-dot-off', verb: 'started' }
  const past = start && new Date(start) <= new Date(now)
  if (state === 'open' && past) return { label: 'Start time passed', dot: 'ui-dot-warn', verb: 'was due' }
  if (past) return { label: '', dot: '', verb: 'started' }
  return { label: '', dot: '', verb: 'starts' }
}
