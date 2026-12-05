<!-- frontend/src/components/mcp/McpAdvancedSection.vue
     "Advanced", collapsed by default: the public address and the extra
     allowed hosts (PUT /mcp/settings; each needs the password and restarts
     the MCP server, which the password step says), then Diagnostics: the
     listener, the MCP server's last report, schema hashes, where the secrets
     come from, and recent commands. Where a value comes from the server
     environment is said here and nowhere else on the page. The page opens it
     (show) when a readiness "Fix" points at Diagnostics. -->
<template>
  <section aria-labelledby="mcp-adv-title">
    <button
      type="button"
      class="w-full flex items-center justify-between gap-3 rounded-lg py-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
      :aria-expanded="open ? 'true' : 'false'"
      :aria-controls="uid + '-panel'"
      @click="open = !open"
    >
      <span class="min-w-0">
        <span id="mcp-adv-title" class="block ui-section-title">Advanced</span>
        <span class="block ui-section-sub">Public address, allowed hosts and diagnostics</span>
      </span>
      <span
        class="material-symbols-outlined text-[20px] text-slate-500 shrink-0 transition-transform duration-150 ease-out"
        :class="open ? 'rotate-180' : ''"
        aria-hidden="true"
      >expand_more</span>
    </button>

    <div v-if="open" :id="uid + '-panel'" class="mt-4 space-y-8">
      <!-- Address -->
      <form class="ui-card" novalidate @submit.prevent="save">
        <div class="p-5 grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-5">
          <div class="min-w-0">
            <label :for="uid + '-base'" class="ui-field-label">Public address</label>
            <input
              :id="uid + '-base'"
              v-model="draft.public_base"
              type="text"
              inputmode="url"
              autocomplete="off"
              spellcheck="false"
              placeholder="https://host:8443"
              class="ui-input"
              :class="issues.public_base ? 'border-loss/50' : ''"
              :aria-invalid="!!issues.public_base"
              :disabled="saving"
            />
            <p v-if="issues.public_base" class="ui-help text-loss">{{ issues.public_base }}</p>
            <p v-else class="ui-help">
              {{ addressHelp }}
              <button
                v-if="canUseServerValue('public_base', sources)"
                type="button"
                class="ml-1 text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200 disabled:opacity-40"
                :disabled="saving"
                @click="openServerValue('public_base')"
              >Use server value</button>
            </p>
          </div>

          <div class="min-w-0">
            <label :for="uid + '-hosts'" class="ui-field-label">Extra allowed hosts</label>
            <input
              :id="uid + '-hosts'"
              v-model="draft.extra_allowed_hosts"
              type="text"
              autocomplete="off"
              spellcheck="false"
              placeholder="prodhost:8443"
              class="ui-input"
              :class="issues.extra_allowed_hosts ? 'border-loss/50' : ''"
              :aria-invalid="!!issues.extra_allowed_hosts"
              :disabled="saving"
            />
            <p v-if="issues.extra_allowed_hosts" class="ui-help text-loss">{{ issues.extra_allowed_hosts }}</p>
            <p v-else-if="hostsWarning" class="ui-help text-amber-400" role="status">{{ hostsWarning }}</p>
            <p v-else class="ui-help">Other host names the server answers on, comma separated{{ sourceLabel(sources.extra_allowed_hosts) ? '. ' + sourceLabel(sources.extra_allowed_hosts) : '' }}</p>
          </div>
        </div>

        <div class="px-5 py-3 border-t border-white/[0.06] flex flex-wrap items-center justify-end gap-3 min-h-14">
          <div v-if="saveFailure" class="mr-auto text-sm text-loss min-w-0" role="alert">
            <ul v-if="saveFailure.errors.length > 1" class="list-disc pl-5 space-y-1">
              <li v-for="(e, i) in saveFailure.errors" :key="i">{{ e }}</li>
            </ul>
            <p v-else>{{ failureText(saveFailure) }}</p>
          </div>
          <p v-else-if="saveMessage" class="mr-auto text-sm text-slate-300" role="status">{{ saveMessage }}</p>
          <button type="button" class="ui-btn-ghost" :disabled="saving || !edited" @click="reset">Reset</button>
          <button type="submit" class="ui-btn-primary" :disabled="saving || !dirty || invalid">Save</button>
        </div>
      </form>

      <!-- Diagnostics -->
      <div>
        <div class="mb-3 flex items-center justify-between gap-3">
          <h3 class="text-sm text-slate-200">Diagnostics</h3>
          <button type="button" class="ui-icon-btn" aria-label="Refresh diagnostics" title="Refresh" @click="emit('refresh')">
            <span class="material-symbols-outlined text-[18px]" aria-hidden="true">refresh</span>
          </button>
        </div>
        <div :id="MCP_ROW_IDS.diagnostics" class="ui-card">
          <dl class="px-5 py-4 grid grid-cols-1 min-[480px]:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-4">
            <div v-for="item in diagnostics" :key="item.label" class="min-w-0">
              <dt class="ui-label">{{ item.label }}</dt>
              <dd class="mt-0.5 text-sm truncate" :class="[item.tone === 'bad' ? 'text-loss' : item.tone === 'warn' ? 'text-amber-400' : 'text-slate-200', item.mono ? 'font-mono' : '']">{{ item.value }}</dd>
              <dd v-if="item.note" class="mt-0.5 text-xs text-slate-500 truncate">{{ item.note }}</dd>
            </div>
          </dl>

          <div class="border-t border-white/[0.06]">
            <p class="px-5 pt-4 ui-label">Recent commands</p>
            <p v-if="!commands.length" class="px-5 pt-1 pb-4 text-sm text-slate-500">None yet</p>
            <ul v-else class="ui-rows mt-1">
              <li v-for="c in commands.slice(0, 8)" :key="c.id" class="px-5 py-2.5 flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm text-slate-200 truncate">{{ c.summary || c.kind }}</p>
                  <p v-if="c.result" class="text-xs text-slate-500 mt-0.5 truncate">{{ c.result }}</p>
                </div>
                <div class="shrink-0 text-right">
                  <p class="flex items-center justify-end gap-1.5 text-xs text-slate-300">
                    <span class="ui-dot" :class="commandDot(c.status)"></span>{{ commandStatusLabel(c.status, enabled) }}
                  </p>
                  <p class="text-xs text-slate-500 mt-0.5 tabular-nums">{{ fmtWhen(c.done_at || c.created_at) }}</p>
                </div>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>

    <McpPasswordDialog
      v-if="dialog"
      :title="dialog.title"
      :description="dialog.description"
      :submit-label="dialog.submitLabel"
      busy-label="Saving…"
      :busy="dialogBusy"
      :failure="dialogFailure"
      @submit="submitDialog"
      @cancel="closeDialog"
    />
  </section>
</template>

<script setup>
import { computed, ref, useId, watch } from 'vue'
import { putMcpSettings } from '../../composables/useMcpSettingsApi.js'
import {
  MCP_ROW_IDS, ago, apiFailure, canUseServerValue, commandDot, commandStatusLabel, draftEdited, failureText, fmtWhen, hashesMatch,
  hasIssues, hostsRemovalWarning, isConflict, needsReenroll, secretLabel, settingsChanges, settingsDirty, settingsDraft,
  settingsIssues, shortHash, sourceLabel, useServerValueBody,
} from '../../utils/mcpSettings.js'
import McpPasswordDialog from './McpPasswordDialog.vue'

const props = defineProps({
  settings: { type: Object, required: true },
  now: { type: Number, default: () => Date.now() },
})
// changed: the PUT answered with the whole settings view; reload: re-read it; refresh: re-read now.
const emit = defineEmits(['changed', 'reload', 'refresh'])

const uid = 'mcp-adv-' + useId()
const open = ref(false)

// The page opens the section when a readiness "Fix" points into it.
defineExpose({ show: () => { open.value = true } })

const enabled = computed(() => !!props.settings.enabled)
const st = computed(() => props.settings.status || {})
const sources = computed(() => props.settings.sources || {})
const secrets = computed(() => props.settings.secrets || {})
const commands = computed(() => (Array.isArray(props.settings.commands) ? props.settings.commands : []))

// ── The form ─────────────────────────────────────────────────────────────────
const saved = ref(settingsDraft(props.settings))
const draft = ref({ ...saved.value })
const saving = ref(false)
const saveFailure = ref(null)
const saveMessage = ref('')

// A new read replaces the saved values; unsaved edits stay.
watch(() => props.settings, s => {
  const next = settingsDraft(s)
  const wasEdited = draftEdited(draft.value, saved.value)
  saved.value = next
  if (!wasEdited) draft.value = { ...next }
})

const issues = computed(() => settingsIssues(draft.value))
const invalid = computed(() => hasIssues(issues.value))
const dirty = computed(() => settingsDirty(draft.value, saved.value, sources.value))
const edited = computed(() => draftEdited(draft.value, saved.value))
const hostsWarning = computed(() => hostsRemovalWarning(draft.value, saved.value, sources.value))
watch(edited, e => { if (e) saveMessage.value = '' })

const addressHelp = computed(() => {
  const env = sourceLabel(sources.value.public_base)
  const reach = props.settings.public_reach === 'private' ? 'Private network address' : props.settings.public_reach === 'public' ? 'Public internet address' : ''
  return [reach, env].filter(Boolean).join('. ') || 'The https address apps reach this server on'
})

function reset() {
  draft.value = { ...saved.value }
  saveFailure.value = null
  saveMessage.value = ''
}

function notes(changes) {
  const out = ['The MCP server restarts to apply this (about 10 s).']
  if (needsReenroll(changes)) out.push('Passkeys are bound to the host name, so a new public address means every user enrolls again.')
  if (hostsWarning.value && Object.prototype.hasOwnProperty.call(changes, 'extra_allowed_hosts')) out.push(hostsWarning.value + '.')
  return out.join(' ')
}

function save() {
  if (saving.value || invalid.value || !dirty.value) return
  saveFailure.value = null
  saveMessage.value = ''
  const changes = settingsChanges(draft.value, saved.value, sources.value)
  openDialog({ kind: 'save', title: 'Save and restart', description: notes(changes), submitLabel: 'Save' })
}

function openServerValue(field) {
  saveFailure.value = null
  saveMessage.value = ''
  openDialog({
    kind: 'server-value',
    field,
    title: 'Use the server value',
    description: "Clears the address set here, so the server environment's applies. " + notes({ [field]: null }),
    submitLabel: 'Use server value',
  })
}

// ── Password step ────────────────────────────────────────────────────────────
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)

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
  let body
  if (d.kind === 'save') {
    // Worked out now, against the latest read (a conflict re-reads it).
    const changes = settingsChanges(draft.value, saved.value, sources.value)
    if (!Object.keys(changes).length) {
      dialog.value = null
      return
    }
    body = { ...changes, password }
  } else {
    body = useServerValueBody(d.field, password)
  }
  dialogBusy.value = true
  saving.value = true
  dialogFailure.value = null
  const res = await putMcpSettings(body)
  dialogBusy.value = false
  saving.value = false
  if (res.ok && res.body) {
    dialog.value = null
    draft.value = settingsDraft(res.body)
    saved.value = settingsDraft(res.body)
    saveMessage.value = 'Saved. The MCP server is restarting to apply it'
    emit('changed', res.body)
  } else {
    dialogFailure.value = apiFailure(res, "Couldn't save")
    if (isConflict(res)) emit('reload')
  }
}

// ── Diagnostics ──────────────────────────────────────────────────────────────
const diagnostics = computed(() => {
  const s = st.value
  const match = hashesMatch(s)
  const items = [
    { label: 'MCP server', value: s.mcp_reachable ? 'Reachable' : 'Not reachable', tone: s.mcp_reachable ? '' : 'bad', note: s.last_report_at ? 'Last report ' + ago(s.last_report_at, props.now) : 'No report yet' },
    { label: 'Listener', value: s.listener_running ? 'Running' : 'Not running', tone: s.listener_running ? '' : 'warn' },
    { label: 'Settings', value: s.settings_applied === true ? 'Applied' : s.settings_applied === false ? 'Restarting to apply' : 'Unknown', tone: s.settings_applied === false ? 'warn' : '' },
    { label: 'API schema', value: shortHash(s.schema_hash) || '—', mono: true },
    { label: 'MCP loaded schema', value: shortHash(s.mcp_schema_hash) || '—', mono: true, tone: match === false ? 'warn' : '', note: match === null ? '' : match ? 'Matches the API' : 'Differs from the API' },
    { label: 'Enrolled users', value: s.enrolled_users ?? '—' },
    { label: 'Service token', value: secretLabel(secrets.value.service_token), tone: secrets.value.service_token === 'missing' || !secrets.value.service_token ? 'bad' : '' },
    { label: 'TOTP key', value: secretLabel(secrets.value.totp_enc_key), tone: secrets.value.totp_enc_key === 'missing' || !secrets.value.totp_enc_key ? 'bad' : '' },
    { label: 'Passkey host', value: props.settings.rp_id || '—', mono: true },
  ]
  if (s.kill_switch === true) items.push({ label: 'Kill switch', value: 'Set on the MCP server', tone: 'bad' })
  if (props.settings.updated_at) items.push({ label: 'Last changed', value: fmtWhen(props.settings.updated_at), note: props.settings.updated_by ? 'by ' + props.settings.updated_by : '' })
  return items
})
</script>
