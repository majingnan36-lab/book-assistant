<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import MarkdownText from '../../shared/MarkdownText.vue';
import RoundtableScene from './RoundtableScene.vue';
import { fetchJson, jsonOptions, responseError, sessionId } from '../../shared/http.js';
import { readEvents } from '../../shared/sse.js';

const books = ref([]);
const selected = ref([]);
const search = ref('');
const loaded = ref(false);
const booksError = ref(false);
const rounds = ref([]);
const busy = ref(false);
const previous = ref(null);
const input = ref(null);
const question = ref('');
const progress = ref('');
const speaker = ref(null);
const speeches = reactive(new Map());
const coverErrors = reactive(new Set());
let active;
let speechNumber = 0;
const stages = { opening: '各书发言', reply: '相互回应', summary: '主持人小结' };
const status = { opening: '各书正在检索并准备发言…', reply: '正在回应其他书的观点…', summary: '主持人正在整理讨论…' };
const notes = {
  no_passages: '书中暂未找到相关原文。', insufficient_evidence: '书中暂未找到足以回答这个问题的依据。',
  unverified_sources: '这条发言的引文未能与本书原文核对。', reply_format: '这条发言重新整理后仍未通过格式校验。',
  rate_limited: '模型暂时达到调用限制，可以稍后再试。', timeout: '等待模型回复超时，可以稍后再试。',
  model_unavailable: '暂时无法获取模型回复，可以稍后再试。', book_unavailable: '暂时无法读取这本书的内容。',
};
const examples = [
  ['团队意见不一致怎么办？', '团队意见不一致时，怎样让讨论回到事实和解决方案？'],
  ['怎样把新方法用到工作中？', '遇到一项陌生任务，怎样验证我真的学会了，并让团队愿意一起试？'],
];
const visible = computed(() => {
  const filter = search.value.trim().toLocaleLowerCase();
  return books.value.filter(book => `${book.title} ${book.author || ''}`.toLocaleLowerCase().includes(filter));
});
const byId = computed(() => new Map(books.value.map((book, index) => [book.id, { book, tone: index % 4 }])));
const guests = computed(() => selected.value.map(id => byId.value.get(id)).filter(Boolean));
const activity = computed(() => {
  const round = rounds.value.at(-1);
  if (!busy.value || !round?.phase || round.phase === 'summary') return {};
  const opening = round.phase === 'opening';
  const responses = new Map(round.statements[round.phase].map(statement => [statement.book_id, statement.status]));
  const eligible = opening ? selected.value : round.statements.opening
    .filter(statement => statement.status === 'grounded').map(statement => statement.book_id);
  return Object.fromEntries(eligible.map(id => {
    const response = responses.get(id);
    if (!response) return [id, { state: 'pending', label: opening ? '准备发言' : '准备回应' }];
    return [id, response === 'grounded' ? { state: 'done', label: opening ? '已发言' : '已回应' } :
      { state: 'unavailable', label: '暂无发言' }];
  }));
});
const submitText = computed(() => previous.value ? '发起追问' : '开始讨论');
const pageRange = ([start, end]) => start === end ? start : `${start}–${end}`;
const peerName = id => byId.value.get(id)?.book.title.replace(/^《|》$/g, '');

async function loadBooks() {
  booksError.value = false;
  try {
    books.value = (await fetchJson('/api/books', { cache: 'no-store' })).filter(book => book.can_read);
    selected.value = books.value.slice(0, 2).map(book => book.id);
    loaded.value = true;
  } catch {
    booksError.value = true;
  }
}

function note(statement) {
  if (statement.reason === 'content_review') return ({
    '20001': '本书的发言请求未通过默认平台审核（20001）。',
    '20002': '本书生成的发言未通过默认平台审核（20002）。',
  })[statement.provider_code] || '本书的发言未通过模型服务的内容审核。';
  return notes[statement.reason] || notes[statement.status === 'insufficient' ? 'insufficient_evidence' : 'model_unavailable'];
}

function example(text) {
  if (busy.value) return;
  question.value = text;
  input.value.focus();
}

let session = sessionId();
function reset() {
  session = sessionId();
  rounds.value = [];
  speaker.value = null;
  speeches.clear();
  previous.value = null;
  question.value = progress.value = '';
  input.value.focus();
}

async function submit() {
  const text = question.value.trim();
  if (busy.value || selected.value.length < 2 || !text) return;
  const payload = { question: text, book_ids: [...selected.value], previous_question: previous.value?.question, previous_summary: previous.value?.summary };
  const round = reactive({ question: text, statements: { opening: [], reply: [] }, message: '正在准备讨论…', id: '',
    phase: '', summary: null, failed: false });
  rounds.value.push(round);
  speaker.value = null;
  speeches.clear();
  const controller = new AbortController();
  active = controller;
  busy.value = true;
  question.value = '';
  progress.value = round.message;
  let phase, total, completed;
  try {
    const response = await fetch('/api/roundtable', jsonOptions('POST', payload, controller.signal, session));
    round.id = response.headers.get('X-Request-ID') || '';
    if (!response.ok) throw await responseError(response, '暂时无法开始讨论，请检查参与书籍后再试。');
    await readEvents(response, (event, data) => {
      if (event === 'phase') {
        phase = data.stage;
        round.phase = phase;
        total = data.total;
        completed = 0;
        round.message = status[phase];
      } else if (event === 'statement') {
        round.statements[data.stage].push(data);
        if (data.status === 'grounded') {
          speaker.value = { id: data.book_id, title: data.title, stage: data.stage, sequence: ++speechNumber };
          speeches.set(data.book_id, speechNumber);
        }
        round.message = `${stages[phase]} · ${++completed}/${total}`;
      } else if (event === 'summary') {
        round.phase = 'summary';
        round.summary = data;
        previous.value = { question: text, summary: data.overview.slice(0, 1200) };
        round.message = data.partial ? '已保留核实出处的发言' :
          data.unavailable_books ? `讨论完成，${data.unavailable_books} 本书的首轮发言未能展示` : '讨论完成';
      } else if (event === 'failure') throw new Error(data.message);
      progress.value = round.message;
    });
    if (!round.summary) throw new Error('讨论中途断开，已收到的发言仍可查看。');
  } catch (error) {
    question.value = text;
    round.failed = !controller.signal.aborted;
    round.message = controller.signal.aborted ? '已停止讨论。' :
      error instanceof TypeError ? '与本地服务的连接已中断，请重试。' : error.message;
    progress.value = round.message;
  } finally {
    busy.value = false;
    active = null;
  }
}

onMounted(loadBooks);
watch(selected, () => { speaker.value = null; speeches.clear(); });
onBeforeUnmount(() => active?.abort());
</script>

<template>
  <BookHeader :shortcuts="[['/session-observation?business=roundtable', '会话总览'], ['/model-settings', '模型配置']]" />
  <main class="roundtable-wrap">
    <header class="roundtable-intro"><div><h1>书籍圆桌</h1>
      <p>你来提问，入席的书各自分享观点，再回应彼此。</p></div>
      <button v-if="rounds.length" type="button" class="quiet-button" :disabled="busy" @click="reset">新讨论</button></header>
    <div class="roundtable-desk">
      <RoundtableScene :guests="guests" :activity="activity" :speaker="speaker" :speeches="speeches"
        :failed-covers="coverErrors" @cover-error="coverErrors.add($event)" />
      <aside class="roundtable-pick" aria-labelledby="pick-title">
        <div class="roundtable-pick-heading"><h2 id="pick-title">邀请书籍</h2><span aria-live="polite">已选 {{ selected.length }} 本</span></div>
        <p role="status">{{ booksError ? '书架暂时无法读取。' : !loaded ? '正在读取书架…' : books.length < 2
          ? '书架至少需要两本可阅读的书才能开始讨论。' : !visible.length ? '没有匹配的书籍。' : busy
            ? '本轮讨论结束后可调整席位。' : '选择至少两本书。7 本起自动切换为影院。' }}</p>
        <label v-if="books.length >= 6" class="roundtable-filter"><span class="visually-hidden">按书名或作者筛选</span>
          <input v-model="search" type="search" placeholder="搜索书名或作者" maxlength="120"></label>
        <fieldset id="roundtable-books" :class="{ 'roundtable-books-scroll': visible.length > 7 }" aria-labelledby="pick-title">
          <label v-for="book in visible" :key="book.id" class="agent-choice" :data-tone="byId.get(book.id).tone">
            <span class="agent-cover" aria-hidden="true"><img v-if="book.cover_url && !coverErrors.has(book.id)" :src="book.cover_url" alt="" loading="lazy"
              @error="coverErrors.add(book.id)"></span>
            <span class="agent-book-text"><span class="agent-title">{{ book.title }}</span><small v-if="book.author">{{ book.author }}</small></span>
            <input v-model="selected" type="checkbox" :value="book.id" :aria-label="book.title"
              :disabled="busy">
            <span class="agent-selection" aria-hidden="true"></span>
          </label>
        </fieldset>
        <button v-if="booksError" class="quiet-button" type="button" @click="loadBooks">重新读取书架</button>
      </aside>
        <form class="roundtable-form" aria-labelledby="discussion-label" @submit.prevent="submit">
          <label id="discussion-label" for="discussion-question">{{ previous ? '继续追问' : '你想讨论什么？' }}</label>
          <textarea id="discussion-question" ref="input" v-model="question" rows="3" maxlength="800" :readonly="busy" required
            placeholder="带一个困惑、一个经历，或想听听不同看法的问题上桌。"></textarea>
          <div class="discussion-examples" aria-label="可试试的问题"><button v-for="[label, text] in examples" :key="label"
            class="quiet-button" type="button" :disabled="busy" @click="example(text)">{{ label }}</button></div>
          <div class="roundtable-form-actions"><p id="discussion-progress" role="status">{{ progress }}</p>
            <button v-if="busy" class="quiet-button" type="button" @click="active?.abort()">停止讨论</button>
            <button class="send" type="submit" :disabled="busy || selected.length < 2 || !question.trim()">{{ submitText }}</button></div>
        </form>
        <section v-if="rounds.length" class="discussion-rounds" aria-label="讨论记录">
          <article v-for="(round, index) in rounds" :key="index" class="discussion-round">
            <h2 class="discussion-question">{{ round.question }}</h2>
            <p class="discussion-stage" :data-error="String(round.failed)">{{ round.message }}
              <small v-if="round.failed && round.id">请求编号 {{ round.id }}</small></p>
            <template v-for="(statements, stage) in round.statements" :key="stage">
              <section v-if="statements.length" class="discussion-section"><h3>{{ stages[stage] }}</h3>
                <div class="discussion-entries">
                  <article v-for="statement in statements" :key="statement.book_id" class="discussion-statement"
                    :data-status="statement.status" :data-tone="byId.get(statement.book_id)?.tone || 0">
                    <h4>{{ statement.title }}</h4>
                    <template v-if="statement.status === 'grounded'">
                      <p v-if="peerName(statement.peer_id)" class="statement-note">回应《{{ peerName(statement.peer_id) }}》</p>
                      <MarkdownText class="statement-content" :text="statement.argument" />
                      <template v-for="[label, value] in [['处理思路', statement.application], ['适用条件', statement.limitation]]" :key="label">
                        <template v-if="value"><h5>{{ label }}</h5><MarkdownText class="statement-content" :text="value" /></template>
                      </template>
                      <div class="discussion-references"><details v-for="source in statement.sources" :key="source.id">
                        <summary>原文第 {{ pageRange(source.pages) }} 页</summary><blockquote>{{ source.quote }}</blockquote>
                        <a :href="source.url" target="_blank" rel="noopener noreferrer">打开 PDF 原文</a>
                      </details></div>
                    </template>
                    <template v-else><p class="statement-note">{{ note(statement) }}</p>
                      <a v-if="byId.get(statement.book_id)?.book.pdf_url" class="statement-book-link" :href="byId.get(statement.book_id).book.pdf_url"
                        target="_blank" rel="noopener noreferrer">查看原书</a></template>
                  </article>
                </div>
              </section>
            </template>
            <section v-if="round.summary" class="discussion-synthesis">
              <h3>{{ round.summary.perspectives ? '圆桌小结' : '通用参考' }}</h3>
              <p v-if="round.summary.fallback_models?.length" class="statement-note">
                本轮曾切换到备用模型 {{ round.summary.fallback_models.join('、') }}
              </p>
              <p class="statement-note">{{ round.summary.perspectives ? `${round.summary.perspectives} 本书提供了核实出处的观点 · ${round.summary.exchanges} 条相互回应`
                : '这轮没有核实到足够的书中依据。' }}</p>
              <MarkdownText class="statement-content" :text="round.summary.overview" />
              <template v-for="[title, items] in [['共识', round.summary.agreements], ['分歧与适用条件', round.summary.differences], ['可以先做什么', round.summary.next_steps]]" :key="title">
                <template v-if="items?.length"><h4>{{ title }}</h4><component :is="title === '可以先做什么' ? 'ol' : 'ul'">
                  <li v-for="(item, i) in items" :key="i">{{ item }}</li></component></template>
              </template>
              <MarkdownText v-if="round.summary.limits" class="statement-content" :text="round.summary.limits" />
              <button type="button" class="quiet-button" @click="input.focus()">继续追问</button>
            </section>
          </article>
        </section>
    </div>
  </main>
</template>
