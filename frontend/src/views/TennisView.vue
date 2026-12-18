<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import AppShell from '../layouts/AppShell.vue'
import TennisInstances from '../components/TennisInstances.vue'
import { getToken } from '../utils/auth.js'
import {
  PAGE_SIZE, calibrationRows, cohortLabel, contributorLabel, forecastQuery, healthState, interval, matchRow,
  metricsQuery, pct, replayRows, sampleNote, matchStatus, skipLabel, venueRows, whenLocal,
} from '../utils/tennis.js'

const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api')
const REFRESH_MS = 60_000
const TABS = [['upcoming', 'Upcoming'], ['results', 'Results'], ['trading', 'Bets'], ['quality', 'Model quality'], ['history', 'Historical replay']]

const tab = ref('upcoming')
const filters = reactive({ tour: '', surface: '', tournament: '', minConfidence: '', cohort: 'h6', dateFrom: '', dateTo: '', finalOnly: false, offset: 0 })
const loading = ref(false)
const loadError = ref('')
const health = ref(null)
const page = ref({ rows: [], total: 0, next_offset: null })
const metrics = ref(null)
const runs = ref([])
const run = ref(null)
const detail = ref(null)
let timer = null
let generation = 0

async function getJson(path) {
  const token = getToken()
  const res = await fetch(`${API_BASE}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  const raw = await res.text()
  let body = null
  try { body = raw ? JSON.parse(raw) : null } catch { body = raw }
  if (!res.ok) throw new Error((body && body.detail) || `HTTP ${res.status}`)
  return body
}

async function load(silent = false) {
  const mine = ++generation
  if (!silent) loading.value = true
  loadError.value = ''
  try {
    const healthNow = await getJson('/tennis/health')
    let next = {}
    if (tab.value === 'trading') {
      next = {}                                  // the instances panel loads itself
    } else if (tab.value === 'upcoming' || tab.value === 'results') {
      next.page = await getJson(`/tennis/forecasts?${forecastQuery(tab.value, filters)}`)
    } else if (tab.value === 'quality') {
      next.metrics = await getJson(`/tennis/metrics?${metricsQuery(filters)}`)
    } else {
      next.runs = (await getJson('/tennis/runs')).runs
      next.run = next.runs.length ? await getJson(`/tennis/runs/${encodeURIComponent(next.runs[0].id)}`) : null
    }
    if (mine !== generation) return
    health.value = healthNow
    if (next.page) page.value = next.page
    if (next.metrics) metrics.value = next.metrics
    if (next.runs) { runs.value = next.runs; run.value = next.run }
  } catch (err) {
    if (mine === generation) loadError.value = err.message || 'Could not load tennis forecasts'
  } finally {
    if (mine === generation && !silent) loading.value = false
  }
}

async function open(id) {
  detail.value = null
  try { detail.value = await getJson(`/tennis/forecasts/${encodeURIComponent(id)}`) } catch (err) { loadError.value = err.message }
}

function setTab(next) { tab.value = next; filters.offset = 0; load() }
function applyFilters() { filters.offset = 0; load() }
function turn(offset) { filters.offset = offset; load() }
function onVisible() { if (!document.hidden) load(true) }

const rows = computed(() => page.value.rows.map(matchRow))
const state = computed(() => healthState(health.value, health.value?.now || new Date().toISOString()))
const bands = computed(() => calibrationRows(metrics.value?.bands))
const venues = computed(() => venueRows(metrics.value?.venues?.forecast))
const closing = computed(() => venueRows(metrics.value?.venues?.close))
const replay = computed(() => replayRows(run.value?.summary))
const counts = computed(() => metrics.value?.counts || {})
const skipReasons = computed(() => Object.entries(counts.value.skip_reasons || {}).map(([k, n]) => ({ label: skipLabel(k), n })))

const when = whenLocal

watch(() => [filters.tour, filters.surface, filters.minConfidence, filters.cohort, filters.finalOnly, filters.dateFrom, filters.dateTo], applyFilters)

onMounted(() => {
  load()
  timer = setInterval(() => load(true), REFRESH_MS)
  document.addEventListener('visibilitychange', onVisible)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisible)
})
</script>

<template>
  <AppShell>
    <main class="ui-page">
      <header class="flex flex-wrap items-end justify-between gap-x-4 gap-y-3">
        <div class="min-w-0">
          <h1 class="ui-page-title">Tennis</h1>
          <p class="ui-page-sub max-w-3xl">
            Match-winner forecasts for ATP and WTA singles, issued before play and graded afterwards.
            Instances bet on them with paper money; no real money is ever used
          </p>
          <p class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500 tabular-nums">
            <span class="inline-flex items-center gap-1.5 text-slate-300"><span class="ui-dot" :class="state.dot"></span>{{ state.label }}</span>
            <span class="text-slate-600" aria-hidden="true">·</span>
            <span>Model {{ health?.champion || 'none promoted' }}</span>
            <template v-if="health?.worker?.last_cycle">
              <span class="text-slate-600" aria-hidden="true">·</span>
              <span>Last check {{ when(health.worker.last_cycle) }}</span>
            </template>
            <template v-if="health?.worker && health.worker.forecasts_enabled === false">
              <span class="text-slate-600" aria-hidden="true">·</span>
              <span>Forecasting is switched off; data is still being collected</span>
            </template>
          </p>
        </div>
        <div class="flex items-center gap-2">
          <div class="ui-seg" role="group" aria-label="View">
            <button v-for="[key, label] in TABS" :key="key" class="ui-seg-btn" :class="tab === key ? 'ui-seg-btn-active' : ''"
                    :aria-pressed="tab === key" @click="setTab(key)">{{ label }}</button>
          </div>
          <button class="ui-icon-btn" title="Refresh" aria-label="Refresh" @click="load()">
            <span class="material-symbols-outlined text-[18px]" :class="loading ? 'animate-spin' : ''">refresh</span>
          </button>
        </div>
      </header>

      <div v-if="loadError" class="mt-6 ui-error">{{ loadError }}</div>

      <TennisInstances :show-book="tab === 'trading'" @open="tab !== 'trading' && setTab('trading')" />

      <section v-if="tab !== 'history' && tab !== 'trading'" class="mt-6 flex flex-wrap items-end gap-3" aria-label="Filters">
        <label class="block"><span class="ui-field-label">Tour</span>
          <select v-model="filters.tour" class="ui-input w-28"><option value="">Both</option><option value="atp">ATP</option><option value="wta">WTA</option></select></label>
        <label class="block"><span class="ui-field-label">Surface</span>
          <select v-model="filters.surface" class="ui-input w-28"><option value="">Any</option><option>Hard</option><option>Clay</option><option>Grass</option></select></label>
        <label class="block"><span class="ui-field-label">Tournament</span>
          <input v-model="filters.tournament" class="ui-input w-44" placeholder="Any" @keyup.enter="applyFilters" @blur="applyFilters"></label>
        <label class="block"><span class="ui-field-label">Confidence</span>
          <select v-model="filters.minConfidence" class="ui-input w-32"><option value="">Any</option><option value="0.6">60% or more</option><option value="0.7">70% or more</option><option value="0.8">80% or more</option><option value="0.9">90% or more</option></select></label>
        <label class="block"><span class="ui-field-label">From</span><input v-model="filters.dateFrom" type="date" class="ui-input w-40"></label>
        <label class="block"><span class="ui-field-label">To</span><input v-model="filters.dateTo" type="date" class="ui-input w-40"></label>
        <template v-if="tab === 'quality'">
          <label class="block"><span class="ui-field-label">Forecasts counted</span>
            <select v-model="filters.cohort" class="ui-input w-56"><option v-for="c in ['h6', 'late_listing', 'missed_cutoff', 'all']" :key="c" :value="c">{{ cohortLabel(c) }}</option></select></label>
          <label class="inline-flex items-center gap-2 pb-2 text-sm text-slate-300"><input v-model="filters.finalOnly" type="checkbox"> Confirmed results only</label>
        </template>
      </section>

      <!-- Upcoming and results -->
      <section v-if="tab === 'upcoming' || tab === 'results'" class="mt-6 ui-card overflow-x-auto">
        <table class="w-full text-sm">
          <thead><tr>
            <th class="ui-th text-left">Match</th><th class="ui-th text-left">Start</th><th class="ui-th text-left">Pick</th>
            <th class="ui-th text-right">Model</th><th class="ui-th text-right">Ranking</th><th class="ui-th text-right">Kalshi</th>
            <th class="ui-th text-right">Polymarket</th><th class="ui-th text-left">{{ tab === 'results' ? 'Result' : 'Main reasons' }}</th>
          </tr></thead>
          <tbody class="ui-rows">
            <tr v-for="r in rows" :key="r.id" class="ui-row cursor-pointer" @click="open(r.id)">
              <td class="px-4 py-3"><p class="text-slate-100">{{ r.title }}</p><p class="text-xs text-slate-500">{{ r.tour }} · {{ r.tournament }} · {{ r.surface }}</p></td>
              <td class="px-4 py-3 text-slate-300 tabular-nums whitespace-nowrap">
                <p>{{ when(r.start) }}</p>
                <p v-if="matchStatus(r.state, r.start).label" class="mt-0.5 inline-flex items-center gap-1.5 text-xs text-slate-400"><span class="ui-dot" :class="matchStatus(r.state, r.start).dot"></span>{{ matchStatus(r.state, r.start).label }}</p>
              </td>
              <td class="px-4 py-3 text-slate-100">{{ r.pick }}</td>
              <td class="px-4 py-3 text-right text-slate-100 tabular-nums">{{ r.confidence }}</td>
              <td class="px-4 py-3 text-right text-slate-400 tabular-nums">{{ r.ranking }}</td>
              <td class="px-4 py-3 text-right text-slate-400 tabular-nums">{{ r.kalshi }}</td>
              <td class="px-4 py-3 text-right text-slate-400 tabular-nums">{{ r.polymarket }}</td>
              <td class="px-4 py-3 text-slate-400">
                <span v-if="tab === 'results' || r.pick === '—'" class="inline-flex items-center gap-1.5"><span class="ui-dot" :class="`ui-dot-${r.result.tone}`"></span>{{ r.result.label }}</span>
                <span v-else>{{ r.reasons.join(', ') }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!rows.length && !loading" class="ui-empty">{{ tab === 'upcoming' ? 'No upcoming matches are listed' : 'No results in this period' }}</p>
        <div v-if="page.total > PAGE_SIZE" class="flex items-center justify-between px-4 py-3 text-xs text-slate-500 tabular-nums">
          <span>{{ filters.offset + 1 }} to {{ filters.offset + rows.length }} of {{ page.total }}</span>
          <span class="flex gap-2">
            <button class="ui-btn ui-btn-ghost" :disabled="!filters.offset" @click="turn(Math.max(0, filters.offset - PAGE_SIZE))">Earlier page</button>
            <button class="ui-btn ui-btn-ghost" :disabled="page.next_offset == null" @click="turn(page.next_offset)">Next page</button>
          </span>
        </div>
      </section>

      <!-- Model quality -->
      <template v-if="tab === 'quality' && metrics">
        <section class="mt-6 ui-card grid grid-cols-2 lg:grid-cols-4 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.06]" aria-label="Summary">
          <div class="px-5 py-4"><p class="text-xs text-slate-500">Winners picked</p>
            <p class="mt-2 text-2xl font-medium text-slate-100 tabular-nums leading-none">{{ pct(metrics.model.accuracy) }}</p>
            <p class="mt-2 text-xs text-slate-500 tabular-nums">Likely range {{ interval(metrics.model.accuracy_ci) }}</p>
            <p class="mt-1 text-xs text-slate-500">{{ sampleNote(metrics.model.n) }}</p></div>
          <div class="px-5 py-4"><p class="text-xs text-slate-500">Simple rules on the same matches</p>
            <p class="mt-2 text-sm text-slate-200 tabular-nums">Higher-ranked player {{ pct(metrics.ranking.accuracy) }}</p>
            <p class="mt-1 text-sm text-slate-200 tabular-nums">Higher-rated player {{ pct(metrics.elo.accuracy) }}</p></div>
          <div class="px-5 py-4"><p class="text-xs text-slate-500">Probability error</p>
            <p class="mt-2 text-sm text-slate-200 tabular-nums">Brier score {{ metrics.model.brier == null ? '—' : metrics.model.brier.toFixed(3) }}</p>
            <p class="mt-1 text-sm text-slate-200 tabular-nums">Log loss {{ metrics.model.log_loss == null ? '—' : metrics.model.log_loss.toFixed(3) }}</p>
            <p class="mt-1 text-xs text-slate-500">Lower is better; a coin flip scores 0.250 and 0.693</p></div>
          <div class="px-5 py-4"><p class="text-xs text-slate-500">Matches</p>
            <p class="mt-2 text-sm text-slate-200 tabular-nums">{{ counts.issued }} forecast, {{ counts.skipped }} not forecast</p>
            <p class="mt-1 text-xs text-slate-500 tabular-nums">{{ counts.final }} confirmed · {{ counts.provisional }} awaiting the record · {{ counts.excluded }} not graded · {{ counts.pending }} pending</p>
            <p v-for="s in skipReasons" :key="s.label" class="mt-1 text-xs text-slate-500 tabular-nums">{{ s.n }} · {{ s.label }}</p></div>
        </section>

        <section class="mt-6 ui-card overflow-x-auto">
          <div class="px-5 pt-4"><h2 class="ui-section-title">Does stated confidence match results?</h2>
            <p class="ui-section-sub">A well-calibrated model wins about as often as it says it will</p></div>
          <table class="mt-3 w-full text-sm"><thead><tr><th class="ui-th text-left">Confidence</th><th class="ui-th text-right">Matches</th><th class="ui-th text-right">Stated</th><th class="ui-th text-right">Actual</th><th class="ui-th text-right">Difference</th></tr></thead>
            <tbody class="ui-rows"><tr v-for="b in bands" :key="b.band" class="ui-row">
              <td class="px-4 py-2 text-slate-300">{{ b.band }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ b.n }}</td>
              <td class="px-4 py-2 text-right tabular-nums text-slate-300">{{ b.stated }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-100">{{ b.actual }}</td>
              <td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ b.gap }}</td></tr></tbody></table>
        </section>

        <section v-for="[title, sub, list] in [['Against market prices when the forecast was made', 'Each market is compared only on matches where it had a usable price', venues], ['Against the last market price before play', 'The model forecast earlier, so the market has newer information here', closing]]" :key="title" class="mt-6 ui-card overflow-x-auto">
          <div class="px-5 pt-4"><h2 class="ui-section-title">{{ title }}</h2><p class="ui-section-sub">{{ sub }}</p></div>
          <table class="mt-3 w-full text-sm"><thead><tr><th class="ui-th text-left">Market</th><th class="ui-th text-right">Matches compared</th><th class="ui-th text-right">Model right</th><th class="ui-th text-right">Market right</th><th class="ui-th text-right">Model Brier</th><th class="ui-th text-right">Market Brier</th><th class="ui-th text-left">Sample</th></tr></thead>
            <tbody class="ui-rows"><tr v-for="v in list" :key="v.venue" class="ui-row">
              <td class="px-4 py-2 text-slate-300">{{ v.venue }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ v.matched }}</td>
              <td class="px-4 py-2 text-right tabular-nums text-slate-100">{{ v.modelAccuracy }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-100">{{ v.venueAccuracy }}</td>
              <td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ v.modelBrier }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ v.venueBrier }}</td>
              <td class="px-4 py-2 text-slate-500">{{ v.note }}</td></tr></tbody></table>
        </section>
      </template>

      <!-- Historical replay -->
      <section v-if="tab === 'history'" class="mt-6 ui-card overflow-x-auto">
        <div class="px-5 pt-4"><h2 class="ui-section-title">Historical replay, 2000 to 2025</h2>
          <p class="ui-section-sub max-w-3xl">The model re-run over past seasons using only what was known before each match. It shows how the method would have done; it is not a record of forecasts made at the time</p>
          <p v-if="run" class="mt-1 text-xs text-slate-500 tabular-nums">Run {{ when(run.created_at) }} · {{ run.summary?.graded?.toLocaleString() }} graded matches</p></div>
        <table v-if="replay.length" class="mt-3 w-full text-sm"><thead><tr><th class="ui-th text-left">Matches</th><th class="ui-th text-right">Graded</th><th class="ui-th text-right">Model right</th><th class="ui-th text-right">Higher-ranked</th><th class="ui-th text-right">Higher-rated</th><th class="ui-th text-right">Brier</th></tr></thead>
          <tbody class="ui-rows"><tr v-for="r in replay" :key="r.group" class="ui-row">
            <td class="px-4 py-2 text-slate-300">{{ r.group }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ Number(r.n).toLocaleString() }}</td>
            <td class="px-4 py-2 text-right tabular-nums text-slate-100">{{ r.model }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ r.ranking }}</td>
            <td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ r.elo }}</td><td class="px-4 py-2 text-right tabular-nums text-slate-400">{{ r.brier }}</td></tr></tbody></table>
        <p v-else-if="!loading" class="ui-empty">No replay has been stored yet</p>
      </section>

      <!-- One forecast -->
      <div v-if="detail" class="ui-overlay" @click.self="detail = null">
        <div class="ui-modal max-w-2xl" role="dialog" aria-label="Forecast detail">
          <div class="ui-modal-head"><h2 class="ui-section-title">{{ detail.forecast.a_name }} v {{ detail.forecast.b_name }}</h2>
            <button class="ui-icon-btn" aria-label="Close" @click="detail = null"><span class="material-symbols-outlined text-[18px]">close</span></button></div>
          <div class="ui-modal-body space-y-4 text-sm">
            <p class="text-slate-400">{{ detail.forecast.tournament }} · {{ detail.forecast.surface }} · {{ matchStatus(detail.fixture?.state, detail.forecast.scheduled_start).verb }} {{ when(detail.forecast.scheduled_start) }}<template v-if="matchStatus(detail.fixture?.state, detail.forecast.scheduled_start).label"> · {{ matchStatus(detail.fixture?.state, detail.forecast.scheduled_start).label }}</template></p>
            <template v-if="detail.forecast.status === 'issued'">
              <p class="text-slate-200 tabular-nums">{{ detail.forecast.a_name }} {{ pct(detail.forecast.p_a) }} · {{ detail.forecast.b_name }} {{ pct(1 - detail.forecast.p_a) }}</p>
              <p class="text-xs text-slate-500 tabular-nums">Made {{ when(detail.forecast.issued_at) }} · {{ cohortLabel(detail.forecast.cohort) }} · model {{ detail.forecast.model_id }} · ranking list of {{ detail.forecast.rank_day }}</p>
              <div><p class="ui-label">What moved the forecast</p>
                <p class="text-xs text-slate-500">The inputs overlap, so read these as the arithmetic of this forecast, not as causes</p>
                <ul class="mt-2 space-y-1 tabular-nums"><li v-for="[name, value] in detail.forecast.contributions.slice(0, 8)" :key="name" class="flex justify-between gap-3">
                  <span class="text-slate-300">{{ contributorLabel(name) }}</span>
                  <span class="text-slate-400">{{ value >= 0 ? 'toward ' + detail.forecast.a_name : 'toward ' + detail.forecast.b_name }} · {{ Math.abs(value).toFixed(2) }}</span></li></ul></div>
            </template>
            <p v-else class="text-slate-300">{{ skipLabel(detail.forecast.reason) }}</p>
            <div v-if="detail.grades.length"><p class="ui-label">Grading history</p>
              <ul class="mt-1 space-y-1 text-xs text-slate-400 tabular-nums"><li v-for="g in detail.grades" :key="g.id">{{ when(g.at) }} · {{ g.graded ? (g.correct ? 'correct' : 'wrong') : 'not graded' }} · {{ g.final ? 'confirmed by the match record' : 'from the market result' }}</li></ul></div>
          </div>
        </div>
      </div>
    </main>
  </AppShell>
</template>
