<!-- frontend/src/components/mcp/McpSetupSteps.vue
     Numbered setup steps for an app, from the server ([{ text, code }]): each
     step's sentence, then its command or value with a copy button. The text
     comes from backend/mcp_client_presets.py with this server's real address
     and client id already filled in. -->
<template>
  <ol class="space-y-5">
    <li v-for="(step, i) in steps" :key="i" class="flex gap-3">
      <span
        class="mt-px size-5 shrink-0 rounded-full bg-raised border border-white/[0.08] text-[11px] font-medium text-slate-300 inline-flex items-center justify-center tabular-nums"
        aria-hidden="true"
      >{{ i + 1 }}</span>
      <div class="min-w-0 flex-1">
        <p class="text-sm text-slate-300 leading-relaxed">{{ step.text }}</p>
        <div v-if="step.code" class="mt-2 flex items-start gap-1 rounded-lg border border-white/[0.07] bg-background-dark pl-3 pr-1 py-1">
          <pre class="flex-1 min-w-0 py-1.5 text-xs leading-relaxed text-slate-200 font-mono whitespace-pre-wrap break-all select-all">{{ step.code }}</pre>
          <button
            type="button"
            class="ui-icon-btn shrink-0"
            :aria-label="copied === i ? 'Copied' : 'Copy step ' + (i + 1)"
            :title="copied === i ? 'Copied' : 'Copy'"
            @click="copy(step.code, i)"
          >
            <span class="material-symbols-outlined text-[16px]" aria-hidden="true">{{ copied === i ? 'check' : 'content_copy' }}</span>
          </button>
        </div>
      </div>
    </li>
  </ol>
  <p v-if="failed" class="ui-help text-loss" role="alert">Couldn't copy. Select the text and copy it</p>
  <span class="sr-only" aria-live="polite">{{ copied === null ? '' : 'Copied step ' + (copied + 1) }}</span>
</template>

<script setup>
import { ref } from 'vue'

defineProps({
  // [{ text, code }] from utils/mcpSettings.js setupSteps
  steps: { type: Array, default: () => [] },
})

const copied = ref(null)
const failed = ref(false)
let timer = null

async function copy(text, i) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = i
    failed.value = false
    clearTimeout(timer)
    timer = setTimeout(() => { copied.value = null }, 2000)
  } catch {
    failed.value = true
  }
}
</script>
