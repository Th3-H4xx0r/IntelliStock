<!-- frontend/src/components/mcp/McpSheet.vue
     A sheet for one thing on the MCP server page: an app's setup steps, a
     connected app's details, the sessions, lockouts or approval devices. Full
     screen on a phone, a centred panel from sm up, as TradeTicket does.
     Escape or a click outside closes it, and focus goes back to the control
     that opened it. -->
<template>
  <Teleport to="body">
    <div class="ui-overlay p-0 items-stretch sm:items-center sm:p-4" @click.self="close" @keydown.esc.stop="close">
      <div
        ref="panel"
        class="ui-modal h-full sm:h-auto sm:max-h-[88vh] rounded-none sm:rounded-2xl border-0 sm:border flex flex-col outline-none"
        :class="wide ? 'sm:max-w-xl' : 'sm:max-w-md'"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="uid + '-title'"
        tabindex="-1"
        style="outline: none"
      >
        <div class="ui-modal-head shrink-0 border-b border-white/[0.06] pb-5">
          <slot name="icon" />
          <div class="min-w-0 flex-1">
            <h2 :id="uid + '-title'" class="text-base font-medium text-slate-100 truncate">{{ title }}</h2>
            <p v-if="subtitle" class="text-sm text-slate-500 mt-0.5">{{ subtitle }}</p>
          </div>
          <button type="button" class="ui-icon-btn -mr-2 -mt-1 shrink-0" aria-label="Close" @click="close">
            <span class="material-symbols-outlined text-[20px]" aria-hidden="true">close</span>
          </button>
        </div>
        <div class="flex-1 min-h-0 overflow-y-auto px-6 py-5">
          <slot />
        </div>
        <div v-if="$slots.footer" class="ui-modal-foot shrink-0">
          <slot name="footer" />
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'

defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  wide: { type: Boolean, default: false },
})
const emit = defineEmits(['close'])

const uid = 'mcp-sheet-' + useId()
const panel = ref(null)
let opener = null

function close() {
  emit('close')
}

onMounted(async () => {
  opener = document.activeElement
  await nextTick()
  panel.value?.focus()
})

onBeforeUnmount(() => {
  if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus()
})
</script>
