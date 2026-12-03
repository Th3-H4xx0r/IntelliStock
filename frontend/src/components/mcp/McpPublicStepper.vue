<!-- frontend/src/components/mcp/McpPublicStepper.vue
     "Make this server public": four steps in one sheet, opened at any of them.
     1 Address: the public https address (nothing saved yet). 2 Proxy: how the
     internet reaches the server (GET /mcp/settings/proxy-guides for that
     address), the chosen proxy's steps, and the trusted proxies and client
     address header; "Save and continue" sends only what changed, with the
     password. 3 Readiness: the server's checklist (public_readiness), each
     failing check with one line on how to fix it and a "Fix" that goes there.
     4 Confirm: the password, then POST /mcp/settings/public-exposure/confirm.
     Saved and confirmed views are handed up ('saved', 'confirmed'); 'fix'
     asks the page to close this and take the operator to a row. Pure logic:
     utils/mcpSettings.js. -->
<template>
  <McpSheet title="Make this server public" :subtitle="stepSubtitle(step)" wide @close="close">
    <!-- 1 Address -->
    <div v-if="step === 'address'">
      <label :for="uid + '-base'" class="ui-field-label">Public address</label>
      <input
        :id="uid + '-base'"
        ref="addressInput"
        v-model="address"
        type="text"
        inputmode="url"
        autocomplete="off"
        spellcheck="false"
        placeholder="https://intellistock-mcp.example.com"
        class="ui-input"
        :class="showAddressIssue ? 'border-loss/50' : ''"
        :aria-invalid="showAddressIssue"
        @blur="addressTouched = true"
        @keydown.enter.prevent="nextFromAddress"
      />
      <p v-if="showAddressIssue" class="ui-help text-loss">{{ addressIssue }}</p>
      <p v-else-if="suggestion" class="ui-help">
        <button
          v-if="address.trim() !== suggestion"
          type="button"
          class="text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200"
          @click="useSuggestion"
        >Use {{ suggestion }}</button>
        <template v-else>The address apps reach this server on</template>
      </p>
      <p v-else class="ui-help">{{ NO_SUGGESTION }}</p>
      <p v-if="draftHostname" class="ui-help">Passkey host: <span class="font-mono text-slate-400">{{ draftHostname }}</span></p>

      <div v-if="isNewAddress" class="mt-5 rounded-lg border border-amber-400/20 bg-amber-400/[0.04] px-4 py-3">
        <p class="flex items-start gap-2 text-sm text-slate-200">
          <span class="ui-dot ui-dot-warn mt-[7px]"></span>
          <span>This is a new address. Passkeys belong to their address, so you enrol a passkey on it after confirming, and every connected app signs in again with the new URL</span>
        </p>
      </div>
    </div>

    <!-- 2 Proxy -->
    <div v-else-if="step === 'proxy'">
      <p :id="uid + '-guides'" class="text-sm text-slate-200">How does the internet reach this server?</p>
      <p v-if="guidesLoading && !guides.length" class="mt-3 text-sm text-slate-500">Loading…</p>
      <p v-else-if="guidesFailure && !guides.length" class="mt-3 text-sm text-loss" role="alert">
        {{ failureText(guidesFailure) }}
        <button type="button" class="ml-1 text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200" @click="loadGuides(true)">Retry</button>
      </p>
      <div v-if="guides.length" class="mt-3 space-y-2" role="radiogroup" :aria-labelledby="uid + '-guides'">
        <label
          v-for="g in guides"
          :key="g.key"
          class="block rounded-lg border px-4 py-3 cursor-pointer transition-colors duration-150 ease-out"
          :class="guideKey === g.key ? 'border-white/[0.16] bg-raised' : 'border-white/[0.07] hover:bg-white/[0.03]'"
        >
          <span class="flex items-start gap-3">
            <input type="radio" :name="uid + '-guide'" :value="g.key" :checked="guideKey === g.key" class="mt-1 accent-slate-200 shrink-0" @change="pickGuide(g.key)" />
            <span class="min-w-0">
              <span class="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-100">{{ g.name }}<span v-if="g.recommended" class="inline-flex items-center h-[18px] px-1.5 rounded-md border border-white/[0.08] text-[11px] leading-none text-slate-400">Recommended</span></span>
              <span v-if="g.summary" class="block text-xs text-slate-500 mt-0.5">{{ g.summary }}</span>
            </span>
          </span>
        </label>
      </div>

      <template v-if="guide && guideSteps.length">
        <h3 class="mt-8 pt-6 border-t border-white/[0.06] mb-4 text-sm text-slate-200">Set up {{ guide.name }}</h3>
        <McpSetupSteps :steps="guideSteps" />
        <ul v-if="guideNotes.length" class="mt-5 pl-8 space-y-1.5">
          <li v-for="(n, i) in guideNotes" :key="i" class="text-xs text-slate-500 leading-relaxed">{{ n }}</li>
        </ul>
      </template>

      <div class="mt-8 pt-6 border-t border-white/[0.06] space-y-5">
        <div>
          <label :for="uid + '-proxies'" class="ui-field-label">Trusted proxies</label>
          <input
            :id="uid + '-proxies'"
            v-model="proxies"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="172.31.250.1/32"
            class="ui-input"
            :class="showProxiesIssue ? 'border-loss/50' : ''"
            :aria-invalid="showProxiesIssue"
            @input="proxiesEdited = true"
            @blur="proxiesTouched = true"
          />
          <p v-if="showProxiesIssue" class="ui-help text-loss">{{ proxiesIssue }}</p>
          <p v-else class="ui-help">{{ guide?.trusted_proxies_hint || 'The addresses your proxy connects to the MCP server from' }}</p>
        </div>
        <div>
          <label :for="uid + '-header'" class="ui-field-label">Client address header</label>
          <select :id="uid + '-header'" v-model="header" class="ui-input" @change="headerEdited = true">
            <option v-for="h in CLIENT_IP_HEADERS" :key="h" :value="h">{{ h }}</option>
          </select>
        </div>
        <p v-if="funnel" class="flex items-start gap-2 text-sm text-amber-400" role="status"><span class="ui-dot ui-dot-warn mt-[7px]"></span><span>{{ funnel }}</span></p>
        <p v-if="addressIssue" class="flex items-start gap-2 text-sm text-amber-400" role="status"><span class="ui-dot ui-dot-warn mt-[7px]"></span><span>Go back and set the public address first</span></p>
      </div>
    </div>

    <!-- 3 Readiness -->
    <div v-else-if="step === 'readiness'">
      <p v-if="refusal" class="mb-5 ui-error px-4 py-3" role="alert">{{ refusal }}</p>
      <p v-if="isPrivate" class="text-sm text-slate-300 leading-relaxed">This address is private: there is nothing to confirm. Go back and use a public address, or Tailscale Funnel</p>
      <template v-else>
        <div class="flex items-center justify-between gap-4">
          <p class="text-sm" :class="summary.tone === 'warn' ? 'text-amber-400' : 'text-slate-200'" aria-live="polite">{{ summary.text }}</p>
          <button type="button" class="ui-btn shrink-0" :disabled="checking" @click="recheck">{{ checking ? 'Checking…' : 'Re-check' }}</button>
        </div>
        <div v-for="g in groups" :key="g.level" class="mt-6">
          <p class="ui-label mb-2">{{ g.title }}</p>
          <ul class="-mx-6 ui-rows border-y border-white/[0.05]">
            <li v-for="c in g.checks" :key="c.id" class="px-6 py-3 flex items-start gap-3">
              <span class="material-symbols-outlined text-[18px] leading-5 shrink-0" :class="CHECK_ICONS[checkState(c)].tone" aria-hidden="true">{{ CHECK_ICONS[checkState(c)].icon }}</span>
              <div class="min-w-0 flex-1">
                <p class="text-sm text-slate-200 leading-5"><span class="sr-only">{{ CHECK_ICONS[checkState(c)].word }}: </span>{{ c.text }}</p>
                <p v-if="readinessFix(c)" class="text-xs text-slate-500 mt-1">
                  {{ readinessFix(c).line }}<template v-if="readinessFix(c).target">
                    <button
                      type="button"
                      class="ml-1.5 text-slate-300 underline decoration-white/20 underline-offset-2 hover:text-slate-100"
                      :aria-label="'Fix: ' + readinessFix(c).line"
                      @click="goFix(readinessFix(c).target)"
                    >Fix</button></template>
                </p>
              </div>
            </li>
          </ul>
        </div>
      </template>
    </div>

    <!-- 4 Confirm -->
    <div v-else>
      <template v-if="live">
        <p class="flex items-center gap-2 text-sm text-slate-100"><span class="ui-dot ui-dot-live"></span>Public sign-in is live</p>
        <p class="mt-1.5 pl-3.5 text-sm text-slate-500 leading-relaxed">Next, enrol a passkey on {{ host }}: create an enrolment link for yourself and open it there</p>
      </template>
      <form v-else :id="uid + '-confirm'" novalidate @submit.prevent="confirm">
        <dl class="space-y-3 text-sm">
          <div v-for="item in summaryItems" :key="item.label">
            <dt class="ui-label">{{ item.label }}</dt>
            <dd class="mt-0.5 text-slate-200 break-all" :class="item.mono ? 'font-mono' : ''">{{ item.value }}</dd>
          </div>
        </dl>
        <button
          v-if="warnings"
          type="button"
          class="mt-4 text-sm text-amber-400 underline decoration-amber-400/30 underline-offset-2 hover:text-amber-300"
          @click="go('readiness')"
        >{{ warnings }}</button>
        <p class="mt-6 text-sm text-slate-300 leading-relaxed">Anyone on the internet can then reach the sign-in page. Signing in still needs your password and a passkey, and real-money trades still need your iPhone</p>
        <div class="mt-5">
          <label :for="uid + '-password'" class="ui-field-label">Your password</label>
          <input
            :id="uid + '-password'"
            ref="passwordInput"
            v-model="password"
            type="password"
            autocomplete="current-password"
            class="ui-input"
            :class="confirmFailure ? 'border-loss/50' : ''"
            :aria-invalid="!!confirmFailure"
            :aria-describedby="confirmFailure ? uid + '-password-error' : undefined"
            :disabled="confirmBusy"
          />
          <p v-if="confirmFailure" :id="uid + '-password-error'" class="ui-help text-loss" role="alert">{{ failureText(confirmFailure) }}</p>
        </div>
      </form>
    </div>

    <template #footer>
      <template v-if="step === 'confirm' && live">
        <button type="button" class="ui-btn" :disabled="!canEnroll" @click="emit('enroll')">Create enrolment link</button>
        <button type="button" class="ui-btn-primary" @click="close">Done</button>
      </template>
      <template v-else>
        <button v-if="index > 0" type="button" class="ui-btn-ghost mr-auto" :disabled="confirmBusy" @click="back">Back</button>
        <button v-else type="button" class="ui-btn-ghost mr-auto" @click="close">Cancel</button>
        <button v-if="step === 'address'" type="button" class="ui-btn-primary" :disabled="!!addressIssue" @click="nextFromAddress">Next</button>
        <button v-else-if="step === 'proxy'" type="button" class="ui-btn-primary" :disabled="!canSaveProxy" @click="saveProxy">Save and continue</button>
        <button v-else-if="step === 'readiness'" type="button" class="ui-btn-primary" :disabled="!ready" @click="go('confirm')">Next</button>
        <button v-else type="submit" :form="uid + '-confirm'" class="ui-btn-primary" :disabled="confirmBusy || !password">
          <span v-if="confirmBusy" class="material-symbols-outlined text-[16px] animate-spin" aria-hidden="true">progress_activity</span>
          {{ confirmBusy ? 'Allowing…' : 'Allow public sign-in' }}
        </button>
      </template>
    </template>
  </McpSheet>

  <!-- Above the sheet, which is on <body> too -->
  <Teleport v-if="dialog" to="body">
      <McpPasswordDialog
        :title="dialog.title"
        :description="dialog.description"
        submit-label="Save"
        busy-label="Saving…"
        :busy="dialogBusy"
        :failure="dialogFailure"
        @submit="submitProxy"
        @cancel="closeDialog"
      />
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'
import { confirmPublicExposure, getProxyGuides, putMcpSettings } from '../../composables/useMcpSettingsApi.js'
import {
  CLIENT_IP_HEADERS, PUBLIC_STEPS, addressHost, addressHostname, addressIsNew, apiFailure, checkState, confirmRefusal,
  confirmSummary, exposureOf, failureText, funnelWarning, guideList, initialGuideKey, initialPublicAddress, isConflict,
  publicAddressIssue, publicMode, proxySaveChanges, proxySaveDialog, readinessFix, readinessGroups, readinessSummary,
  setupSteps, stepIndex, stepSubtitle, suggestedPublicBase, trustedProxiesIssue, warningsToRead,
} from '../../utils/mcpSettings.js'
import McpPasswordDialog from './McpPasswordDialog.vue'
import McpSetupSteps from './McpSetupSteps.vue'
import McpSheet from './McpSheet.vue'

const props = defineProps({
  // The last GET /mcp/settings body; the page re-reads it while this is open.
  settings: { type: Object, required: true },
  // The step to open at: 'address' | 'proxy' | 'readiness' | 'confirm'.
  initialStep: { type: String, default: 'address' },
  // The page is re-reading the settings after a save.
  polling: { type: Boolean, default: false },
  // Re-reads GET /mcp/settings; resolves when done.
  reload: { type: Function, required: true },
  // An enrolment link can be made (MCP on, with an address).
  canEnroll: { type: Boolean, default: false },
})
// close; saved / confirmed: a route answered with the whole settings view;
// fix: { row, advanced } to take the operator to; enroll: the enrolment-link flow.
const emit = defineEmits(['close', 'saved', 'confirmed', 'fix', 'enroll'])

const uid = 'mcp-public-' + useId()
const NO_SUGGESTION = 'A subdomain of your own domain, like intellistock-mcp.<your domain>'
const CHECK_ICONS = {
  ok: { icon: 'check_circle', tone: 'text-gain', word: 'Done' },
  blocker: { icon: 'cancel', tone: 'text-loss', word: 'Blocker' },
  warning: { icon: 'error', tone: 'text-amber-400', word: 'Warning' },
  manual: { icon: 'radio_button_unchecked', tone: 'text-slate-500', word: 'Check yourself' },
}

const step = ref(PUBLIC_STEPS.some(s => s.key === props.initialStep) ? props.initialStep : 'address')
const index = computed(() => stepIndex(step.value))
const mode = computed(() => publicMode(props.settings))
const host = computed(() => addressHost(props.settings.public_base))

function close() {
  if (dialogBusy.value || confirmBusy.value) return
  emit('close')
}

function go(key) {
  refusal.value = ''
  step.value = key
}

function back() {
  if (index.value > 0) go(PUBLIC_STEPS[index.value - 1].key)
}

// ── 1 Address ────────────────────────────────────────────────────────────────
const address = ref(initialPublicAddress(props.settings))
const addressTouched = ref(false)
const addressInput = ref(null)
const addressIssue = computed(() => publicAddressIssue(address.value))
// A format problem shows as soon as there is text; "required" only after the field is left.
const showAddressIssue = computed(() => !!addressIssue.value && (addressTouched.value || !!address.value.trim()))
const suggestion = computed(() => suggestedPublicBase(typeof window === 'undefined' ? '' : window.location.hostname))
const draftHostname = computed(() => (addressIssue.value ? '' : addressHostname(address.value.trim())))
const isNewAddress = computed(() => !addressIssue.value && addressIsNew(address.value, props.settings))

function useSuggestion() {
  address.value = suggestion.value
  addressTouched.value = true
}

function nextFromAddress() {
  addressTouched.value = true
  if (!addressIssue.value) go('proxy')
}

// ── 2 Proxy ──────────────────────────────────────────────────────────────────
const guidesBody = ref(null)
const guidesFor = ref(null)          // the address the guides were read for
const guidesLoading = ref(false)
const guidesFailure = ref(null)
const guides = computed(() => guideList(guidesBody.value))
const guideKey = ref('')
const guide = computed(() => guides.value.find(g => g.key === guideKey.value) || null)
const guideSteps = computed(() => setupSteps(guide.value))
const guideNotes = computed(() => (Array.isArray(guide.value?.notes) ? guide.value.notes.filter(n => String(n ?? '').trim()).map(String) : []))
let guidesRun = 0

// The fields start from the saved values; a guide fills them in until they are edited.
const saved = exposureOf(props.settings)
const savedProxies = Array.isArray(saved.trusted_proxies) ? saved.trusted_proxies.map(String) : []
const proxies = ref(savedProxies.join(', '))
const header = ref(CLIENT_IP_HEADERS.includes(saved.client_ip_header) ? saved.client_ip_header : CLIENT_IP_HEADERS[0])
const proxiesEdited = ref(false)
const headerEdited = ref(false)
const proxiesTouched = ref(false)
const keepSaved = savedProxies.length > 0 && CLIENT_IP_HEADERS.includes(saved.client_ip_header)
const proxiesIssue = computed(() => trustedProxiesIssue(proxies.value))
const showProxiesIssue = computed(() => !!proxiesIssue.value && (proxiesTouched.value || !!proxies.value.trim()))
const funnel = computed(() => funnelWarning(guideKey.value, address.value.trim()))

function fillFrom(g) {
  if (!g) return
  if (!proxiesEdited.value && Array.isArray(g.trusted_proxies)) proxies.value = g.trusted_proxies.map(String).join(', ')
  if (!headerEdited.value && CLIENT_IP_HEADERS.includes(g.client_ip_header)) header.value = g.client_ip_header
}

function pickGuide(key) {
  guideKey.value = key
  fillFrom(guide.value)
}

async function loadGuides(force = false) {
  const base = address.value.trim()
  if (addressIssue.value) return
  if (!force && guidesFor.value === base && (guidesBody.value || guidesLoading.value)) return
  const run = ++guidesRun
  guidesFor.value = base
  guidesLoading.value = true
  guidesFailure.value = null
  const res = await getProxyGuides(base)
  if (run !== guidesRun) return
  guidesLoading.value = false
  if (res.ok && res.body) {
    const first = !guidesBody.value
    guidesBody.value = res.body
    if (!guides.value.some(g => g.key === guideKey.value)) {
      guideKey.value = initialGuideKey(props.settings, guides.value, base)
      if (!(first && keepSaved)) fillFrom(guide.value)
    }
  } else {
    guidesFailure.value = res.status === 404
      ? { message: "This server can't list proxy guides yet. Fill in the two fields below", errors: [], password: '' }
      : apiFailure(res, "Couldn't load the proxy guides")
  }
}

watch(step, s => { if (s === 'proxy') loadGuides() }, { immediate: true })

const proxyForm = computed(() => ({
  public_base: address.value,
  trusted_proxies: proxies.value,
  client_ip_header: header.value,
  exposure: guide.value?.exposure,
}))
const canSaveProxy = computed(() => !addressIssue.value && !proxiesIssue.value && !dialogBusy.value)

// ── Password step (saving) ───────────────────────────────────────────────────
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)

function saveProxy() {
  proxiesTouched.value = true
  if (!canSaveProxy.value) return
  const changes = proxySaveChanges(props.settings, proxyForm.value)
  if (!Object.keys(changes).length) {
    go('readiness')
    return
  }
  dialogFailure.value = null
  dialog.value = proxySaveDialog(changes)
}

function closeDialog() {
  if (dialogBusy.value) return
  dialog.value = null
  dialogFailure.value = null
}

async function submitProxy(password) {
  if (!dialog.value || dialogBusy.value) return
  // Worked out now, against the latest read (a conflict re-reads it).
  const changes = proxySaveChanges(props.settings, proxyForm.value)
  if (!Object.keys(changes).length) {
    dialog.value = null
    go('readiness')
    return
  }
  dialogBusy.value = true
  dialogFailure.value = null
  const res = await putMcpSettings({ ...changes, password })
  dialogBusy.value = false
  if (res.ok && res.body) {
    dialog.value = null
    proxiesEdited.value = false
    headerEdited.value = false
    emit('saved', res.body)
    go('readiness')
  } else {
    dialogFailure.value = apiFailure(res, "Couldn't save")
    if (isConflict(res)) props.reload()
  }
}

// ── 3 Readiness ──────────────────────────────────────────────────────────────
const readiness = computed(() => props.settings.public_readiness || {})
const isPrivate = computed(() => readiness.value.exposure === 'private' || mode.value === 'private')
const ready = computed(() => !isPrivate.value && readiness.value.ready === true)
const summary = computed(() => readinessSummary(readiness.value))
const groups = computed(() => readinessGroups(readiness.value))
const recheckBusy = ref(false)
const checking = computed(() => recheckBusy.value || props.polling)
const refusal = ref('')

async function recheck() {
  if (recheckBusy.value) return
  recheckBusy.value = true
  try {
    await props.reload()
  } finally {
    recheckBusy.value = false
  }
}

function goFix(target) {
  if (!target) return
  if (target.step) go(target.step)
  else emit('fix', target)
}

// ── 4 Confirm ────────────────────────────────────────────────────────────────
const summaryItems = computed(() => confirmSummary(props.settings))
const warnings = computed(() => warningsToRead(readiness.value))
const live = computed(() => mode.value === 'live')
const password = ref('')
const passwordInput = ref(null)
const confirmBusy = ref(false)
const confirmFailure = ref(null)

async function confirm() {
  if (confirmBusy.value || !password.value) return
  const value = password.value
  password.value = ''
  confirmBusy.value = true
  confirmFailure.value = null
  const res = await confirmPublicExposure(value)
  confirmBusy.value = false
  if (res.ok && res.body) {
    emit('confirmed', res.body)
    return
  }
  const refused = confirmRefusal(res)
  if (refused) {
    go('readiness')
    refusal.value = refused.detail
    props.reload()
    return
  }
  confirmFailure.value = apiFailure(res, "Couldn't allow public sign-in")
  if (isConflict(res)) props.reload()
  await nextTick()
  passwordInput.value?.focus()
}

watch(step, async s => {
  confirmFailure.value = null
  await nextTick()
  if (s === 'address') addressInput.value?.focus()
  else if (s === 'confirm') passwordInput.value?.focus()
})

onMounted(async () => {
  await nextTick()
  if (step.value === 'address') addressInput.value?.focus()
})
</script>

