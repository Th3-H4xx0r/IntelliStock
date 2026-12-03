<!-- frontend/src/components/mcp/McpClientsSection.vue
     "Connected apps": every app that can sign in to the MCP server, one row
     each (mark, name, state, last use and sessions), with a switch and a ⋯
     menu (Show setup steps, Edit, End sessions, Remove), and its access tier
     beside its name. The tier picker (Access), the client id, the redirect
     URIs and the setup steps live in the app's sheet; raising a tier, or any
     change to Jarvis's, asks for the password, lowering an app's does not. "Add app" adds
     one by hand. Adding, editing, approving or turning an app on ask for the
     password (McpPasswordDialog); turning one off, ending its sessions and
     removing it ask the page to confirm (emit 'confirm'). Every change answers
     with the whole settings view, handed up as 'changed'; a 409 or 404 asks
     for a re-read ('reload'). Pure logic: utils/mcpSettings.js. -->
<template>
  <section :id="MCP_ROW_IDS.apps" aria-labelledby="mcp-apps-title">
    <div class="mb-4 flex items-end justify-between gap-3">
      <div class="min-w-0">
        <h2 id="mcp-apps-title" class="ui-section-title">Connected apps</h2>
        <p class="ui-section-sub">Apps that can sign in to this server</p>
      </div>
      <button type="button" class="ui-btn shrink-0" :disabled="busy" @click="openAdd">
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">add</span>Add app
      </button>
    </div>

    <div class="ui-card">
      <p v-if="!clients.length" class="px-5 py-8 text-sm text-slate-500 text-center">No apps yet. Connect one above</p>
      <ul v-else class="ui-rows">
        <li v-for="c in clients" :key="(c.builtin ? 'builtin:' : 'client:') + c.client_id" class="min-h-16 pl-3 pr-3 sm:pl-4 py-2 flex items-center gap-2 sm:gap-3">
          <button
            type="button"
            class="min-w-0 flex-1 flex items-center gap-3 rounded-lg px-1 py-1.5 text-left transition-colors duration-150 ease-out hover:bg-white/[0.02] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
            :aria-label="clientName(c) + (clientTier(c, settings) ? ', ' + tierLabel(clientTier(c, settings)) : '') + ', ' + clientStatusLabel(c) + '. Show details'"
            @click="openDetail(c)"
          >
            <McpAppLogo :logo="c.logo || ''" :monogram="c.monogram || ''" :name="clientName(c)" />
            <span class="min-w-0 flex-1">
              <span class="flex items-center gap-2 min-w-0">
                <span class="text-sm text-slate-100 truncate">{{ clientName(c) }}</span>
                <span v-if="clientTier(c, settings)" class="inline-flex items-center h-[18px] px-1.5 rounded-md border border-white/[0.08] text-[11px] leading-none text-slate-400 shrink-0">{{ tierLabel(clientTier(c, settings)) }}</span>
              </span>
              <span class="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500 min-w-0">
                <span class="ui-dot" :class="clientDot(c)"></span>
                <span class="truncate"><span :class="c.status === 'pending' ? 'text-amber-400' : ''">{{ clientStatusLabel(c) }}</span> · {{ clientMeta(c, now) }}</span>
              </span>
            </span>
          </button>

          <button
            v-if="c.status === 'pending'"
            type="button"
            class="ui-btn shrink-0"
            :disabled="busy"
            @click="openOn(c)"
          >Approve</button>
          <span v-else-if="c.builtin" class="text-xs text-slate-500 shrink-0 px-1">Server</span>
          <button
            v-else
            type="button"
            role="switch"
            class="ui-switch shrink-0 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
            :aria-checked="c.enabled !== false ? 'true' : 'false'"
            :aria-label="'Let ' + clientName(c) + ' sign in'"
            :disabled="busy"
            @click="onSwitch(c)"
          ><span class="ui-switch-knob"></span></button>

          <div class="relative shrink-0" :data-mcp-menu="c.client_id">
            <button
              type="button"
              class="ui-icon-btn"
              :class="menuFor === c.client_id ? 'bg-raised text-slate-200' : ''"
              aria-haspopup="menu"
              :aria-expanded="menuFor === c.client_id ? 'true' : 'false'"
              :aria-label="'More actions for ' + clientName(c)"
              @click.stop="toggleMenu(c.client_id)"
            >
              <span class="material-symbols-outlined text-[18px]" aria-hidden="true">more_horiz</span>
            </button>
            <div v-if="menuFor === c.client_id" class="ui-menu" role="menu" @keydown="onMenuKey($event, c.client_id)">
              <button type="button" role="menuitem" class="ui-menu-item" @click="closeMenu(); openDetail(c)">Show setup steps</button>
              <button v-if="!c.builtin" type="button" role="menuitem" class="ui-menu-item" :disabled="busy" @click="closeMenu(); openEdit(c)">Edit</button>
              <button type="button" role="menuitem" class="ui-menu-item" :disabled="busy || !hasSessions(c)" @click="closeMenu(); askEndSessions(c)">End sessions</button>
              <template v-if="!c.builtin">
                <div class="ui-menu-sep" role="separator"></div>
                <button type="button" role="menuitem" class="ui-menu-item text-loss" :disabled="busy" @click="closeMenu(); askRemove(c)">Remove</button>
              </template>
            </div>
          </div>
        </li>
      </ul>
    </div>

    <!-- One app's details and setup steps -->
    <McpSheet v-if="detail" :title="clientName(detail)" :subtitle="clientStatusLabel(detail) + ' · ' + clientMeta(detail, now)" wide @close="detailId = ''">
      <template #icon>
        <McpAppLogo :logo="detail.logo || ''" :monogram="detail.monogram || ''" :name="clientName(detail)" size="lg" />
      </template>

      <template v-if="detailTier">
        <h3 :id="uid + '-access'" class="text-sm text-slate-200 mb-3">Access</h3>
        <div class="space-y-2" role="radiogroup" :aria-labelledby="uid + '-access'">
          <label
            v-for="t in TIERS"
            :key="t"
            class="block rounded-lg border px-4 py-3 transition-colors duration-150 ease-out"
            :class="[shownTier === t ? 'border-white/[0.16] bg-raised' : 'border-white/[0.07] hover:bg-white/[0.03]', tierLocked ? 'cursor-default' : 'cursor-pointer']"
          >
            <span class="flex items-start gap-3">
              <input
                type="radio"
                :name="uid + '-tier'"
                :value="t"
                :checked="shownTier === t"
                :disabled="tierLocked"
                class="mt-1 accent-slate-200 shrink-0"
                @change="chooseTier(t)"
              />
              <span class="min-w-0">
                <span class="block text-sm text-slate-100">{{ TIER_LABELS[t] }}</span>
                <span class="block text-xs text-slate-500 mt-0.5">{{ TIER_DESCRIPTIONS[t] }}</span>
              </span>
            </span>
          </label>
        </div>
        <p v-if="tierFailure" class="ui-help text-loss" role="alert">{{ tierFailure }}</p>
        <p class="ui-help">{{ TIER_FOOTNOTE }}</p>
      </template>

      <template v-if="detailSteps.length">
        <h3 class="text-sm text-slate-200 mb-4" :class="detailTier ? 'mt-8 pt-6 border-t border-white/[0.06]' : ''">Setup</h3>
        <McpSetupSteps :steps="detailSteps" />
      </template>

      <h3 class="text-sm text-slate-200" :class="detailSteps.length || detailTier ? 'mt-8 pt-6 border-t border-white/[0.06]' : ''">Details</h3>
      <dl class="mt-3 space-y-3 text-sm">
        <div>
          <dt class="ui-label">Client ID</dt>
          <dd class="mt-0.5 font-mono text-slate-200 break-all select-all">{{ detail.client_id }}</dd>
        </div>
        <div>
          <dt class="ui-label">Redirect URIs</dt>
          <dd v-for="u in uris(detail)" :key="u" class="mt-0.5 font-mono text-xs text-slate-300 break-all">{{ u }}</dd>
          <dd v-if="detail.loopback_any_port" class="mt-1 text-xs text-slate-500">Local addresses match on any port</dd>
        </div>
        <div>
          <dt class="ui-label">Added</dt>
          <dd class="mt-0.5 text-slate-300">{{ addedLine(detail) }}</dd>
        </div>
      </dl>

      <template #footer>
        <button v-if="!detail.builtin" type="button" class="ui-btn mr-auto" :disabled="busy" @click="editFromDetail">Edit</button>
        <button type="button" class="ui-btn-primary" @click="detailId = ''">Done</button>
      </template>
    </McpSheet>

    <!-- Password step: add, edit, approve or turn on an app, or raise its access.
         On <body>, above the app's sheet. -->
    <Teleport v-if="dialog" to="body">
      <McpPasswordDialog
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
          <div>
            <label :for="uid + '-name'" class="ui-field-label">Name</label>
            <input
              :id="uid + '-name'"
              v-model="form.name"
              type="text"
              autocomplete="off"
              placeholder="My MCP app"
              class="ui-input"
              :class="showIssue('name') ? 'border-loss/50' : ''"
              :aria-invalid="showIssue('name')"
              :disabled="dialogBusy"
              @blur="form.touched = true"
            />
            <p v-if="showIssue('name')" class="ui-help text-loss">{{ formIssues.name }}</p>
          </div>
          <div v-if="dialog.kind === 'add'">
            <label :for="uid + '-id'" class="ui-field-label">Client ID</label>
            <input
              :id="uid + '-id'"
              v-model="form.client_id"
              type="text"
              autocomplete="off"
              spellcheck="false"
              placeholder="my-app"
              class="ui-input font-mono"
              :class="showIssue('client_id') ? 'border-loss/50' : ''"
              :aria-invalid="showIssue('client_id')"
              :disabled="dialogBusy"
              @blur="form.touched = true"
            />
            <p v-if="showIssue('client_id')" class="ui-help text-loss">{{ formIssues.client_id }}</p>
            <p v-else class="ui-help">Enter the same ID in the app</p>
          </div>
          <div>
            <label :for="uid + '-uris'" class="ui-field-label">Redirect URIs</label>
            <textarea
              :id="uid + '-uris'"
              v-model="form.redirect_uris"
              rows="3"
              spellcheck="false"
              placeholder="http://127.0.0.1:8765/callback"
              class="ui-input font-mono text-xs"
              :class="showIssue('redirect_uris') ? 'border-loss/50' : ''"
              :aria-invalid="showIssue('redirect_uris')"
              :disabled="dialogBusy"
              @blur="form.touched = true"
            ></textarea>
            <p v-if="showIssue('redirect_uris')" class="ui-help text-loss">{{ formIssues.redirect_uris }}</p>
            <p v-else class="ui-help">One per line, up to {{ REDIRECT_URIS_MAX }}. Local addresses match on any port</p>
          </div>
        </template>
      </McpPasswordDialog>
    </Teleport>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { createMcpClient, deleteMcpClient, putMcpSettings, revokeMcpSessions, updateMcpClient } from '../../composables/useMcpSettingsApi.js'
import {
  MCP_ROW_IDS, REDIRECT_URIS_MAX, TIERS, TIER_DESCRIPTIONS, TIER_FOOTNOTE, TIER_LABELS, apiFailure, clientChanges, clientDot,
  clientDraft, clientIssues, clientList, clientMeta, clientName, clientNeedsPassword, clientOffBody, clientOnBody,
  clientOnLabel, clientRevokeBody, clientStatusLabel, clientTier, failureText, fmtWhen, hasIssues, isConflict,
  newClientBody, presetForClient, presetList, setupSteps, tierChange, tierDialog, tierLabel,
} from '../../utils/mcpSettings.js'
import McpAppLogo from './McpAppLogo.vue'
import McpPasswordDialog from './McpPasswordDialog.vue'
import McpSetupSteps from './McpSetupSteps.vue'
import McpSheet from './McpSheet.vue'

const props = defineProps({
  // The last GET /mcp/settings body (or a mutating route's answer).
  settings: { type: Object, required: true },
  // The page's clock, for "Used 3 min ago".
  now: { type: Number, default: () => Date.now() },
})
// changed: a route answered with the whole settings view; reload: re-read it;
// confirm: { title, body, actionLabel, destructive, run } for the page's confirm box;
// command: a queued command to watch (ending sessions).
const emit = defineEmits(['changed', 'reload', 'confirm', 'command'])

const uid = 'mcp-clients-' + useId()

const clients = computed(() => clientList(props.settings))
const presets = computed(() => presetList(props.settings))

function uris(client) {
  return Array.isArray(client?.redirect_uris) ? client.redirect_uris.map(String) : []
}

function clientById(id) {
  return clients.value.find(c => c.client_id === id) || null
}

// "Dec 2, 5:18 PM by pwuser", "Dec 2, 5:18 PM · registered itself", or "Set by the server".
function addedLine(client) {
  if (client.builtin || client.origin === 'builtin') return 'Set by the server environment'
  const when = fmtWhen(client.created_at)
  if (client.origin === 'dcr') return [when, 'registered itself'].filter(Boolean).join(' · ')
  if (client.origin === 'migrated') return [when, 'moved from the old server settings'].filter(Boolean).join(' · ')
  return [when, client.created_by ? 'by ' + client.created_by : ''].filter(Boolean).join(' ') || '—'
}

function hasSessions(client) {
  return Number(client?.active_sessions) > 0
}

// A route's answer: hand the settings up, or the failure as one line.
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

// ── Details sheet ────────────────────────────────────────────────────────────
// Kept by client id, so it follows the latest read.
const detailId = ref('')
const detail = computed(() => (detailId.value ? clientById(detailId.value) : null))
// The steps the server rendered for this app, else its preset's.
const detailSteps = computed(() => {
  if (!detail.value) return []
  const own = setupSteps(detail.value)
  if (own.length) return own
  return setupSteps(presetForClient(detail.value, presets.value))
})

function openDetail(client) {
  detailId.value = client.client_id
  pendingTier.value = ''
  tierFailure.value = ''
}

// ── Access tier ──────────────────────────────────────────────────────────────
// The picked tier shows at once; it falls back to the saved one when the
// password step is cancelled or the change fails.
const detailTier = computed(() => (detail.value ? clientTier(detail.value, props.settings) : ''))
const pendingTier = ref('')
const tierBusy = ref(false)
const tierFailure = ref('')
const shownTier = computed(() => pendingTier.value || detailTier.value)
const tierLocked = computed(() => tierBusy.value || busy.value || !!dialog.value)

async function chooseTier(tier) {
  const c = detail.value
  if (!c || tierLocked.value) return
  tierFailure.value = ''
  const change = tierChange(c, props.settings, tier)
  if (!change) {
    pendingTier.value = ''
    return
  }
  pendingTier.value = tier
  if (change.needsPassword) {
    openDialog({
      kind: 'tier',
      clientId: c.client_id,
      jarvis: change.jarvis,
      tier,
      ...tierDialog(c, tier),
      submitLabel: 'Save',
      busyLabel: 'Saving…',
    })
    return
  }
  tierBusy.value = true
  tierFailure.value = finish(await updateMcpClient(c.client_id, change.body), "Couldn't change the access")
  tierBusy.value = false
  pendingTier.value = ''
}

function editFromDetail() {
  const c = detail.value
  detailId.value = ''
  if (c) openEdit(c)
}

// ── Password dialog ──────────────────────────────────────────────────────────
// { kind: 'add' | 'edit' | 'on' | 'tier', clientId?, jarvis?, tier?, title, description, submitLabel, busyLabel }
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)
const busy = computed(() => dialogBusy.value)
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
  if (dialog.value?.kind === 'tier') pendingTier.value = ''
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
  } else if (d.kind === 'tier') {
    // Jarvis's tier is a server setting; any other app's is on its entry.
    res = d.jarvis
      ? await putMcpSettings({ jarvis_tier: d.tier, password })
      : await updateMcpClient(d.clientId, { tier: d.tier, password })
  }
  dialogBusy.value = false
  if (res?.ok) {
    if (d.kind === 'tier') pendingTier.value = ''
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
    title: 'Add app',
    description: 'For an app without a card above. It can sign in as soon as it is added',
    submitLabel: 'Add',
    busyLabel: 'Adding…',
  })
}

function openEdit(client) {
  form.value = { ...clientDraft(client), touched: false }
  openDialog({
    kind: 'edit',
    clientId: client.client_id,
    title: 'Edit ' + clientName(client),
    description: 'Client ID ' + client.client_id + ". It can't be changed",
    submitLabel: 'Save',
    busyLabel: 'Saving…',
  })
}

// Approve a waiting app, or turn one back on.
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

// ── On / off, sessions and remove ────────────────────────────────────────────
function onSwitch(client) {
  if (busy.value) return
  const changes = client.enabled !== false ? clientOffBody() : { enabled: true }
  if (clientNeedsPassword(changes)) {
    openOn(client)
    return
  }
  emit('confirm', {
    title: 'Turn off ' + clientName(client) + '?',
    body: 'Its sessions end and it can no longer sign in. Turning it back on needs your password',
    actionLabel: 'Turn off',
    destructive: true,
    run: async () => finish(await updateMcpClient(client.client_id, changes), "Couldn't turn the app off"),
  })
}

function askEndSessions(client) {
  if (busy.value) return
  emit('confirm', {
    title: 'End ' + clientName(client) + "'s sessions?",
    body: 'It stays connected, but has to sign in again',
    actionLabel: 'End sessions',
    destructive: true,
    run: async () => {
      const res = await revokeMcpSessions(clientRevokeBody(client))
      if (!res.ok) {
        if (res.status === 404) emit('reload')
        return failureText(apiFailure(res, "Couldn't end the sessions"))
      }
      emit('command', res.body?.command)
      return ''
    },
  })
}

function askRemove(client) {
  if (busy.value) return
  emit('confirm', {
    title: 'Remove ' + clientName(client) + '?',
    body: 'Its sessions end and it can no longer sign in. Adding it again needs your password',
    actionLabel: 'Remove',
    destructive: true,
    run: async () => finish(await deleteMcpClient(client.client_id), "Couldn't remove the app"),
  })
}

// ── Row menu ─────────────────────────────────────────────────────────────────
// One menu open at a time, as on Instances: opening focuses the first item,
// arrows move, Escape closes and returns focus to the ⋯ button, and a
// pointerdown outside closes it.
const menuFor = ref('')

function menuRoot(id) {
  return document.querySelector('[data-mcp-menu="' + CSS.escape(String(id)) + '"]')
}
function menuItems(id) {
  return [...(menuRoot(id)?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])]
}
function toggleMenu(id) {
  menuFor.value = menuFor.value === id ? '' : id
  if (menuFor.value) nextTick(() => menuItems(id)[0]?.focus())
}
function closeMenu(returnFocus = false) {
  const id = menuFor.value
  menuFor.value = ''
  if (returnFocus && id) menuRoot(id)?.querySelector('[aria-haspopup]')?.focus()
}
function onMenuKey(e, id) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
  e.preventDefault()
  const items = menuItems(id)
  if (!items.length) return
  const i = items.indexOf(document.activeElement)
  const next = e.key === 'ArrowDown' ? (i + 1) % items.length : (i - 1 + items.length) % items.length
  items[next].focus()
}
function onDocPointer(e) {
  if (menuFor.value && !e.target.closest?.('[data-mcp-menu]')) closeMenu()
}
function onDocKey(e) {
  if (e.key === 'Escape' && menuFor.value) closeMenu(true)
}
onMounted(() => {
  document.addEventListener('pointerdown', onDocPointer)
  document.addEventListener('keydown', onDocKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointer)
  document.removeEventListener('keydown', onDocKey)
})

defineExpose({ openAdd })
</script>
