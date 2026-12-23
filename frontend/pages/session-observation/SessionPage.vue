<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { fetchJson } from '../../shared/http.js';
import SessionObservation from '../reader/SessionObservation.vue';
import { states, elapsed } from '../reader/trace-format.js';

const types = { '': '全部来源', book_qa: '单书问答', roundtable: '圆桌问答', model_test: '配置试问' };
const initial = new URLSearchParams(location.search).get('business');
const business = ref(Object.hasOwn(types, initial) ? initial : '');
const status = ref('');
const query = ref('');
const page = ref(1);
const report = ref(null);
const error = ref('');
const auto = ref(true);
const turns = ref([]);
const viewer = ref(null);
const opening = ref('');
const selectedHour = ref(null);
let timer, active, debounce;
const pages = computed(() => Math.max(1, Math.ceil((report.value?.total || 0) / (report.value?.page_size || 15))));
const format = n => n?.toLocaleString('zh-CN') ?? '—';
const time = ms => new Date(ms + 28800000).toISOString().slice(5, 19).replace('T', ' ');
const hourly = computed(() => report.value?.hourly ?? Array(24).fill(0));
const peak = computed(() => Math.max(...hourly.value, 1));
function hour(i) {
  return time(report.value.server_time_ms - (23-i)*3600000).slice(0, 8) + ' 时 · ' + hourly.value[i] + ' 轮';
}
function schedule() {
  clearTimeout(timer);
  if (auto.value) timer = setTimeout(() => document.hidden ? schedule() : load(), 5000);
}
async function load(target = page.value) {
  clearTimeout(timer);
  clearTimeout(debounce);
  active?.abort();
  const controller = active = new AbortController();
  try {
    const params = new URLSearchParams({ business: business.value, status: status.value, q: query.value.trim(), page: target });
    const data = await fetchJson('/api/observations?' + params, { cache: 'no-store', signal: controller.signal });
    if (controller !== active) return;
    if (!data.items.length && target > 1) return load(1);
    report.value = data;
    page.value = target;
    error.value = '';
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message;
  } finally {
    if (controller === active) schedule();
  }
}
function search() {
  clearTimeout(debounce);
  clearTimeout(timer);
  debounce = setTimeout(() => load(1), 280);
}
async function inspect(row) {
  opening.value = row.id;
  try {
    const data = await fetchJson('/api/observations?session=' + encodeURIComponent(row.session), {cache:'no-store'});
    if (opening.value !== row.id) return;
    turns.value = data.turns.map(t => ({...t, question: t.question || row.models || '历史调用'}));
    await nextTick();
    await viewer.value.open(row.id);
  } catch (e) { error.value = e.message; }
  finally { if (opening.value === row.id) opening.value = ''; }
}
onMounted(() => load());
onBeforeUnmount(() => {
  clearTimeout(timer);
  clearTimeout(debounce);
  active?.abort();
  active = null;
});
</script>

<template>
  <BookHeader :shortcut="['/model-observation', '模型调用观测']" />
  <main class="sessions">
    <header class="sessions-title">
      <h1>会话观测总览</h1>
      <div><label><input type="checkbox" v-model="auto" @change="schedule"> 每 5 秒刷新</label>
        <button type="button" @click="load()">↻ 刷新</button></div>
    </header>
    <div class="sessions-band">
      <dl>
        <div><dt>会话数</dt><dd>{{ format(report?.sessions) }}</dd></div>
        <div><dt>问答回合</dt><dd>{{ format(report?.total) }}</dd></div>
        <div><dt>模型调用</dt><dd>{{ format(report?.calls) }}</dd></div>
        <div><dt>已记录 Token</dt><dd>{{ format(report?.tokens) }}</dd></div>
      </dl>
      <div class="session-activity" v-if="report">
        <span>{{ selectedHour == null ? '近 24 个小时段 · 回合数' : hour(selectedHour) }}</span>
        <div @mouseleave="selectedHour=null" aria-label="每小时回合数">
          <i v-for="(n,i) in hourly" :key="i" :title="hour(i)" @mouseenter="selectedHour=i"
            :style="{height: Math.max(5, 100*n/peak)+'%'}" :class="{ filled:n }"></i>
        </div>
      </div>
    </div>
    <section class="sessions-ledger" aria-label="会话记录">
      <div class="sessions-filter">
        <nav aria-label="会话来源">
          <button v-for="(label,key) in types" :key="key" type="button" :aria-pressed="business===key"
            @click="business=key; load(1)">{{ label }}</button>
        </nav>
        <input v-model="query" type="search" maxlength="200" placeholder="搜索问题、书名、模型或编号" aria-label="搜索会话"
          @input="search" @keydown.enter="load(1)">
        <select v-model="status" aria-label="会话状态" @change="load(1)">
          <option value="">全部状态</option>
          <option v-for="(label,key) in states" :key="key" :value="key">{{ label }}</option>
        </select>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="report">
        <div class="sessions-caption">
          <span>每行对应一轮问答，打开后可切换同一会话的回合。</span>
          <span>{{ report.running }} 轮运行中 · {{ time(report.server_time_ms).slice(6) }} 更新</span>
        </div>
        <div class="session-line session-labels" aria-hidden="true">
          <span>北京时间</span><span>来源</span><span>问题与书籍</span><span>模型 / 调用</span>
          <span>Token</span><span>耗时</span><span>状态</span>
        </div>
        <button v-for="item in report.items" :key="item.id" type="button" class="session-line session-entry"
          :aria-busy="opening===item.id" @click="inspect(item)">
          <time>{{ time(item.started).slice(0,5) }} <strong>{{ time(item.started).slice(6) }}</strong></time>
          <span class="session-kind" :data-kind="item.business">{{ types[item.business] || '其他' }}</span>
          <span class="session-topic"><strong :title="item.question">{{ item.question || (item.legacy ? '历史调用摘要' : '未记录问题') }}</strong>
            <small :title="item.books || item.trace">{{ item.books || item.id }}</small></span>
          <span class="session-model"><span :title="item.models">{{ item.models || '—' }}</span><small>{{ item.calls }} 次调用</small></span>
          <span class="session-tokens" :title="item.missing ? '部分用量未上报' : '输入与输出总和'">{{ item.missing && !item.tokens ? '—' : format(item.tokens) + (item.missing ? '+' : '') }}</span>
          <span class="session-duration">{{ elapsed(item.duration ?? (item.status==='running' ? report.server_time_ms-item.started : null)) }}</span>
          <span class="session-state" :data-status="item.status">{{ states[item.status] || item.status }}</span>
          <span class="session-arrow" aria-hidden="true">›</span>
        </button>
        <p v-if="!report.items.length" class="sessions-empty">{{ query || business || status ? '没有符合筛选条件的会话。' : '还没有会话。发起单书问答、圆桌讨论或配置试问后，记录会出现在这里。' }}</p>
        <footer>
          <span>共 {{ report.total }} 轮 · 第 {{ page }} / {{ pages }} 页</span>
          <button type="button" :disabled="page<=1" @click="load(page-1)">上一页</button>
          <button type="button" :disabled="page>=pages" @click="load(page+1)">下一页</button>
        </footer>
      </template>
      <p v-else-if="!error">正在读取会话…</p>
    </section>
    <p class="sessions-note">完整记录保存在本机，包含提问、书籍片段和模型回复。历史摘要根据已有指标和日志还原，耗时按首末调用估算。Token 仅统计已上报用量。</p>
  </main>
  <SessionObservation ref="viewer" :turns />
</template>
