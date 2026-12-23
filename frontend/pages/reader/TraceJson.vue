<script setup>
import { computed, onBeforeUnmount, ref } from 'vue';

const props = defineProps({
  value: { required: true },
  label: { type: String, required: true },
  codeId: String,
  expanded: Boolean,
  plain: Boolean,
});
const code = ref(null);
const status = ref('');
let resetStatus;
const source = computed(() => props.plain ? String(props.value) : JSON.stringify(props.value, null, 2) ?? '');
const tokens = computed(() => {
  const text = source.value;
  if (props.plain) return [{ text }];
  const parts = [];
  let end = 0;
  for (const match of text.matchAll(/"(?:\\.|[^"\\])*"|(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)|\b(?:true|false|null)\b/gi)) {
    const [value, number] = match;
    if (match.index > end) parts.push({ text: text.slice(end, match.index) });
    end = match.index + value.length;
    const kind = value.startsWith('"') ? (text[end] === ':' ? 'key' : 'string') : number ? 'number' : 'literal';
    parts.push({ text: value, kind });
  }
  if (end < text.length) parts.push({ text: text.slice(end) });
  return parts;
});

async function copyJson() {
  clearTimeout(resetStatus);
  status.value = '';
  try {
    await navigator.clipboard.writeText(source.value);
    status.value = '已复制';
    resetStatus = setTimeout(() => { status.value = ''; }, 2200);
  } catch {
    const selection = window.getSelection();
    if (selection && code.value) {
      const range = document.createRange();
      range.selectNodeContents(code.value);
      selection.removeAllRanges();
      selection.addRange(range);
      status.value = '无法访问剪贴板，请手动复制选中的 JSON。';
    } else {
      status.value = '无法访问剪贴板，请手动选择并复制内容。';
    }
  }
}

onBeforeUnmount(() => clearTimeout(resetStatus));
</script>

<template>
  <div class="trace-json-view" :class="{ 'trace-full-json': expanded }" role="group" :aria-label="label">
    <div class="trace-json-actions">
      <span class="trace-json-status" role="status">{{ status }}</span>
      <button type="button" class="trace-json-copy" @click="copyJson">{{ plain ? '复制原文' : '复制 JSON' }}</button>
    </div>
    <pre :id="codeId" ref="code" class="trace-json" tabindex="0"><code><template
      v-for="(token, index) in tokens" :key="index"><span v-if="token.kind" :class="'json-' + token.kind">{{ token.text }}</span><template
      v-else>{{ token.text }}</template></template></code></pre>
  </div>
</template>
