<script setup>
// Tennis instances: each one bets on the forecasts by its own strategy, on paper.
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { getToken } from '../utils/auth.js'
import { configToForm, demoAccounts, formToConfig, instanceRow, tradeRow } from '../utils/tennisTrading.js'

const props = defineProps({ showBook: { type: Boolean, default: false } })
const emit = defineEmits(['open'])

const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api')
const REFRESH_MS = 30_000

const instances = ref([])
const presets = ref([])
const defaults = ref(null)
const accounts = ref([])
const selectedId = ref('')
const book = ref(null)
const error = ref('')
const busy = ref(false)
const editing = ref(null)          // null, 'new' or an instance id
const form = reactive({ name: '', preset: 'edge-quarter-kelly', brokerageId: '', rules: null })
let timer = null

async function call(path, method = 'GET', body) {
  const token = getToken()
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const raw = await res.text()
  let data = null
  try { data = raw ? JSON.parse(raw) : null } catch { data = raw }
  if (!res.ok) throw new Error((data && (data.detail || data.error)) || `HTTP ${res.status}`)
  return data
}

async function load() {
  try {
    instances.value = (await call('/tennis/instances')).instances
    if (!instances.value.some((i) => i.id === selectedId.value)) selectedId.value = instances.value[0]?.id || ''
    book.value = selectedId.value ? await call(`/tennis/instances/${encodeURIComponent(selectedId.value)}/trades`) : null
    error.value = ''
  } catch (err) { error.value = err.message || 'Could not load tennis instances' }
}

async function loadSetup() {
  try {
    const s = await call('/tennis/strategies')
    presets.value = s.presets
    defaults.value = s.defaults
    accounts.value = demoAccounts((await call('/brokerages')).accounts)
  } catch (err) { error.value = err.message }
}

async function act(fn) {
  if (busy.value) return
  busy.value = true
  try { await fn(); await load() } catch (err) { error.value = err.message } finally { busy.value = false }
}

function pick(id) { selectedId.value = id; emit('open'); load() }

function openNew() {
  Object.assign(form, { name: '', preset: presets.value[0]?.id || '', brokerageId: '', rules: configToForm(defaults.value) })
  editing.value = 'new'
}

function openEdit(inst) {
  Object.assign(form, { name: inst.name, preset: inst.preset || '', brokerageId: inst.account?.id || '', rules: configToForm(inst.config) })
  editing.value = inst.id
}

function applyPreset() {
  const preset = presets.value.find((p) => p.id === form.preset)
  if (preset) form.rules = { ...configToForm({ ...defaults.value, ...preset.config }), bankroll: form.rules.bankroll }
}

function save() {
  const body = { name: form.name.trim(), preset: form.preset || undefined, config: formToConfig(form.rules), brokerage_id: form.brokerageId || null }
  act(async () => {
    if (editing.value === 'new') selectedId.value = (await call('/tennis/instances', 'POST', body)).id
    else await call(`/tennis/instances/${encodeURIComponent(editing.value)}`, 'PATCH', body)
    editing.value = null
  })
}

const startStop = (row) => act(() => call(`/instances/${encodeURIComponent(row.id)}/${row.running ? 'stop' : 'start'}`, 'POST'))
function remove(row) {
  if (!confirm(`Delete instance "${row.name}"? Its bets stay in the record but the instance is removed.`)) return
  act(() => call(`/instances/${encodeURIComponent(row.id)}?force=true`, 'DELETE'))
}

const rows = computed(() => instances.value.map((i) => instanceRow(i, presets.value)))
const trades = computed(() => (book.value?.trades || []).map(tradeRow))
const selected = computed(() => instances.value.find((i) => i.id === selectedId.value) || null)
const presetAbout = computed(() => presets.value.find((p) => p.id === form.preset)?.about || '')

function when(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
}

onMounted(async () => { await loadSetup(); await load(); timer = setInterval(load, REFRESH_MS) })
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div>
    <div v-if="error" class="mt-6 ui-error">{{ error }}</div>

    <section class="mt-6" aria-labelledby="tn-instances">
      <div class="mb-3 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="tn-instances" class="ui-section-title">Instances</h2>
          <p class="ui-section-sub max-w-3xl">
            Each instance bets on the forecasts by its own strategy, with paper money at the real Kalshi price.
            Run several side by side to compare them. Select one to see its bets. Orders only ever go to Kalshi's demo exchange
          </p>
        </div>
        <button class="ui-btn" :disabled="!defaults" @click="openNew">
          <span class="material-symbols-outlined text-[16px]">add</span> New instance
        </button>
      </div>

      <div v-if="!rows.length" class="ui-card px-5 py-8 text-sm text-slate-400">
        No tennis instances yet. Create one, pick a strategy and start it
      </div>
      <div v-else class="ui-card overflow-x-auto">
        <table class="w-full text-sm">
          <thead><tr>
            <th class="ui-th text-left">Instance</th><th class="ui-th text-left">Status</th><th class="ui-th text-left">Account</th>
            <th class="ui-th text-right">Value</th><th class="ui-th text-right">Profit</th><th class="ui-th text-right">Return on stakes</th>
            <th class="ui-th text-left">Bets</th><th class="ui-th"></th>
          </tr></thead>
          <tbody class="ui-rows">
            <tr v-for="r in rows" :key="r.id" class="ui-row cursor-pointer" :class="r.id === selectedId ? 'bg-raised shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]' : ''" :aria-selected="r.id === selectedId" @click="pick(r.id)">
              <td class="px-4 py-3"><p class="text-slate-100">{{ r.name }}</p><p class="text-xs text-slate-500">{{ r.strategy }}</p></td>
              <td class="px-4 py-3 text-slate-300 whitespace-nowrap"><span class="inline-flex items-center gap-2"><span class="ui-dot" :class="r.dot"></span>{{ r.status }}</span></td>
              <td class="px-4 py-3 text-slate-400">{{ r.account }}</td>
              <td class="px-4 py-3 text-right text-slate-100 tabular-nums">{{ r.equity }}</td>
              <td class="px-4 py-3 text-right tabular-nums" :class="r.pnlTone">{{ r.pnl }}</td>
              <td class="px-4 py-3 text-right text-slate-400 tabular-nums">{{ r.roi }}</td>
              <td class="px-4 py-3 text-slate-400 whitespace-nowrap">{{ r.record }}</td>
              <td class="px-4 py-3" @click.stop>
                <div class="flex items-center justify-end gap-1">
                  <button class="ui-btn" :class="r.running ? 'text-loss' : ''" :disabled="busy" @click="startStop(r)">
                    <span class="material-symbols-outlined text-[16px]">{{ r.running ? 'pause' : 'play_arrow' }}</span>{{ r.running ? 'Stop' : 'Start' }}
                  </button>
                  <button class="ui-btn-ghost" @click="openEdit(instances.find((i) => i.id === r.id))">Edit</button>
                  <button class="ui-icon-btn hover:text-loss disabled:opacity-40" :disabled="busy" title="Delete instance" aria-label="Delete instance" @click="remove(r)">
                    <span class="material-symbols-outlined text-[18px]">delete</span>
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="selected && props.showBook" class="mt-8" aria-labelledby="tn-book">
      <div class="mb-3">
        <h2 id="tn-book" class="ui-section-title">{{ selected.name }}: bets and skips</h2>
        <p class="ui-section-sub">
          Newest first. Profit counts the paper bet at the real Kalshi price, less Kalshi's fee
          <template v-if="selected.health?.error"> · Demo account problem: {{ selected.health.error }}</template>
        </p>
      </div>
      <div v-if="!trades.length" class="ui-card px-5 py-8 text-sm text-slate-400">
        Nothing decided yet. A running instance decides each match once a Kalshi price is captured, in the seven hours before it starts
      </div>
      <div v-else class="ui-card overflow-x-auto">
        <table class="w-full text-sm">
          <thead><tr>
            <th class="ui-th text-left">Match</th><th class="ui-th text-left">Decided</th><th class="ui-th text-left">Decision</th>
            <th class="ui-th text-right">Edge</th><th class="ui-th text-right">Stake</th><th class="ui-th text-left">Demo exchange</th><th class="ui-th text-left">Result</th>
          </tr></thead>
          <tbody class="ui-rows">
            <tr v-for="t in trades" :key="t.id" class="ui-row">
              <td class="px-4 py-3"><p class="text-slate-100">{{ t.match }}</p><p class="text-xs text-slate-500">{{ t.where }}</p></td>
              <td class="px-4 py-3 text-slate-400 tabular-nums whitespace-nowrap">{{ when(t.at) }}</td>
              <td class="px-4 py-3" :class="t.bet ? 'text-slate-100' : 'text-slate-500'">{{ t.what }}</td>
              <td class="px-4 py-3 text-right text-slate-400 tabular-nums">{{ t.edge }}</td>
              <td class="px-4 py-3 text-right text-slate-300 tabular-nums">{{ t.stake }}</td>
              <td class="px-4 py-3 text-slate-400">{{ t.demo }}</td>
              <td class="px-4 py-3 tabular-nums" :class="t.tone">{{ t.result }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <div v-if="editing" class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 p-4" @click.self="editing = null">
      <form class="ui-card mt-16 w-full max-w-2xl p-6" @submit.prevent="save">
        <h2 class="ui-section-title">{{ editing === 'new' ? 'New tennis instance' : 'Edit tennis instance' }}</h2>
        <div class="mt-4 grid gap-4 sm:grid-cols-2">
          <label class="block sm:col-span-2"><span class="ui-field-label">Name</span>
            <input v-model="form.name" class="ui-input w-full" required placeholder="Underdogs, quarter Kelly"></label>
          <label class="block sm:col-span-2"><span class="ui-field-label">Strategy</span>
            <select v-model="form.preset" class="ui-input w-full" @change="applyPreset">
              <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
            <span class="mt-1 block text-xs text-slate-500">{{ presetAbout }} Adjust any setting below</span></label>
          <label class="block"><span class="ui-field-label">Starting paper money ($)</span>
            <input v-model="form.rules.bankroll" type="number" min="1" step="1" class="ui-input w-full"></label>
          <label class="block"><span class="ui-field-label">Kalshi demo account</span>
            <select v-model="form.brokerageId" class="ui-input w-full">
              <option value="">None: paper only</option>
              <option v-for="a in accounts" :key="a.id" :value="a.id">{{ a.name }}</option>
            </select></label>
          <label class="block"><span class="ui-field-label">Smallest edge to bet (points)</span>
            <input v-model="form.rules.minEdge" type="number" min="0" max="50" step="0.5" class="ui-input w-full"></label>
          <label class="block"><span class="ui-field-label">Share of Kelly stake (%)</span>
            <input v-model="form.rules.kelly" type="number" min="0" max="100" step="2.5" class="ui-input w-full"></label>
          <label class="block"><span class="ui-field-label">Most on one match (% of money)</span>
            <input v-model="form.rules.maxStake" type="number" min="0.1" max="25" step="0.5" class="ui-input w-full"></label>
          <label class="block"><span class="ui-field-label">Model must be at least (% sure)</span>
            <input v-model="form.rules.minConfidence" type="number" min="50" max="100" step="1" class="ui-input w-full"></label>
          <label class="block"><span class="ui-field-label">Bet on</span>
            <select v-model="form.rules.side" class="ui-input w-full">
              <option value="any">Either player</option><option value="favorite">The model's favourite only</option><option value="underdog">The model's underdog only</option>
            </select></label>
          <div class="block"><span class="ui-field-label">Price range (cents)</span>
            <div class="flex items-center gap-2">
              <input v-model="form.rules.minPrice" type="number" min="1" max="99" class="ui-input w-full" aria-label="Lowest price">
              <span class="text-slate-500">to</span>
              <input v-model="form.rules.maxPrice" type="number" min="1" max="99" class="ui-input w-full" aria-label="Highest price">
            </div></div>
          <div class="flex items-center gap-5 text-sm text-slate-300 sm:col-span-2">
            <label class="inline-flex items-center gap-2"><input v-model="form.rules.atp" type="checkbox"> ATP</label>
            <label class="inline-flex items-center gap-2"><input v-model="form.rules.wta" type="checkbox"> WTA</label>
          </div>
        </div>
        <p v-if="!accounts.length" class="mt-4 text-xs text-slate-500">
          No Kalshi demo account is linked yet. The instance still bets on paper; add a demo account under Brokerages to also send its orders to the demo exchange
        </p>
        <div class="mt-6 flex justify-end gap-2">
          <button type="button" class="ui-btn-ghost" @click="editing = null">Cancel</button>
          <button type="submit" class="ui-btn" :disabled="busy || !form.name.trim()">{{ editing === 'new' ? 'Create' : 'Save' }}</button>
        </div>
      </form>
    </div>
  </div>
</template>
