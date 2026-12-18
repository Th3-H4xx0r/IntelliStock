<script setup>
// A small label pill: green or red only for a result or an edge, otherwise neutral.
import { chipClass } from '../../utils/tennis.js'

defineProps({
  label: { type: String, required: true },
  tone: { type: String, default: 'neutral' },     // gain | loss | neutral
  dot: { type: String, default: '' },             // a ui-dot-* class, for a status
})
</script>

<template>
  <span :class="chipClass(tone)"><span v-if="dot" class="ui-dot" :class="dot" aria-hidden="true"></span>{{ label }}</span>
</template>
