<script setup>
// The tennis instances: select one to see its account and bets; start, stop, edit or delete it.
import { computed } from 'vue'
import { instanceRow } from '../../utils/tennisTrading.js'

const props = defineProps({
  instances: { type: Array, required: true },
  presets: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
  busy: { type: Boolean, default: false },
  canCreate: { type: Boolean, default: false },
  loaded: { type: Boolean, default: false },
})
const emit = defineEmits(['select', 'create', 'edit', 'toggle', 'remove'])

const rows = computed(() => props.instances.map((i) => ({ ...instanceRow(i, props.presets), raw: i })))
</script>

<template>
  <section class="mt-8" aria-labelledby="tn-instances">
    <div class="mb-3 flex flex-wrap items-end justify-between gap-3">
      <div class="min-w-0">
        <h2 id="tn-instances" class="ui-section-title">Instances</h2>
        <p class="ui-section-sub max-w-3xl">
          Each instance bets on the forecasts by its own strategy, with paper money at the real Kalshi price.
          Select one to see its account and bets. Orders only ever go to Kalshi's demo exchange
        </p>
      </div>
      <button class="ui-btn" :disabled="!canCreate" @click="emit('create')">
        <span class="material-symbols-outlined text-[16px]">add</span> New instance
      </button>
    </div>

    <div v-if="!loaded" class="ui-card ui-rows" aria-hidden="true">
      <div v-for="n in 2" :key="n" class="h-14 px-5 flex items-center"><div class="h-4 w-48 ui-skel"></div></div>
    </div>
    <div v-else-if="!rows.length" class="ui-card ui-empty">
      <p>No tennis instances yet. Create one, pick a strategy and start it</p>
      <button class="ui-btn-primary" :disabled="!canCreate" @click="emit('create')">
        <span class="material-symbols-outlined text-[16px]">add</span> New instance
      </button>
    </div>
    <div v-else class="ui-card overflow-hidden">
      <div class="tn-inst-grid hidden md:grid ui-th">
        <span>Instance</span><span>Status</span><span class="hidden lg:block">Record</span>
        <span class="text-right">Value</span><span></span>
      </div>
      <ul class="ui-rows">
        <li v-for="r in rows" :key="r.id"
            class="tn-inst-grid grid items-center min-h-16 px-5 py-3 cursor-pointer transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:bg-white/[0.03]"
            :class="r.id === selectedId ? 'bg-raised shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]' : 'hover:bg-white/[0.03]'"
            tabindex="0" :aria-current="r.id === selectedId ? 'true' : undefined"
            @click="emit('select', r.id)" @keydown.enter.self="emit('select', r.id)">
          <span class="min-w-0">
            <span class="block text-sm text-slate-100 truncate">{{ r.name }}</span>
            <span class="block text-xs text-slate-500 mt-0.5 truncate">
              <span class="md:hidden inline-flex items-center gap-1.5 mr-1.5 align-middle"><span class="ui-dot" :class="r.dot"></span>{{ r.status }} ·</span>{{ r.strategy }} · {{ r.account }}
            </span>
          </span>
          <span class="hidden md:inline-flex items-center gap-2 text-sm" :class="r.running ? 'text-slate-200' : 'text-slate-500'">
            <span class="ui-dot" :class="r.dot"></span>{{ r.status }}
          </span>
          <span class="hidden lg:block text-sm text-slate-400 truncate">{{ r.record }}</span>
          <span class="text-right tabular-nums">
            <span class="block text-sm text-slate-100">{{ r.equity }}</span>
            <span class="block text-xs mt-0.5" :class="r.pnlTone">{{ r.pnl }}<template v-if="r.pnlPct !== '—'"> ({{ r.pnlPct }})</template></span>
          </span>
          <div class="tn-inst-actions flex items-center justify-end gap-1" @click.stop>
            <button class="ui-btn" :class="r.running ? 'text-loss' : ''" :disabled="busy" @click="emit('toggle', r.raw)">
              <span class="material-symbols-outlined text-[16px]">{{ r.running ? 'pause' : 'play_arrow' }}</span>{{ r.running ? 'Stop' : 'Start' }}
            </button>
            <button class="ui-btn-ghost" @click="emit('edit', r.raw)">Edit</button>
            <button class="ui-icon-btn hover:text-loss disabled:opacity-40" :disabled="busy" title="Delete instance" aria-label="Delete instance" @click="emit('remove', r.raw)">
              <span class="material-symbols-outlined text-[18px]">delete</span>
            </button>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
/* Phone: name and value, actions underneath. md adds status; lg adds the record. */
.tn-inst-grid {
  grid-template-columns: minmax(0, 1fr) auto;
  column-gap: 16px;
  row-gap: 8px;
}
.tn-inst-grid > .tn-inst-actions { grid-column: 1 / -1; justify-content: flex-start; }
@media (min-width: 768px) {
  .tn-inst-grid { grid-template-columns: minmax(0, 1fr) 104px 136px auto; }
  .tn-inst-grid > .tn-inst-actions { grid-column: auto; justify-content: flex-end; }
}
@media (min-width: 1024px) {
  .tn-inst-grid { grid-template-columns: minmax(0, 1fr) 104px minmax(0, 200px) 136px auto; }
}
</style>
