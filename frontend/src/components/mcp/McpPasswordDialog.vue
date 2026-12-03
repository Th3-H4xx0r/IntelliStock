<!-- frontend/src/components/mcp/McpPasswordDialog.vue
     The password step for an MCP server action: turning it on, connecting or
     adding an app, saving the address or hosts, creating an enrollment link,
     clearing lockouts. Extra fields go in the default slot, above the password.
     The password lives only here: it is handed to the parent on submit and the
     field is cleared at once, so every request needs it typed again. A 403
     password message shows under the field; a 400 list, a 409 or a 429 below. -->
<template>
  <div class="ui-overlay" role="dialog" aria-modal="true" :aria-labelledby="`${uid}-title`" @keydown.esc="cancel">
    <form ref="formEl" class="ui-modal max-w-md" novalidate @submit.prevent="submit">
      <div class="ui-modal-head">
        <div class="min-w-0">
          <h2 :id="`${uid}-title`" class="text-base font-medium text-slate-100">{{ title }}</h2>
          <p v-if="description" class="text-sm text-slate-500 mt-1">{{ description }}</p>
        </div>
      </div>

      <div class="ui-modal-body space-y-4">
        <slot />

        <div>
          <label :for="`${uid}-password`" class="ui-field-label">Your password</label>
          <input
            :id="`${uid}-password`"
            v-model="password"
            type="password"
            autocomplete="current-password"
            class="ui-input"
            :class="failure?.password ? 'border-loss/50' : ''"
            :aria-invalid="!!failure?.password"
            :aria-describedby="failure?.password ? `${uid}-password-error` : undefined"
            :disabled="busy"
          />
          <p v-if="failure?.password" :id="`${uid}-password-error`" class="ui-help text-loss" role="alert">{{ failure.password }}</p>
        </div>

        <div v-if="failure && (failure.message || (failure.errors && failure.errors.length))" class="text-sm text-loss" role="alert">
          <ul v-if="failure.errors && failure.errors.length > 1" class="list-disc pl-5 space-y-1">
            <li v-for="(e, i) in failure.errors" :key="i">{{ e }}</li>
          </ul>
          <p v-else>{{ failure.message }}</p>
        </div>
      </div>

      <div class="ui-modal-foot">
        <button type="button" class="ui-btn-ghost" :disabled="busy" @click="cancel">Cancel</button>
        <button type="submit" class="ui-btn-primary" :disabled="busy || !password || !canSubmit">
          <span v-if="busy" class="material-symbols-outlined text-[16px] animate-spin" aria-hidden="true">progress_activity</span>
          {{ busy ? busyLabel : submitLabel }}
        </button>
      </div>
    </form>
  </div>
</template>

<script setup>
import { nextTick, onMounted, ref, useId, watch } from 'vue'

const props = defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  submitLabel: { type: String, default: 'Confirm' },
  busyLabel: { type: String, default: 'Working…' },
  busy: { type: Boolean, default: false },
  // False while the slot's own fields are not ready.
  canSubmit: { type: Boolean, default: true },
  // { message, errors, password } from utils/mcpSettings.js apiFailure, or null.
  failure: { type: Object, default: null },
})
const emit = defineEmits(['submit', 'cancel'])

const uid = `mcp-pw-${useId()}`
const password = ref('')
const formEl = ref(null)

function submit() {
  if (props.busy || !password.value || !props.canSubmit) return
  const value = password.value
  password.value = ''
  emit('submit', value)
}

function cancel() {
  if (props.busy) return
  password.value = ''
  emit('cancel')
}

onMounted(() => {
  formEl.value?.querySelector('input:not([disabled]):not([readonly])')?.focus()
})

// After a failed request the cleared password field takes the focus again.
watch(() => [props.failure, props.busy], async ([failure, busy]) => {
  if (!failure || busy) return
  await nextTick()
  formEl.value?.querySelector('input[type="password"]')?.focus()
})
</script>
