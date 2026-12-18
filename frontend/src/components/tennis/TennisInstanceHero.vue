<script setup>
// The selected instance at a glance: its paper account value over time (the app's
// portfolio chart), the figures that say how it is doing, and its Kalshi demo account.
import { computed } from 'vue'
import PortfolioChart from '../PortfolioChart.vue'
import TennisStatTile from './TennisStatTile.vue'
import { whenLocal } from '../../utils/tennis.js'
import { demoView, equityHistory, summaryTiles } from '../../utils/tennisTrading.js'

const props = defineProps({
  instance: { type: Object, required: true },
  summary: { type: Object, default: null },
  equity: { type: Object, default: null },
  demo: { type: Object, default: null },            // { portfolio, positions, error } or null when paper only
  ready: { type: Boolean, default: false },
})
const emit = defineEmits(['edit'])

const history = computed(() => equityHistory(props.equity, props.summary))
const tiles = computed(() => summaryTiles(props.summary))
const account = computed(() => props.demo && props.instance.account ? demoView(props.instance.account, props.demo.portfolio, props.demo.positions) : null)
const status = computed(() => (props.instance.crashed ? 'Crashed' : props.instance.running ? 'Running' : 'Stopped'))
const label = computed(() => {
  const last = props.instance.health?.last_cycle
  return [status.value, 'paper money at Kalshi prices', last ? `last check ${whenLocal(last)}` : ''].filter(Boolean).join(' · ')
})
</script>

<template>
  <section class="mt-10 grid grid-cols-1 gap-x-8 gap-y-8 items-start lg:grid-cols-[minmax(0,1fr)_340px]" aria-label="Instance account">
    <div class="min-w-0">
      <PortfolioChart
        v-if="ready"
        :key="instance.id"
        :account="{ id: instance.id, account_name: instance.name }"
        variant="hero"
        :history="history"
        :label="label"
        caption="Since start"
        empty-text="No value history yet. It fills in as the instance runs"
      />
      <div v-else class="space-y-3" aria-hidden="true">
        <div class="h-4 w-40 ui-skel"></div>
        <div class="h-11 w-64 rounded-md bg-raised"></div>
        <div class="h-[300px] rounded-lg bg-surface mt-6"></div>
      </div>
    </div>

    <div class="ui-card px-5 py-5 min-w-0 lg:row-span-2">
      <p class="text-sm font-medium text-slate-200">How it is doing</p>
      <div class="mt-4 grid grid-cols-2 gap-x-4 gap-y-5">
        <TennisStatTile v-for="t in tiles" :key="t.key" :label="t.label" :value="t.value" :sub="t.sub" :tone="t.tone" />
      </div>
    </div>

    <div class="min-w-0">
      <div class="mb-3">
        <h2 class="ui-section-title">Kalshi demo account</h2>
        <p class="ui-section-sub">A demo account: no real money. Each bet is copied there as an order</p>
      </div>
      <div v-if="instance.account" class="ui-card px-5 py-4 grid grid-cols-3 sm:grid-cols-[minmax(0,1fr)_auto_auto_auto] items-center gap-x-8 gap-y-3">
        <span class="min-w-0 col-span-3 sm:col-span-1">
          <span class="block text-sm text-slate-100 truncate">{{ instance.account.name }}</span>
          <span class="block text-xs text-slate-500 mt-0.5">Kalshi · Demo</span>
        </span>
        <span>
          <span class="block text-xs text-slate-500">Value</span>
          <span class="block text-sm text-slate-100 tabular-nums mt-0.5">{{ account ? account.value : '—' }}</span>
        </span>
        <span>
          <span class="block text-xs text-slate-500">Cash</span>
          <span class="block text-sm text-slate-100 tabular-nums mt-0.5">{{ account ? account.cash : '—' }}</span>
        </span>
        <span>
          <span class="block text-xs text-slate-500">Positions</span>
          <span class="block text-sm text-slate-100 tabular-nums mt-0.5">{{ account ? account.positions : '—' }}</span>
        </span>
        <p v-if="demo && demo.error" class="col-span-3 sm:col-span-4 text-xs text-loss">Could not reach the demo account: {{ demo.error }}</p>
        <p v-if="instance.health?.error" class="col-span-3 sm:col-span-4 text-xs text-loss">Demo order problem: {{ instance.health.error }}</p>
      </div>
      <div v-else class="ui-card px-5 py-4 flex items-center justify-between gap-3">
        <p class="text-sm text-slate-400">Paper only: no demo account linked</p>
        <button class="ui-btn shrink-0" @click="emit('edit')">Link one</button>
      </div>
    </div>
  </section>
</template>
