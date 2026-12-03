<!-- frontend/src/components/mcp/McpPublicAccessSection.vue
     "Public access": whether cloud AI apps can reach this server over the
     internet (settings.exposure, settings.public_readiness). One row for the
     mode (private, public but not confirmed, or live) with the next action;
     while public, the readiness, the reverse proxy and the passkeys on the new
     address. A banner says when a settings change paused public sign-in.
     Every change happens in the stepper the page holds (McpPublicStepper):
     this section asks the page to open it ('open', with the step), to stop
     public sign-in ('stop', a confirm without password) or to create an
     enrolment link ('enroll'). Pure logic: utils/mcpSettings.js. -->
<template>
  <section :id="MCP_ROW_IDS.publicAccess" aria-labelledby="mcp-public-title">
    <div class="mb-4">
      <h2 id="mcp-public-title" class="ui-section-title">Public access</h2>
      <p class="ui-section-sub">Let cloud AI apps reach this server over the internet</p>
    </div>

    <div v-if="banner" class="mb-3 rounded-xl border border-amber-400/20 bg-amber-400/[0.04] px-5 py-4 flex items-center justify-between gap-4" role="status">
      <div class="min-w-0">
        <p class="flex items-center gap-2 text-sm text-amber-400"><span class="ui-dot ui-dot-warn"></span>{{ banner.title }}</p>
        <p class="mt-1 pl-3.5 text-xs text-slate-400">{{ banner.line }}</p>
      </div>
      <button type="button" class="ui-btn shrink-0" @click="emit('open', 'readiness')">Review</button>
    </div>

    <div class="ui-card">
      <ul class="ui-rows">
        <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0">
            <p class="flex items-center gap-2 text-sm text-slate-100"><span class="ui-dot" :class="publicModeDot(mode)"></span>{{ publicModeLabel(mode) }}</p>
            <p class="text-xs text-slate-500 mt-0.5">{{ publicModeHelper(settings) }}</p>
          </div>
          <button
            type="button"
            class="ui-btn shrink-0"
            :class="action.destructive ? 'text-loss' : ''"
            :disabled="busy"
            @click="onAction"
          >{{ action.label }}</button>
        </li>
        <li v-if="mode === 'pending'" class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0">
            <p class="text-sm text-slate-100">Readiness</p>
            <p class="text-xs mt-0.5" :class="readiness.tone === 'warn' ? 'text-amber-400' : 'text-slate-500'">{{ readiness.text }}</p>
          </div>
          <button type="button" class="ui-btn shrink-0" @click="emit('open', 'readiness')">Review</button>
        </li>
        <li v-if="mode !== 'private'" class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0">
            <p class="text-sm text-slate-100">Reverse proxy</p>
            <p class="text-xs mt-0.5 break-words" :class="proxy.tone === 'warn' ? 'text-amber-400' : 'text-slate-500'">{{ proxy.text }}</p>
          </div>
          <button type="button" class="ui-btn shrink-0" @click="emit('open', 'proxy')">Change</button>
        </li>
        <li v-if="mode !== 'private'" class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0">
            <p class="text-sm text-slate-100">Passkeys</p>
            <p class="text-xs mt-0.5" :class="passkeys.tone === 'warn' ? 'text-amber-400' : 'text-slate-500'">{{ passkeys.text }}</p>
          </div>
          <button type="button" class="ui-btn shrink-0" :disabled="!canEnroll" @click="emit('enroll')">Create link</button>
        </li>
      </ul>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import {
  MCP_ROW_IDS, passkeyRowLine, proxyRowLine, publicContinueStep, publicMode, publicModeAction, publicModeDot,
  publicModeHelper, publicModeLabel, readinessRowLine, withdrawnBanner,
} from '../../utils/mcpSettings.js'

const props = defineProps({
  // The last GET /mcp/settings body (or a mutating route's answer).
  settings: { type: Object, required: true },
  // The page's clock, for "3 min ago".
  now: { type: Number, default: () => Date.now() },
  // An enrolment link can be made (MCP on, with an address).
  canEnroll: { type: Boolean, default: false },
  // The page is busy with a dialog or a confirm.
  busy: { type: Boolean, default: false },
})
// open: the stepper at a step ('address' | 'proxy' | 'readiness' | 'confirm');
// stop: confirm, then withdraw public sign-in; enroll: the enrolment-link flow.
const emit = defineEmits(['open', 'stop', 'enroll'])

const mode = computed(() => publicMode(props.settings))
const action = computed(() => publicModeAction(mode.value))
const banner = computed(() => withdrawnBanner(props.settings, props.now))
const readiness = computed(() => readinessRowLine(props.settings.public_readiness))
const proxy = computed(() => proxyRowLine(props.settings))
const passkeys = computed(() => passkeyRowLine(props.settings))

function onAction() {
  if (mode.value === 'live') emit('stop')
  else if (mode.value === 'pending') emit('open', publicContinueStep(props.settings))
  else emit('open', 'address')
}
</script>
