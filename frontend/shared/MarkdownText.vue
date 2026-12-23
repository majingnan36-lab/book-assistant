<script setup>
import { computed } from 'vue';
import { renderMarkdown } from './reply-markdown.js';

const props = defineProps({ text: { type: String, default: '' } });
const rendered = computed(() => renderMarkdown(props.text || ''));
</script>

<template>
  <div :class="rendered.className" v-html="rendered.innerHTML"></div>
</template>
