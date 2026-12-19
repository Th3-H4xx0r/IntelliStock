<script setup>
// The selected instance's bets: open ones first with their live P/L, then settled ones,
// then the matches it passed on, quieter and apart.
import { computed, ref } from 'vue'
import TennisChip from './TennisChip.vue'

const props = defineProps({
  book: { type: Object, required: true },           // bookView(): { open, settled, passed }
  ready: { type: Boolean, default: false },
})

const PASSED_SHOWN = 8
const allPassed = ref(false)
const passed = computed(() => (allPassed.value ? props.book.passed : props.book.passed.slice(0, PASSED_SHOWN)))
const groups = computed(() => [
  { key: 'open', title: 'Open bets', sub: 'Valued at the live Kalshi price, less the fee paid', list: props.book.open,
    empty: 'No open bets. A running instance bets in the seven hours before a match, once Kalshi has a price' },
  { key: 'settled', title: 'Settled bets', sub: 'Newest first', list: props.book.settled, empty: 'No bets have settled yet' },
])
</script>

<template>
  <div v-if="!ready" class="mt-12 ui-card ui-rows" aria-hidden="true">
    <div v-for="n in 3" :key="n" class="h-28 px-5 flex items-center"><div class="h-4 w-56 ui-skel"></div></div>
  </div>
  <template v-else>
    <section v-for="g in groups" :key="g.key" class="mt-12" :aria-labelledby="`tn-${g.key}`">
      <div class="mb-3">
        <h2 :id="`tn-${g.key}`" class="ui-section-title">{{ g.title }} <span class="text-slate-500 font-normal tabular-nums">{{ g.list.length }}</span></h2>
        <p class="ui-section-sub">{{ g.sub }}</p>
      </div>
      <div class="ui-card overflow-hidden">
        <p v-if="!g.list.length" class="ui-empty">{{ g.empty }}</p>
        <ul v-else class="ui-rows">
          <li v-for="b in g.list" :key="b.id" class="px-5 py-4">
            <div class="flex items-start justify-between gap-4">
              <div class="min-w-0">
                <p class="text-base font-medium text-slate-100 leading-snug">
                  {{ b.player }} <span class="font-normal text-slate-500">to beat {{ b.opponent }}</span>
                </p>
                <p class="mt-0.5 text-xs text-slate-500 truncate">{{ b.where }}</p>
                <div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1.5">
                  <TennisChip v-if="b.match" :label="b.match.label" :dot="b.match.dot" />
                  <span class="text-xs text-slate-400 tabular-nums">{{ b.start }}</span>
                  <TennisChip v-if="b.demo" :label="`Demo: ${b.demo.label}`" :title="b.demoError || undefined" />
                </div>
              </div>
              <div class="shrink-0 text-right">
                <p class="text-2xl font-medium tabular-nums leading-none" :class="b.pnlTone">{{ b.pnl }}</p>
                <p class="mt-1.5 text-xs tabular-nums text-slate-500">
                  <span v-if="b.pnlPct" :class="b.pnlTone">{{ b.pnlPct }}</span>
                  <span v-if="b.open" class="ml-1">{{ b.pnl === '—' ? 'No live price yet' : 'at the live price' }}</span>
                </p>
                <TennisChip v-if="!b.open" class="mt-2" :label="b.outcome.label" :tone="b.outcome.tone" />
              </div>
            </div>
            <dl class="mt-4 grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 gap-x-6 gap-y-3 text-sm tabular-nums">
              <div><dt class="text-xs text-slate-500">Bought</dt><dd class="mt-0.5 text-slate-200">{{ b.bought }}</dd></div>
              <div><dt class="text-xs text-slate-500">{{ b.nowLabel }}</dt>
                <dd class="mt-0.5 text-slate-200">{{ b.now }}<span v-if="b.now !== '—'" class="ml-1.5 text-xs" :class="b.change.tone">{{ b.change.label }}</span></dd></div>
              <div><dt class="text-xs text-slate-500">Model vs market</dt>
                <dd class="mt-0.5 text-slate-200">{{ b.model }} <span class="text-slate-500">vs</span> {{ b.market }}</dd></div>
              <div><dt class="text-xs text-slate-500">Edge</dt><dd class="mt-0.5"><TennisChip :label="b.edge.label" :tone="b.edge.tone" /></dd></div>
              <div><dt class="text-xs text-slate-500">Stake</dt>
                <dd class="mt-0.5 text-slate-200">{{ b.stake }} <span class="text-xs text-slate-500">+ {{ b.fee }} fee</span></dd></div>
              <div><dt class="text-xs text-slate-500">To win</dt><dd class="mt-0.5 text-slate-200">{{ b.toWin }}</dd></div>
            </dl>
            <p v-if="b.news" class="mt-3 text-xs text-slate-400">{{ b.news }}</p>
          </li>
        </ul>
      </div>
    </section>

    <section class="mt-12" aria-labelledby="tn-passed">
      <div class="mb-3">
        <h2 id="tn-passed" class="ui-section-title">Passed on <span class="text-slate-500 font-normal tabular-nums">{{ book.passed.length }}</span></h2>
        <p class="ui-section-sub">Matches it looked at and did not bet, with the edge it saw</p>
      </div>
      <div class="ui-card overflow-hidden">
        <p v-if="!book.passed.length" class="ui-empty">Nothing passed on yet</p>
        <template v-else>
          <ul class="ui-rows">
            <li v-for="p in passed" :key="p.id" class="tn-pass-grid grid items-center min-h-14 px-5 py-2.5">
              <span class="min-w-0">
                <span class="block text-sm text-slate-300 truncate">{{ p.title }}</span>
                <span class="block text-xs text-slate-500 mt-0.5 truncate">{{ p.reason }}</span>
                <span v-if="p.news" class="block text-xs text-slate-500 mt-0.5 truncate" :title="p.news">{{ p.news }}</span>
              </span>
              <span class="hidden md:block min-w-0 text-xs text-slate-500 tabular-nums">
                <span class="block truncate">{{ p.where }}</span><span class="block mt-0.5">{{ p.start }}</span>
              </span>
              <span class="hidden sm:block min-w-0 text-xs text-slate-500 truncate">Would have backed {{ p.backing }}</span>
              <span class="text-right text-sm tabular-nums" :class="p.edgeTone">
                {{ p.edge.label }}<span class="block text-xs text-slate-500">edge</span>
              </span>
            </li>
          </ul>
          <div v-if="book.passed.length > PASSED_SHOWN" class="h-12 px-5 flex items-center border-t border-white/[0.06]">
            <button class="ui-btn-ghost -ml-3" @click="allPassed = !allPassed">{{ allPassed ? 'Show fewer' : `Show all ${book.passed.length}` }}</button>
          </div>
        </template>
      </div>
    </section>
  </template>
</template>

<style scoped>
/* Phone: match and edge; sm adds who it would have backed; md adds where and when. */
.tn-pass-grid { grid-template-columns: minmax(0, 1fr) 64px; column-gap: 16px; }
@media (min-width: 640px) { .tn-pass-grid { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) 64px; } }
@media (min-width: 768px) { .tn-pass-grid { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) minmax(0, 1fr) 64px; } }
</style>
