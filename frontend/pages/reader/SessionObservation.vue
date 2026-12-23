<script setup>
import { computed, ref, onBeforeUnmount } from 'vue';
import { responseError } from '../../shared/http.js';
import { duration, elapsed, states, title } from './trace-format.js';
import TraceBranch from './TraceBranch.vue';
import TraceJson from './TraceJson.vue';
import ModelExchange from './ModelExchange.vue';

const props = defineProps({ turns: { type: Array, required: true }, pdfUrl: String });
const dialog = ref(null);
const selected = ref('');
const mode = ref('tree');
const details = ref('info');
const jsonFields = ref({});
const focus = ref('');
const collapsed = ref(new Set());
const snapshot = ref(null);
const message = ref('');
const loadError = ref(null);
let timer;
let active;

const lookup = computed(() => {
  const entries = snapshot.value?.spans || [];
  const ids = new Set(entries.map(span => span.span_id));
  const index = new Map();
  for (const span of entries) {
    const parent = ids.has(span.parent_span_id) ? span.parent_span_id : null;
    if (!index.has(parent)) index.set(parent, []);
    index.get(parent).push(span);
  }
  return index;
});
const tree = computed(() => {
  const rows = [];
  function flatten(parent, depth) {
    for (const span of lookup.value.get(parent) || []) {
      rows.push({ span, depth });
      if (!collapsed.value.has(span.span_id)) flatten(span.span_id, depth + 1);
    }
  }
  flatten(null, 0);
  return rows;
});
const chosen = computed(() => snapshot.value?.spans.find(span => span.span_id === focus.value));
const roundStatus = computed(() => {
  const data = snapshot.value;
  if (data?.status === 'ok' && data.spans.some(s => s.attributes?.partial ||
      (s.name === 'roundtable.agent' && s.status === 'error'))) return 'partial';
  return data?.status;
});
const roundResult = computed(() => {
  const output = chosen.value?.output;
  return output?.summary?.overview || output?.principle || output?.answer || output?.failure?.message
    || output?.message || output?.question;
});
const sourceUrl = computed(() => {
  const parent = snapshot.value?.spans.find(span => span.span_id === chosen.value?.parent_span_id);
  const id = parent?.input?.book_id;
  return id ? '/api/books/' + encodeURIComponent(id) + '/pdf' : props.pdfUrl;
});
const total = computed(() => {
  if (!snapshot.value) return 0;
  const root = snapshot.value.spans.find(row => row.span_id === snapshot.value.root_span_id);
  return root ? duration(root, snapshot.value.server_time_ms) : 0;
});
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit',
  second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23' });
const at = value => value == null ? '—' : clock.format(value);
const fields = computed(() => chosen.value ? [
  ['开始时间', at(chosen.value.start_unix_ms)], ['结束时间', at(chosen.value.end_unix_ms)],
  ['耗时', elapsed(duration(chosen.value, snapshot.value.server_time_ms))], ['类型', chosen.value.kind],
  ['Trace ID', chosen.value.trace_id], ['Span ID', chosen.value.span_id], ['父 Span ID', chosen.value.parent_span_id],
] : []);

function stop() {
  clearTimeout(timer);
  active?.abort();
  active = null;
}

async function open(id = props.turns.at(-1)?.id) {
  if (!id) return;
  if (!dialog.value.open) dialog.value.showModal();
  stop();
  selected.value = id;
  snapshot.value = null;
  loadError.value = null;
  focus.value = '';
  collapsed.value.clear();
  const local = props.turns.find(turn => turn.id === id)?.snapshot;
  if (local) {
    snapshot.value = local;
    message.value = '此回合显示浏览器记录。';
    select(local.root_span_id);
    return;
  }
  await refresh(id);
}

async function refresh(id) {
  const controller = new AbortController();
  active = controller;
  if (!snapshot.value) message.value = '正在读取链路…';
  let response;
  try {
    response = await fetch(`/api/observations/${id}`, { signal: controller.signal, cache: 'no-store' });
    if (!response.ok) throw await responseError(response, '链路暂时无法读取。');
    const data = await response.json();
    if (active !== controller) return;
    snapshot.value = data;
    message.value = '';
    loadError.value = null;
    if (!focus.value || !data.spans.some(span => span.span_id === focus.value)) select(data.root_span_id);
    if (data.status === 'running') timer = setTimeout(() => refresh(id), 500);
  } catch (error) {
    if (active === controller && !controller.signal.aborted) {
      message.value = error.message;
      loadError.value = { request_id: id, error: { message: error.message },
        response: response ? { status: response.status } : null };
    }
  }
}

function select(id) {
  focus.value = id;
  details.value = 'info';
  jsonFields.value = {};
}

function toggle(id) {
  if (collapsed.value.has(id)) collapsed.value.delete(id);
  else collapsed.value.add(id);
}

function scale(span) {
  const start = snapshot.value.spans[0]?.start_unix_ms ?? span.start_unix_ms;
  const totalMs = Math.max(total.value, 1);
  const offset = Math.min(100, Math.max(0, span.start_unix_ms - start) / totalMs * 100);
  const width = Math.min(100 - offset, duration(span, snapshot.value.server_time_ms) / totalMs * 100);
  return {
    inlineSize: `${width}%`,
    insetInlineStart: `min(${offset}%, calc(100% - 3px))`,
  };
}

onBeforeUnmount(stop);
defineExpose({ open, close: () => dialog.value?.close() });
</script>

<template>
  <dialog ref="dialog" id="observation-dialog" class="trace-dialog" aria-labelledby="trace-title" @close="stop">
    <header class="trace-head">
      <div><h2 id="trace-title">会话观测</h2>
        <p id="observation-summary" aria-live="polite">
          <template v-if="snapshot">{{ states[roundStatus] || roundStatus }} · {{ elapsed(total) }} · {{ snapshot.spans.length }} 个步骤</template>
          <template v-else>查看每一步执行状态与耗时</template>
        </p>
      </div>
      <button type="button" class="quiet-button" @click="dialog.close()">关闭</button>
    </header>
    <div class="trace-toolbar">
      <label>查看回合<select :value="selected" @change="open($event.target.value)">
        <option v-for="(turn, i) in turns" :key="turn.id" :value="turn.id">第 {{ i + 1 }} 轮 · {{ turn.question }}</option>
      </select></label>
      <nav aria-label="链路视图">
        <button v-for="(label, key) in { tree: '调用树', graph: '链路图', raw: '原始运行记录' }"
          :key="key" type="button" :aria-pressed="mode === key" @click="mode = key">{{ label }}</button>
      </nav>
    </div>
    <p v-if="message" class="trace-message" role="status">{{ message }}</p>
    <p v-if="snapshot?.spans[0]?.legacy" class="trace-message">历史摘要仅展示留存的模型调用与报文，无法还原完整的业务步骤和引用核验结果。</p>
    <TraceJson v-if="snapshot && mode === 'raw'" :value="snapshot" code-id="observation-raw"
      label="原始运行记录 JSON" expanded />
    <div v-else-if="snapshot" class="observation-layout trace-layout">
      <section v-if="mode === 'tree'" class="trace-lanes" aria-label="执行步骤">
        <div class="trace-ruler">
          <h3>执行步骤</h3>
          <div class="trace-axis"><span>0 ms</span><span>{{ elapsed(total) }}</span></div>
        </div>
        <div v-for="{ span, depth } in tree" :key="span.span_id" class="observation-row" :data-state="span.status"
          :class="{ 'trace-row-selected': span.span_id === focus, 'trace-child-row': depth > 0 }" :style="{ '--trace-depth': depth }">
          <button v-if="lookup.has(span.span_id)" type="button" class="observation-toggle"
            :aria-label="`${collapsed.has(span.span_id) ? '展开' : '收起'}${title(span)}`"
            :aria-expanded="!collapsed.has(span.span_id)" @click="toggle(span.span_id)"><span aria-hidden="true"></span></button>
          <button type="button" class="trace-row-target" :aria-pressed="focus === span.span_id"
            :aria-label="title(span)" :aria-describedby="`trace-row-state-${span.span_id} trace-row-duration-${span.span_id}`"
            @click="select(span.span_id)">
            <span class="trace-row-label">
              <strong>{{ title(span) }}</strong>
              <span :id="`trace-row-state-${span.span_id}`" class="trace-row-state">{{ states[span.status] || span.status }}</span>
            </span>
            <span class="trace-row-time">
              <span class="trace-track" aria-hidden="true"><i :style="scale(span)"></i></span>
              <span :id="`trace-row-duration-${span.span_id}`" class="trace-row-duration">{{ elapsed(duration(span, snapshot.server_time_ms)) }}</span>
            </span>
          </button>
        </div>
      </section>
      <section v-else class="trace-map" aria-label="链路节点图" tabindex="0">
        <TraceBranch :branches="lookup.get(null) || []" :by-parent="lookup" :selected="focus" :now="snapshot.server_time_ms" root @select="select" />
      </section>
      <section v-if="chosen" :key="chosen.span_id" id="observation-detail" class="trace-inspector" aria-label="Span 详情">
        <header><div><p>{{ chosen.name }}</p><h3>{{ title(chosen) }}</h3></div>
          <span class="trace-state" :data-state="chosen.status">{{ states[chosen.status] || chosen.status }}</span></header>
        <nav aria-label="步骤详情">
          <button v-for="(label, key) in { info: '信息', attributes: '属性', raw: '原始' }" :key="key" type="button"
            :aria-pressed="details === key" @click="details = key">{{ label }}</button>
        </nav>
        <TraceJson v-if="details === 'raw'" :value="chosen" label="Span 原始 JSON" />
        <dl v-else-if="details === 'attributes'" class="trace-fields">
          <template v-for="(value, label) in chosen.attributes" :key="label">
            <dt>{{ label }}</dt>
            <dd><TraceJson v-if="value && typeof value === 'object'" :value="value" :label="'属性 ' + label" />
              <template v-else>{{ value ?? '—' }}</template></dd>
          </template>
        </dl>
        <template v-else-if="chosen.name === 'model.chat' && chosen.input?.payload">
          <ModelExchange :span="chosen" :spans="snapshot.spans" :pdf-url="sourceUrl" />
          <details class="exchange-meta"><summary>时间与链路标识</summary>
            <dl class="trace-fields"><template v-for="[label, value] in fields" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></template></dl>
          </details>
        </template>
        <template v-else>
          <section v-if="chosen.business && chosen.input?.question" class="round-overview">
            <small>{{ chosen.input.titles?.join(' · ') || title(chosen) }}</small>
            <h4>{{ chosen.input.question }}</h4>
            <template v-if="chosen.output?.statements">
              <details v-for="entry in chosen.output.statements" :key="entry.stage + entry.book_id">
                <summary>{{ entry.stage === 'opening' ? '发言' : '回应' }} · {{ entry.title }}</summary>
                <p>{{ entry.argument || '本书未提供已核验的观点。' }}</p>
                <p v-if="entry.application">{{ entry.application }}</p>
                <p v-if="entry.limitation">{{ entry.limitation }}</p>
              </details>
            </template>
            <strong v-if="chosen.output?.summary">主持人总结</strong>
            <p v-if="roundResult">{{ roundResult }}</p>
          </section>
          <p v-if="chosen.name === 'model.chat'" class="trace-message">{{ chosen.status === 'running' ? '正在准备请求报文…' : '本次记录仅有请求摘要，未保存完整报文。' }}</p>
          <dl class="trace-fields"><template v-for="[label, value] in fields" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></template></dl>
          <section v-for="(label, key) in { input: '输入', output: '输出' }"
            :key="key" class="observation-payload trace-payload">
            <header><h4>{{ label }}</h4><div role="group" :aria-label="`${label}格式`">
              <button type="button" :aria-pressed="jsonFields[key] === false" @click="jsonFields[key] = false">字段</button>
              <button type="button" :aria-pressed="jsonFields[key] !== false" @click="jsonFields[key] = true">JSON</button>
            </div></header>
            <TraceJson v-if="jsonFields[key] !== false" :value="chosen[key] ?? null" :label="label + ' JSON'" />
            <p v-else-if="chosen[key] == null" class="trace-message">本步骤未记录{{ label }}。</p>
            <dl v-else class="trace-fields"><template v-for="(value, field) in chosen[key]" :key="field">
              <dt>{{ field }}</dt>
              <dd><TraceJson v-if="value && typeof value === 'object'" :value="value" :label="label + '字段 ' + field" />
                <template v-else>{{ value === null ? 'null' : value }}</template></dd>
            </template></dl>
          </section>
        </template>
      </section>
    </div>
    <TraceJson v-else-if="loadError" :value="loadError" label="链路读取错误 JSON" expanded />
  </dialog>
</template>
