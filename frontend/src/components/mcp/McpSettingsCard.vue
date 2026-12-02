<!-- frontend/src/components/mcp/McpSettingsCard.vue
     The "MCP (Jarvis)" settings row: an on/off switch and a one-line status;
     expanded, the MCP server's settings, its status, the clients that can sign
     in (McpClientsSection), enrollment links, sessions, lockouts, approval
     devices and recent commands. GET /mcp/settings
     fills it; PUT /mcp/settings saves it. Turning on, and changing the address,
     port, client id or hosts, asks for the password (McpPasswordDialog);
     turning off, the expiry and revoking sessions do not. An enrollment link is
     shown once and lives only in this component. Pure logic:
     utils/mcpSettings.js. Requests: composables/useMcpSettingsApi.js. -->
<template>
  <section aria-labelledby="mcp-row-title">
    <div class="ui-card overflow-hidden">
      <!-- The row: disclosure + switch -->
      <div class="flex items-center gap-3 pr-5">
        <button
          type="button"
          class="flex-1 min-w-0 min-h-14 pl-5 py-3 flex items-center gap-3 text-left transition-colors duration-150 ease-out hover:bg-white/[0.03] focus-visible:outline-none focus-visible:bg-white/[0.04]"
          :aria-expanded="open ? 'true' : 'false'"
          :aria-controls="uid + '-panel'"
          @click="open = !open"
        >
          <span class="min-w-0 flex-1">
            <span id="mcp-row-title" class="block text-sm text-slate-100">MCP (Jarvis)</span>
            <span class="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500 min-w-0">
              <span v-if="settings" class="ui-dot" :class="dot"></span>
              <span class="truncate">{{ rowLine }}</span>
            </span>
          </span>
          <span
            class="material-symbols-outlined text-slate-500 text-[18px] shrink-0 transition-transform duration-150 ease-out"
            :class="open ? 'rotate-180' : ''"
            aria-hidden="true"
          >expand_more</span>
        </button>
        <button
          type="button"
          role="switch"
          class="ui-switch disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/25"
          :aria-checked="enabled ? 'true' : 'false'"
          aria-label="MCP (Jarvis)"
          :disabled="!settings || busyToggle"
          @click="onToggle"
        ><span class="ui-switch-knob"></span></button>
      </div>

      <!-- Expanded -->
      <div v-if="open" :id="uid + '-panel'" class="border-t border-white/[0.06]">
        <div v-if="loading" class="p-5 space-y-3" aria-hidden="true">
          <div class="ui-skel h-3.5 w-32"></div>
          <div class="ui-skel h-24 w-full rounded-lg"></div>
        </div>

        <div v-else-if="loadFailure" class="px-5 py-4 flex items-center justify-between gap-4">
          <p class="text-sm text-slate-400 min-w-0">{{ failureText(loadFailure) }}</p>
          <button type="button" class="ui-btn shrink-0" @click="load()">Retry</button>
        </div>

        <template v-else-if="settings">
          <!-- Status -->
          <div class="px-5 py-5">
            <div class="flex items-center justify-between gap-3 mb-3">
              <h3 class="text-sm text-slate-200">Status</h3>
              <div class="flex items-center gap-2">
                <span v-if="polling" class="text-xs text-slate-500">Checking…</span>
                <button type="button" class="ui-icon-btn" title="Refresh" aria-label="Refresh MCP status" @click="refresh">
                  <span class="material-symbols-outlined text-[18px]">refresh</span>
                </button>
              </div>
            </div>
            <div v-if="notConfigured" class="mb-3 rounded-lg border border-loss/20 bg-loss/5 px-4 py-3 text-sm" role="alert">
              <p class="flex items-center gap-2 text-loss"><span class="ui-dot ui-dot-error"></span>{{ notConfigured.title }}</p>
              <ul v-if="notConfigured.problems.length" class="mt-1.5 pl-3.5 space-y-0.5 text-xs text-slate-400">
                <li v-for="(p, i) in notConfigured.problems" :key="i">{{ p }}</li>
              </ul>
            </div>
            <dl class="grid grid-cols-2 sm:grid-cols-3 gap-x-6 gap-y-3 rounded-lg border border-white/[0.06] bg-background-dark/60 px-4 py-3">
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">MCP</dt>
                <dd class="text-sm text-slate-200 mt-0.5">{{ enabled ? 'On' : 'Off' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">MCP server</dt>
                <dd class="text-sm mt-0.5" :class="st.mcp_reachable ? 'text-slate-200' : 'text-loss'">{{ st.mcp_reachable ? 'Reachable' : 'Not reachable' }}</dd>
                <dd class="text-xs text-slate-500 mt-0.5">{{ st.last_report_at ? 'Last report ' + ago(st.last_report_at, now) : 'No report yet' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">Settings</dt>
                <dd class="text-sm mt-0.5" :class="st.settings_applied === false ? 'text-amber-400' : 'text-slate-200'">{{ appliedText }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">Listener</dt>
                <dd class="text-sm mt-0.5" :class="st.listener_running ? 'text-slate-200' : 'text-loss'">{{ st.listener_running ? 'Running' : 'Not running' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">Enrolled users</dt>
                <dd class="text-sm text-slate-200 mt-0.5 tabular-nums">{{ st.enrolled_users ?? '—' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">Active sessions</dt>
                <dd class="text-sm text-slate-200 mt-0.5 tabular-nums">{{ st.active_sessions ?? '—' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">API schema</dt>
                <dd class="text-sm text-slate-200 mt-0.5 font-mono truncate">{{ shortHash(st.schema_hash) || '—' }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">MCP loaded schema</dt>
                <dd class="text-sm text-slate-200 mt-0.5 font-mono truncate">{{ shortHash(st.mcp_schema_hash) || '—' }}</dd>
                <dd v-if="schemaMatch !== null" class="text-xs mt-0.5" :class="schemaMatch ? 'text-slate-500' : 'text-amber-400'">{{ schemaMatch ? 'Matches the API' : 'Differs from the API' }}</dd>
              </div>
              <div v-if="st.kill_switch === true" class="min-w-0">
                <dt class="text-xs text-slate-500">Kill switch</dt>
                <dd class="text-sm text-loss mt-0.5">Set on the MCP server</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">Service token</dt>
                <dd class="text-sm mt-0.5" :class="secrets.service_token === 'missing' || !secrets.service_token ? 'text-loss' : 'text-slate-200'">{{ secretLabel(secrets.service_token) }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="text-xs text-slate-500">TOTP key</dt>
                <dd class="text-sm mt-0.5" :class="secrets.totp_enc_key === 'missing' || !secrets.totp_enc_key ? 'text-loss' : 'text-slate-200'">{{ secretLabel(secrets.totp_enc_key) }}</dd>
              </div>
              <div v-if="settings.updated_at" class="min-w-0">
                <dt class="text-xs text-slate-500">Last changed</dt>
                <dd class="text-sm text-slate-200 mt-0.5">{{ fmtWhen(settings.updated_at) }}</dd>
                <dd v-if="settings.updated_by" class="text-xs text-slate-500 mt-0.5 truncate">by {{ settings.updated_by }}</dd>
              </div>
            </dl>
          </div>

          <!-- Settings -->
          <form class="border-t border-white/[0.06]" novalidate @submit.prevent="save">
            <div class="px-5 pt-5">
              <h3 class="text-sm text-slate-200">Settings</h3>
            </div>
            <div class="p-5 grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-5">
              <div class="min-w-0">
                <label :for="uid + '-base'" class="ui-field-label">
                  Public address<span v-if="sourceLabel(sources.public_base)" class="text-slate-500"> · {{ sourceLabel(sources.public_base) }}</span>
                </label>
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
                <p v-else-if="keepsServerValue('public_base', draft, saved, sources)" class="ui-help">Empty keeps the server value</p>
                <p v-else class="ui-help">Passkey host (rp_id): <span class="text-slate-400 font-mono">{{ settings.rp_id || '—' }}</span></p>
                <button v-if="canUseServerValue('public_base', sources)" type="button" class="mt-1 text-xs text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200 disabled:opacity-40" :disabled="saving" @click="openServerValue('public_base')">Use server value</button>
              </div>

              <div class="min-w-0">
                <label :for="uid + '-port'" class="ui-field-label">
                  Jarvis callback port<span v-if="sourceLabel(sources.jarvis_callback_port)" class="text-slate-500"> · {{ sourceLabel(sources.jarvis_callback_port) }}</span>
                </label>
                <input
                  :id="uid + '-port'"
                  v-model="draft.jarvis_callback_port"
                  type="text"
                  inputmode="numeric"
                  autocomplete="off"
                  placeholder="8765"
                  class="ui-input tabular-nums"
                  :class="issues.jarvis_callback_port ? 'border-loss/50' : ''"
                  :aria-invalid="!!issues.jarvis_callback_port"
                  :disabled="saving"
                />
                <p v-if="issues.jarvis_callback_port" class="ui-help text-loss">{{ issues.jarvis_callback_port }}</p>
                <p v-else-if="keepsServerValue('jarvis_callback_port', draft, saved, sources)" class="ui-help">Empty keeps the server value</p>
                <p v-else class="ui-help truncate">Redirect URI: <span class="text-slate-400 font-mono">{{ settings.jarvis_redirect_uri || '—' }}</span></p>
                <button v-if="canUseServerValue('jarvis_callback_port', sources)" type="button" class="mt-1 text-xs text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200 disabled:opacity-40" :disabled="saving" @click="openServerValue('jarvis_callback_port')">Use server value</button>
              </div>

              <div class="min-w-0">
                <label :for="uid + '-client'" class="ui-field-label">
                  Client id<span v-if="sourceLabel(sources.jarvis_client_id)" class="text-slate-500"> · {{ sourceLabel(sources.jarvis_client_id) }}</span>
                </label>
                <input
                  :id="uid + '-client'"
                  v-model="draft.jarvis_client_id"
                  type="text"
                  autocomplete="off"
                  spellcheck="false"
                  placeholder="jarvis"
                  class="ui-input"
                  :class="issues.jarvis_client_id ? 'border-loss/50' : ''"
                  :aria-invalid="!!issues.jarvis_client_id"
                  :disabled="saving"
                />
                <p v-if="issues.jarvis_client_id" class="ui-help text-loss">{{ issues.jarvis_client_id }}</p>
                <p v-else-if="keepsServerValue('jarvis_client_id', draft, saved, sources)" class="ui-help">Empty keeps the server value</p>
                <p v-else class="ui-help">The client id Jarvis signs in with</p>
                <button v-if="canUseServerValue('jarvis_client_id', sources)" type="button" class="mt-1 text-xs text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200 disabled:opacity-40" :disabled="saving" @click="openServerValue('jarvis_client_id')">Use server value</button>
              </div>

              <div class="min-w-0">
                <label :for="uid + '-hosts'" class="ui-field-label">
                  Extra allowed hosts<span v-if="sourceLabel(sources.extra_allowed_hosts)" class="text-slate-500"> · {{ sourceLabel(sources.extra_allowed_hosts) }}</span>
                </label>
                <input
                  :id="uid + '-hosts'"
                  v-model="draft.extra_allowed_hosts"
                  type="text"
                  autocomplete="off"
                  spellcheck="false"
                  placeholder="server7:8443"
                  class="ui-input"
                  :class="issues.extra_allowed_hosts ? 'border-loss/50' : ''"
                  :aria-invalid="!!issues.extra_allowed_hosts"
                  :disabled="saving"
                />
                <p v-if="issues.extra_allowed_hosts" class="ui-help text-loss">{{ issues.extra_allowed_hosts }}</p>
                <p v-else-if="hostsWarning" class="ui-help text-amber-400" role="status">{{ hostsWarning }}</p>
                <p v-else class="ui-help">Comma-separated host or host:port</p>
                <button v-if="canUseServerValue('extra_allowed_hosts', sources)" type="button" class="mt-1 text-xs text-slate-400 underline decoration-white/20 underline-offset-2 hover:text-slate-200 disabled:opacity-40" :disabled="saving" @click="openServerValue('extra_allowed_hosts')">Use server value</button>
              </div>

              <div class="min-w-0">
                <label :for="uid + '-ttl'" class="ui-field-label">
                  Chatbot approval expiry (minutes)<span v-if="sourceLabel(sources.chatbot_approval_ttl_min)" class="text-slate-500"> · {{ sourceLabel(sources.chatbot_approval_ttl_min) }}</span>
                </label>
                <input
                  :id="uid + '-ttl'"
                  v-model="draft.chatbot_approval_ttl_min"
                  type="text"
                  inputmode="numeric"
                  autocomplete="off"
                  placeholder="Never"
                  class="ui-input tabular-nums"
                  :class="issues.chatbot_approval_ttl_min ? 'border-loss/50' : ''"
                  :aria-invalid="!!issues.chatbot_approval_ttl_min"
                  :disabled="saving"
                />
                <p v-if="issues.chatbot_approval_ttl_min" class="ui-help text-loss">{{ issues.chatbot_approval_ttl_min }}</p>
                <p v-else class="ui-help">Empty or 0 means never expire (the default). Up to {{ TTL_MAX_MIN }}</p>
              </div>
            </div>

            <div class="px-5 pb-5 space-y-1 text-xs text-slate-500">
              <p>Turning MCP on or off applies in a few seconds, with no redeploy.</p>
              <p>Changing the address, port, client id or hosts asks for your password and restarts the MCP server automatically (about 10 s).</p>
              <p>A new public address means enrolling again: passkeys are bound to the host name.</p>
            </div>

            <div class="px-5 py-4 border-t border-white/[0.06] flex flex-wrap items-center justify-end gap-3">
              <div v-if="saveFailure" class="mr-auto text-sm text-loss min-w-0" role="alert">
                <ul v-if="saveFailure.errors.length > 1" class="list-disc pl-5 space-y-1">
                  <li v-for="(e, i) in saveFailure.errors" :key="i">{{ e }}</li>
                </ul>
                <p v-else>{{ failureText(saveFailure) }}</p>
              </div>
              <p v-else-if="saveMessage" class="mr-auto text-sm text-gain" role="status">{{ saveMessage }}</p>
              <button type="button" class="ui-btn-ghost" :disabled="saving || !edited" @click="reset">Reset</button>
              <button type="submit" class="ui-btn-primary" :disabled="saving || !dirty || invalid">
                <span v-if="saving" class="material-symbols-outlined text-[16px] animate-spin" aria-hidden="true">progress_activity</span>
                {{ saving ? 'Saving…' : 'Save' }}
              </button>
            </div>
          </form>

          <!-- Clients -->
          <McpClientsSection
            :settings="settings"
            :now="now"
            @changed="onClientsChanged"
            @reload="load({ quiet: true })"
            @confirm="askConfirm"
          />

          <!-- Enrollment -->
          <div class="border-t border-white/[0.06] px-5 py-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div class="min-w-0">
              <h3 class="text-sm text-slate-200">Enrollment</h3>
              <p class="text-xs text-slate-500 mt-0.5">
                {{ canEnroll ? 'A single-use link that sets up Jarvis sign-in for a user. Valid for 10 minutes' : 'Turn MCP on and set a public address first' }}
              </p>
            </div>
            <button type="button" class="ui-btn shrink-0" :disabled="!canEnroll" @click="openEnroll">Create enrollment link</button>
          </div>

          <!-- Sessions -->
          <div class="border-t border-white/[0.06] px-5 py-5">
            <div class="flex items-center justify-between gap-3 mb-3">
              <div class="min-w-0">
                <h3 class="text-sm text-slate-200">Sessions</h3>
                <p class="text-xs text-slate-500 mt-0.5">Apps signed in now</p>
              </div>
              <button v-if="sessions.length" type="button" class="ui-btn text-loss shrink-0" @click="askRevokeAll">Revoke all sessions</button>
            </div>
            <p v-if="!sessions.length" class="text-sm text-slate-500">No active sessions</p>
            <ul v-else class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.06]">
              <li v-for="s in sessions" :key="s.id" class="px-4 py-2.5 flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm text-slate-100 truncate">
                    {{ s.username || 'Unknown user' }}<span class="text-slate-500"> · {{ sessionClientName(s) }}</span>
                  </p>
                  <p class="text-xs text-slate-500 mt-0.5">
                    <span class="font-mono">{{ String(s.id || '').slice(0, 8) }}</span>
                    · started {{ fmtWhen(s.created_at) }}
                    · {{ s.last_used_at ? 'used ' + ago(s.last_used_at, now) : 'not used yet' }}
                    · expires {{ fmtWhen(s.expires_at) }}
                  </p>
                </div>
                <button type="button" class="ui-btn text-loss shrink-0" @click="askRevoke(s)">Revoke</button>
              </li>
            </ul>
          </div>

          <!-- Lockouts -->
          <div class="border-t border-white/[0.06] px-5 py-5">
            <div class="flex items-center justify-between gap-3 mb-3">
              <div class="min-w-0">
                <h3 class="text-sm text-slate-200">Lockouts</h3>
                <p class="text-xs text-slate-500 mt-0.5">Sign-in paused after too many failed attempts</p>
              </div>
              <button v-if="lockouts.length" type="button" class="ui-btn shrink-0" @click="openClear(null)">Clear all</button>
            </div>
            <p v-if="!lockouts.length" class="text-sm text-slate-500">No lockouts</p>
            <ul v-else class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.06]">
              <li v-for="(l, i) in lockouts" :key="(l.scope || '') + ':' + (l.username || '') + ':' + i" class="px-4 py-2.5 flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm text-slate-100 truncate">{{ lockoutLabel(l) }}</p>
                  <p class="text-xs text-slate-500 mt-0.5">Until {{ fmtWhen(l.until) || '—' }}</p>
                </div>
                <button type="button" class="ui-btn shrink-0" @click="openClear(l)">Clear</button>
              </li>
            </ul>
          </div>

          <!-- Approval devices -->
          <div class="border-t border-white/[0.06] px-5 py-5">
            <div class="mb-3">
              <h3 class="text-sm text-slate-200">Approval devices</h3>
              <p class="text-xs text-slate-500 mt-0.5">Phones that approve Jarvis's requests</p>
            </div>
            <div v-if="devicesLoading && !devices.length" class="ui-skel h-12 w-full rounded-lg" aria-hidden="true"></div>
            <p v-else-if="devicesFailure" class="text-sm text-loss">{{ failureText(devicesFailure) }}</p>
            <p v-else-if="!devices.length" class="text-sm text-slate-500">None yet. Register an iPhone in the iOS app</p>
            <ul v-else class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.06]">
              <li v-for="d in devices" :key="d.device_id" class="px-4 py-2.5 flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm text-slate-100 truncate">{{ d.name || 'Unnamed device' }}</p>
                  <p class="text-xs text-slate-500 mt-0.5 truncate">Added {{ fmtWhen(d.created_at) || '—' }} · {{ deviceState(d, now) }}</p>
                </div>
                <button type="button" class="ui-btn text-loss shrink-0" @click="askRemoveDevice(d)">Remove</button>
              </li>
            </ul>
          </div>

          <!-- Recent commands -->
          <div class="border-t border-white/[0.06] px-5 py-5">
            <div class="mb-3">
              <h3 class="text-sm text-slate-200">Recent commands</h3>
              <p class="text-xs text-slate-500 mt-0.5">Actions sent to the MCP server, newest first</p>
            </div>
            <p v-if="!commands.length" class="text-sm text-slate-500">No commands yet</p>
            <ul v-else class="rounded-lg border border-white/[0.06] divide-y divide-white/[0.06]">
              <li v-for="c in commands" :key="c.id" class="px-4 py-2.5 flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm text-slate-100 truncate">{{ c.summary || c.kind }}</p>
                  <p v-if="c.result" class="text-xs text-slate-500 mt-0.5 truncate">{{ c.result }}</p>
                </div>
                <div class="shrink-0 text-right">
                  <p class="flex items-center justify-end gap-1.5 text-sm text-slate-300">
                    <span class="ui-dot" :class="commandDot(c.status)"></span>{{ commandStatusLabel(c.status, enabled) }}
                  </p>
                  <p class="text-xs text-slate-500 mt-0.5 tabular-nums">{{ fmtWhen(c.done_at || c.created_at) }}</p>
                </div>
              </li>
            </ul>
          </div>
        </template>
      </div>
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
      <template v-if="dialog.kind === 'enable' && dialog.needAddress">
        <div>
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
          <p v-else class="ui-help">The https address Jarvis reaches this server on</p>
        </div>
        <div>
          <label :for="uid + '-en-port'" class="ui-field-label">Jarvis callback port</label>
          <input
            :id="uid + '-en-port'"
            v-model="enableForm.jarvis_callback_port"
            type="text"
            inputmode="numeric"
            autocomplete="off"
            placeholder="8765"
            class="ui-input tabular-nums"
            :class="showEnableIssue('jarvis_callback_port') ? 'border-loss/50' : ''"
            :disabled="dialogBusy"
            @blur="enableForm.touched = true"
          />
          <p v-if="showEnableIssue('jarvis_callback_port')" class="ui-help text-loss">{{ enableFormIssues.jarvis_callback_port }}</p>
        </div>
      </template>

      <div v-else-if="dialog.kind === 'enroll'">
        <label :for="uid + '-en-user'" class="ui-field-label">Username</label>
        <input
          :id="uid + '-en-user'"
          v-model="enrollUsername"
          type="text"
          autocomplete="off"
          spellcheck="false"
          class="ui-input"
          :disabled="dialogBusy"
        />
      </div>
    </McpPasswordDialog>

    <!-- Enrollment link: shown once -->
    <div
      v-if="enrolled"
      class="ui-overlay"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="uid + '-link-title'"
      @keydown.esc="closeLink"
    >
      <div class="ui-modal max-w-lg">
        <div class="ui-modal-head">
          <div class="min-w-0">
            <h2 :id="uid + '-link-title'" class="text-base font-medium text-slate-100">Enrollment link for {{ enrolled.username }}</h2>
            <p class="text-sm text-slate-500 mt-1">
              Single use. Expires {{ fmtWhen(enrolled.expires_at) || 'in 10 minutes' }}. It won't be shown again
            </p>
          </div>
        </div>
        <div class="ui-modal-body">
          <div class="flex items-start gap-2 rounded-lg border border-white/[0.08] bg-background-dark px-3 py-2">
            <code class="flex-1 min-w-0 py-1.5 text-xs text-slate-200 font-mono break-all select-all">{{ enrolled.link }}</code>
            <button
              ref="copyBtn"
              type="button"
              class="ui-icon-btn shrink-0"
              :title="copied ? 'Copied' : 'Copy link'"
              :aria-label="copied ? 'Copied' : 'Copy link'"
              @click="copyLink"
            >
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
    <div
      v-if="confirmBox"
      class="ui-overlay"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="uid + '-confirm-title'"
      @keydown.esc="closeConfirm"
    >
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
          <button
            ref="confirmBtn"
            type="button"
            :class="confirmBox.destructive ? 'ui-btn text-loss' : 'ui-btn'"
            :disabled="confirmBusy"
            @click="runConfirm"
          >{{ confirmBusy ? 'Working…' : confirmBox.actionLabel }}</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { getUser } from '../../utils/auth.js'
import {
  createEnrollmentLink, clearMcpLockouts, getMcpSettings, listApprovalDevices, putMcpSettings,
  removeApprovalDevice, revokeMcpSessions,
} from '../../composables/useMcpSettingsApi.js'
import {
  POLL_INTERVAL_MS, TTL_MAX_MIN, ago, canUseServerValue, configWarning, draftEdited, hostsRemovalWarning, isConflict,
  keepsServerValue, useServerValueBody, apiFailure, clearLockoutBody, commandDot, commandStatusLabel, deviceState,
  disableBody, enableBody, enableIssues, enableNeedsAddress, failureText, fmtWhen, hasIssues, hashesMatch,
  isPasswordRequired, lockoutLabel, needsPassword, needsReenroll, pollFinished, restartsServer, secretLabel, settingsChanges, settingsDirty,
  sessionClientName, settingsDraft, settingsIssues, shortHash, sourceLabel, statusDot, statusLine, withCommand,
} from '../../utils/mcpSettings.js'
import McpClientsSection from './McpClientsSection.vue'
import McpPasswordDialog from './McpPasswordDialog.vue'

const uid = 'mcp-' + useId()

// ── Settings ─────────────────────────────────────────────────────────────────
const settings = ref(null)          // the last GET /mcp/settings body
const loading = ref(true)
const loadFailure = ref(null)
const open = ref(false)
const now = ref(Date.now())

const saved = ref(null)             // the draft of the last read
const draft = ref(settingsDraft(null))
const saving = ref(false)
const saveFailure = ref(null)
const saveMessage = ref('')

const enabled = computed(() => !!settings.value?.enabled)
const st = computed(() => settings.value?.status || {})
const sources = computed(() => settings.value?.sources || {})
const secrets = computed(() => settings.value?.secrets || {})
const sessions = computed(() => (Array.isArray(st.value.sessions) ? st.value.sessions : []))
const lockouts = computed(() => (Array.isArray(st.value.lockouts) ? st.value.lockouts : []))
const commands = computed(() => (Array.isArray(settings.value?.commands) ? settings.value.commands : []))
const schemaMatch = computed(() => hashesMatch(st.value))
const notConfigured = computed(() => configWarning(st.value))
const dot = computed(() => statusDot(settings.value))
const canEnroll = computed(() => enabled.value && !!settings.value?.public_base)

const rowLine = computed(() => {
  if (settings.value) return statusLine(settings.value)
  if (loading.value) return 'Loading…'
  return failureText(loadFailure.value)
})

const appliedText = computed(() => {
  if (st.value.settings_applied === true) return 'Applied'
  if (st.value.settings_applied === false) return 'Restarting to apply'
  return 'Unknown'
})

const issues = computed(() => settingsIssues(draft.value))
const invalid = computed(() => hasIssues(issues.value))
const dirty = computed(() => settingsDirty(draft.value, saved.value, sources.value))
const edited = computed(() => draftEdited(draft.value, saved.value))
const hostsWarning = computed(() => hostsRemovalWarning(draft.value, saved.value, sources.value))

function apply(body, { keepDraft = false } = {}) {
  settings.value = body
  const next = settingsDraft(body)
  const wasEdited = draftEdited(draft.value, saved.value)
  saved.value = next
  if (!keepDraft || !wasEdited) draft.value = { ...next }
  now.value = Date.now()
}

async function load({ quiet = false } = {}) {
  if (!quiet) {
    loading.value = true
    loadFailure.value = null
  }
  const res = await getMcpSettings()
  if (res.ok && res.body) {
    apply(res.body, { keepDraft: quiet })
    loadFailure.value = null
  } else if (!quiet) {
    loadFailure.value = apiFailure(res, "Couldn't load MCP settings")
  } else if (res.status === 401) {
    stopPolling()
  }
  loading.value = false
  return res
}

function reset() {
  if (saved.value) draft.value = { ...saved.value }
  saveFailure.value = null
  saveMessage.value = ''
}

function savedMessage(changes) {
  if (!restartsServer(changes)) return 'Saved'
  const parts = ['Saved. The MCP server restarts to apply (about 10 s)']
  if (needsReenroll(changes)) parts.push('Enroll again: passkeys are bound to the host name')
  return parts.join('. ')
}

function saveNotes(changes) {
  const notes = ['Saving restarts the MCP server (about 10 s).']
  if (needsReenroll(changes)) notes.push('A new public address means enrolling again.')
  if (hostsWarning.value && Object.prototype.hasOwnProperty.call(changes, 'extra_allowed_hosts')) notes.push(hostsWarning.value + '.')
  return notes.join(' ')
}

async function save() {
  if (saving.value || invalid.value || !dirty.value) return
  saveFailure.value = null
  saveMessage.value = ''
  const changes = settingsChanges(draft.value, saved.value, sources.value)
  if (needsPassword(changes)) {
    openDialog({ kind: 'save', title: 'Save MCP settings', description: saveNotes(changes), submitLabel: 'Save', busyLabel: 'Saving…' })
    return
  }
  saving.value = true
  const res = await putMcpSettings(changes)
  saving.value = false
  if (res.ok && res.body) {
    apply(res.body)
    saveMessage.value = savedMessage(changes)
  } else if (isPasswordRequired(res)) {
    // The server wants the password after all: ask, and send the same changes.
    openDialog({ kind: 'save', title: 'Save MCP settings', description: 'Enter your password to save', submitLabel: 'Save', busyLabel: 'Saving…' })
  } else {
    saveFailure.value = apiFailure(res, "Couldn't save")
    // Changed elsewhere since this page read it: show the server's values.
    if (isConflict(res)) load({ quiet: true })
  }
}

const FIELD_NAMES = {
  public_base: 'public address', jarvis_callback_port: 'callback port',
  jarvis_client_id: 'client id', extra_allowed_hosts: 'extra hosts',
}

// "Use server value": clear the app's value for one field (null), so the
// server's environment value or default applies. Needs the password.
function openServerValue(field) {
  const notes = ['Clears the ' + FIELD_NAMES[field] + " set here, so the server's own value applies. The MCP server restarts (about 10 s)."]
  if (field === 'public_base') notes.push('A new public address means enrolling again.')
  saveFailure.value = null
  saveMessage.value = ''
  openDialog({ kind: 'server-value', field, title: 'Use the server value', description: notes.join(' '), submitLabel: 'Use server value', busyLabel: 'Saving…' })
}

// "Saved" stays until the next edit.
watch(edited, e => { if (e) saveMessage.value = '' })

// ── Re-reading after an action ───────────────────────────────────────────────
const polling = ref(false)
let pollTimer = null
let pollRun = 0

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

// A client change answers with the whole settings view. Unsaved edits in the
// settings form stay; the status is re-read while the MCP server picks it up.
function onClientsChanged(body) {
  apply(body, { keepDraft: true })
  startPolling({ applied: true })
}

// ── Approval devices ─────────────────────────────────────────────────────────
const devices = ref([])
const devicesLoading = ref(false)
const devicesLoaded = ref(false)
const devicesFailure = ref(null)

async function loadDevices() {
  devicesLoading.value = true
  const res = await listApprovalDevices()
  devicesLoading.value = false
  devicesLoaded.value = true
  if (res.ok) {
    devices.value = Array.isArray(res.body?.devices) ? res.body.devices.filter(d => d?.device_id) : []
    devicesFailure.value = null
  } else {
    devicesFailure.value = apiFailure(res, "Couldn't load approval devices")
  }
}

watch(open, o => { if (o && !devicesLoaded.value && !devicesLoading.value) loadDevices() })

// ── Password dialog ──────────────────────────────────────────────────────────
// { kind: 'enable' | 'save' | 'enroll' | 'clear', title, description, submitLabel, busyLabel, ... }
const dialog = ref(null)
const dialogBusy = ref(false)
const dialogFailure = ref(null)
const enableForm = ref({ public_base: '', jarvis_callback_port: '', touched: false })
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
    if (res.ok && res.body) {
      apply(res.body, { keepDraft: true })
      startPolling({ applied: true })
    }
  } else if (d.kind === 'save') {
    // Worked out now, against the latest read (a conflict re-reads it).
    const changes = settingsChanges(draft.value, saved.value, sources.value)
    if (!Object.keys(changes).length) {
      dialogBusy.value = false
      dialog.value = null
      return
    }
    res = await putMcpSettings({ ...changes, password })
    if (res.ok && res.body) {
      apply(res.body)
      saveMessage.value = savedMessage(changes)
      startPolling({ applied: true })
    }
  } else if (d.kind === 'server-value') {
    res = await putMcpSettings(useServerValueBody(d.field, password))
    if (res.ok && res.body) {
      apply(res.body, { keepDraft: true })
      draft.value = { ...draft.value, [d.field]: saved.value[d.field] }
      saveMessage.value = savedMessage({ [d.field]: null })
      startPolling({ applied: true })
    }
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
  // Prefilled from what the form holds now, saved or not.
  enableForm.value = {
    public_base: draft.value.public_base,
    jarvis_callback_port: draft.value.jarvis_callback_port,
    touched: false,
  }
  openDialog({
    kind: 'enable',
    needAddress,
    title: 'Turn on MCP',
    description: needAddress
      ? 'Jarvis needs a public address and a callback port. MCP comes on within a few seconds'
      : 'Jarvis can connect within a few seconds. No redeploy',
    submitLabel: 'Turn on',
    busyLabel: 'Turning on…',
  })
}

function openEnroll() {
  enrollUsername.value = getUser()?.username || ''
  openDialog({
    kind: 'enroll',
    title: 'Create enrollment link',
    description: 'A single-use link that sets up Jarvis sign-in for this user. Valid for 10 minutes',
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
  const problem = await confirmBox.value.run()
  confirmBusy.value = false
  if (problem) confirmError.value = problem
  else confirmBox.value = null
}

function afterCommand(command) {
  if (command?.id) {
    settings.value = withCommand(settings.value, command)
    startPolling({ commandId: command.id })
  } else {
    startPolling({ applied: true })
  }
}

// ── On / off ─────────────────────────────────────────────────────────────────
const busyToggle = computed(() => dialogBusy.value || confirmBusy.value)

function onToggle() {
  if (!settings.value || busyToggle.value) return
  if (enabled.value) {
    askConfirm({
      title: 'Turn off MCP?',
      body: 'Every app loses access within a few seconds. Turning it back on needs your password',
      actionLabel: 'Turn off',
      destructive: true,
      run: async () => {
        const res = await putMcpSettings(disableBody())
        if (!res.ok || !res.body) {
          if (isConflict(res)) load({ quiet: true })
          return failureText(apiFailure(res, "Couldn't turn MCP off"))
        }
        apply(res.body, { keepDraft: true })
        startPolling({ applied: true })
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
    title: 'Revoke this session?',
    body: (session.username || 'Unknown user') + ' · ' + sessionClientName(session) + '. It has to sign in again',
    actionLabel: 'Revoke',
    destructive: true,
    run: async () => {
      const res = await revokeMcpSessions({ session_id: session.id })
      if (!res.ok) return failureText(apiFailure(res, "Couldn't revoke the session"))
      afterCommand(res.body?.command)
      return ''
    },
  })
}

function askRevokeAll() {
  askConfirm({
    title: 'Revoke all sessions?',
    body: 'Every MCP session ends. Every app has to sign in again',
    actionLabel: 'Revoke all',
    destructive: true,
    run: async () => {
      const res = await revokeMcpSessions({ all: true })
      if (!res.ok) return failureText(apiFailure(res, "Couldn't revoke the sessions"))
      afterCommand(res.body?.command)
      return ''
    },
  })
}

function askRemoveDevice(device) {
  askConfirm({
    title: 'Remove ' + (device.name || 'this device') + '?',
    body: "It can no longer approve Jarvis's requests",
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
// The status is re-read every 30 s while the page is visible, so "last
// report 12 s ago" and "reachable" never describe an old read.
const REFRESH_MS = 30000
let clock = null
let lastRead = 0

onMounted(() => {
  load().then(() => { lastRead = Date.now() })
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
