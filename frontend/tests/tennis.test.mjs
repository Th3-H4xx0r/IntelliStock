import { test } from 'node:test'
import { whenLocal, matchStatus } from '../src/utils/tennis.js'
import assert from 'node:assert/strict'
import {
  FEATURE_LABELS, calibrationRows, cohortLabel, contributorLabel, forecastQuery, gradeLabel, healthState,
  interval, matchRow, metricsQuery, pct, replayRows, sampleNote, skipLabel, venueRows,
} from '../src/utils/tennis.js'

test('pct formats a share and leaves gaps as a dash', () => {
  assert.equal(pct(0.6729), '67.3%')
  assert.equal(pct(0.5, 0), '50%')
  assert.equal(pct(null), '—')
  assert.equal(pct(undefined), '—')
  assert.equal(pct(Number.NaN), '—')
})

test('interval reads as a range', () => {
  assert.equal(interval([0.581, 0.764]), '58.1% to 76.4%')
  assert.equal(interval(null), '—')
})

test('forecastQuery sends only the filters that are set', () => {
  assert.equal(forecastQuery('upcoming', {}), 'when=upcoming&limit=50&offset=0')
  assert.equal(
    forecastQuery('results', { tour: 'wta', surface: 'Clay', tournament: ' Rome ', minConfidence: '0.7', offset: 50 }),
    'when=results&limit=50&offset=50&tour=wta&surface=Clay&tournament=Rome&min_confidence=0.7')
})

test('metricsQuery carries cohort, dates and final-only', () => {
  assert.equal(metricsQuery({}), 'cohort=h6')
  assert.equal(
    metricsQuery({ tour: 'atp', cohort: 'all', dateFrom: '2026-01-01', dateTo: '2026-06-30', finalOnly: true }),
    'cohort=all&tour=atp&date_from=2026-01-01&date_to=2026-06-30&final_only=true')
})

test('matchRow names the favourite and its probability', () => {
  const row = matchRow({
    id: 'f1', status: 'issued', a_name: 'Alan Able', b_name: 'Bob Baker', p_a: 0.31, p_rank: 0.4, p_elo: 0.45,
    tournament: 'Doha', surface: 'Hard', tour: 'atp', cohort: 'h6', scheduled_start: '2026-12-17T15:00:00Z',
    grade: null, quotes: { kalshi: { mid_a: 0.35 }, polymarket: null },
    top_contributors: [['rank', -0.5], ['serve', 0.1]],
  })
  assert.equal(row.title, 'Alan Able v Bob Baker')
  assert.equal(row.pick, 'Bob Baker')
  assert.equal(row.confidence, '69.0%')
  assert.equal(row.kalshi, '65.0%')          // the venue's price for the same player
  assert.equal(row.polymarket, '—')
  assert.equal(row.ranking, '60.0%')
  assert.equal(row.result.label, 'Pending')
  assert.deepEqual(row.reasons, ['World ranking', 'Serve points won'])
})

test('matchRow shows a skipped match with its reason and no numbers', () => {
  const row = matchRow({ id: 's', status: 'skipped', reason: 'missing_rank', a_name: 'A', b_name: 'B', quotes: {} })
  assert.equal(row.pick, '—')
  assert.equal(row.confidence, '—')
  assert.equal(row.result.label, 'Not forecast: a player is outside the ranked top 150')
})

test('gradeLabel covers every state', () => {
  assert.deepEqual(gradeLabel(null), { label: 'Pending', tone: 'off' })
  assert.deepEqual(gradeLabel({ graded: true, correct: true, final: true }), { label: 'Correct', tone: 'live' })
  assert.deepEqual(gradeLabel({ graded: true, correct: false, final: true }), { label: 'Wrong', tone: 'error' })
  assert.deepEqual(gradeLabel({ graded: true, correct: true, final: false }), { label: 'Correct (awaiting the match record)', tone: 'warn' })
  assert.deepEqual(gradeLabel({ graded: false, excluded: 'incomplete', final: true }), { label: 'Not graded: retirement or walkover', tone: 'off' })
  assert.deepEqual(gradeLabel({ graded: false, excluded: 'void', final: false }), { label: 'Not graded: market voided', tone: 'off' })
})

test('labels fall back to the raw value', () => {
  assert.equal(skipLabel('ranking_stale'), 'Not forecast: no ranking list of the right age')
  assert.equal(skipLabel('something_new'), 'Not forecast: something_new')
  assert.equal(cohortLabel('h6'), 'Six hours before the start')
  assert.equal(cohortLabel('late_listing'), 'Listed late')
  assert.equal(contributorLabel('bp_save'), 'Break points saved')
  assert.equal(contributorLabel('mystery'), 'mystery')
  assert.equal(Object.keys(FEATURE_LABELS).length, 18)
})

test('sampleNote warns on small samples', () => {
  assert.equal(sampleNote(0), 'No graded matches yet')
  assert.equal(sampleNote(12), '12 graded matches: too few to judge')
  assert.equal(sampleNote(250), '250 graded matches')
})

test('calibrationRows compare stated confidence with the hit rate', () => {
  const rows = calibrationRows([
    { min_confidence: 0.5, n: 10, mean_confidence: 0.55, hit_rate: 0.6 },
    { min_confidence: 0.9, n: 0, mean_confidence: null, hit_rate: null },
  ])
  assert.deepEqual(rows[0], { band: '50% to 90%', n: 10, stated: '55.0%', actual: '60.0%', gap: '+5.0 pts' })
  assert.deepEqual(rows[1], { band: '90% and above', n: 0, stated: '—', actual: '—', gap: '—' })
})

test('venueRows put the model and each venue on the same matches', () => {
  const block = {
    graded: 10,
    kalshi: { n: 4, missing: 6, coverage: 0.4, model: { accuracy: 0.75, brier: 0.2, log_loss: 0.6 }, venue: { accuracy: 0.5, brier: 0.22, log_loss: 0.63 } },
    polymarket: { n: 0, missing: 10, coverage: 0, model: { accuracy: null, brier: null, log_loss: null }, venue: { accuracy: null, brier: null, log_loss: null } },
  }
  const rows = venueRows(block)
  assert.deepEqual(rows[0], {
    venue: 'Kalshi', matched: '4 of 10', modelAccuracy: '75.0%', venueAccuracy: '50.0%',
    modelBrier: '0.200', venueBrier: '0.220', note: '4 graded matches: too few to judge' })
  assert.equal(rows[1].venue, 'Polymarket')
  assert.equal(rows[1].modelAccuracy, '—')
  assert.deepEqual(venueRows(null), [])
})

test('healthState reads the worker heartbeat', () => {
  const now = '2026-12-17T12:00:00Z'
  assert.equal(healthState({ worker: {} }, now).label, 'Worker has not run')
  assert.equal(healthState({ worker: { last_cycle: '2026-12-17T11:58:00Z', providers: { a: { ok: true } } } }, now).label, 'Collecting')
  assert.equal(healthState({ worker: { last_cycle: '2026-12-17T11:58:00Z', providers: { 'kalshi:atp': { ok: false }, b: { ok: true } } } }, now).label, 'A source is failing: kalshi:atp')
  assert.equal(healthState({ worker: { last_cycle: '2026-12-17T10:00:00Z', providers: {} } }, now).label, 'Worker is behind')
  assert.equal(healthState(null, now).dot, 'ui-dot-off')
})

test('replayRows flatten a stored replay summary', () => {
  const rows = replayRows({
    forecasts: 100, graded: 90,
    all: { model: { n: 90, accuracy: 0.67, brier: 0.21 }, ranking: { accuracy: 0.64 }, elo: { accuracy: 0.66 } },
    'atp/main': { model: { n: 40, accuracy: 0.66, brier: 0.22 }, ranking: { accuracy: 0.63 }, elo: { accuracy: 0.65 } },
    main_2024_2025: { model: { n: 5, accuracy: 0.6, brier: 0.24 }, ranking: { accuracy: 0.6 }, elo: { accuracy: 0.6 } },
  })
  assert.deepEqual(rows.map((r) => r.group), ['All matches', 'ATP, main tour', 'Main tour, 2024 to 2025'])
  assert.deepEqual(rows[0], { group: 'All matches', n: '90', model: '67.0%', ranking: '64.0%', elo: '66.0%', brier: '0.210' })
  assert.deepEqual(replayRows(null), [])
})

test('whenLocal shows the viewer\'s local time and names the timezone', () => {
  assert.equal(whenLocal('2026-12-18T04:05:00Z', 'America/Chicago'), 'Dec 17, 22:05 CST')
  assert.equal(whenLocal('2026-07-01T18:30:00Z', 'America/New_York'), 'Jul 1, 14:30 EDT')
  assert.equal(whenLocal(null), '—')
  assert.match(whenLocal('2026-12-18T04:05:00Z'), /^Dec 1[78], \d\d:05 \S+$/)
})

test('matchStatus says what the match is doing now', () => {
  const now = '2026-12-18T04:53:00Z'
  assert.deepEqual(matchStatus('live', '2026-12-18T04:05:00Z', now), { label: 'Live now', dot: 'ui-dot-live', verb: 'started' })
  assert.deepEqual(matchStatus('closed', '2026-12-18T01:00:00Z', now), { label: 'Finished', dot: 'ui-dot-off', verb: 'started' })
  assert.deepEqual(matchStatus('open', '2026-12-18T04:05:00Z', now), { label: 'Start time passed', dot: 'ui-dot-warn', verb: 'was due' })
  assert.deepEqual(matchStatus('open', '2026-12-18T09:00:00Z', now), { label: '', dot: '', verb: 'starts' })
  assert.deepEqual(matchStatus(null, '2026-12-18T09:00:00Z', now), { label: '', dot: '', verb: 'starts' })
  assert.deepEqual(matchStatus(null, '2026-12-10T09:00:00Z', now), { label: '', dot: '', verb: 'started' })
  assert.equal(matchRow({ id: 'x', status: 'skipped', reason: 'started', a_name: 'A', b_name: 'B', state: 'live',
    scheduled_start: '2026-12-18T04:05:00Z' }).state, 'live')
})
