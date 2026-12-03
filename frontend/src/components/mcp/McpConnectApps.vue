<!-- frontend/src/components/mcp/McpConnectApps.vue
     "Connect an app": one card per AI app the server knows how to serve
     (GET /mcp/settings client_presets, from backend/mcp_client_presets.py,
     which cites each app's docs). Tapping a card that one password step can
     add (POST /mcp/settings/clients { preset }) asks for the password, adds the
     app, then shows its setup steps with this server's address and client id.
     A connected app, or one added by hand ("Other app"), goes straight to the
     steps. An app this server can't serve yet (one that connects from the
     cloud while the public address is private) says why; while the public
     address waits for confirmation its card says so. -->
<template>
  <section aria-labelledby="mcp-connect-title">
    <div class="mb-4">
      <h2 id="mcp-connect-title" class="ui-section-title">Connect an app</h2>
      <p class="ui-section-sub">Pick the app you use to get its setup steps for this server</p>
    </div>

    <ul class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 sm:gap-3">
      <li v-for="p in presets" :key="p.key">
        <button
          type="button"
          class="group w-full h-full min-h-[68px] ui-card px-4 py-3 flex items-center gap-3 text-left transition-colors duration-150 ease-out hover:bg-raised/60 hover:border-white/[0.1] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
          :aria-label="cardLabel(p)"
          @click="openPreset(p)"
        >
          <McpAppLogo :logo="p.logo || ''" :monogram="p.monogram || ''" :name="p.name" />
          <span class="min-w-0 flex-1">
            <span class="block text-sm text-slate-100 truncate">{{ p.name }}</span>
            <span class="mt-0.5 flex items-center gap-1.5 text-xs min-w-0" :class="p.connected ? 'text-slate-300' : 'text-slate-500'">
              <span v-if="p.connected" class="ui-dot ui-dot-live"></span>
              <span class="truncate">{{ presetBadge(p, settings) || p.summary }}</span>
            </span>
          </span>
          <span class="material-symbols-outlined text-[18px] text-slate-600 transition-colors duration-150 ease-out group-hover:text-slate-400" aria-hidden="true">chevron_right</span>
        </button>
      </li>
    </ul>

    <!-- Password step: adds the preset -->
    <McpPasswordDialog
      v-if="connecting"
      :title="'Connect ' + connecting.name"
      :description="'Adds ' + connecting.name + ' as an app that can sign in. Its setup steps come next'"
      submit-label="Connect"
      busy-label="Connecting…"
      :busy="busy"
      :failure="failure"
      @submit="submitConnect"
      @cancel="closeConnect"
    />

    <!-- Setup steps -->
    <McpSheet
      v-if="shown"
      :title="shownPreset.name"
      :subtitle="shownPreset.summary"
      wide
      @close="shown = ''"
    >
      <template #icon>
        <McpAppLogo :logo="shownPreset.logo || ''" :monogram="shownPreset.monogram || ''" :name="shownPreset.name" size="lg" />
      </template>

      <div v-if="shownPreset.available === false" class="rounded-lg border border-amber-400/20 bg-amber-400/[0.04] px-4 py-3">
        <p class="flex items-start gap-2 text-sm text-slate-200">
          <span class="ui-dot ui-dot-warn mt-[7px]"></span>
          <span>{{ shownPreset.unavailable_reason || "This server can't serve this app yet" }}</span>
        </p>
      </div>
      <template v-else>
        <p v-if="shownPreset.connected" class="mb-5 flex items-center gap-2 text-sm text-slate-300">
          <span class="ui-dot ui-dot-live"></span>Connected<span v-if="shownPreset.connected_client_id" class="text-slate-500"> · client ID <span class="font-mono text-slate-400">{{ shownPreset.connected_client_id }}</span></span>
        </p>
        <McpSetupSteps :steps="setupSteps(shownPreset)" />
      </template>

      <template #footer>
        <a
          v-if="shownPreset.docs_url"
          :href="shownPreset.docs_url"
          target="_blank"
          rel="noopener noreferrer"
          class="ui-btn-ghost mr-auto"
        >{{ shownPreset.name }} docs<span class="material-symbols-outlined text-[16px]" aria-hidden="true">open_in_new</span></a>
        <button v-if="shownPreset.registration === 'manual' && shownPreset.available !== false" type="button" class="ui-btn" @click="addByHand">Add app</button>
        <button type="button" class="ui-btn-primary" @click="shown = ''">Done</button>
      </template>
    </McpSheet>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { createMcpClient } from '../../composables/useMcpSettingsApi.js'
import { apiFailure, isConflict, presetAction, presetBadge, presetClientBody, presetList, setupSteps } from '../../utils/mcpSettings.js'
import McpAppLogo from './McpAppLogo.vue'
import McpPasswordDialog from './McpPasswordDialog.vue'
import McpSetupSteps from './McpSetupSteps.vue'
import McpSheet from './McpSheet.vue'

const props = defineProps({
  // The last GET /mcp/settings body (or a mutating route's answer).
  settings: { type: Object, required: true },
})
// changed: a route answered with the whole settings view; reload: re-read it;
// add-by-hand: open the Connected apps "Add app" form.
const emit = defineEmits(['changed', 'reload', 'add-by-hand'])

const presets = computed(() => presetList(props.settings))

// The sheet shows a preset by key, so it follows the latest read.
const shown = ref('')
const shownPreset = computed(() => presets.value.find(p => p.key === shown.value) || { name: '' })

const connecting = ref(null)
const busy = ref(false)
const failure = ref(null)

function cardLabel(p) {
  const state = presetBadge(p, props.settings)
  return p.name + (state ? ', ' + state.toLowerCase() : '') + '. Show setup steps'
}

function openPreset(p) {
  if (presetAction(p) === 'connect') {
    failure.value = null
    connecting.value = p
  } else {
    shown.value = p.key
  }
}

function closeConnect() {
  if (busy.value) return
  connecting.value = null
  failure.value = null
}

async function submitConnect(password) {
  const p = connecting.value
  if (!p || busy.value) return
  busy.value = true
  failure.value = null
  const res = await createMcpClient(presetClientBody(p, password))
  busy.value = false
  if (res.ok) {
    connecting.value = null
    if (res.body) emit('changed', res.body)
    else emit('reload')
    shown.value = p.key
  } else {
    failure.value = apiFailure(res, "Couldn't connect " + p.name)
    if (isConflict(res)) emit('reload')
  }
}

function addByHand() {
  shown.value = ''
  emit('add-by-hand')
}
</script>
