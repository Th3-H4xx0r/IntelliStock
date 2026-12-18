<script setup>
// One figure in a stat card: the same label / value / note as the Kalshi account summary.
defineProps({
  label: { type: String, required: true },
  value: { type: String, required: true },
  sub: { type: String, default: '' },
  tone: { type: String, default: 'text-slate-100' },
})
</script>

<template>
  <div class="min-w-0">
    <p class="text-xs text-slate-500">{{ label }}</p>
    <p class="mt-1 text-xl font-medium tabular-nums leading-tight" :class="tone">{{ value }}</p>
    <p v-if="sub" class="mt-1 text-xs text-slate-500 leading-snug">{{ sub }}</p>
  </div>
</template>
