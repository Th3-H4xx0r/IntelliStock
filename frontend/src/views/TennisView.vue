<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import AppShell from '../layouts/AppShell.vue'
import TennisBets from '../components/tennis/TennisBets.vue'
import TennisForecastDetail from '../components/tennis/TennisForecastDetail.vue'
import TennisForecastList from '../components/tennis/TennisForecastList.vue'
import TennisInstanceForm from '../components/tennis/TennisInstanceForm.vue'
import TennisInstanceHero from '../components/tennis/TennisInstanceHero.vue'
import TennisInstanceList from '../components/tennis/TennisInstanceList.vue'
import TennisModelQuality from '../components/tennis/TennisModelQuality.vue'
import TennisReplay from '../components/tennis/TennisReplay.vue'
import { useTennisInstances } from '../composables/useTennisInstances.js'
import { getToken } from '../utils/auth.js'
import { PAGE_SIZE, cohortLabel, forecastQuery, healthState, matchRow, matchStatus, metricsQuery, whenLocal } from '../utils/tennis.js'
import { betFixtures, bookView } from '../utils/tennisTrading.js'

const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api')
const REFRESH_MS = 60_000            // forecasts, metrics and the worker heartbeat
const INSTANCE_REFRESH_MS = 30_000   // the selected instance's account, bets and prices
const TABS = [['upcoming', 'Upcoming'], ['results', 'Results'], ['trading', 'Bets'], ['quality', 'Model quality'], ['history', 'Historical replay']]

const tab = ref('upcoming')
const filters = reactive({ tour: '', surface: '', tournament: '', minConfidence: '', cohort: 'h6', dateFrom: '', dateTo: '', finalOnly: false, offset: 0 })
const loading = ref(false)
const loadError = ref('')
const health = ref(null)
const page = ref({ rows: [], total: 0, next_offset: null })
const metrics = ref(null)
const run = ref(null)
const detail = ref(null)
const editing = ref(null)            // null, 'new' or the instance being edited
let timer = null
let instanceTimer = null
let generation = 0

const inst = useTennisInstances()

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
      next = {}                                  // the instance data loads on its own clock
    } else if (tab.value === 'upcoming' || tab.value === 'results') {
      next.page = await getJson(`/tennis/forecasts?${forecastQuery(tab.value, filters)}`)
    } else if (tab.value === 'quality') {
      next.metrics = await getJson(`/tennis/metrics?${metricsQuery(filters)}`)
    } else {
      const runs = (await getJson('/tennis/runs')).runs
      next.run = runs.length ? await getJson(`/tennis/runs/${encodeURIComponent(runs[0].id)}`) : null
      next.hasRun = true
    }
    if (mine !== generation) return
    health.value = healthNow
    if (next.page) page.value = next.page
    if (next.metrics) metrics.value = next.metrics
    if (next.hasRun) run.value = next.run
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
function refresh() { load(); inst.load() }
function onVisible() { if (!document.hidden) { load(true); inst.load() } }

function select(id) { inst.select(id); if (tab.value !== 'trading') setTab('trading') }
async function save(body) {
  if (await inst.save(editing.value === 'new' ? 'new' : editing.value.id, body)) editing.value = null
}

const rows = computed(() => page.value.rows.map((r) => ({ ...matchRow(r), status: matchStatus(r.state, r.scheduled_start) })))
const state = computed(() => healthState(health.value, health.value?.now || new Date().toISOString()))
const book = computed(() => bookView(inst.book.value?.trades))
const bets = computed(() => betFixtures(inst.book.value?.trades))

const when = whenLocal

watch(() => [filters.tour, filters.surface, filters.minConfidence, filters.cohort, filters.finalOnly, filters.dateFrom, filters.dateTo], applyFilters)

onMounted(() => {
  load()
  inst.loadSetup()
  inst.load()
  timer = setInterval(() => { if (!document.hidden) load(true) }, REFRESH_MS)
  instanceTimer = setInterval(() => { if (!document.hidden) inst.load() }, INSTANCE_REFRESH_MS)
  document.addEventListener('visibilitychange', onVisible)
})
onUnmounted(() => {
  clearInterval(timer)
  clearInterval(instanceTimer)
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
        <div class="flex items-center gap-2 max-w-full">
          <div class="ui-seg max-w-full overflow-x-auto" role="group" aria-label="View">
            <button v-for="[key, label] in TABS" :key="key" class="ui-seg-btn whitespace-nowrap" :class="tab === key ? 'ui-seg-btn-active' : ''"
                    :aria-pressed="tab === key" @click="setTab(key)">{{ label }}</button>
          </div>
          <button class="ui-icon-btn shrink-0" title="Refresh" aria-label="Refresh" @click="refresh">
            <span class="material-symbols-outlined text-[18px]" :class="loading ? 'animate-spin' : ''">refresh</span>
          </button>
        </div>
      </header>

      <div v-if="loadError" class="mt-6 ui-error">{{ loadError }}</div>
      <div v-if="inst.error.value" class="mt-6 ui-error">{{ inst.error.value }}</div>

      <TennisInstanceList
        :instances="inst.instances.value"
        :presets="inst.presets.value"
        :selected-id="inst.selectedId.value"
        :busy="inst.busy.value"
        :can-create="Boolean(inst.defaults.value)"
        :loaded="inst.loaded.value"
        @select="select"
        @create="editing = 'new'"
        @edit="(i) => (editing = i)"
        @toggle="inst.startStop"
        @remove="inst.remove"
      />

      <!-- Bets: the selected instance's account, then its bets -->
      <template v-if="tab === 'trading' && inst.selected.value">
        <TennisInstanceHero
          :instance="inst.selected.value"
          :summary="inst.summary.value"
          :equity="inst.equity.value"
          :demo="inst.demo.value"
          :ready="inst.book.value != null"
          @edit="editing = inst.selected.value"
        />
        <TennisBets :key="inst.selectedId.value" :book="book" :ready="inst.book.value != null" />
      </template>

      <section v-if="tab !== 'history' && tab !== 'trading'" class="mt-12 flex flex-wrap items-end gap-3" aria-label="Filters">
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
          <label class="inline-flex items-center gap-2 h-9 text-sm text-slate-300"><input v-model="filters.finalOnly" type="checkbox"> Confirmed results only</label>
        </template>
      </section>

      <TennisForecastList
        v-if="tab === 'upcoming' || tab === 'results'"
        :rows="rows"
        :results="tab === 'results'"
        :loading="loading"
        :bets="bets"
        :bet-by="inst.selected.value?.name || ''"
        :total="page.total"
        :offset="filters.offset"
        :page-size="PAGE_SIZE"
        :next-offset="page.next_offset"
        @open="open"
        @turn="turn"
      />

      <TennisModelQuality v-if="tab === 'quality' && metrics" :metrics="metrics" />

      <TennisReplay v-if="tab === 'history'" :run="run" :loading="loading" />

      <TennisForecastDetail v-if="detail" :detail="detail" @close="detail = null" />

      <TennisInstanceForm
        v-if="editing && inst.defaults.value"
        :instance="editing === 'new' ? null : editing"
        :presets="inst.presets.value"
        :defaults="inst.defaults.value"
        :accounts="inst.accounts.value"
        :busy="inst.busy.value"
        @close="editing = null"
        @save="save"
      />
    </main>
  </AppShell>
</template>
