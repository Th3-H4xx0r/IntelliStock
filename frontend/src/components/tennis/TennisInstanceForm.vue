<script setup>
// Create or edit a tennis instance: its strategy, money, rules and the Kalshi demo account it mirrors to.
import { computed, reactive } from 'vue'
import { configToForm, formToConfig } from '../../utils/tennisTrading.js'

const props = defineProps({
  instance: { type: Object, default: null },        // null for a new instance
  presets: { type: Array, default: () => [] },
  defaults: { type: Object, required: true },
  accounts: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'save'])

const form = reactive(props.instance
  ? { name: props.instance.name, preset: props.instance.preset || '', brokerageId: props.instance.account?.id || '', rules: configToForm(props.instance.config) }
  : { name: '', preset: props.presets[0]?.id || '', brokerageId: '', rules: configToForm(props.defaults) })

const presetAbout = computed(() => props.presets.find((p) => p.id === form.preset)?.about || '')

function applyPreset() {
  const preset = props.presets.find((p) => p.id === form.preset)
  if (preset) form.rules = { ...configToForm({ ...props.defaults, ...preset.config }), bankroll: form.rules.bankroll }
}

function submit() {
  emit('save', { name: form.name.trim(), preset: form.preset || undefined, config: formToConfig(form.rules), brokerage_id: form.brokerageId || null })
}
</script>

<template>
  <div class="ui-overlay items-start overflow-y-auto" @click.self="emit('close')">
    <form class="ui-modal max-w-2xl my-12" role="dialog" :aria-label="instance ? 'Edit tennis instance' : 'New tennis instance'" @submit.prevent="submit">
      <div class="ui-modal-head">
        <div class="min-w-0">
          <h2 class="ui-section-title">{{ instance ? 'Edit tennis instance' : 'New tennis instance' }}</h2>
          <p class="ui-section-sub">Paper money at the real Kalshi price; orders only ever go to the demo exchange</p>
        </div>
        <button type="button" class="ui-icon-btn ml-auto shrink-0" aria-label="Close" @click="emit('close')">
          <span class="material-symbols-outlined text-[18px]">close</span>
        </button>
      </div>
      <div class="ui-modal-body grid gap-4 sm:grid-cols-2">
        <label class="block sm:col-span-2"><span class="ui-field-label">Name</span>
          <input v-model="form.name" class="ui-input" required placeholder="Underdogs, quarter Kelly"></label>
        <label class="block sm:col-span-2"><span class="ui-field-label">Strategy</span>
          <select v-model="form.preset" class="ui-input" @change="applyPreset">
            <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
          <span class="ui-help block">{{ presetAbout }} Adjust any setting below</span></label>
        <label class="block"><span class="ui-field-label">Starting paper money ($)</span>
          <input v-model="form.rules.bankroll" type="number" min="1" step="1" class="ui-input"></label>
        <label class="block"><span class="ui-field-label">Kalshi demo account</span>
          <select v-model="form.brokerageId" class="ui-input">
            <option value="">None: paper only</option>
            <option v-for="a in accounts" :key="a.id" :value="a.id">{{ a.name }}</option>
          </select></label>
        <label class="block"><span class="ui-field-label">Smallest edge to bet (points)</span>
          <input v-model="form.rules.minEdge" type="number" min="0" max="50" step="0.5" class="ui-input"></label>
        <label class="block"><span class="ui-field-label">Share of Kelly stake (%)</span>
          <input v-model="form.rules.kelly" type="number" min="0" max="100" step="2.5" class="ui-input"></label>
        <label class="block"><span class="ui-field-label">Most on one match (% of money)</span>
          <input v-model="form.rules.maxStake" type="number" min="0.1" max="25" step="0.5" class="ui-input"></label>
        <label class="block"><span class="ui-field-label">Model must be at least (% sure)</span>
          <input v-model="form.rules.minConfidence" type="number" min="50" max="100" step="1" class="ui-input"></label>
        <label class="block"><span class="ui-field-label">Bet on</span>
          <select v-model="form.rules.side" class="ui-input">
            <option value="any">Either player</option><option value="favorite">The model's favourite only</option><option value="underdog">The model's underdog only</option>
          </select></label>
        <div class="block"><span class="ui-field-label">Price range (cents)</span>
          <div class="flex items-center gap-2">
            <input v-model="form.rules.minPrice" type="number" min="1" max="99" class="ui-input" aria-label="Lowest price">
            <span class="text-slate-500">to</span>
            <input v-model="form.rules.maxPrice" type="number" min="1" max="99" class="ui-input" aria-label="Highest price">
          </div></div>
        <label class="block"><span class="ui-field-label">News check</span>
          <select v-model="form.rules.newsMode" class="ui-input">
            <option value="off">Off</option><option value="adjust">Adjust for news</option>
          </select>
          <span class="ui-help block">An LLM reads each player's headlines from the last week before a bet</span></label>
        <label class="block"><span class="ui-field-label">News model</span>
          <input v-model="form.rules.newsModel" class="ui-input" placeholder="openai/gpt-5.4-nano" spellcheck="false" autocomplete="off">
          <span class="ui-help block">A saved model's name, id or model id. Blank uses the server default</span></label>
        <div class="flex items-center gap-5 text-sm text-slate-300 sm:col-span-2">
          <label class="inline-flex items-center gap-2"><input v-model="form.rules.atp" type="checkbox"> ATP</label>
          <label class="inline-flex items-center gap-2"><input v-model="form.rules.wta" type="checkbox"> WTA</label>
        </div>
        <p v-if="!accounts.length" class="text-xs text-slate-500 sm:col-span-2">
          No Kalshi demo account is linked yet. The instance still bets on paper; add a demo account under Brokerages to also send its orders to the demo exchange
        </p>
      </div>
      <div class="ui-modal-foot">
        <button type="button" class="ui-btn-ghost" @click="emit('close')">Cancel</button>
        <button type="submit" class="ui-btn-primary" :disabled="busy || !form.name.trim()">{{ instance ? 'Save' : 'Create' }}</button>
      </div>
    </form>
  </div>
</template>
