<!-- frontend/src/components/mcp/McpAppLogo.vue
     An app's mark on a small graphite tile: a bundled monochrome SVG from
     assets/mcp-logos (simple-icons, CC0; GitHub Copilot under MIT; sources and
     licences sit at the top of each file), or a monogram where no licensed mark
     exists. Nothing is fetched from the network. Decorative: the app's name is
     always written next to it. -->
<template>
  <span
    class="shrink-0 inline-flex items-center justify-center rounded-lg bg-raised border border-white/[0.06] text-slate-200"
    :class="size === 'lg' ? 'size-10' : 'size-8'"
    aria-hidden="true"
  >
    <span v-if="svg" class="mcp-logo" :class="size === 'lg' ? 'size-5' : 'size-4'" v-html="svg"></span>
    <span v-else class="font-medium tracking-tight" :class="size === 'lg' ? 'text-sm' : 'text-xs'">{{ letters }}</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'

// Bundled at build time; each file's leading comment (its licence) is dropped
// before it is placed inline, and the mark takes the text colour.
const FILES = import.meta.glob('../../assets/mcp-logos/*.svg', { query: '?raw', import: 'default', eager: true })
const MARKS = Object.fromEntries(Object.entries(FILES).map(([path, raw]) => {
  const key = path.split('/').pop().replace(/\.svg$/, '')
  const svg = String(raw)
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<title>[\s\S]*?<\/title>/, '')
    .replace('<svg ', '<svg fill="currentColor" focusable="false" ')
    .trim()
  return [key, svg]
}))

const props = defineProps({
  // A logo key from the server (e.g. "claudecode"); unknown or empty falls back to the monogram.
  logo: { type: String, default: '' },
  monogram: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: String, default: 'md' },
})

const svg = computed(() => (props.logo && MARKS[props.logo]) || '')
const letters = computed(() => {
  const m = String(props.monogram || '').trim()
  if (m) return m.slice(0, 2)
  const words = String(props.name || '?').trim().split(/\s+/)
  return (words.length > 1 ? words[0][0] + words[1][0] : words[0].slice(0, 2)).toUpperCase()
})
</script>

<style scoped>
.mcp-logo :deep(svg) { width: 100%; height: 100%; display: block; }
</style>
