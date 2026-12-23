<script setup>
import { computed, onMounted, ref } from 'vue';

const props = defineProps({ call: { type: Object, required: true }, format: { type: Function, required: true } });
const emit = defineEmits(['close']);
const dialog = ref(null);
const available = fields => fields.filter(([, value]) => value != null && value !== '' && value !== '-');
const meta = computed(() => available([
  ['来源', props.call.sourceLabel], ['阶段', props.call.phaseLabel], ['开始时间', props.call.startedLabel],
]));
const timings = computed(() => [
  { key: 'headers', label: '响应头耗时', value: props.call.time_to_headers_ms },
  { key: 'first', label: '首段正文耗时', value: props.call.first_text_ms },
  { key: 'total', label: '总耗时', value: props.call.duration_ms },
].filter(item => item.value != null));
const milestones = computed(() => {
  const total = props.call.duration_ms;
  if (!(total > 0)) return [];
  return timings.value.filter(item => item.value <= total).map(item => ({ ...item, position: item.value / total * 100 }));
});
const transport = computed(() => available([
  ['HTTP 状态码', props.call.upstream_status], ['尝试序号', props.call.attempt],
]));
const callNotes = computed(() => available([
  ['上游业务码', props.call.upstream_code], ['格式修复', props.call.repair ? '是' : null],
]));
const tokens = computed(() => [
  { kind: 'input', label: '输入 Token', value: props.call.prompt_tokens },
  { kind: 'output', label: '输出 Token', value: props.call.completion_tokens },
].filter(item => item.value != null));
const inputTokenPercent = computed(() => {
  const { prompt_tokens: input, completion_tokens: output } = props.call;
  return input != null && output != null && input + output > 0 ? 100 * input / (input + output) : null;
});
const delivery = computed(() => available([
  ['SSE 数据帧', props.call.sse_frames], ['输出字符数', props.call.output_chars],
]));
const identifiers = computed(() => available([
  ['请求编号', props.call.request_id], ['Trace ID', props.call.trace_id], ['Span ID', props.call.span_id],
  ['上游请求编号', props.call.upstream_request],
]));

onMounted(() => dialog.value.showModal());
</script>

<template>
  <dialog ref="dialog" id="model-detail" class="call-detail" aria-labelledby="model-detail-title"
    @click.self="dialog.close()" @close="emit('close')">
    <header class="call-head">
      <div class="call-head-top">
        <h2 id="model-detail-title">调用详情</h2>
        <form method="dialog"><button class="call-close" aria-label="关闭" autofocus>×</button></form>
      </div>
      <div class="call-identity">
        <p class="call-model">{{ call.modelLabel }}</p>
        <span v-if="call.statusLabel" class="call-status" :data-state="call.status">{{ call.statusLabel }}</span>
      </div>
      <dl class="call-meta">
        <div v-for="[label, value] in meta" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
      </dl>
    </header>
    <div class="call-body">
      <p v-if="call.failureLabel" class="call-failure"><strong>失败原因</strong><span>{{ call.failureLabel }}</span></p>
      <section v-if="timings.length" class="call-timing" aria-labelledby="call-timing-title">
        <h3 id="call-timing-title">响应耗时</h3>
        <div v-if="milestones.length" class="call-rail" aria-hidden="true">
          <span class="call-rail-fill"></span>
          <i v-for="item in milestones" :key="item.key" class="call-milestone" :data-milestone="item.key"
            :style="{ '--position': item.position + '%' }"></i>
        </div>
        <dl class="call-times">
          <div v-for="item in timings" :key="item.key" :data-milestone="item.key">
            <dt>{{ item.label }}</dt><dd>{{ format(item.value, ' ms') }}</dd>
          </div>
        </dl>
      </section>
      <div v-if="transport.length || callNotes.length || tokens.length || delivery.length" class="call-groups">
        <section v-if="transport.length || callNotes.length" class="call-panel call-transport" aria-labelledby="call-transport-title">
          <h3 id="call-transport-title">调用记录</h3>
          <dl v-if="transport.length" class="call-readouts">
            <div v-for="[label, value] in transport" :key="label"
              :data-http="label === 'HTTP 状态码' ? Math.floor(value / 100) : undefined">
              <dt>{{ label }}</dt><dd>{{ format(value) }}</dd>
            </div>
          </dl>
          <dl v-if="callNotes.length" class="call-facts">
            <div v-for="[label, value] in callNotes" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
          </dl>
        </section>
        <section v-if="tokens.length || delivery.length" class="call-panel call-usage" aria-labelledby="call-usage-title">
          <h3 id="call-usage-title">用量与输出</h3>
          <dl v-if="tokens.length" class="call-token-values">
            <div v-for="token in tokens" :key="token.kind" :data-token="token.kind">
              <dt>{{ token.label }}</dt><dd>{{ format(token.value) }}</dd>
            </div>
          </dl>
          <div v-if="inputTokenPercent !== null" class="call-token-bar" :style="{ '--input-share': inputTokenPercent + '%' }" aria-hidden="true">
            <span></span><span></span>
          </div>
          <dl v-if="delivery.length" class="call-facts">
            <div v-for="[label, value] in delivery" :key="label"><dt>{{ label }}</dt><dd>{{ format(value) }}</dd></div>
          </dl>
        </section>
      </div>
      <section v-if="identifiers.length" class="call-id" aria-labelledby="call-id-title">
        <h3 id="call-id-title">链路标识</h3>
        <dl><div v-for="[label, value] in identifiers" :key="label"><dt>{{ label }}</dt><dd><code>{{ value }}</code></dd></div></dl>
      </section>
    </div>
  </dialog>
</template>

<style scoped src="./call-detail.css"></style>
