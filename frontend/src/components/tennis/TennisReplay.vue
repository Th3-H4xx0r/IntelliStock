<script setup>
// The stored historical replay: how the method would have done over past seasons.
import { computed } from 'vue'
import { replayRows, whenLocal } from '../../utils/tennis.js'

const props = defineProps({
  run: { type: Object, default: null },
  loading: { type: Boolean, default: false },
})
const rows = computed(() => replayRows(props.run?.summary))
</script>

<template>
  <section class="mt-8" aria-labelledby="tn-replay">
    <div class="mb-3">
      <h2 id="tn-replay" class="ui-section-title">Historical replay, 2000 to 2025</h2>
      <p class="ui-section-sub max-w-3xl">The model re-run over past seasons using only what was known before each match. It shows how the method would have done; it is not a record of forecasts made at the time</p>
      <p v-if="run" class="mt-1 text-xs text-slate-500 tabular-nums">Run {{ whenLocal(run.created_at) }} · {{ run.summary?.graded?.toLocaleString() }} graded matches</p>
    </div>
    <div class="ui-card overflow-x-auto">
      <table v-if="rows.length" class="w-full text-sm">
        <thead><tr>
          <th class="ui-th text-left font-normal">Matches</th><th class="ui-th text-right font-normal">Graded</th>
          <th class="ui-th text-right font-normal">Model right</th><th class="ui-th text-right font-normal">Ahead of ranking</th>
          <th class="ui-th text-right font-normal">Higher-ranked</th><th class="ui-th text-right font-normal">Higher-rated</th><th class="ui-th text-right font-normal">Brier</th>
        </tr></thead>
        <tbody class="ui-rows">
          <tr v-for="r in rows" :key="r.group">
            <td class="px-5 py-3 text-slate-200 whitespace-nowrap">{{ r.group }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ Number(r.n).toLocaleString() }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-100 font-medium">{{ r.model }}</td>
            <td class="px-5 py-3 text-right tabular-nums whitespace-nowrap" :class="r.leadTone">{{ r.lead }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ r.ranking }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ r.elo }}</td>
            <td class="px-5 py-3 text-right tabular-nums text-slate-400">{{ r.brier }}</td>
          </tr>
        </tbody>
      </table>
      <div v-else-if="loading" class="ui-rows" aria-hidden="true">
        <div v-for="n in 4" :key="n" class="h-12 px-5 flex items-center"><div class="h-4 w-48 ui-skel"></div></div>
      </div>
      <p v-else class="ui-empty">No replay has been stored yet</p>
    </div>
  </section>
</template>
