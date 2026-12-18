<script setup>
// One forecast: the probabilities, what moved them, and every grade it has had.
import { computed } from 'vue'
import TennisStatTile from './TennisStatTile.vue'
import { cohortLabel, contributorLabel, matchStatus, pct, skipLabel, whenLocal } from '../../utils/tennis.js'

const props = defineProps({ detail: { type: Object, required: true } })
const emit = defineEmits(['close'])

const f = computed(() => props.detail.forecast)
const status = computed(() => matchStatus(props.detail.fixture?.state, f.value.scheduled_start))
const when = whenLocal
</script>

<template>
  <div class="ui-overlay" @click.self="emit('close')">
    <div class="ui-modal max-w-2xl" role="dialog" aria-label="Forecast detail">
      <div class="ui-modal-head">
        <div class="min-w-0">
          <h2 class="ui-section-title">{{ f.a_name }} v {{ f.b_name }}</h2>
          <p class="ui-section-sub">{{ f.tournament }} · {{ f.surface }} · {{ status.verb }} {{ when(f.scheduled_start) }}<template v-if="status.label"> · {{ status.label }}</template></p>
        </div>
        <button class="ui-icon-btn ml-auto shrink-0" aria-label="Close" @click="emit('close')"><span class="material-symbols-outlined text-[18px]">close</span></button>
      </div>
      <div class="ui-modal-body space-y-5 text-sm max-h-[70vh] overflow-y-auto">
        <template v-if="f.status === 'issued'">
          <div class="grid grid-cols-2 gap-4 rounded-xl bg-raised px-4 py-4">
            <TennisStatTile :label="f.a_name" :value="pct(f.p_a)" />
            <TennisStatTile :label="f.b_name" :value="pct(1 - f.p_a)" />
          </div>
          <p class="text-xs text-slate-500 tabular-nums">Made {{ when(f.issued_at) }} · {{ cohortLabel(f.cohort) }} · model {{ f.model_id }} · ranking list of {{ f.rank_day }}</p>
          <div>
            <p class="text-sm font-medium text-slate-200">What moved the forecast</p>
            <p class="text-xs text-slate-500 mt-0.5">The inputs overlap, so read these as the arithmetic of this forecast, not as causes</p>
            <ul class="mt-3 ui-rows tabular-nums">
              <li v-for="[name, value] in (f.contributions || []).slice(0, 8)" :key="name" class="flex justify-between gap-3 py-2">
                <span class="text-slate-300">{{ contributorLabel(name) }}</span>
                <span class="text-slate-400">toward {{ value >= 0 ? f.a_name : f.b_name }} · {{ Math.abs(value).toFixed(2) }}</span>
              </li>
            </ul>
          </div>
        </template>
        <p v-else class="text-slate-300">{{ skipLabel(f.reason) }}</p>
        <div v-if="detail.grades && detail.grades.length">
          <p class="text-sm font-medium text-slate-200">Grading history</p>
          <ul class="mt-2 space-y-1 text-xs text-slate-400 tabular-nums">
            <li v-for="g in detail.grades" :key="g.id">{{ when(g.at) }} · {{ g.graded ? (g.correct ? 'correct' : 'wrong') : 'not graded' }} · {{ g.final ? 'confirmed by the match record' : 'from the market result' }}</li>
          </ul>
        </div>
      </div>
    </div>
  </div>
</template>
