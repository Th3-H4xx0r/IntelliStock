<script setup>
// One stored credential in the Edit brokerage dialog, under its field: the
// password prompt when this field's eye opened it, or the revealed value,
// read-only, with Copy. Presentational only: BrokeragesView owns the state and
// the request (utils/brokerageReveal.js), and nothing here is bound to the form
// that Save submits, so a revealed secret is never sent as a new one.
import { nextTick, ref, watch } from 'vue'

const props = defineProps({
  /** The field's label, e.g. "API key ID": names the read-only box for screen readers. */
  label: { type: String, required: true },
  /** This field's eye opened the password prompt. */
  promptOpen: { type: Boolean, default: false },
  /** The values are revealed (value may still be empty when nothing is stored). */
  revealed: { type: Boolean, default: false },
  value: { type: String, default: '' },
  busy: { type: Boolean, default: false },
  error: { type: String, default: '' },
  copyLabel: { type: String, default: 'Copy' },
  /** A line under the revealed value (the legacy plaintext warning). */
  note: { type: String, default: '' },
})
const password = defineModel('password', { type: String, default: '' })
const emit = defineEmits(['submit', 'cancel', 'copy'])

const passwordInput = ref(null)
watch(() => props.promptOpen, async open => {
  if (!open) return
  await nextTick()
  passwordInput.value?.focus()
})
</script>

<template>
  <form v-if="promptOpen" class="mt-2 rounded-lg border border-white/[0.07] px-3 py-3 space-y-2"
    @submit.prevent="emit('submit')">
    <p class="text-xs text-slate-400 leading-relaxed">
      Enter your IntelliStock password to show the stored key ID and secret.
      They hide again after 30 seconds.
    </p>
    <div class="flex items-center gap-2">
      <input ref="passwordInput" v-model="password" type="password" autocomplete="current-password"
        placeholder="Your password" aria-label="Your IntelliStock password"
        class="ui-input flex-1" :disabled="busy" />
      <button type="submit" class="ui-btn-primary" :disabled="busy || !password">
        <span v-if="busy" class="material-symbols-outlined text-[16px] animate-spin">progress_activity</span>
        Reveal
      </button>
      <button type="button" class="ui-btn-ghost" @click="emit('cancel')">Cancel</button>
    </div>
    <p v-if="error" class="text-xs text-loss" role="alert">{{ error }}</p>
  </form>

  <div v-else-if="revealed" class="mt-2">
    <div class="flex items-center gap-2">
      <input :value="value" readonly type="text" autocomplete="off" spellcheck="false"
        :placeholder="value ? '' : 'Nothing stored'" :aria-label="`Stored ${label}`"
        class="ui-input font-mono flex-1 text-slate-100" @focus="$event.target.select()" />
      <button type="button" class="ui-btn h-9" :disabled="!value" @click="emit('copy')">{{ copyLabel }}</button>
    </div>
    <p v-if="note" class="mt-2 flex items-start gap-2 text-xs text-slate-300">
      <span class="ui-dot ui-dot-warn mt-1.5"></span>
      <span>{{ note }}</span>
    </p>
  </div>
</template>
