<script setup>
// Upcoming matches or results: the pick and the model's probability up front, the market
// prices for the same player beside it, and the model's edge over Kalshi in colour.
import TennisChip from './TennisChip.vue'
import { whenLocal } from '../../utils/tennis.js'

defineProps({
  rows: { type: Array, required: true },            // matchRow() rows, each with .status from matchStatus()
  results: { type: Boolean, default: false },       // the Results tab
  loading: { type: Boolean, default: false },
  bets: { type: Object, default: () => new Map() }, // fixture_key -> player the selected instance backed
  betBy: { type: String, default: '' },             // the selected instance's name
  total: { type: Number, default: 0 },
  offset: { type: Number, default: 0 },
  pageSize: { type: Number, required: true },
  nextOffset: { type: Number, default: null },
})
const emit = defineEmits(['open', 'turn'])
const when = whenLocal
</script>

<template>
  <section class="mt-6 ui-card overflow-hidden" :aria-label="results ? 'Results' : 'Upcoming matches'">
    <div class="tn-fc-grid hidden lg:grid ui-th">
      <span>Match</span><span>Start</span><span>Pick</span>
      <span class="text-right">Kalshi</span><span class="text-right">Polymarket</span><span class="text-right">Edge vs Kalshi</span>
      <span>{{ results ? 'Result' : 'Main reasons' }}</span>
    </div>
    <ul v-if="rows.length" class="ui-rows">
      <li v-for="r in rows" :key="r.id"
          class="tn-fc-grid grid items-center min-h-16 px-5 py-3 cursor-pointer transition-colors duration-150 ease-out hover:bg-white/[0.03] focus-visible:outline-none focus-visible:bg-white/[0.03]"
          tabindex="0" @click="emit('open', r.id)" @keydown.enter.self="emit('open', r.id)">
        <!-- Match; on narrow screens this cell also carries the start, the pick and the prices -->
        <div class="min-w-0">
          <p class="text-sm text-slate-100 truncate">{{ r.title }}</p>
          <p class="text-xs text-slate-500 mt-0.5 truncate">{{ r.tour }} · {{ r.tournament }} · {{ r.surface }}</p>
          <div class="lg:hidden mt-2 space-y-1.5">
            <p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400 tabular-nums">
              <span>{{ when(r.start) }}</span>
              <TennisChip v-if="r.status.label" :label="r.status.label" :dot="r.status.dot" />
            </p>
            <p v-if="r.pick !== '—'" class="text-xs text-slate-500 tabular-nums">
              Pick <span class="text-slate-200">{{ r.pick }}</span> · Kalshi {{ r.kalshi }}<span v-if="r.kalshiLate"> (listed late)</span> · Polymarket {{ r.polymarket }}<span v-if="r.polymarketLate"> (listed late)</span>
            </p>
            <p v-else class="text-xs text-slate-500">{{ r.result.label }}</p>
            <div v-if="bets.has(r.fixtureKey) || (results && r.pick !== '—')" class="flex flex-wrap gap-2">
              <TennisChip v-if="bets.has(r.fixtureKey)" :label="`Bet on ${bets.get(r.fixtureKey)}`" :title="betBy ? `${betBy} has a bet on this match` : undefined" />
              <TennisChip v-if="results && r.pick !== '—'" :label="r.resultChip.label" :tone="r.resultChip.tone" :title="r.resultChip.note || undefined" />
            </div>
          </div>
        </div>

        <div class="hidden lg:block text-sm text-slate-300 tabular-nums">
          <p class="whitespace-nowrap">{{ when(r.start) }}</p>
          <TennisChip v-if="r.status.label" class="mt-1" :label="r.status.label" :dot="r.status.dot" />
        </div>

        <div class="hidden lg:block min-w-0">
          <template v-if="r.pick !== '—'">
            <p class="text-sm text-slate-100 truncate">{{ r.pick }}</p>
            <p class="mt-0.5 text-lg font-medium text-slate-100 tabular-nums leading-tight">{{ r.confidence }} <span class="text-xs font-normal text-slate-500">model</span></p>
            <p class="text-xs text-slate-500 tabular-nums">Ranking alone {{ r.ranking }}</p>
            <TennisChip v-if="bets.has(r.fixtureKey)" class="mt-1" :label="`Bet on ${bets.get(r.fixtureKey)}`" :title="betBy ? `${betBy} has a bet on this match` : undefined" />
          </template>
          <p v-else class="text-sm text-slate-500">No forecast</p>
        </div>

        <div class="hidden lg:block text-right text-sm text-slate-300 tabular-nums">
          {{ r.kalshi }}<span v-if="r.kalshiLate" class="block text-xs text-slate-500">listed late</span>
        </div>
        <div class="hidden lg:block text-right text-sm text-slate-300 tabular-nums">
          {{ r.polymarket }}<span v-if="r.polymarketLate" class="block text-xs text-slate-500">listed late</span>
        </div>

        <!-- Narrow: model % and edge; wide: the edge chip alone -->
        <div class="text-right">
          <p v-if="r.pick !== '—'" class="lg:hidden text-lg font-medium text-slate-100 tabular-nums leading-tight">{{ r.confidence }}</p>
          <TennisChip v-if="r.edge.label !== '—'" class="mt-1 lg:mt-0" :label="r.edge.label" :tone="r.edge.tone" />
          <span v-else-if="r.pick !== '—'" class="block mt-1 lg:mt-0 text-sm text-slate-500">—</span>
        </div>

        <div class="hidden lg:block min-w-0 text-sm">
          <template v-if="r.pick === '—'"><span class="text-slate-500">{{ r.result.label }}</span></template>
          <template v-else-if="results">
            <TennisChip :label="r.resultChip.label" :tone="r.resultChip.tone" />
            <span v-if="r.resultChip.note" class="block mt-1 text-xs text-slate-500">{{ r.resultChip.note }}</span>
          </template>
          <span v-else class="text-slate-400">{{ r.reasons.join(', ') || '—' }}</span>
        </div>
      </li>
    </ul>
    <div v-else-if="loading" class="ui-rows" aria-hidden="true">
      <div v-for="n in 4" :key="n" class="h-16 px-5 flex items-center"><div class="h-4 w-56 ui-skel"></div></div>
    </div>
    <p v-else class="ui-empty">{{ results ? 'No results in this period' : 'No upcoming matches are listed' }}</p>

    <div v-if="total > pageSize" class="h-12 px-3 flex items-center justify-between border-t border-white/[0.06]">
      <button class="ui-icon-btn disabled:opacity-30" :disabled="!offset" aria-label="Earlier page" @click="emit('turn', Math.max(0, offset - pageSize))">
        <span class="material-symbols-outlined text-[18px]">chevron_left</span>
      </button>
      <span class="text-xs text-slate-500 tabular-nums">{{ offset + 1 }} to {{ offset + rows.length }} of {{ total }}</span>
      <button class="ui-icon-btn disabled:opacity-30" :disabled="nextOffset == null" aria-label="Next page" @click="emit('turn', nextOffset)">
        <span class="material-symbols-outlined text-[18px]">chevron_right</span>
      </button>
    </div>
  </section>
</template>

<style scoped>
/* Narrow: the match (with its pick and prices) and the model's number; lg: every column. */
.tn-fc-grid { grid-template-columns: minmax(0, 1fr) auto; column-gap: 16px; }
@media (min-width: 1024px) {
  .tn-fc-grid { grid-template-columns: minmax(0, 1.35fr) 132px minmax(0, 1.15fr) 72px 88px 104px minmax(0, 1fr); }
}
</style>
