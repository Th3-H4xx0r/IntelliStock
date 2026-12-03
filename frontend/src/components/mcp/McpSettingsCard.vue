<!-- frontend/src/components/mcp/McpSettingsCard.vue
     The MCP server page, top to bottom: the header (on/off switch and one
     status line, plus a banner only when something is wrong), Connect an app
     (McpConnectApps), Connected apps (McpClientsSection), Sign-in & security
     (enrollment link, sessions, lockouts, approval devices, approval expiry,
     self-registration) and Advanced (McpAdvancedSection). GET /mcp/settings
     fills it and is re-read every 30 s while visible, and every 2 s for a
     moment after an action. Turning on, adding or approving an app, creating
     an enrollment link and clearing lockouts ask for the password
     (McpPasswordDialog); turning off and ending sessions ask to confirm. An
     enrollment link is shown once and lives only in this component. Pure
     logic: utils/mcpSettings.js. Requests: composables/useMcpSettingsApi.js. -->
<template>
  <div>
    <!-- Header -->
    <header class="flex items-start justify-between gap-4">
      <div class="min-w-0">
        <h1 :id="uid + '-title'" class="ui-page-title">MCP server</h1>
        <p class="ui-page-sub">Let AI apps work with IntelliStock through the Model Context Protocol</p>
        <p class="mt-3 h-5 flex items-center gap-2 text-sm text-slate-400 min-w-0" aria-live="polite">
          <span class="ui-dot" :class="settings ? dot : 'ui-dot-off'"></span>
          <span class="truncate">{{ headerLine }}</span>
        </p>
      </div>
      <button
        type="button"
        role="switch"
        class="ui-switch mt-1.5 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
        :aria-checked="enabled ? 'true' : 'false'"
        :aria-labelledby="uid + '-title'"
        :disabled="!settings || busyToggle"
        @click="onToggle"
      ><span class="ui-switch-knob"></span></button>
    </header>

    <div v-if="problem" class="mt-6 rounded-xl border px-5 py-4" :class="problem.tone === 'error' ? 'border-loss/20 bg-loss/5' : 'border-amber-400/20 bg-amber-400/[0.04]'" role="alert">
      <p class="flex items-center gap-2 text-sm" :class="problem.tone === 'error' ? 'text-loss' : 'text-amber-400'">
        <span class="ui-dot" :class="problem.tone === 'error' ? 'ui-dot-error' : 'ui-dot-warn'"></span>{{ problem.title }}
      </p>
      <ul v-if="problem.problems.length" class="mt-1.5 pl-3.5 space-y-0.5 text-xs text-slate-400">
        <li v-for="(p, i) in problem.problems" :key="i">{{ p }}</li>
      </ul>
    </div>

    <!-- Loading / failure -->
    <div v-if="loading && !settings" class="mt-12 space-y-3" aria-hidden="true">
      <div class="ui-skel h-4 w-32"></div>
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        <div v-for="i in 6" :key="i" class="h-[68px] rounded-xl bg-surface"></div>
      </div>
      <div class="ui-skel h-4 w-40 mt-12"></div>
      <div class="h-40 rounded-xl bg-surface"></div>
    </div>
    <div v-else-if="loadFailure && !settings" class="mt-12 ui-error flex items-center justify-between gap-4">
      <p class="min-w-0">{{ failureText(loadFailure) }}</p>
      <button type="button" class="ui-btn shrink-0" @click="load()">Retry</button>
    </div>

    <template v-else-if="settings">
      <McpConnectApps
        class="mt-12"
        :settings="settings"
        @changed="onChanged"
        @reload="load({ quiet: true })"
        @add-by-hand="clientsSection?.openAdd()"
      />

      <McpClientsSection
        ref="clientsSection"
        class="mt-12"
        :settings="settings"
        :now="now"
        @changed="onChanged"
        @reload="load({ quiet: true })"
        @confirm="askConfirm"
        @command="afterCommand"
      />

      <!-- Sign-in & security -->
      <section class="mt-12" aria-labelledby="mcp-sec-title">
        <div class="mb-4">
          <h2 id="mcp-sec-title" class="ui-section-title">Sign-in &amp; security</h2>
          <p class="ui-section-sub">Who can sign in, and what needs your approval</p>
        </div>
        <div class="ui-card">
          <ul class="ui-rows">
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p class="text-sm text-slate-100">Enrollment link</p>
                <p class="text-xs text-slate-500 mt-0.5">{{ canEnroll ? 'Sets up sign-in for one user. Single use, valid for 10 minutes' : 'Turn the MCP server on first' }}</p>
              </div>
              <button type="button" class="ui-btn shrink-0" :disabled="!canEnroll" @click="openEnroll">Create link</button>
            </li>
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p class="text-sm text-slate-100">Sessions</p>
                <p class="text-xs text-slate-500 mt-0.5">{{ sessions.length ? countText(sessions.length, 'active session', 'active sessions') : 'No one is signed in' }}</p>
              </div>
              <button v-if="sessions.length" type="button" class="ui-btn shrink-0" @click="sheet = 'sessions'">Manage</button>
            </li>
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p class="text-sm text-slate-100">Lockouts</p>
                <p class="text-xs mt-0.5" :class="lockouts.length ? 'text-amber-400' : 'text-slate-500'">{{ lockouts.length ? countText(lockouts.length, 'sign-in paused', 'sign-ins paused') + ' after failed attempts' : 'None' }}</p>
              </div>
              <button v-if="lockouts.length" type="button" class="ui-btn shrink-0" @click="sheet = 'lockouts'">Review</button>
            </li>
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p class="text-sm text-slate-100">Approval devices</p>
                <p class="text-xs mt-0.5" :class="devicesFailure ? 'text-loss' : 'text-slate-500'">{{ devicesLine }}</p>
              </div>
              <button v-if="devices.length" type="button" class="ui-btn shrink-0" @click="sheet = 'devices'">Manage</button>
            </li>
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p class="text-sm text-slate-100">Approval expiry</p>
                <p class="text-xs text-slate-500 mt-0.5">How long a request waits for your approval: {{ ttlText }}</p>
              </div>
              <button type="button" class="ui-btn shrink-0" @click="openTtl">Change</button>
            </li>
            <li class="ui-row min-h-16 py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <p :id="uid + '-dcr'" class="text-sm text-slate-100">Let apps register themselves</p>
                <p class="text-xs mt-0.5" :class="dcrFailure ? 'text-loss' : 'text-slate-500'">{{ dcrFailure ? failureText(dcrFailure) : 'New apps wait for your approval before they can sign in' }}</p>
              </div>
              <button
                type="button"
                role="switch"
                class="ui-switch shrink-0 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
                :aria-checked="settings.dcr_enabled === true ? 'true' : 'false'"
                :aria-labelledby="uid + '-dcr'"
                :disabled="dcrBusy || dialogBusy"
                @click="onDcrToggle"
              ><span class="ui-switch-knob"></span></button>
            </li>
          </ul>
        </div>
      </section>

      <McpAdvancedSection
        class="mt-12 pt-8 border-t border-white/[0.06]"
        :settings="settings"
        :now="now"
        @changed="onChanged"
        @reload="load({ quiet: true })"
        @refresh="refresh"
      />
    </template>

    <!-- Sessions -->
    <McpSheet v-if="sheet === 'sessions'" title="Sessions" :subtitle="countText(sessions.length, 'active session', 'active sessions')" @close="sheet = ''">
      <p v-if="!sessions.length" class="text-sm text-slate-500">No one is signed in</p>
      <ul v-else class="-mx-6 ui-rows border-y border-white/[0.05]">
        <li v-for="s in sessions" :key="s.id" class="px-6 py-3 flex items-center justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm text-slate-100 truncate">{{ sessionClientName(s) }}<span class="text-slate-500"> · {{ s.username || 'Unknown user' }}</span></p>
            <p class="text-xs text-slate-500 mt-0.5 truncate">{{ s.last_used_at ? 'Used ' + ago(s.last_used_at, now) : 'Not used yet' }} · expires {{ fmtWhen(s.expires_at) }}</p>
          </div>
          <button type="button" class="ui-btn text-loss shrink-0" @click="askRevoke(s)">End</button>
        </li>
      </ul>
      <template #footer>
        <button type="button" class="ui-btn text-loss mr-auto" :disabled="!sessions.length" @click="askRevokeAll">End all</button>
        <button type="button" class="ui-btn-primary" @click="sheet = ''">Done</button>
      </template>
    </McpSheet>

    <!-- Lockouts -->
    <McpSheet v-if="sheet === 'lockouts'" title="Lockouts" subtitle="Sign-in pauses after too many failed attempts" @close="sheet = ''">
      <p v-if="!lockouts.length" class="text-sm text-slate-500">None</p>
      <ul v-else class="-mx-6 ui-rows border-y border-white/[0.05]">
        <li v-for="(l, i) in lockouts" :key="(l.scope || '') + ':' + (l.username || '') + ':' + i" class="px-6 py-3 flex items-center justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm text-slate-100 truncate">{{ lockoutLabel(l) }}</p>
            <p class="text-xs text-slate-500 mt-0.5">Until {{ fmtWhen(l.until) || '—' }}</p>
          </div>
          <button type="button" class="ui-btn shrink-0" @click="openClear(l)">Clear</button>
        </li>
      </ul>
      <template #footer>
        <button type="button" class="ui-btn mr-auto" :disabled="!lockouts.length" @click="openClear(null)">Clear all</button>
        <button type="button" class="ui-btn-primary" @click="sheet = ''">Done</button>
      </template>
    </McpSheet>

    <!-- Approval devices -->
    <McpSheet v-if="sheet === 'devices'" title="Approval devices" subtitle="Phones that approve what an AI app asks to do" @close="sheet = ''">
      <p v-if="!devices.length" class="text-sm text-slate-500">None yet. Register an iPhone in the iOS app</p>
      <ul v-else class="-mx-6 ui-rows border-y border-white/[0.05]">
        <li v-for="d in devices" :key="d.device_id" class="px-6 py-3 flex items-center justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm text-slate-100 truncate">{{ d.name || 'Unnamed device' }}</p>
            <p class="text-xs text-slate-500 mt-0.5 truncate">Added {{ fmtWhen(d.created_at) || '—' }} · {{ deviceState(d, now) }}</p>
          </div>
          <button type="button" class="ui-btn text-loss shrink-0" @click="askRemoveDevice(d)">Remove</button>
        </li>
      </ul>
      <template #footer>
        <button type="button" class="ui-btn-primary" @click="sheet = ''">Done</button>
      </template>
    </McpSheet>

    <!-- Password step -->
    <McpPasswordDialog
      v-if="dialog"
      :title="dialog.title"
      :description="dialog.description"
      :submit-label="dialog.submitLabel"
      :busy-label="dialog.busyLabel"
      :busy="dialogBusy"
      :can-submit="dialogReady"
      :failure="dialogFailure"
      @submit="submitDialog"
      @cancel="closeDialog"
    >
      <div v-if="dialog.kind === 'enable' && dialog.needAddress">
        <label :for="uid + '-en-base'" class="ui-field-label">Public address</label>
        <input
          :id="uid + '-en-base'"
          v-model="enableForm.public_base"
          type="text"
          inputmode="url"
          autocomplete="off"
          spellcheck="false"
          placeholder="https://host:8443"
          class="ui-input"
          :class="showEnableIssue('public_base') ? 'border-loss/50' : ''"
          :disabled="dialogBusy"
          @blur="enableForm.touched = true"
        />
        <p v-if="showEnableIssue('public_base')" class="ui-help text-loss">{{ enableFormIssues.public_base }}</p>
        <p v-else class="ui-help">The https address apps reach this server on</p>
      </div>
      <div v-else-if="dialog.kind === 'enroll'">
        <label :for="uid + '-en-user'" class="ui-field-label">Username</label>
        <input :id="uid + '-en-user'" v-model="enrollUsername" type="text" autocomplete="off" spellcheck="false" class="ui-input" :disabled="dialogBusy" />
      </div>
    </McpPasswordDialog>

    <!-- Approval expiry -->
    <div v-if="ttlOpen" class="ui-overlay" role="dialog" aria-modal="true" :aria-labelledby="uid + '-ttl-title'" @keydown.esc="closeTtl">
      <form class="ui-modal max-w-sm" novalidate @submit.prevent="saveTtl">
        <div class="ui-modal-head">
          <div class="min-w-0">
            <h2 :id="uid + '-ttl-title'" class="text-base font-medium text-slate-100">Approval expiry</h2>
            <p class="text-sm text-slate-500 mt-1">A request you haven't approved is refused after this long</p>
          </div>
        </div>
        <div class="ui-modal-body">
          <label :for="uid + '-ttl'" class="ui-field-label">Minutes</label>
          <input
            :id="uid + '-ttl'"
            ref="ttlInput"
            v-model="ttlDraft"
            type="text"
            inputmode="numeric"
            autocomplete="off"
            placeholder="No limit"
            class="ui-input tabular-nums"
            :class="ttlIssue ? 'border-loss/50' : ''"
            :aria-invalid="!!ttlIssue"
            :disabled="ttlBusy"
          />
          <p v-if="ttlIssue" class="ui-help text-loss">{{ ttlIssue }}</p>
          <p v-else-if="ttlError" class="ui-help text-loss" role="alert">{{ ttlError }}</p>
          <p v-else class="ui-help">Empty or 0 means no limit. Up to {{ TTL_MAX_MIN }}</p>
        </div>
        <div class="ui-modal-foot">
          <button type="button" class="ui-btn-ghost" :disabled="ttlBusy" @click="closeTtl">Cancel</button>
          <button type="submit" class="ui-btn-primary" :disabled="ttlBusy || !!ttlIssue">{{ ttlBusy ? 'Saving…' : 'Save' }}</button>
        </div>
      </form>
    </div>

    <!-- Enrollment link: shown once -->
    <div v-if="enrolled" class="ui-overlay" role="dialog" aria-modal="true" :aria-labelledby="uid + '-link-title'" @keydown.esc="closeLink">
      <div class="ui-modal max-w-lg">
        <div class="ui-modal-head">
          <div class="min-w-0">
            <h2 :id="uid + '-link-title'" class="text-base font-medium text-slate-100">Enrollment link for {{ enrolled.username }}</h2>
            <p class="text-sm text-slate-500 mt-1">Single use. Expires {{ fmtWhen(enrolled.expires_at) || 'in 10 minutes' }}. It won't be shown again</p>
          </div>
        </div>
        <div class="ui-modal-body">
          <div class="flex items-start gap-2 rounded-lg border border-white/[0.08] bg-background-dark px-3 py-2">
            <code class="flex-1 min-w-0 py-1.5 text-xs text-slate-200 font-mono break-all select-all">{{ enrolled.link }}</code>
            <button ref="copyBtn" type="button" class="ui-icon-btn shrink-0" :title="copied ? 'Copied' : 'Copy link'" :aria-label="copied ? 'Copied' : 'Copy link'" @click="copyLink">
              <span class="material-symbols-outlined text-[16px]">{{ copied ? 'check' : 'content_copy' }}</span>
            </button>
          </div>
          <p v-if="copyFailed" class="ui-help text-loss">Couldn't copy. Select the link and copy it</p>
          <p v-else class="ui-help">Anyone with this link can enroll as {{ enrolled.username }} until it is used or expires</p>
        </div>
        <div class="ui-modal-foot">
          <button type="button" class="ui-btn-primary" @click="closeLink">Done</button>
        </div>
      </div>
    </div>

    <!-- Confirm (no password) -->
    <div v-if="confirmBox" class="ui-overlay" role="dialog" aria-modal="true" :aria-labelledby="uid + '-confirm-title'" @keydown.esc="closeConfirm">
      <div class="ui-modal max-w-sm">
        <div class="ui-modal-head">
          <div class="min-w-0">
            <h2 :id="uid + '-confirm-title'" class="text-base font-medium text-slate-100">{{ confirmBox.title }}</h2>
            <p class="text-sm text-slate-500 mt-1">{{ confirmBox.body }}</p>
          </div>
        </div>
        <div v-if="confirmError" class="ui-modal-body">
          <p class="text-sm text-loss" role="alert">{{ confirmError }}</p>
        </div>
        <div class="ui-modal-foot">
          <button type="button" class="ui-btn-ghost" :disabled="confirmBusy" @click="closeConfirm">Cancel</button>
          <button ref="confirmBtn" type="button" :class="confirmBox.destructive ? 'ui-btn text-loss' : 'ui-btn'" :disabled="confirmBusy" @click="runConfirm">{{ confirmBusy ? 'Working…' : confirmBox.actionLabel }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { getUser } from '../../utils/auth.js'
import {
  clearMcpLockouts, createEnrollmentLink, getMcpSettings, listApprovalDevices, putMcpSettings, removeApprovalDevice,
  revokeMcpSessions,
} from '../../composables/useMcpSettingsApi.js'
import {
  POLL_INTERVAL_MS, TTL_MAX_MIN, ago, apiFailure, clearLockoutBody, dcrBody, deviceState, disableBody, enableBody,
  enableIssues, enableNeedsAddress, failureText, fmtWhen, hasIssues, isConflict, lockoutLabel, pollFinished,
  sessionClientName, statusDot, statusLine, statusProblem, ttlBody, ttlFieldIssue, ttlLabel, withCommand,
} from '../../utils/mcpSettings.js'
import McpAdvancedSection from './McpAdvancedSection.vue'
import McpClientsSection from './McpClientsSection.vue'
import McpConnectApps from './McpConnectApps.vue'
import McpPasswordDialog from './McpPasswordDialog.vue'
import McpSheet from './McpSheet.vue'

const uid = 'mcp-' + useId()

// ── Settings ─────────────────────────────────────────────────────────────────
const settings = ref(null)          // the last GET /mcp/settings body
const loading = ref(true)
const loadFailure = ref(null)
const now = ref(Date.now())
const clientsSection = ref(null)
const sheet = ref('')               // 'sessions' | 'lockouts' | 'devices' | ''

const enabled = computed(() => !!settings.value?.enabled)
const st = computed(() => settings.value?.status || {})
const sessions = computed(() => (Array.isArray(st.value.sessions) ? st.value.sessions : []))
const lockouts = computed(() => (Array.isArray(st.value.lockouts) ? st.value.lockouts : []))
const dot = computed(() => statusDot(settings.value))
const problem = computed(() => statusProblem(settings.value))
const canEnroll = computed(() => enabled.value && !!settings.value?.public_base)
const ttlText = computed(() => (settings.value?.chatbot_approval_ttl_min ? ttlLabel(settings.value.chatbot_approval_ttl_min) : 'no limit'))

const headerLine = computed(() => {
  if (settings.value) return statusLine(settings.value)
  if (loading.value) return 'Loading…'
  return 'Status unknown'
})

function countText(n, one, many) {
  return n + ' ' + (n === 1 ? one : many)
}

function apply(body) {
  settings.value = body
  now.value = Date.now()
}

async function load({ quiet = false } = {}) {
  if (!quiet) {
    loading.value = true
    loadFailure.value = null
  }
  const res = await getMcpSettings()
  if (res.ok && res.body) {
    apply(res.body)
    loadFailure.value = null
  } else if (!quiet) {
    loadFailure.value = apiFailure(res, "Couldn't load MCP settings")
  } else if (res.status === 401) {
    stopPolling()
  }
  loading.value = false
  return res
}

// ── Re-reading after an action ───────────────────────────────────────────────
let pollTimer = null
let pollRun = 0
const polling = ref(false)

function stopPolling() {
  pollRun++
  if (pollTimer) clearTimeout(pollTimer)
  pollTimer = null
  polling.value = false
}

// Re-read every POLL_INTERVAL_MS until the watched command leaves pending, or
// the MCP server runs the settings shown, or POLL_WINDOW_MS has passed.
function startPolling(watchFor) {
  stopPolling()
  const run = pollRun
  const started = Date.now()
  polling.value = true
  const tick = async () => {
    if (run !== pollRun) return
    await load({ quiet: true })
    if (run !== pollRun) return
    if (pollFinished(settings.value, watchFor, Date.now() - started)) {
      pollTimer = null
      polling.value = false
      return
    }
    pollTimer = setTimeout(tick, POLL_INTERVAL_MS)
  }
  pollTimer = setTimeout(tick, POLL_INTERVAL_MS)
}

function refresh() {
  load({ quiet: true })
  loadDevices()
}

// A section's change answers with the whole settings view; the status is
// re-read while the MCP server picks it up.
function onChanged(body) {
  apply(body)
  startPolling({ applied: true })
}

function afterCommand(command) {
  if (command?.id) {
    settings.value = withCommand(settings.value, command)
    startPolling({ commandId: command.id })
  } else {
    startPolling({ applied: true })
  }
}

// ── Approval devices ─────────────────────────────────────────────────────────
const devices = ref([])
const devicesLoading = ref(false)
const devicesFailure = ref(null)

const devicesLine = computed(() => {
  if (devicesFailure.value) return failureText(devicesFailure.value)
  if (devicesLoading.value && !devices.value.length) return 'Loading…'
  if (!devices.value.length) return 'None yet. Register an iPhone in the iOS app'
  return countText(devices.value.length, 'phone approves', 'phones approve') + ' what an AI app asks to do'
})

async function loadDevices() {
  devicesLoading.value = true
  const res = await listApprovalDevices()
  devicesLoading.value = false
  if (res.ok) {
    devices.value = Array.isArray(res.body?.devices) ? res.body.devices.filter(d => d?.device_id) : []
    devicesFailure.value = null
  } else {
    devicesFailure.value = apiFailure(res, "Couldn't load approval devices")
  }
}

// ── Password dialog ──────────────────────────────────────────────────────────
// { kind: 'enable' | 'enroll' | 'clear' | 'dcr', title, description, submitLabel, busyLabel, ... }
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)
const enableForm = ref({ public_base: '', touched: false })
const enrollUsername = ref('')

const enableFormIssues = computed(() => enableIssues(enableForm.value))
// A format problem shows as soon as there is text; "required" only after the field is left.
function showEnableIssue(field) {
  const f = enableForm.value
  return !!enableFormIssues.value[field] && (f.touched || !!String(f[field] ?? '').trim())
}
const dialogReady = computed(() => {
  if (!dialog.value) return false
  if (dialog.value.kind === 'enable' && dialog.value.needAddress) return !hasIssues(enableFormIssues.value)
  if (dialog.value.kind === 'enroll') return !!enrollUsername.value.trim()
  return true
})

function openDialog(d) {
  dialogFailure.value = null
  dialogBusy.value = false
  dialog.value = d
}

function closeDialog() {
  if (dialogBusy.value) return
  dialog.value = null
  dialogFailure.value = null
}

async function submitDialog(password) {
  const d = dialog.value
  if (!d || dialogBusy.value) return
  dialogBusy.value = true
  dialogFailure.value = null
  let res
  if (d.kind === 'enable') {
    res = await putMcpSettings(enableBody(settings.value, d.needAddress ? enableForm.value : null, password))
    if (res.ok && res.body) onChanged(res.body)
  } else if (d.kind === 'dcr') {
    res = await putMcpSettings(dcrBody(true, password))
    if (res.ok && res.body) onChanged(res.body)
  } else if (d.kind === 'enroll') {
    res = await createEnrollmentLink(enrollUsername.value.trim(), password)
    if (res.ok && res.body?.link) {
      enrolled.value = { link: String(res.body.link), username: String(res.body.username || enrollUsername.value.trim()), expires_at: res.body.expires_at }
      copied.value = false
      copyFailed.value = false
    }
  } else if (d.kind === 'clear') {
    res = await clearMcpLockouts(clearLockoutBody(d.lockout, password))
    if (res.ok) afterCommand(res.body?.command)
  }
  dialogBusy.value = false
  if (res?.ok) {
    dialog.value = null
  } else {
    dialogFailure.value = apiFailure(res, "Couldn't complete the request")
    // Changed elsewhere since this page read it: show the server's values.
    if (isConflict(res) && d.kind !== 'enroll') load({ quiet: true })
  }
}

function openEnable() {
  const needAddress = enableNeedsAddress(settings.value)
  enableForm.value = { public_base: settings.value?.public_base || '', touched: false }
  openDialog({
    kind: 'enable',
    needAddress,
    title: 'Turn on the MCP server',
    description: needAddress
      ? 'Apps reach this server on its public address. It comes on within a few seconds'
      : 'Connected apps can sign in within a few seconds',
    submitLabel: 'Turn on',
    busyLabel: 'Turning on…',
  })
}

function openEnroll() {
  enrollUsername.value = getUser()?.username || ''
  openDialog({
    kind: 'enroll',
    title: 'Create enrollment link',
    description: 'A single-use link that sets up sign-in for this user. Valid for 10 minutes',
    submitLabel: 'Create link',
    busyLabel: 'Creating…',
  })
}

function openClear(lockout) {
  const all = !lockout || lockout.scope === 'global' || lockout.username == null
  openDialog({
    kind: 'clear',
    lockout,
    title: all ? 'Clear every lockout' : 'Clear lockout for ' + lockout.username,
    description: all ? 'Every user, and the global lockout, can sign in again' : lockout.username + ' can sign in again',
    submitLabel: 'Clear',
    busyLabel: 'Clearing…',
  })
}

// ── Let apps register themselves ─────────────────────────────────────────────
const dcrBusy = ref(false)
const dcrFailure = ref(null)

async function onDcrToggle() {
  if (dcrBusy.value || !settings.value) return
  dcrFailure.value = null
  if (settings.value.dcr_enabled !== true) {
    openDialog({
      kind: 'dcr',
      title: 'Let apps register themselves',
      description: 'An app that registers itself stays off until you approve it under Connected apps',
      submitLabel: 'Turn on',
      busyLabel: 'Turning on…',
    })
    return
  }
  dcrBusy.value = true
  const res = await putMcpSettings(dcrBody(false))
  dcrBusy.value = false
  if (res.ok && res.body) onChanged(res.body)
  else {
    dcrFailure.value = apiFailure(res, "Couldn't turn it off")
    if (isConflict(res)) load({ quiet: true })
  }
}

// ── Approval expiry (no password) ────────────────────────────────────────────
const ttlOpen = ref(false)
const ttlDraft = ref('')
const ttlBusy = ref(false)
const ttlError = ref('')
const ttlInput = ref(null)
const ttlIssue = computed(() => ttlFieldIssue(ttlDraft.value))

async function openTtl() {
  const v = settings.value?.chatbot_approval_ttl_min
  ttlDraft.value = v ? String(v) : ''
  ttlError.value = ''
  ttlOpen.value = true
  await nextTick()
  ttlInput.value?.focus()
}

function closeTtl() {
  if (ttlBusy.value) return
  ttlOpen.value = false
}

async function saveTtl() {
  if (ttlBusy.value || ttlIssue.value) return
  ttlBusy.value = true
  ttlError.value = ''
  const res = await putMcpSettings(ttlBody(ttlDraft.value))
  ttlBusy.value = false
  if (res.ok && res.body) {
    apply(res.body)
    ttlOpen.value = false
  } else {
    ttlError.value = failureText(apiFailure(res, "Couldn't save"))
    if (isConflict(res)) load({ quiet: true })
  }
}

// ── Enrollment link (shown once, never stored) ──────────────────────────────
const enrolled = ref(null)
const copied = ref(false)
const copyFailed = ref(false)
const copyBtn = ref(null)

async function copyLink() {
  if (!enrolled.value) return
  try {
    await navigator.clipboard.writeText(enrolled.value.link)
    copied.value = true
    copyFailed.value = false
  } catch {
    copyFailed.value = true
  }
}

function closeLink() {
  enrolled.value = null
  copied.value = false
  copyFailed.value = false
}

watch(enrolled, async v => {
  if (v) {
    await nextTick()
    copyBtn.value?.focus()
  }
})

// ── Confirm (no password) ────────────────────────────────────────────────────
// { title, body, actionLabel, destructive, run: async () => failure message or '' }
const confirmBox = ref(null)
const confirmBusy = ref(false)
const confirmError = ref('')
const confirmBtn = ref(null)

async function askConfirm(box) {
  confirmError.value = ''
  confirmBusy.value = false
  confirmBox.value = box
  await nextTick()
  confirmBtn.value?.focus()
}

function closeConfirm() {
  if (confirmBusy.value) return
  confirmBox.value = null
  confirmError.value = ''
}

async function runConfirm() {
  if (!confirmBox.value || confirmBusy.value) return
  confirmBusy.value = true
  confirmError.value = ''
  const problemText = await confirmBox.value.run()
  confirmBusy.value = false
  if (problemText) confirmError.value = problemText
  else confirmBox.value = null
}

// ── On / off ─────────────────────────────────────────────────────────────────
const busyToggle = computed(() => dialogBusy.value || confirmBusy.value)

function onToggle() {
  if (!settings.value || busyToggle.value) return
  if (enabled.value) {
    askConfirm({
      title: 'Turn off the MCP server?',
      body: 'Every app loses access within a few seconds. Turning it back on needs your password',
      actionLabel: 'Turn off',
      destructive: true,
      run: async () => {
        const res = await putMcpSettings(disableBody())
        if (!res.ok || !res.body) {
          if (isConflict(res)) load({ quiet: true })
          return failureText(apiFailure(res, "Couldn't turn the MCP server off"))
        }
        onChanged(res.body)
        return ''
      },
    })
  } else {
    openEnable()
  }
}

// ── Sessions and devices ─────────────────────────────────────────────────────
function askRevoke(session) {
  askConfirm({
    title: 'End this session?',
    body: sessionClientName(session) + ' (' + (session.username || 'unknown user') + ') has to sign in again',
    actionLabel: 'End session',
    destructive: true,
    run: async () => {
      const res = await revokeMcpSessions({ session_id: session.id })
      if (!res.ok) return failureText(apiFailure(res, "Couldn't end the session"))
      afterCommand(res.body?.command)
      return ''
    },
  })
}

function askRevokeAll() {
  askConfirm({
    title: 'End every session?',
    body: 'Every app has to sign in again',
    actionLabel: 'End all',
    destructive: true,
    run: async () => {
      const res = await revokeMcpSessions({ all: true })
      if (!res.ok) return failureText(apiFailure(res, "Couldn't end the sessions"))
      afterCommand(res.body?.command)
      return ''
    },
  })
}

function askRemoveDevice(device) {
  askConfirm({
    title: 'Remove ' + (device.name || 'this device') + '?',
    body: 'It can no longer approve what an AI app asks to do',
    actionLabel: 'Remove',
    destructive: true,
    run: async () => {
      const res = await removeApprovalDevice(device.device_id)
      if (!res.ok) return failureText(apiFailure(res, "Couldn't remove the device"))
      await loadDevices()
      return ''
    },
  })
}

// ── Lifecycle ────────────────────────────────────────────────────────────────
// The status is re-read every 30 s while the page is visible, so "reachable"
// and "used 3 min ago" never describe an old read.
const REFRESH_MS = 30000
let clock = null
let lastRead = 0

onMounted(() => {
  load().then(() => { lastRead = Date.now() })
  loadDevices()
  clock = setInterval(() => {
    now.value = Date.now()
    if (polling.value || !settings.value || document.visibilityState === 'hidden') return
    if (Date.now() - lastRead < REFRESH_MS) return
    lastRead = Date.now()
    load({ quiet: true })
  }, 5000)
})

onBeforeUnmount(() => {
  stopPolling()
  if (clock) clearInterval(clock)
  // Never outlive the view: the link is single use and shown once.
  enrolled.value = null
  dialog.value = null
})
</script>
