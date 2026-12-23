<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { fetchJson } from '../../shared/http.js';
import CallDetail from './CallDetail.vue';
import MetricChart from './MetricChart.vue';

const numbers = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
const services = { book_qa: '单书问答', roundtable: '书籍圆桌', model_test: '配置试问', unknown: '未识别来源' };
const phases = { opening: '各书发言', reply: '相互回应', summary: '主持人小结',
  ask: '直接问书', auto: '自动问答', experience: '聊经历', learn: '学习', practice: '练习', overview: '概览', connectivity: '连通性测试' };
const states = { ok: '成功', error: '失败', cancelled: '已取消' };
const errors = { '20001': '请求未通过审核', '20002': '回复未通过审核', '429': '调用限流',
  ReadTimeout: '等待模型超时', ConnectTimeout: '连接模型超时', ConnectError: '连接失败' };
const definitions = [
  { key: 'requests', title: '请求次数', unit: ' 次', lines: [{ key: 'requests', label: '调用', color: '--chart-primary' }],
    note: '每次已结束的模型尝试单独计数，包含重试与格式修复。' },
  { key: 'tokens', title: 'Token 用量', unit: '', lines: [{ key: 'prompt_tokens', label: '输入', color: '--chart-primary' },
    { key: 'completion_tokens', label: '输出', color: '--chart-secondary' }], note: '用量来自模型接口实际返回的 Token。' },
  { key: 'success_rate', title: '调用成功率', unit: '%', max: 100,
    lines: [{ key: 'success_rate', label: '成功率', color: '--chart-primary' }], note: '按已记录的成功和失败计算，取消单列。' },
  { key: 'ttft_ms', title: '首段正文耗时', unit: ' ms',
    lines: [{ key: 'ttft_ms', label: '平均首段正文', color: '--chart-primary' }], note: '统计成功调用中，从发起请求到收到首段正文的耗时。' },
  { key: 'duration_ms', title: '总耗时', unit: ' ms',
    lines: [{ key: 'duration_ms', label: '平均总耗时', color: '--chart-primary' }], note: '统计成功调用中，从发起请求到流结束的耗时。' },
];
const filters = reactive({ model: '', business: '', start: '', end: '' });
const report = ref(null);
const error = ref('');
const loading = ref(false);
const pagingError = ref('');
const recentTable = ref(null);
const selectedMetric = ref('requests');
const selectedBucket = ref(null);
const call = ref(null);
let pending;
let appliedFilters;

const fmt = (value, unit = '') => value == null ? '—' : `${numbers.format(value)}${unit}`;
const modelName = value => ({ unknown: '未记录模型', custom: '自定义模型' })[value] || value;
const explain = row => errors[row.upstream_code] || errors[row.upstream_status] || errors[row.error_type];
const metrics = computed(() => definitions.filter(item => report.value?.summary[item.key] != null));
const leadingMetrics = computed(() => metrics.value.at(-1)?.key === 'duration_ms' ? metrics.value.length - 1 : 0);
const metric = computed(() => metrics.value.find(item => item.key === selectedMetric.value) || metrics.value[0]);
const lines = computed(() => metric.value?.lines.filter(line => report.value.trend.some(bucket => bucket[line.key] != null)) || []);
const bucket = computed(() => report.value?.trend[selectedBucket.value]);
const pagination = computed(() => report.value?.pagination);
const recentMetrics = computed(() => {
  const rows = report.value?.recent || [];
  return {
    duration: rows.some(row => row.duration_ms != null),
    firstText: rows.some(row => row.first_text_ms != null),
    tokens: rows.some(row => row.prompt_tokens != null || row.completion_tokens != null),
  };
});
const latest = computed(() => report.value?.aggregation?.last_run
  ? clock.format(new Date(report.value.aggregation.last_run)) : '');

function chooseMetric(key) {
  selectedMetric.value = key;
  selectedBucket.value = report.value.trend.findLastIndex(bucket => bucket.requests && bucket[key] != null);
  if (selectedBucket.value < 0) selectedBucket.value = null;
}

async function load({ page = 1, pageSize = pagination.value?.page_size ?? 10, paging = false } = {}) {
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  loading.value = true;
  error.value = '';
  pagingError.value = '';
  try {
    const values = paging ? appliedFilters : { ...filters };
    const query = new URLSearchParams(Object.entries(values).filter(([, value]) => value));
    query.set('page', page);
    query.set('page_size', pageSize);
    const data = await fetchJson(`/api/model-observation?${query}`, { signal: controller.signal, cache: 'no-store' });
    if (pending !== controller) return;
    report.value = data;
    if (recentTable.value) recentTable.value.scrollTop = 0;
    if (!paging) {
      filters.start = data.start;
      filters.end = data.end;
      appliedFilters = { ...values, start: data.start, end: data.end };
      chooseMetric(metric.value?.key || 'requests');
    }
  } catch (failure) {
    if (pending !== controller || controller.signal.aborted) return;
    const message = failure instanceof TypeError ? '本地服务暂时无法连接，请重新查询。' : failure.message;
    if (paging) pagingError.value = message;
    else {
      report.value = null;
      error.value = message;
    }
  } finally {
    if (pending === controller) loading.value = false;
  }
}

function preset(days) {
  const today = Date.now() + 8 * 3600000;
  filters.start = new Date(today - (days - 1) * 86400000).toISOString().slice(0, 10);
  filters.end = new Date(today).toISOString().slice(0, 10);
  load();
}

function reset() {
  Object.assign(filters, { model: '', business: '', start: '', end: '' });
  load();
}

function showDetail(row) {
  call.value = {
    ...row,
    modelLabel: modelName(row.model),
    sourceLabel: services[row.business],
    phaseLabel: phases[row.stage],
    statusLabel: states[row.status],
    startedLabel: clock.format(row.started_ms),
    failureLabel: explain(row),
  };
}

onMounted(() => load());
onBeforeUnmount(() => pending?.abort());
</script>

<template>
  <BookHeader :shortcuts="[['/session-observation', '会话总览'], ['/model-settings', '模型配置']]" />
  <main class="monitor">
    <header class="monitor-intro">
      <h1>模型调用观测</h1>
      <div v-if="report" class="monitor-schedule">
        <span>每 5 分钟统计 · 每天 00:00 汇总（北京时间）</span>
        <small v-if="latest">最近统计 {{ latest }}</small>
      </div>
    </header>
    <form class="monitor-filters" aria-label="筛选模型调用" @submit.prevent="load()">
      <label>模型<select v-model="filters.model"><option value="">全部模型</option>
        <option v-for="model in report?.models || []" :key="model" :value="model">{{ modelName(model) }}</option>
      </select></label>
      <label>调用来源<select v-model="filters.business" name="business"><option value="">全部来源</option>
        <option v-for="(label, key) in services" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <label>开始日期<input v-model="filters.start" type="date"></label>
      <label>结束日期<input v-model="filters.end" type="date"></label>
      <div class="monitor-actions"><button class="send" :disabled="loading">查询</button>
        <button type="button" class="quiet-button" @click="reset">重置</button></div>
      <div class="monitor-presets"><button v-for="(label, days) in { 1: '今天', 7: '近 7 天', 30: '近 30 天' }"
        :key="days" type="button" class="quiet-button" @click="preset(Number(days))">{{ label }}</button></div>
    </form>
    <p v-if="error || !report?.summary.requests" class="monitor-message" :class="{ error }" role="status">
      {{ error || (loading ? '正在读取调用记录…' : '所选范围内没有模型调用记录。') }}
    </p>
    <template v-if="report?.summary.requests">
      <section class="monitor-workbench" aria-labelledby="workbench-title">
        <header class="monitor-section-heading"><h2 id="workbench-title">指标概览</h2>
          <p>{{ report.start }} 至 {{ report.end }}<span v-if="report.start === report.end"> · 按小时</span><span v-else> · 按天</span></p></header>
        <div class="monitor-metrics" :class="{ 'monitor-metrics-aligned': leadingMetrics }"
          :style="leadingMetrics ? { '--leading-metrics': leadingMetrics } : undefined" role="group" aria-label="选择趋势指标">
          <button v-for="item in metrics" :key="item.key" type="button" :aria-pressed="item.key === metric.key" class="monitor-metric"
            @click="chooseMetric(item.key)">
            <span>{{ item.title }}</span><strong>{{ fmt(report.summary[item.key], item.unit.trim() === '次' ? '' : item.unit) }}</strong>
          </button>
        </div>
        <div class="monitor-chart-workspace">
          <figure class="monitor-figure">
            <header><h3>{{ metric.title }}趋势</h3><span v-for="line in lines" :key="line.key">
              <i :style="{ background: `var(${line.color})` }" aria-hidden="true"></i>{{ line.label }}
            </span></header>
            <MetricChart :trend="report.trend" :lines :selected="selectedBucket" :unit="metric.unit" :max="metric.max" @select="selectedBucket = $event" />
            <figcaption>点选图中的时段，或使用左右方向键。无记录时段按 0 绘制。</figcaption>
          </figure>
          <aside class="monitor-context" aria-label="当前时段">
            <p class="monitor-bucket">{{ bucket?.label || '所选范围' }}</p>
            <dl v-if="bucket && lines.length">
              <template v-for="line in lines" :key="line.key">
                <dt>{{ line.label }}</dt><dd>{{ fmt(bucket[line.key] ?? 0, metric.unit) }}</dd>
              </template>
            </dl>
            <p v-if="bucket && !bucket.requests" class="monitor-missing">此时段无调用记录，按 0 显示。</p>
            <p v-else-if="bucket && lines.some(line => bucket[line.key] == null)" class="monitor-missing">此时段缺少指标记录，缺失值按 0 显示。</p>
            <p class="monitor-metric-note">{{ metric.note }}</p>
          </aside>
        </div>
        <p v-if="!report.all_statuses_logged" class="monitor-message">所选范围包含日志记录不完整的历史调用。</p>
      </section>
      <section class="monitor-history" aria-labelledby="monitor-history" :aria-busy="loading">
        <header class="monitor-section-heading"><h2 id="monitor-history">最近调用</h2>
          <p v-if="pagination">共 {{ fmt(pagination.total) }} 条</p></header>
        <div ref="recentTable" class="monitor-table-scroll" :class="{ 'monitor-table-extended': report.recent.length > 10 }"
          tabindex="0" role="region" aria-label="模型调用记录">
          <table><thead><tr>
            <th>开始时间</th><th>调用来源</th><th>模型</th><th>状态</th>
            <th v-if="recentMetrics.duration">总耗时</th>
            <th v-if="recentMetrics.firstText">首段正文</th>
            <th v-if="recentMetrics.tokens">输入 / 输出 Token</th>
            <th>详情</th>
          </tr></thead>
            <tbody id="model-recent"><tr v-for="row in report.recent" :key="row.trace_id + row.span_id">
              <td>{{ clock.format(row.started_ms) }}</td><td>{{ services[row.business] }}</td><td>{{ modelName(row.model) }}</td>
              <td><span class="monitor-state" :data-state="row.status">{{ states[row.status] }}{{ row.status === 'error' && explain(row) ? ` · ${explain(row)}` : '' }}</span></td>
              <td v-if="recentMetrics.duration">{{ fmt(row.duration_ms, ' ms') }}</td>
              <td v-if="recentMetrics.firstText">{{ fmt(row.first_text_ms, ' ms') }}</td>
              <td v-if="recentMetrics.tokens">{{ fmt(row.prompt_tokens) }} / {{ fmt(row.completion_tokens) }}</td>
              <td><button type="button" class="quiet-button" :aria-label="`查看 ${clock.format(row.started_ms)} 的调用详情`" @click="showDetail(row)">查看</button></td>
            </tr></tbody>
          </table>
        </div>
        <nav v-if="pagination" class="monitor-pagination" aria-label="最近调用分页">
          <label>每页条数
            <select :value="pagination.page_size" :disabled="loading"
              @change="load({ pageSize: Number($event.target.value), paging: true })">
              <option v-for="size in [10, 30, 50, 100]" :key="size" :value="size">{{ size }} 条 / 页</option>
            </select>
          </label>
          <div class="monitor-page-controls">
            <button type="button" class="quiet-button" :disabled="loading || pagination.page === 1"
              @click="load({ page: pagination.page - 1, paging: true })">上一页</button>
            <span role="status">第 {{ pagination.page }} / {{ pagination.total_pages }} 页</span>
            <button type="button" class="quiet-button" :disabled="loading || pagination.page === pagination.total_pages"
              @click="load({ page: pagination.page + 1, paging: true })">下一页</button>
          </div>
        </nav>
        <p v-if="pagingError" class="monitor-message error" role="alert">{{ pagingError }}</p>
      </section>
    </template>
  </main>
  <CallDetail v-if="call" :call :format="fmt" @close="call = null" />
</template>
