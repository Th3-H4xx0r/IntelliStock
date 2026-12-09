<!-- frontend/src/components/trade/TradeDetailModal.vue
     One order's whole trade, opened from an order row (the dashboard's Orders
     and the stock page's Orders). The server pairs the round trip and does the
     maths (GET /brokerages/{id}/trades/{order_id}, backend/trade_detail.py);
     this draws it: the profit, a price chart with every fill marked and
     labelled, then the legs, the maths, the bot's reasons, the order
     mechanics, the market and notes. Formatting lives in utils/tradeDetail.js.
     Read-only: nothing here places, changes or cancels an order.
     Escape or a click outside closes it; Tab stays inside while it is open,
     and focus goes back to the row that opened it. -->
<template>
  <Teleport to="body">
    <div class="ui-overlay" @click.self="close">
      <div
        ref="panel"
        class="ui-modal max-w-3xl max-h-[calc(100vh-2rem)] flex flex-col focus:outline-none"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="ids.title"
        :aria-describedby="view?.statusLine ? ids.status : undefined"
        tabindex="-1"
        @keydown="onKeydown"
      >
        <!-- Title, status, size -->
        <div class="ui-modal-head border-b border-white/[0.06]">
          <div class="min-w-0 flex-1">
            <h2 :id="ids.title" class="text-base font-medium text-slate-100 truncate">{{ heading }}</h2>
            <p v-if="view?.statusLine" :id="ids.status" class="text-sm text-slate-400 mt-1 tabular-nums">{{ view.statusLine }}</p>
            <p v-if="view?.positionLine" class="text-xs text-slate-500 mt-1 tabular-nums">{{ view.positionLine }}</p>
          </div>
          <button ref="closeBtn" type="button" class="ui-icon-btn shrink-0 -mr-2 -mt-1" aria-label="Close" @click="close">
            <span class="material-symbols-outlined text-[20px]" aria-hidden="true">close</span>
          </button>
        </div>

        <div class="overflow-y-auto overscroll-contain pb-6">
          <!-- Loading -->
          <div v-if="state === 'loading'" class="px-6 pt-5 space-y-3" aria-busy="true">
            <span class="sr-only">Loading the trade</span>
            <div class="ui-skel h-9 w-44 rounded-md" aria-hidden="true"></div>
            <div class="ui-skel h-4 w-36" aria-hidden="true"></div>
            <div class="ui-skel h-[260px] w-full rounded-lg mt-5" aria-hidden="true"></div>
            <div class="ui-skel h-4 w-full" aria-hidden="true"></div>
            <div class="ui-skel h-4 w-2/3" aria-hidden="true"></div>
          </div>

          <!-- Failed, or nothing to draw: say so, and keep the order's own record -->
          <div v-else-if="state === 'error' || !view?.supported || view?.empty" class="px-6 pt-5 space-y-4">
            <div v-if="state === 'error'" class="ui-error flex items-center justify-between gap-4" role="alert">
              <span>{{ error }}</span>
              <button type="button" class="ui-btn shrink-0" @click="load">Retry</button>
            </div>
            <p v-else class="text-sm text-slate-400">
              {{ view?.supported === false ? 'Trade detail is available for Alpaca accounts only.' : 'There is no trade to show for this order.' }}
            </p>
            <dl v-if="record.length" class="grid grid-cols-2 sm:grid-cols-3 gap-x-6 gap-y-3 rounded-lg border border-white/[0.06] bg-background-dark/60 px-4 py-3">
              <div v-for="d in record" :key="d.label" class="min-w-0" :class="d.label === 'Order ID' ? 'col-span-2 sm:col-span-3' : ''">
                <dt class="text-xs text-slate-500">{{ d.label }}</dt>
                <dd
                  class="text-sm text-slate-200 mt-0.5 tabular-nums truncate"
                  :class="d.label === 'Order ID' ? 'font-mono text-xs text-slate-400 select-all' : ''"
                  :title="d.value"
                >{{ d.value }}</dd>
              </div>
            </dl>
          </div>

          <template v-else>
            <!-- Profit and the chart -->
            <section class="px-6 pt-5" aria-label="Result and price chart">
              <div class="flex flex-wrap items-end justify-between gap-4">
                <div class="min-w-0">
                  <p
                    class="font-medium tabular-nums leading-none tracking-[-0.02em]"
                    :class="[view.pnl.tone, pnlIsAmount ? 'text-[32px]' : 'text-xl']"
                  >{{ view.pnl.headline }}</p>
                  <p class="mt-2 text-sm tabular-nums">
                    <span v-if="view.pnl.pct" :class="view.pnl.tone">{{ view.pnl.pct }}</span>
                    <span class="text-slate-500" :class="view.pnl.pct ? 'ml-1.5' : ''">{{ view.pnl.caption }}</span>
                  </p>
                </div>
                <div v-if="view.views.length > 1" class="ui-seg" role="group" aria-label="Chart">
                  <button
                    v-for="v in view.views"
                    :key="v.key"
                    type="button"
                    class="ui-seg-btn"
                    :class="activeView === v.key ? 'ui-seg-btn-active' : ''"
                    :aria-pressed="activeView === v.key"
                    @click="activeView = v.key"
                  >{{ v.label }}</button>
                </div>
              </div>

              <div class="mt-5">
                <div v-if="model" class="h-[260px]">
                  <VueApexCharts
                    :key="activeView"
                    type="line"
                    height="260"
                    :options="chartOptions"
                    :series="chartSeries"
                  />
                </div>
                <div v-else class="h-20 flex items-center justify-center rounded-lg border border-white/[0.06] text-sm text-slate-500 text-center px-6">
                  No price history to chart for this trade
                </div>
              </div>
            </section>

            <!-- Legs -->
            <section v-if="view.legs.length" class="px-6 pt-6" :aria-labelledby="ids.legs">
              <h3 :id="ids.legs" class="text-sm font-medium text-slate-200 mb-2">Legs</h3>
              <ul class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.05]">
                <li
                  v-for="l in view.legs"
                  :key="l.key"
                  class="px-4 py-2.5 flex items-center justify-between gap-4 tabular-nums"
                  :class="l.tapped ? 'bg-white/[0.03]' : ''"
                >
                  <span class="min-w-0">
                    <span class="flex items-center gap-2 text-sm text-slate-100">
                      {{ l.label }}
                      <span v-if="l.tapped" class="td-pill">This order</span>
                    </span>
                    <span class="block text-xs text-slate-500 mt-0.5 truncate">{{ l.qty }} at {{ l.price }} · {{ l.when }}</span>
                  </span>
                  <span class="text-sm shrink-0" :class="l.tone">{{ l.amount }}</span>
                </li>
              </ul>
            </section>

            <!-- The maths -->
            <section v-if="view.math.length" class="px-6 pt-6" :aria-labelledby="ids.math">
              <h3 :id="ids.math" class="text-sm font-medium text-slate-200 mb-2">The maths</h3>
              <dl class="td-dl">
                <div v-for="d in view.math" :key="d.label" class="min-w-0">
                  <dt class="text-xs text-slate-500">{{ d.label }}</dt>
                  <dd class="text-sm mt-0.5 tabular-nums truncate" :class="d.tone || 'text-slate-200'" :title="d.value">{{ d.value }}</dd>
                </div>
              </dl>
            </section>

            <!-- Why the bot traded -->
            <section v-if="view.reasoning.length" class="px-6 pt-6" :aria-labelledby="ids.why">
              <h3 :id="ids.why" class="text-sm font-medium text-slate-200 mb-2">Why the bot traded</h3>
              <ul class="space-y-2">
                <li v-for="r in view.reasoning" :key="r.key" class="rounded-lg border border-white/[0.06] bg-background-dark/60 px-4 py-3">
                  <div class="flex items-baseline justify-between gap-4 text-xs text-slate-500 tabular-nums">
                    <span class="min-w-0 truncate">{{ [r.side, r.strategy, r.when].filter(Boolean).join(' · ') }}</span>
                    <span v-if="r.score" class="shrink-0">Score <span class="text-slate-300">{{ r.score }}</span></span>
                  </div>
                  <p class="text-sm text-slate-200 mt-1.5 leading-relaxed whitespace-pre-line break-words">{{ r.reason }}</p>
                  <p v-if="r.source" class="text-xs text-slate-500 mt-1.5">{{ r.source }}</p>
                </li>
              </ul>
            </section>

            <!-- Order details -->
            <section v-if="view.orders.length" class="px-6 pt-6" :aria-labelledby="ids.orders">
              <h3 :id="ids.orders" class="text-sm font-medium text-slate-200 mb-2">Order details</h3>
              <ul class="space-y-2">
                <li
                  v-for="b in view.orders"
                  :key="b.key"
                  class="rounded-lg border bg-background-dark/60 px-4 py-3"
                  :class="b.tapped ? 'border-white/[0.18]' : 'border-white/[0.06]'"
                >
                  <div class="flex items-center gap-2 text-sm">
                    <span class="text-slate-100">{{ b.title }}</span>
                    <span class="text-slate-500">· {{ b.subtitle }}</span>
                    <span v-if="b.tapped" class="td-pill">This order</span>
                  </div>
                  <dl class="grid grid-cols-2 sm:grid-cols-3 gap-x-6 gap-y-2.5 mt-2.5">
                    <div v-for="d in b.rows" :key="d.label" class="min-w-0" :class="d.label === 'Order ID' ? 'col-span-2 sm:col-span-3' : ''">
                      <dt class="text-xs text-slate-500">{{ d.label }}</dt>
                      <dd
                        class="text-sm text-slate-200 mt-0.5 tabular-nums truncate"
                        :class="d.label === 'Order ID' ? 'font-mono text-xs text-slate-400 select-all' : ''"
                        :title="d.value"
                      >{{ d.value }}</dd>
                    </div>
                  </dl>
                </li>
              </ul>
            </section>

            <!-- Market -->
            <section v-if="view.market.length" class="px-6 pt-6" :aria-labelledby="ids.market">
              <h3 :id="ids.market" class="text-sm font-medium text-slate-200 mb-2">Market</h3>
              <dl class="td-dl">
                <div v-for="d in view.market" :key="d.label" class="min-w-0">
                  <dt class="text-xs text-slate-500 truncate">{{ d.label }}</dt>
                  <dd class="text-sm mt-0.5 tabular-nums" :class="d.tone || 'text-slate-200'">{{ d.value }}</dd>
                </div>
              </dl>
            </section>

            <!-- Notes -->
            <section v-if="view.notes.length" class="px-6 pt-6" :aria-labelledby="ids.notes">
              <h3 :id="ids.notes" class="text-sm font-medium text-slate-200 mb-2">Notes</h3>
              <ul class="space-y-1.5 text-sm text-slate-400 leading-relaxed list-disc pl-5 marker:text-slate-600">
                <li v-for="(n, i) in view.notes" :key="i">{{ n }}</li>
              </ul>
            </section>
          </template>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import VueApexCharts from 'vue3-apexcharts'
import { apiGet } from '../../composables/useDashboardData.js'
import { fmtUsd } from '../../utils/dashboardAnalytics.js'
import { orderDetails } from '../../utils/orderBook.js'
import {
  axisLabel, chartModel, fmtTradePrice, timeAtIndex, tradeDetailPath, tradeLoadError, tradeView,
} from '../../utils/tradeDetail.js'

const props = defineProps({
  brokerageId: { type: [String, Number], required: true },
  orderId: { type: String, required: true },
  // The order-book row that was tapped, if the caller has it: its title while
  // the trade loads, and its own record if the trade cannot be shown.
  order: { type: Object, default: null },
})
const emit = defineEmits(['close'])

const uid = Math.random().toString(36).slice(2, 8)
const ids = {
  title: `td-title-${uid}`, status: `td-status-${uid}`, legs: `td-legs-${uid}`, math: `td-math-${uid}`,
  why: `td-why-${uid}`, orders: `td-orders-${uid}`, market: `td-market-${uid}`, notes: `td-notes-${uid}`,
}

const panel = ref(null)
const closeBtn = ref(null)
const state = ref('loading')   // 'loading' | 'error' | 'ready'
const error = ref('')
const body = ref(null)
const activeView = ref(null)
let ctl = null
let generation = 0

async function load() {
  generation += 1
  const gen = generation
  ctl?.abort()
  ctl = new AbortController()
  state.value = 'loading'
  error.value = ''
  try {
    const d = await apiGet(tradeDetailPath(props.brokerageId, props.orderId), { signal: ctl.signal })
    if (gen !== generation) return
    body.value = d
    state.value = 'ready'
  } catch (e) {
    if (gen !== generation || e?.name === 'AbortError') return
    body.value = null
    error.value = tradeLoadError(e)
    state.value = 'error'
  }
}

const view = computed(() => (state.value === 'ready' ? tradeView(body.value) : null))
const heading = computed(() => view.value?.title || props.order?.symbol || 'Trade')
const pnlIsAmount = computed(() => /^[+−]/.test(view.value?.pnl?.headline || ''))
const record = computed(() => (props.order ? orderDetails(props.order) : []))

// The stock view first; the option view when that is all there is.
watch(view, v => {
  const keys = (v?.views || []).map(x => x.key)
  if (!keys.includes(activeView.value)) activeView.value = keys[0] || null
})

// ── Chart ────────────────────────────────────────────────────────────────────
const activeSeries = computed(() => {
  const s = body.value?.trade?.series
  return activeView.value && s ? s[activeView.value] : null
})
const model = computed(() => {
  const m = activeSeries.value ? chartModel(activeSeries.value) : null
  return m && m.data.length >= 2 && m.bounds ? m : null
})
const isContract = computed(() => activeView.value === 'contract')

const chartSeries = computed(() => (model.value
  ? [{ name: activeSeries.value?.symbol || 'Price', data: model.value.data }]
  : []))

const chartLabel = computed(() => {
  const m = model.value
  if (!m) return ''
  const name = activeSeries.value?.symbol || heading.value
  const span = `${timeAtIndex(m, 0, { long: true })} to ${timeAtIndex(m, m.data.length - 1, { long: true })}`
  const marks = m.markers.map(x => x.label).filter(Boolean).join('; ')
  return `${name} price, ${span}.${marks ? ` Marked: ${marks}.` : ''}`
})

const AXIS = { colors: '#85858b', fontSize: '11px', fontFamily: 'inherit' }
const LABEL_STYLE = {
  background: '#1e1e20', color: '#e4e4e7', fontSize: '11px', fontFamily: 'inherit', fontWeight: 500,
  padding: { left: 6, right: 6, top: 3, bottom: 3 },
}

function fmtAxis(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return ''
  return Math.abs(n) >= 1000 ? fmtUsd(n).replace(/\.\d\d$/, '') : fmtTradePrice(Math.round(n * 100) / 100)
}

const chartOptions = computed(() => {
  const m = model.value
  if (!m) return {}
  const n = m.data.length
  const ticks = Math.min(4, n - 1)
  const step = (n - 1) / ticks
  const posSize = view.value?.positionSize || 0
  const contract = isContract.value

  // Shaded risk (below a short put's strike), then the dashed levels.
  const bands = m.bands.map(b => ({
    y: b.y, y2: b.y2, fillColor: '#e5484d', opacity: 0.07, borderColor: 'transparent', borderWidth: 0, strokeDashArray: 0,
    label: { text: '' },
  }))
  // Breakeven is labelled under its line: it sits just below the strike.
  const levels = m.levels.map(l => ({
    y: l.y,
    borderColor: l.kind === 'strike' ? 'rgba(237,237,237,0.5)' : 'rgba(237,237,237,0.3)',
    strokeDashArray: 4,
    borderWidth: 1,
    label: {
      text: l.label,
      position: m.levelSide,
      textAnchor: m.levelSide === 'left' ? 'start' : 'end',
      offsetX: m.levelSide === 'left' ? 4 : -4,
      offsetY: l.kind === 'breakeven' ? 14 : -2,
      borderWidth: 0,
      style: { ...LABEL_STYLE, background: 'transparent', color: '#a1a1aa', fontWeight: 400, padding: { left: 0, right: 0, top: 0, bottom: 0 } },
    },
  }))
  // A fill is a solid dot; an expiry, assignment or exercise (no order) a ring.
  // Sells are labelled above the line, buys below.
  const points = m.markers.map(x => {
    const ring = ['expiry', 'assignment', 'exercise'].includes(x.kind)
    return {
      x: x.x,
      y: x.y,
      marker: {
        size: 5, fillColor: ring ? '#0f0f10' : '#ededed', strokeColor: ring ? '#ededed' : '#0f0f10', strokeWidth: 2, radius: 2,
      },
      label: {
        text: x.label,
        borderColor: 'rgba(255,255,255,0.08)',
        borderWidth: 1,
        borderRadius: 6,
        offsetY: x.below ? 36 + x.stack * 24 : -(6 + x.stack * 24),
        textAnchor: x.anchor,
        offsetX: x.anchor === 'start' ? -8 : x.anchor === 'end' ? 8 : 0,
        style: LABEL_STYLE,
      },
    }
  })

  return {
    chart: {
      type: 'line',
      background: 'transparent',
      fontFamily: 'Inter, sans-serif',
      toolbar: { show: false },
      zoom: { enabled: false },
      animations: { enabled: false },
      parentHeightOffset: 0,
      // ApexCharts' own chart description and arrow-key reading of the points.
      accessibility: { enabled: true, description: chartLabel.value },
    },
    colors: [view.value?.color || '#a1a1aa'],
    stroke: { curve: 'straight', width: 2 },
    dataLabels: { enabled: false },
    // Thin option prints are drawn as dots too, so a lone print still shows.
    markers: { size: contract ? 3 : 0, strokeWidth: 0, hover: { size: 4 } },
    grid: {
      borderColor: 'rgba(255,255,255,0.05)',
      xaxis: { lines: { show: false } },
      yaxis: { lines: { show: true } },
      padding: { left: 28, right: 8, top: 0, bottom: 0 },
    },
    annotations: { yaxis: [...bands, ...levels], points },
    xaxis: {
      type: 'numeric',
      min: 0,
      max: n - 1,
      tickAmount: ticks,
      labels: { style: AXIS, rotate: 0, hideOverlappingLabels: true, formatter: v => axisLabel(m, v, step) },
      axisBorder: { show: false },
      axisTicks: { show: false },
      crosshairs: { show: true, stroke: { color: 'rgba(237,237,237,0.25)', width: 1, dashArray: 0 } },
      tooltip: { enabled: false },
    },
    yaxis: {
      opposite: true,
      min: m.bounds.min,
      max: m.bounds.max,
      forceNiceScale: false,
      tickAmount: 4,
      labels: { style: AXIS, formatter: fmtAxis },
    },
    tooltip: {
      theme: 'dark',
      marker: { show: false },
      custom: ({ dataPointIndex }) => {
        const y = m.data[dataPointIndex]?.[1]
        if (y == null) return ''
        const worth = contract && posSize ? `<div class="text-slate-400">Position ${fmtUsd(y * posSize)}</div>` : ''
        return `<div class="px-2.5 py-1.5 text-xs tabular-nums"><div class="text-slate-500">${timeAtIndex(m, dataPointIndex, { long: true })}</div><div class="text-slate-100">${fmtTradePrice(y)}</div>${worth}</div>`
      },
    },
    legend: { show: false },
    theme: { mode: 'dark' },
  }
})

// ── Dialog plumbing ──────────────────────────────────────────────────────────
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
let opener = null
let bodyOverflow = ''

function close() {
  emit('close')
}

function onKeydown(e) {
  if (e.key !== 'Tab' || !panel.value) return
  const els = [...panel.value.querySelectorAll(FOCUSABLE)].filter(el => el.getClientRects().length)
  if (!els.length) { e.preventDefault(); panel.value.focus(); return }
  const first = els[0]
  const last = els[els.length - 1]
  const active = document.activeElement
  if (e.shiftKey && (active === first || active === panel.value)) { e.preventDefault(); last.focus() }
  else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus() }
}

// Escape works wherever focus is; focus that wanders out comes back.
function onDocKeydown(e) {
  if (e.key === 'Escape') { e.preventDefault(); close() }
}
function onDocFocusIn(e) {
  if (panel.value && !panel.value.contains(e.target)) panel.value.focus()
}

watch(() => [props.brokerageId, props.orderId], load)

onMounted(() => {
  opener = document.activeElement
  bodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', onDocKeydown)
  document.addEventListener('focusin', onDocFocusIn)
  nextTick(() => closeBtn.value?.focus())
  load()
})

onBeforeUnmount(() => {
  generation += 1
  ctl?.abort()
  document.removeEventListener('keydown', onDocKeydown)
  document.removeEventListener('focusin', onDocFocusIn)
  document.body.style.overflow = bodyOverflow
  if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus()
})
</script>

<style scoped>
.td-dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 24px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.06);
  background: rgba(15, 15, 16, 0.6);
  padding: 12px 16px;
}
@media (min-width: 640px) {
  .td-dl { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
.td-pill {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 11px;
  color: #d4d4d8;
  background: #1e1e20;
  border: 1px solid rgba(255, 255, 255, 0.07);
}
</style>
