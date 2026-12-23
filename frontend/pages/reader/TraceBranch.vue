<script setup>
import { duration, elapsed, phases, states, title } from './trace-format.js';

defineProps({ branches: Array, byParent: Map, selected: String, now: Number, root: Boolean });
const emit = defineEmits(['select']);
</script>

<template>
  <ul :class="root ? 'observation-roots' : 'observation-children'">
    <li v-for="span in branches" :key="span.span_id" class="trace-branch" :data-state="span.status">
      <span v-if="!root" class="trace-connector" aria-hidden="true"></span>
      <button type="button" class="observation-card" :data-phase="span.name" :data-state="span.status"
        :aria-pressed="span.span_id === selected" @click="emit('select', span.span_id)">
        <span class="trace-node-phase">{{ phases[span.name] || span.kind }}</span>
        <strong>{{ title(span) }}</strong>
        <span class="trace-node-state">{{ states[span.status] || span.status }} · {{ elapsed(duration(span, now)) }}</span>
      </button>
      <TraceBranch v-if="byParent.has(span.span_id)" :branches="byParent.get(span.span_id)"
        :by-parent="byParent" :selected="selected" :now="now" @select="emit('select', $event)" />
    </li>
  </ul>
</template>
