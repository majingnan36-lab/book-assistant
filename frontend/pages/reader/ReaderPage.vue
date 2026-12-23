<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { fetchJson, jsonOptions, pageLabel, responseError, sessionId } from '../../shared/http.js';
import { readEvents } from '../../shared/sse.js';
import ReaderAnswer from './ReaderAnswer.vue';
import ReadingGuide from './ReadingGuide.vue';
import SessionObservation from './SessionObservation.vue';

const bookId = location.pathname.split('/').filter(Boolean)[1];
const endpoint = bookId ? `/api/books/${encodeURIComponent(bookId)}` : '/api/book';
const book = ref(null);
const bookError = ref(false);
const coverFailed = ref(false);
const guide = ref(null);
const guideFailed = ref(false);
const guidePractice = ref(false);
const guideDialog = ref(null);
const observation = ref(null);
const entries = ref([]);
const turns = ref([]);
let session = sessionId();
const history = ref([]);
const input = ref(null);
const messageArea = ref(null);
const composer = ref(null);
const sourcePanel = ref(null);
const draft = ref('');
const mode = ref('auto');
const topic = ref(null);
const busy = ref(false);
const visibleSources = ref([]);
const focusedSource = ref('');
let active;
let guideRequest;
let id = 0;
const modes = { auto: '随意聊', ask: '直接问书', experience: '聊聊经历' };
const guided = { learn: '主题学习', practice: '情境练习', overview: '全书导览' };
const placeholders = {
  auto: '最近遇到了什么？也可以问一个书中的问题…', ask: '你想了解书中的哪个观点？',
  experience: '可以从最近发生的一件小事说起…', learn: '说说你想多了解这个主题的哪一部分…',
  practice: '试着说一句，或写下你的判断…', overview: '这个导览里，你还想了解哪一部分？',
};
const steps = [
  ['search', '查找原文', '正在检索相关章节和段落…'], ['answer', '等待模型', '正在等待模型响应…'],
  ['writing', '生成回答', '模型正在组织这轮回复…'], ['citations', '核对引用', '正在核对引文和 PDF 页码…'],
];
const starters = computed(() => guide.value?.scenes?.length ? guide.value.scenes : (book.value?.questions || []).map(text => ({ label: text, prompt: text })));
const clock = seconds => seconds < 60 ? `已用 ${seconds} 秒` : `已用 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
const followupExcluded = ['insufficient', 'clarify', 'practice_continue', 'practice', 'practice_review'];

function showFollowups(entry) {
  return entry.answer && entry.mode !== 'ask' && !followupExcluded.includes(entry.answer.status);
}

function setMode(value, selected = null) { mode.value = value; topic.value = selected; }
function editMode(value) { if (!busy.value) { setMode(value); input.value.focus(); } }

function loadGuide() {
  guideRequest ??= fetchJson(`${endpoint}/guide`).then(data => (guide.value = data)).catch(error => {
    guideRequest = null;
    throw error;
  });
  return guideRequest;
}

function openGuide(practice = false) {
  guidePractice.value = practice;
  guideFailed.value = false;
  guideDialog.value.show();
  loadGuide().catch(() => { guideFailed.value = true; });
}

function beginExperience() {
  if (busy.value) return;
  guideDialog.value.close();
  setMode('experience');
  entries.value.push({ id: ++id, greeting: '最近有哪件小事让你一直放在心上？可以从当时发生了什么说起。' });
  input.value.focus({ preventScroll: true });
}

function startTopic(runMode, selected) {
  if (busy.value) return;
  guideDialog.value.close();
  setMode(runMode, selected);
  submit(runMode === 'practice' ? `带我练习「${selected.title}」。` : `带我了解「${selected.title}」。`, true);
}

function overview() {
  if (busy.value) return;
  guideDialog.value.close();
  setMode('overview');
  submit('带我认识这本书的核心议题、阅读顺序，以及它能用在哪些情境。', true);
  setMode('auto');
}

async function showSource(entry, sourceId) {
  visibleSources.value = entry.answer?.sources || [];
  focusedSource.value = sourceId;
  await nextTick();
  const selected = [...sourcePanel.value.querySelectorAll('details')].find(detail => detail.dataset.source === sourceId);
  if (!selected) return;
  selected.open = true;
  selected.querySelector('summary')?.focus({ preventScroll: true });
  selected.scrollIntoView({ block: 'nearest' });
}

function remember(entry, answer) {
  const sources = answer.sources || [];
  let kind = 'answered';
  let lines = [];
  if (answer.status === 'insufficient') lines = ['可以再告诉我一点具体情况吗？'];
  else if (answer.status === 'clarify') {
    kind = 'clarify'; lines = [answer.message, answer.question];
  } else if (['practice', 'practice_continue'].includes(answer.status)) {
    kind = 'practice'; lines = [answer.message, answer.scenario, answer.question];
  } else if (answer.status === 'practice_review') lines = [answer.review, answer.question];
  else {
    kind = entry.mode === 'practice' ? 'practice' : 'answered';
    lines = [answer.situation, answer.principle, answer.roleplay, answer.next_step, answer.reflection,
      ...(answer.analysis || []).map(point => `${point.title}：${point.text.slice(0, 240)}`), answer.advice, answer.limitations];
  }
  const item = { role: 'assistant', step: kind, content: lines.filter(Boolean).join('\n').slice(0, 2400) || '已回复。' };
  const sourceIds = kind === 'practice' ? (answer.source_ids || sources.map(source => source.id)) : [];
  if (sourceIds.length) item.source_ids = sourceIds;
  history.value = [...history.value, { role: 'user', content: entry.question }, item].slice(-6);
  if (answer.status !== 'practice_continue') {
    visibleSources.value = sources;
    focusedSource.value = sources[0]?.id || '';
  }
}

async function keepVisible() {
  await nextTick();
  const bubble = messageArea.value?.lastElementChild;
  if (!bubble || !composer.value || observation.value == null) return;
  const box = bubble.getBoundingClientRect();
  const room = Math.min(innerHeight, composer.value.getBoundingClientRect().top);
  const headerBottom = document.querySelector('.topbar')?.getBoundingClientRect().bottom ?? 0;
  const distance = Math.min(box.top - headerBottom - 12, box.bottom + 14 - room);
  if (distance > 0) scrollBy({ top: distance });
}

async function ask(entry) {
  if (active) return;
  const controller = new AbortController();
  active = controller;
  busy.value = true;
  Object.assign(entry, { pending: true, progress: '正在提交问题…', step: -1, seconds: 0, error: '',
    retryable: true, requestId: '', observationId: '' });
  keepVisible();
  const started = performance.now();
  const startedAt = Date.now();
  const request = {
    question: entry.question, history: history.value, mode: entry.mode, topic: entry.topic?.id, start_topic: entry.start,
  };
  let httpStatus = null;
  const interval = setInterval(() => { entry.seconds = Math.floor((performance.now() - started) / 1000); }, 1000);
  try {
    const response = await fetch(`${endpoint}/ask`, jsonOptions('POST', request, controller.signal, session));
    if (active !== controller) return;
    httpStatus = response.status;
    entry.requestId = response.headers.get('X-Request-ID') || '';
    if (/^[a-f0-9]{16}$/.test(entry.requestId)) {
      entry.observationId = entry.requestId;
      turns.value.push({ id: entry.observationId, question: entry.question });
    }
    if (!response.ok) throw await responseError(response, '提问失败，请检查问题后重试。');
    await readEvents(response, (event, data) => {
      if (active !== controller) return;
      if (event === 'phase') {
        const stage = steps.findIndex(([key]) => key === data.phase);
        if (stage <= entry.step) return;
        entry.step = stage;
        entry.progress = data.phase === 'answer' && Number.isInteger(data.candidates) ? data.candidates
          ? `找到 ${data.candidates} 段相关原文，正在等待模型响应…` : '正在结合对话准备回答…' : steps[stage][2];
      } else if (event === 'model_retry') {
        entry.step = 1;
        entry.progress = `${data.model || '当前模型'}暂时异常，正在自动重试（第 ${data.retry ?? data.attempt}/${data.total} 次）…`;
      } else if (event === 'model_fallback') {
        entry.step = 1;
        entry.progress = `正在切换到备用模型 ${data.model}…`;
      } else if (event === 'answer_repair') entry.progress = '正在调整回复格式并重新核对…';
      else if (event === 'context_answer') entry.progress = '书中依据不足，正在结合对话回答…';
      else if (event === 'failure') {
        entry.retryable = data.retryable !== false;
        throw new Error(data.message);
      } else if (event === 'answer') {
        entry.answer = data;
        entry.pending = false;
        remember(entry, data);
      }
    });
    if (!entry.answer && !controller.signal.aborted) throw new Error('回答中途断开，请重试。');
  } catch (error) {
    if (!controller.signal.aborted) entry.error = error instanceof TypeError ? '本地服务连接中断，请确认服务正在运行。' : error.message;
  } finally {
    clearInterval(interval);
    if (active === controller) {
      if (!entry.observationId && !controller.signal.aborted) {
        const endedAt = Date.now();
        const status = entry.error ? 'error' : 'ok';
        const output = entry.error ? { status, error: { message: entry.error },
          response: httpStatus === null ? null : { status: httpStatus } } : entry.answer;
        entry.observationId = `local-${turns.value.length + 1}`;
        turns.value.push({ id: entry.observationId, question: entry.question, snapshot: {
          source: 'browser', status, root_span_id: 'browser', server_time_ms: endedAt,
          spans: [{ span_id: 'browser', name: 'browser.ask', kind: 'client', status,
            start_unix_ms: startedAt, end_unix_ms: endedAt, duration_ms: Math.round(performance.now() - started),
            attributes: { method: 'POST', path: `${endpoint}/ask` }, input: request, output }],
        } });
      }
      active = null;
      busy.value = false;
      entry.pending = false;
      keepVisible();
    }
  }
}

function submit(question = draft.value.trim(), start = false) {
  if (!question || busy.value) return;
  if (!start) draft.value = '';
  const entry = reactive({ id: ++id, question, mode: mode.value, topic: topic.value, start, answer: null });
  entries.value.push(entry);
  ask(entry);
}

function retry(entry) {
  if (busy.value) return;
  if (entries.value.at(-1) === entry) ask(entry);
  else { draft.value = entry.question; input.value.focus(); }
}

function useStarter(text) {
  if (busy.value) return;
  setMode(guide.value?.scenes?.length ? 'experience' : 'auto');
  draft.value = text;
  input.value.focus();
}

function practiceAgain(entry) {
  if (busy.value) return;
  setMode('practice', entry.topic);
  submit(`围绕我刚聊的事带我练一次：${entry.question.slice(0, 300)}`, true);
}

function restart() {
  session = sessionId();
  active?.abort();
  active = null;
  observation.value.close();
  turns.value = [];
  entries.value = [];
  history.value = [];
  focusedSource.value = '';
  visibleSources.value = [];
  setMode('auto');
  draft.value = '';
  busy.value = false;
  input.value.focus({ preventScroll: true });
  window.scrollTo({ top: 0 });
}

function enter(event) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  submit();
}

onMounted(async () => {
  try {
    book.value = await fetchJson(endpoint);
    document.title = `书页问答 · ${book.value.title}`;
    loadGuide().catch(() => null);
  } catch { bookError.value = true; }
});
onBeforeUnmount(() => active?.abort());
</script>

<template>
  <BookHeader><div class="reader-actions">
    <a class="back-shelf" href="/">返回书架</a>
    <button id="open-guide" class="quiet-button" type="button" @click="openGuide()">阅读导览</button>
    <button id="new-chat" class="quiet-button" type="button" :disabled="!entries.length" @click="restart">新对话</button>
  </div></BookHeader>
  <main class="workspace">
    <section class="dialogue" aria-label="书籍对话">
      <div id="conversation" class="conversation">
        <div v-if="!entries.length" id="welcome" class="welcome">
          <p class="reading"><span aria-hidden="true"></span><strong>{{ book ? `正在阅读《${book.title}》` : '正在载入书籍' }}</strong></p>
          <h1>从这本书开始</h1><p class="intro">先从一个感兴趣的主题，或最近发生的一件小事说起。</p>
          <div class="reading-choices" aria-label="选择开始方式">
            <button class="reading-choice" type="button" @click="openGuide()"><strong>带我认识这本书</strong><span>先看它讲什么</span></button>
            <button class="reading-choice" type="button" @click="beginExperience"><strong>聊聊我最近的经历</strong><span>一起理清头绪</span></button>
            <button class="reading-choice" type="button" @click="openGuide(true)"><strong>带我练习一个方法</strong><span>从一个小场景试起</span></button>
          </div>
          <div id="ideas" class="ideas" aria-label="从一个场景开始"><button v-for="item in starters" :key="item.label" class="idea" type="button"
            @click="useStarter(item.prompt)">{{ item.label }}</button></div>
        </div>
        <div id="messages" ref="messageArea" class="messages" role="log" aria-live="polite" aria-label="问答记录">
          <template v-for="entry in entries" :key="entry.id">
            <article v-if="entry.question" class="bubble user" aria-label="你的问题"><p>{{ entry.question }}</p></article>
            <article class="bubble assistant" aria-label="助手回答">
              <p v-if="entry.greeting">{{ entry.greeting }}</p>
              <div v-else-if="entry.pending" class="answer-progress">
                <div class="progress-heading"><p class="progress-status" role="status">{{ entry.progress }}</p>
                  <span class="progress-elapsed" aria-hidden="true">{{ clock(entry.seconds) }}</span></div>
                <ol class="progress-steps" aria-label="回答处理进度"><li v-for="([key, label], i) in steps" :key="key"
                  :class="{ 'step-done': i < entry.step }" :aria-current="i === entry.step ? 'step' : undefined">
                  <span class="step-marker" aria-hidden="true"></span><span>{{ label }}</span></li></ol>
              </div>
              <template v-else-if="entry.answer">
                <p v-if="entry.answer.fallback_model" class="review-notice">本轮由备用模型 {{ entry.answer.fallback_model }} 回答</p>
                <ReaderAnswer :answer="entry.answer" :mode="entry.mode" :request-id="entry.requestId"
                  @source="showSource(entry, $event)" />
              </template>
              <template v-else-if="entry.error">
                <p class="error">{{ entry.error }}</p>
                <p v-if="entry.requestId" class="request-reference">请求编号 <code>{{ entry.requestId }}</code></p>
                <button v-if="entry.retryable" type="button" class="retry" @click="retry(entry)">重试</button>
              </template>
              <div v-if="showFollowups(entry) || entry.observationId" class="reader-answer-actions" role="group" aria-label="回答操作">
                <template v-if="showFollowups(entry)">
                  <button v-if="entry.mode !== 'practice'" type="button" class="answer-action answer-action-primary" @click="practiceAgain(entry)">试着练一下</button>
                  <button type="button" class="answer-action" @click="editMode('experience')">联系我的经历</button>
                </template>
                <button v-if="entry.observationId" type="button" class="answer-action answer-action-trace" @click="observation.open(entry.observationId)">
                  <span class="answer-trace-mark" aria-hidden="true"></span>查看链路
                </button>
              </div>
            </article>
          </template>
        </div>
      </div>
      <div ref="composer" class="compose-area">
        <div class="compose-controls"><div class="reading-modes" aria-label="对话方式">
          <button v-for="(label, key) in modes" :key="key" type="button" :aria-pressed="mode === key" @click="editMode(key)">{{ label }}</button>
          <span v-if="guided[mode]" id="guided-mode" role="status">{{ guided[mode] }}{{ topic ? ` · ${topic.title}` : '' }}</span>
        </div><button id="open-observation" class="quiet-button observation-open" type="button" :disabled="!turns.length" @click="observation.open()">会话观测</button></div>
        <form id="question-form" class="composer" @submit.prevent="submit()">
          <label class="visually-hidden" for="question">说说你的经历或问题</label>
          <textarea id="question" ref="input" v-model="draft" :placeholder="placeholders[mode]" rows="2" maxlength="800" required @keydown="enter"></textarea>
          <button id="send" class="send" type="submit" :disabled="busy"><span>发送</span><span aria-hidden="true">↑</span></button>
        </form>
        <div class="compose-meta">
          <a v-if="book" id="model-status" href="/model-settings" :title="'打开模型配置'">
            {{ book.model_label ? `模型：${book.model_label}` : book.model_configured ? '模型已启用' : '配置问答模型' }}
          </a>
          <span v-else id="model-status" role="status">{{ bookError ? '知识库连接失败，请刷新重试' : '正在读取知识库' }}</span>
          <span class="shortcut">Enter 发送，Shift + Enter 换行</span></div>
      </div>
    </section>
    <aside class="reading-panel" aria-label="阅读来源">
      <div class="book-panel"><div class="book-art" aria-hidden="true"><div class="cover">
        <span class="cover-title">{{ book?.title || '书页' }}</span><span class="cover-author">{{ book?.author }}</span>
        <img v-if="book?.cover_url && !coverFailed" class="cover-preview" :src="book.cover_url" alt="" @error="coverFailed = true">
      </div></div>
        <h2>{{ book ? `《${book.title}》` : '正在载入' }}</h2><p v-if="book?.author" class="book-author">{{ book.author }}</p>
        <div class="book-meta"><span>{{ book ? `${book.passages} 个原文片段${book.review_pages.length ? ` · ${book.review_pages.length} 页待补录` : ''}`
          : bookError ? '片段载入失败' : '正在载入' }}</span>
          <a v-if="book?.pdf_url" id="open-pdf" :href="book.pdf_url" target="_blank" rel="noopener">打开原书</a></div>
      </div>
      <section class="sources-panel" aria-labelledby="sources-heading"><h2 id="sources-heading" tabindex="-1">原文出处</h2>
        <p v-if="!visibleSources.length" class="source-placeholder">回答中的引用会出现在这里。</p>
        <div id="sources" ref="sourcePanel"><details v-for="(source, i) in visibleSources" :key="source.id" class="citation"
          :open="focusedSource === source.id" :data-source="source.id">
          <summary>{{ i + 1 }}. {{ pageLabel(source.pages) }} · {{ source.title }}</summary><blockquote>{{ source.quote }}</blockquote>
          <a :href="source.url" target="_blank" rel="noopener">在原书中查看</a>
        </details></div>
      </section>
    </aside>
  </main>
  <ReadingGuide ref="guideDialog" :guide :failed="guideFailed" :practice="guidePractice" @retry="openGuide(guidePractice)"
    @topic="startTopic" @overview="overview" @experience="beginExperience" />
  <SessionObservation ref="observation" :turns :pdf-url="book?.pdf_url" />
</template>
