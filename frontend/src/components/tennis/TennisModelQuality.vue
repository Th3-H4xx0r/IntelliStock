<script setup>
// How good the forecasts have been: hit rate against simple rules, calibration, and the markets.
import { computed } from 'vue'
import TennisStatTile from './TennisStatTile.vue'
import { calibrationRows, interval, leadOver, pct, sampleNote, skipLabel, venueRows } from '../../utils/tennis.js'

const props = defineProps({ metrics: { type: Object, required: true } })

const m = computed(() => props.metrics.model || {})
const counts = computed(() => props.metrics.counts || {})
const lead = computed(() => leadOver(m.value.accuracy, props.metrics.ranking?.accuracy, m.value.n))
const bands = computed(() => calibrationRows(props.metrics.bands))
const tables = computed(() => [
  { title: 'Against market prices when the forecast was made', sub: 'Each market is compared only on matches where it had a usable price', rows: venueRows(props.metrics.venues?.forecast) },
  { title: 'Against the last market price before play', sub: 'The model forecast earlier, so the market has newer information here', rows: venueRows(props.metrics.venues?.close) },
])
const skipReasons = computed(() => Object.entries(counts.value.skip_reasons || {}).map(([k, n]) => ({ label: skipLabel(k), n })))
const fixed3 = (v) => (v == null ? '—' : Number(v).toFixed(3))
</script>

<template>
  <section class="mt-6 ui-card px-5 py-5" aria-label="Summary">
    <div class="grid grid-cols-2 lg:grid-cols-4 gap-x-6 gap-y-6">
      <div class="min-w-0">
        <p class="text-xs text-slate-500">Winners picked</p>
        <p class="mt-1 text-[32px] font-medium text-slate-100 tabular-nums leading-none">{{ pct(m.accuracy) }}</p>
        <p class="mt-2 text-xs text-slate-500 tabular-nums">Likely range {{ interval(m.accuracy_ci) }}</p>
        <p class="mt-0.5 text-xs text-slate-500">{{ sampleNote(m.n) }}</p>
      </div>
      <TennisStatTile label="Ahead of the higher-ranked player" :value="lead.label" :tone="lead.tone"
        :sub="`Higher-ranked ${pct(metrics.ranking?.accuracy)} · higher-rated ${pct(metrics.elo?.accuracy)}`" />
      <TennisStatTile label="Brier score" :value="fixed3(m.brier)" :sub="`Log loss ${fixed3(m.log_loss)}. Lower is better; a coin flip scores 0.250 and 0.693`" />
      <div class="min-w-0">
        <p class="text-xs text-slate-500">Matches</p>
        <p class="mt-1 text-xl font-medium text-slate-100 tabular-nums leading-tight">{{ counts.issued ?? '—' }} <span class="text-sm font-normal text-slate-500">forecast</span></p>
        <p class="mt-1 text-xs text-slate-500 tabular-nums">{{ counts.skipped ?? 0 }} not forecast · {{ counts.final ?? 0 }} confirmed · {{ counts.provisional ?? 0 }} awaiting the record · {{ counts.excluded ?? 0 }} not graded · {{ counts.pending ?? 0 }} pending</p>
        <p v-for="s in skipReasons" :key="s.label" class="mt-0.5 text-xs text-slate-500 tabular-nums">{{ s.n }} · {{ s.label }}</p>
      </div>
    </div>
  </section>

  <section class="mt-12" aria-labelledby="tn-calibration">
    <div class="mb-3">
      <h2 id="tn-calibration" class="ui-section-title">Does stated confidence match results?</h2>
      <p class="ui-section-sub">A well-calibrated model wins about as often as it says it will</p>
    </div>
    <div class="ui-card overflow-x-auto">
      <table class="w-full text-sm">
        <thead><tr>
          <th class="ui-th text-left font-normal">Confidence</th><th class="ui-th text-right font-normal">Matches</th>
          <th class="ui-th text-right font-normal">Stated</th><th class="ui-th text-right font-normal">Actual</th><th class="ui-th text-right font-normal">Difference</th>
        </tr></thead>
        <tbody class="ui-rows">
          <tr v-for="b in bands" :key="b.band">
            <td class="px-5 py-3 text-slate-300 whitespace-nowrap">{{ b.band }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ b.n }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-300">{{ b.stated }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-100">{{ b.actual }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ b.gap }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!bands.length" class="ui-empty">No graded matches yet</p>
    </div>
  </section>

  <section v-for="t in tables" :key="t.title" class="mt-12">
    <div class="mb-3">
      <h2 class="ui-section-title">{{ t.title }}</h2>
      <p class="ui-section-sub">{{ t.sub }}. Green or red once there are enough matches to judge</p>
    </div>
    <div class="ui-card overflow-x-auto">
      <table class="w-full text-sm">
        <thead><tr>
          <th class="ui-th text-left font-normal">Market</th><th class="ui-th text-right font-normal">Matches compared</th>
          <th class="ui-th text-right font-normal">Model right</th><th class="ui-th text-right font-normal">Market right</th>
          <th class="ui-th text-right font-normal">Model Brier</th><th class="ui-th text-right font-normal">Market Brier</th><th class="ui-th text-left font-normal">Sample</th>
        </tr></thead>
        <tbody class="ui-rows">
          <tr v-for="v in t.rows" :key="v.venue">
            <td class="px-5 py-3 text-slate-200">{{ v.venue }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400 whitespace-nowrap">{{ v.matched }}</td>
            <td class="px-5 py-3 text-right tabular-nums" :class="v.modelTone">{{ v.modelAccuracy }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-300">{{ v.venueAccuracy }}</td>
            <td class="px-5 py-3 text-right tabular-nums" :class="v.brierTone">{{ v.modelBrier }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-300">{{ v.venueBrier }}</td>
            <td class="px-5 py-3 text-slate-500 whitespace-nowrap">{{ v.note }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
