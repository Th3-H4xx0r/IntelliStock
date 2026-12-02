<!-- frontend/src/components/mcp/McpClientsSection.vue
     The "Clients" part of the MCP settings row: the apps that can sign in to
     the MCP server, and the "Let apps register themselves" switch. Jarvis comes
     first, read-only here: its fields are the sign-in settings above. Adding,
     editing, approving or turning on a client, and turning the switch on, ask
     for the password (McpPasswordDialog); turning a client off and removing it
     ask the card to confirm (emit 'confirm'). Every change answers with the
     whole settings view, handed to the card as 'changed'; a 409 or 404 asks it
     to re-read ('reload'). Pure logic: utils/mcpSettings.js. -->
<template>
  <div class="border-t border-white/[0.06] px-5 py-5">
    <div class="flex items-center justify-between gap-3 mb-3">
      <div class="min-w-0">
        <h3 class="text-sm text-slate-200">Clients</h3>
        <p class="text-xs text-slate-500 mt-0.5">Apps that can sign in to the MCP server</p>
      </div>
      <button type="button" class="ui-btn shrink-0" :disabled="busy" @click="openAdd">Add client</button>
    </div>
    <p v-if="settings.mcp_url" class="mb-3 text-xs text-slate-500 truncate">
      MCP address: <span class="text-slate-400 font-mono">{{ settings.mcp_url }}</span>
    </p>

    <p v-if="!clients.length" class="text-sm text-slate-500">No clients</p>
    <ul v-else class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.06]">
      <li v-for="(c, i) in clients" :key="(c.builtin ? 'builtin:' : 'client:') + (c.client_id || i)" class="px-4 py-3">
        <div class="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
          <div class="min-w-0 grow basis-60">
            <p class="text-sm text-slate-100 truncate">
              {{ clientName(c) }}<span v-if="c.client_id" class="text-slate-500"> · <span class="font-mono">{{ c.client_id }}</span></span>
            </p>
            <p class="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500 min-w-0">
              <span class="ui-dot" :class="clientDot(c)"></span>
              <span class="truncate"><span :class="c.status === 'pending' ? 'text-amber-400' : ''">{{ clientStatusLabel(c) }}</span> · {{ clientMeta(c, now) }}</span>
            </p>
            <p class="text-xs text-slate-500 mt-0.5 truncate" :title="uris(c).join(', ')">
              Redirect: <span class="text-slate-400 font-mono">{{ uris(c).join(', ') || '—' }}</span>
            </p>
          </div>

          <p v-if="c.builtin" class="shrink-0 text-xs text-slate-500">Change it in Settings above</p>
          <div v-else class="shrink-0 flex flex-wrap items-center justify-end gap-2">
            <button
              v-if="clientActions(c).includes('approve')"
              type="button"
              class="ui-btn"
              :disabled="busy"
              @click="openOn(c)"
            >{{ clientOnLabel(c) }}</button>
            <button
              v-else
              type="button"
              role="switch"
              class="ui-switch disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
              :aria-checked="c.enabled ? 'true' : 'false'"
              :aria-label="clientName(c)"
              :disabled="busy"
              @click="onSwitch(c)"
            ><span class="ui-switch-knob"></span></button>
            <button type="button" class="ui-btn" :disabled="busy" @click="openEdit(c)">Edit</button>
            <button type="button" class="ui-btn text-loss" :disabled="busy" @click="askRemove(c)">Remove</button>
          </div>
        </div>

        <div v-if="c.add_command" class="mt-3">
          <p class="text-xs text-slate-500">Add it to Claude Code:</p>
          <div class="mt-1.5 flex items-start gap-2 rounded-lg border border-white/[0.08] bg-background-dark px-3 py-1">
            <code class="flex-1 min-w-0 py-1.5 text-xs text-slate-200 font-mono break-all select-all">{{ c.add_command }}</code>
            <button
              type="button"
              class="ui-icon-btn shrink-0"
              :title="copiedId === c.client_id ? 'Copied' : 'Copy command'"
              :aria-label="copiedId === c.client_id ? 'Copied' : 'Copy command'"
              @click="copyCommand(c)"
            >
              <span class="material-symbols-outlined text-[16px]">{{ copiedId === c.client_id ? 'check' : 'content_copy' }}</span>
            </button>
          </div>
          <p v-if="copyFailedId === c.client_id" class="ui-help text-loss">Couldn't copy. Select the command and copy it</p>
        </div>
      </li>
    </ul>

    <!-- Dynamic client registration -->
    <div class="mt-4 flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-sm text-slate-200">
          Let apps register themselves<span v-if="sourceLabel(sources.dcr_enabled)" class="text-slate-500"> · {{ sourceLabel(sources.dcr_enabled) }}</span>
        </p>
        <p class="text-xs text-slate-500 mt-0.5">New apps stay off until you approve them here.</p>
        <p v-if="dcrFailure" class="ui-help text-loss" role="alert">{{ failureText(dcrFailure) }}</p>
      </div>
      <button
        type="button"
        role="switch"
        class="ui-switch disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
        :aria-checked="dcrOn ? 'true' : 'false'"
        aria-label="Let apps register themselves"
        :disabled="busy"
        @click="onDcrToggle"
      ><span class="ui-switch-knob"></span></button>
    </div>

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
      <template v-if="dialog.kind === 'add' || dialog.kind === 'edit'">
        <div v-if="dialog.kind === 'add' && presets.length" class="flex flex-wrap items-center gap-2">
          <span class="text-xs text-slate-500">Preset:</span>
          <button
            v-for="p in presets"
            :key="p.key || p.client_id"
            type="button"
            class="ui-btn"
            :disabled="dialogBusy"
            @click="usePreset(p)"
          >{{ p.name || p.client_id }}</button>
        </div>
        <div>
          <label :for="uid + '-name'" class="ui-field-label">Name</label>
          <input
            :id="uid + '-name'"
            v-model="form.name"
            type="text"
            autocomplete="off"
            class="ui-input"
            :class="showIssue('name') ? 'border-loss/50' : ''"
            :aria-invalid="showIssue('name')"
            :disabled="dialogBusy"
            @blur="form.touched = true"
          />
          <p v-if="showIssue('name')" class="ui-help text-loss">{{ formIssues.name }}</p>
        </div>
        <div v-if="dialog.kind === 'add'">
          <label :for="uid + '-id'" class="ui-field-label">Client id</label>
          <input
            :id="uid + '-id'"
            v-model="form.client_id"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="claude-code"
            class="ui-input"
            :class="showIssue('client_id') ? 'border-loss/50' : ''"
            :aria-invalid="showIssue('client_id')"
            :disabled="dialogBusy"
            @blur="form.touched = true"
          />
          <p v-if="showIssue('client_id')" class="ui-help text-loss">{{ formIssues.client_id }}</p>
          <p v-else class="ui-help">Can't be changed later</p>
        </div>
        <div>
          <label :for="uid + '-uris'" class="ui-field-label">Redirect URIs</label>
          <textarea
            :id="uid + '-uris'"
            v-model="form.redirect_uris"
            rows="3"
            autocomplete="off"
            spellcheck="false"
            placeholder="http://localhost/callback"
            class="ui-input block h-auto py-2 font-mono text-xs resize-y"
            :class="showIssue('redirect_uris') ? 'border-loss/50' : ''"
            :aria-invalid="showIssue('redirect_uris')"
            :disabled="dialogBusy"
            @blur="form.touched = true"
          ></textarea>
          <p v-if="showIssue('redirect_uris')" class="ui-help text-loss break-all">{{ formIssues.redirect_uris }}</p>
          <p v-else class="ui-help">One per line, up to {{ REDIRECT_URIS_MAX }}. A localhost address matches any port at sign-in</p>
        </div>
      </template>
    </McpPasswordDialog>
  </div>
</template>

<script setup>
import { computed, ref, useId } from 'vue'
import {
  createMcpClient, deleteMcpClient, putMcpSettings, updateMcpClient,
} from '../../composables/useMcpSettingsApi.js'
import {
  REDIRECT_URIS_MAX, apiFailure, clientActions, clientChanges, clientDot, clientDraft, clientIssues, clientList,
  clientMeta, clientName, clientNeedsPassword, clientOffBody, clientOnBody, clientOnLabel, clientStatusLabel,
  dcrBody, failureText, hasIssues, isConflict, needsPassword, newClientBody, sourceLabel,
} from '../../utils/mcpSettings.js'
import McpPasswordDialog from './McpPasswordDialog.vue'

const props = defineProps({
  // The last GET /mcp/settings body (or a mutating route's answer).
  settings: { type: Object, required: true },
  // The card's clock, for "used 3 min ago".
  now: { type: Number, default: () => Date.now() },
})
// changed: a route answered with the whole settings view; reload: re-read it;
// confirm: { title, body, actionLabel, destructive, run } for the card's confirm box.
const emit = defineEmits(['changed', 'reload', 'confirm'])

const uid = 'mcp-clients-' + useId()

const clients = computed(() => clientList(props.settings))
const presets = computed(() => (Array.isArray(props.settings.client_presets) ? props.settings.client_presets.filter(p => p && typeof p === 'object') : []))
const sources = computed(() => props.settings.sources || {})
const dcrOn = computed(() => props.settings.dcr_enabled === true)
const dcrBusy = ref(false)
const dcrFailure = ref(null)

function uris(client) {
  return Array.isArray(client?.redirect_uris) ? client.redirect_uris.map(String) : []
}

function clientById(id) {
  return clients.value.find(c => c.client_id === id) || null
}

// A route's answer: hand the settings to the card, or the failure as one line.
// A 409 (changed elsewhere) or 404 (removed elsewhere) also re-reads.
function finish(res, fallback) {
  if (res.ok) {
    if (res.body) emit('changed', res.body)
    else emit('reload')
    return ''
  }
  if (isConflict(res) || res.status === 404) emit('reload')
  return failureText(apiFailure(res, fallback))
}

// ── Password dialog ──────────────────────────────────────────────────────────
// { kind: 'add' | 'edit' | 'on' | 'dcr', clientId?, title, description, submitLabel, busyLabel }
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)
const busy = computed(() => dialogBusy.value || dcrBusy.value)
const form = ref({ ...clientDraft(null), touched: false })

const formIssues = computed(() => clientIssues(form.value, clients.value, { isNew: dialog.value?.kind !== 'edit' }))
// A format problem shows as soon as there is text; "required" only after a field is left.
function showIssue(field) {
  const f = form.value
  return !!formIssues.value[field] && (f.touched || !!String(f[field] ?? '').trim())
}
const dialogReady = computed(() => {
  const d = dialog.value
  if (!d) return false
  if (d.kind === 'add') return !hasIssues(formIssues.value)
  if (d.kind === 'edit') {
    return !hasIssues(formIssues.value) && Object.keys(clientChanges(form.value, clientById(d.clientId))).length > 0
  }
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
  if (d.kind === 'add') {
    res = await createMcpClient(newClientBody(form.value, password))
  } else if (d.kind === 'edit') {
    // Worked out now, against the latest read (a conflict re-reads it).
    const changes = clientChanges(form.value, clientById(d.clientId))
    if (!Object.keys(changes).length) {
      dialogBusy.value = false
      dialog.value = null
      return
    }
    res = await updateMcpClient(d.clientId, { ...changes, password })
  } else if (d.kind === 'on') {
    res = await updateMcpClient(d.clientId, clientOnBody(password))
  } else if (d.kind === 'dcr') {
    res = await putMcpSettings(dcrBody(true, password))
  }
  dialogBusy.value = false
  if (res?.ok) {
    dialog.value = null
    if (res.body) emit('changed', res.body)
    else emit('reload')
  } else {
    dialogFailure.value = apiFailure(res, "Couldn't complete the request")
    if (isConflict(res) || res?.status === 404) emit('reload')
  }
}

function openAdd() {
  form.value = { ...clientDraft(null), touched: false }
  openDialog({
    kind: 'add',
    title: 'Add client',
    description: 'The app can sign in as soon as it is added',
    submitLabel: 'Add',
    busyLabel: 'Adding…',
  })
}

// A preset only fills the form.
function usePreset(preset) {
  form.value = { ...clientDraft(preset), touched: false }
}

function openEdit(client) {
  form.value = { ...clientDraft(client), touched: false }
  openDialog({
    kind: 'edit',
    clientId: client.client_id,
    title: 'Edit ' + clientName(client),
    description: 'Client id ' + client.client_id + ". It can't be changed",
    submitLabel: 'Save',
    busyLabel: 'Saving…',
  })
}

// Approve a waiting client, or turn one back on.
function openOn(client) {
  const approve = client.status === 'pending'
  openDialog({
    kind: 'on',
    clientId: client.client_id,
    title: clientOnLabel(client) + ' ' + clientName(client),
    description: approve ? 'It registered itself. Once approved it can sign in' : 'It can sign in again',
    submitLabel: clientOnLabel(client),
    busyLabel: approve ? 'Approving…' : 'Turning on…',
  })
}

// ── On / off and remove ──────────────────────────────────────────────────────
function onSwitch(client) {
  if (busy.value) return
  const changes = client.enabled ? clientOffBody() : { enabled: true }
  if (clientNeedsPassword(changes)) {
    openOn(client)
    return
  }
  emit('confirm', {
    title: 'Turn off ' + clientName(client) + '?',
    body: 'Its sessions end and it can no longer sign in. Turning it back on needs your password',
    actionLabel: 'Turn off',
    destructive: true,
    run: async () => finish(await updateMcpClient(client.client_id, changes), "Couldn't turn the client off"),
  })
}

function askRemove(client) {
  if (busy.value) return
  emit('confirm', {
    title: 'Remove ' + clientName(client) + '?',
    body: 'Its sessions end and it can no longer sign in. Adding it again needs your password',
    actionLabel: 'Remove',
    destructive: true,
    run: async () => finish(await deleteMcpClient(client.client_id), "Couldn't remove the client"),
  })
}

// ── Let apps register themselves ─────────────────────────────────────────────

async function onDcrToggle() {
  if (busy.value) return
  dcrFailure.value = null
  const next = !dcrOn.value
  if (needsPassword({ dcr_enabled: next })) {
    openDialog({
      kind: 'dcr',
      title: 'Let apps register themselves',
      description: 'New apps stay off until you approve them here.',
      submitLabel: 'Turn on',
      busyLabel: 'Turning on…',
    })
    return
  }
  dcrBusy.value = true
  const res = await putMcpSettings(dcrBody(false))
  dcrBusy.value = false
  if (res.ok && res.body) {
    emit('changed', res.body)
  } else {
    dcrFailure.value = apiFailure(res, "Couldn't turn it off")
    if (isConflict(res)) emit('reload')
  }
}

// ── Copying a command ────────────────────────────────────────────────────────
const copiedId = ref('')
const copyFailedId = ref('')

async function copyCommand(client) {
  if (!client?.add_command) return
  try {
    await navigator.clipboard.writeText(client.add_command)
    copiedId.value = client.client_id
    copyFailedId.value = ''
  } catch {
    copiedId.value = ''
    copyFailedId.value = client.client_id
  }
}
</script>
