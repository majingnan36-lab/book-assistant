<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { fetchJson, jsonOptions } from '../../shared/http.js';
import BookCard from './BookCard.vue';
import SupplementDialog from './SupplementDialog.vue';
import { isProcessing } from '../../shared/book-processing.js';

const books = ref([]);
const loaded = ref(false);
const query = ref('');
const tabs = [
  { id: 'published', label: '已上架', empty: '书架还没有上架的书。' },
  { id: 'pending', label: '待上架', empty: '新上传的书会在这里等待加工和上架。' },
  { id: 'unlisted', label: '已下架', empty: '还没有下架的书。' },
];
const requestedView = new URLSearchParams(location.search).get('shelf');
const view = ref(tabs.some(tab => tab.id === requestedView) ? requestedView : 'published');
const notice = ref('');
const dialog = ref(null);
const titleInput = ref(null);
const picker = ref(null);
const drag = ref('');
const retries = reactive(new Set());
const reviewId = ref(null);
const reviewBook = computed(() => books.value.find(book => book.id === reviewId.value));
const reviewError = ref('');
let reviewTrigger;
const publicationUpdates = reactive(new Set());
const tabGroup = ref(null);
const help = 'PDF 会先保存到「待上架」。加工完成后可以上架并启用问答。';
const upload = reactive({ file: null, book: null, pending: false,
  title: '', author: '', progress: 0, fileNote: '', note: help, error: '' });
const shelfCounts = computed(() => {
  const counts = { published: 0, pending: 0, unlisted: 0 };
  for (const book of books.value) counts[book.shelf_state]++;
  return counts;
});
const sectionBooks = computed(() => books.value.filter(book => book.shelf_state === view.value));
const visible = computed(() => {
  const key = query.value.trim().toLocaleLowerCase();
  return sectionBooks.value.filter(book => `${book.title} ${book.author}`.toLocaleLowerCase().includes(key));
});
const changes = computed(() => upload.book ? Object.fromEntries(
  ['title', 'author'].filter(key => upload[key].trim() !== upload.book[key]).map(key => [key, upload[key].trim()]),
) : {});
const submitLabel = computed(() => upload.pending ? upload.book ? '正在保存…' : '正在上传…'
  : upload.book ? '保存' : '上传 PDF');
let timer;
let request;

function selectView(value) {
  view.value = value;
  const url = new URL(location.href);
  if (value !== 'published') url.searchParams.set('shelf', value);
  else url.searchParams.delete('shelf');
  history.replaceState(history.state, '', url);
}

async function refresh() {
  clearTimeout(timer);
  request?.abort();
  const current = new AbortController();
  request = current;
  try {
    const data = await fetchJson('/api/books?include_unlisted=true', { signal: current.signal, cache: 'no-store' });
    if (request !== current) return;
    const previous = new Map(books.value.map(book => [book.id, book.status]));
    const finished = data.find(book => book.stage === 'ready' && ['queued', 'processing'].includes(previous.get(book.id)));
    if (finished) {
      const detail = finished.shelf_state === 'pending' ? '可以在「待上架」中上架并启用问答。'
        : finished.shelf_state === 'unlisted' ? '仍保留在「已下架」中。'
        : finished.review_pages.length ? `另有 ${finished.review_pages.length} 页待补录。` : '可以开始问答。';
      notice.value = `《${finished.title}》已处理完成，${detail}`;
    }
    books.value = data;
    if (reviewId.value && !reviewBook.value) closeReview();
    loaded.value = true;
    if (data.some(isProcessing)) timer = setTimeout(refresh, 900);
  } catch {
    if (current.signal.aborted) return;
    notice.value = '暂时无法读取书架，正在重试。';
    timer = setTimeout(refresh, 2500);
  }
}

function selectFile(file) {
  Object.assign(upload, { file: null, error: '', fileNote: '文件大小最多 500 MB' });
  if (!file) return;
  if (!file.name.toLowerCase().endsWith('.pdf')) upload.error = '请选择 PDF 文件。';
  else if (!file.size) upload.error = '文件是空的，请换一份 PDF。';
  else if (file.size > 500 * 1024 * 1024) upload.error = '文件大小不能超过 500 MB。';
  else {
    upload.file = file;
    upload.fileNote = file.size >= 1048576 ? `${(file.size / 1048576).toFixed(1)} MB` : `${Math.ceil(file.size / 1024)} KB`;
  }
}

async function open(file = null, book = null) {
  if (dialog.value.open) return;
  Object.assign(upload, { book, title: book?.title || '',
    author: book?.author || '', note: book ? '手动保存的书名和作者会用于书架与问答。' : help });
  selectFile(file);
  await nextTick();
  picker.value.value = '';
  dialog.value.showModal();
  (book ? titleInput.value : picker.value).focus();
}

function submitPdf(file) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const values = new URLSearchParams({ filename: file.name });
    xhr.open('POST', `/api/books?${values}`);
    xhr.setRequestHeader('Content-Type', 'application/pdf');
    xhr.responseType = 'json';
    xhr.upload.onprogress = event => {
      if (!event.lengthComputable) return;
      upload.progress = Math.round(event.loaded * 100 / event.total);
      upload.fileNote = upload.progress === 100 ? '已传输，正在检查文件…' : `正在上传 ${upload.progress}%`;
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) { resolve(xhr.response); return; }
      const id = xhr.getResponseHeader('X-Request-ID');
      const detail = typeof xhr.response?.detail === 'string' ? xhr.response.detail : '无法上传 PDF，请重试。';
      reject(new Error(id ? `${detail} 请求编号 ${id}` : detail));
    };
    xhr.onerror = () => reject(new Error('上传连接中断，请重试。'));
    xhr.send(file);
  });
}

async function submit() {
  if (upload.pending) return;
  if (upload.book && !Object.keys(changes.value).length) return dialog.value.close();
  if (upload.book && !upload.title.trim()) {
    upload.error = '请输入书名。';
    titleInput.value.focus();
    return;
  }
  if (!upload.book && !upload.file) {
    upload.error = '请先选择 PDF。';
    picker.value.focus();
    return;
  }
  Object.assign(upload, { pending: true, progress: 0, error: '' });
  try {
    if (upload.book) {
      const saved = await fetchJson(`/api/books/${upload.book.id}`, jsonOptions('PATCH', changes.value), '暂时无法保存书目信息，请重试。');
      books.value = books.value.map(book => book.id === saved.id ? saved : book);
      notice.value = `已更新《${saved.title}》的书目信息。`;
      dialog.value.close();
    } else {
      const { book, duplicate } = await submitPdf(upload.file);
      books.value = [book, ...books.value.filter(item => item.id !== book.id)];
      query.value = '';
      selectView(book.shelf_state);
      notice.value = duplicate
        ? `《${book.title}》已在「${tabs.find(tab => tab.id === book.shelf_state).label}」中。`
        : `《${book.title}》已上传到「待上架」。可以打开原书，或选择「设置加工」。`;
      dialog.value.close();
    }
    refresh();
  } catch (error) {
    upload.error = error.message;
  } finally {
    upload.pending = false;
  }
}

function openReview(id, trigger) {
  reviewError.value = '';
  reviewTrigger = trigger;
  reviewId.value = id;
}

function closeReview() {
  const card = reviewTrigger?.closest('.shelf-item');
  reviewId.value = null;
  nextTick(() => (reviewTrigger?.isConnected ? reviewTrigger : card?.querySelector('.book-processing'))?.focus());
}

async function retry(book) {
  if (retries.has(book.id)) return;
  reviewError.value = '';
  retries.add(book.id);
  try {
    clearTimeout(timer);
    request?.abort();
    const updated = await fetchJson(`/api/books/${book.id}/retry`, { method: 'POST' }, '暂时无法开始补录，请稍后再试。');
    books.value = books.value.map(item => item.id === updated.id ? updated : item);
    notice.value = book.can_read && book.published ? '已加入补录队列，已收录的内容可以继续问答。' : '已加入补录队列。';
  } catch (error) {
    if (reviewId.value === book.id) reviewError.value = error.message;
    else notice.value = error.message;
  } finally {
    retries.delete(book.id);
    refresh();
  }
}

async function changePublication(book) {
  if (publicationUpdates.has(book.id)) return;
  publicationUpdates.add(book.id);
  try {
    const updated = await fetchJson(`/api/books/${book.id}/publication`,
      jsonOptions('PUT', { published: !book.published }), '暂时无法更新上架状态，请重试。');
    books.value = books.value.map(item => item.id === updated.id ? updated : item);
    if (book.shelf_state === 'pending' && updated.published) {
      selectView('published');
      notice.value = `《${updated.title}》已上架，可以开始问答。`;
    } else {
      notice.value = updated.published ? `《${updated.title}》已重新上架。` : `《${updated.title}》已下架，可在「已下架」中恢复。`;
    }
    nextTick(() => tabGroup.value?.querySelector('[aria-pressed="true"]')?.focus());
    refresh();
  } catch (error) {
    notice.value = error.message;
  } finally {
    publicationUpdates.delete(book.id);
  }
}

function drop(event, source) {
  drag.value = '';
  const file = event.dataTransfer.files[0];
  if (!file || upload.pending) return;
  if (source === 'invite') open(file);
  else if (!upload.book) selectFile(file);
}

function restore(event) { if (event.persisted) refresh(); }
onMounted(() => { refresh(); window.addEventListener('pageshow', restore); });
onBeforeUnmount(() => { clearTimeout(timer); request?.abort(); window.removeEventListener('pageshow', restore); });
</script>

<template>
  <BookHeader>
    <nav class="shelf-tools" aria-label="书架工具">
      <a href="/session-observation" class="shelf-sessions">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M5 3.5h14a2.5 2.5 0 0 1 2.5 2.5v9a2.5 2.5 0 0 1-2.5 2.5h-8l-5.5 4v-4H5A2.5 2.5 0 0 1 2.5 15V6A2.5 2.5 0 0 1 5 3.5Z"/>
          <circle cx="8" cy="10.5" r=".65"/><circle cx="12" cy="10.5" r=".65"/><circle cx="16" cy="10.5" r=".65"/>
        </svg>
        会话总览
      </a>
      <a href="/model-observation">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 13h5l3-9 4 16 3-10 2 3h3"/></svg>
        模型调用观测
      </a>
      <a href="/model-settings">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M3 7h3m6 0h9M3 17h9m6 0h3"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/>
        </svg>
        模型配置
      </a>
      <a href="/updates">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5v5h5M3.3 10a9 9 0 1 1 1 6M12 7v5l3 2"/></svg>
        更新历程
      </a>
    </nav>
    <button id="add-book" class="send" type="button" @click="open()"><span aria-hidden="true">＋</span> 添加书籍</button>
  </BookHeader>
  <main class="shelf-wrap">
    <section class="shelf-intro" aria-labelledby="shelf-title">
      <div class="shelf-copy">
        <h1 id="shelf-title">我的书架</h1>
        <p>选一本书，从一段原文、一个问题或一场书籍圆桌开始。</p>
        <button id="open-upload" type="button" class="import-invite" :class="{ dragging: drag === 'invite' }"
          @click="open()" @dragover.prevent="drag = 'invite'" @dragleave="drag = ''" @drop.prevent="drop($event, 'invite')">
          <span class="sheet-mark" aria-hidden="true"><i></i><i></i></span>
          <span><strong>添加一本书</strong><small>拖入 PDF 或选择文件</small></span>
        </button>
      </div>
      <div class="shelf-vignette" aria-hidden="true">
        <div class="reading-orbit"></div>
        <div class="reading-folio">
          <div class="folio-page folio-left"><i></i><i></i><i></i></div>
          <div class="folio-page folio-right"><i></i><i></i><i></i></div>
          <span class="folio-bookmark"></span>
        </div>
      </div>
    </section>
    <a class="roundtable-invite" href="/roundtable">
      <span class="roundtable-mark" aria-hidden="true"><i></i><i></i><i></i></span>
      <span><strong>书籍圆桌</strong><small>选几本书，让它们围绕同一个问题展开讨论。</small></span>
      <span class="roundtable-invite-action">进入圆桌</span>
    </a>
    <section class="shelf-content" aria-label="书架上的书">
      <div class="shelf-toolbar">
        <div ref="tabGroup" class="shelf-views" role="group" aria-label="书籍上架状态">
          <button v-for="tab in tabs" :key="tab.id" type="button" :aria-pressed="view === tab.id" @click="selectView(tab.id)">
            {{ tab.label }}<span v-if="loaded">{{ shelfCounts[tab.id] }}</span>
          </button>
        </div>
        <label class="shelf-search"><span class="search-mark" aria-hidden="true"></span>
          <span class="visually-hidden">按书名或作者搜索</span>
          <input id="book-search" v-model="query" type="search" placeholder="搜索书名或作者" maxlength="120"></label></div>
      <p v-if="notice" class="shelf-notice" role="status">{{ notice }}</p>
      <p v-if="!loaded || query.trim()" class="shelf-filter-result" role="status">
        {{ !loaded ? '正在读取书架…' : `找到 ${visible.length} 本书` }}</p>
      <div id="book-grid" class="book-grid"><BookCard v-for="book in visible" :key="book.id" :book :busy="retries.has(book.id)"
        :publishing="publicationUpdates.has(book.id)" @review="openReview" @edit="open(null, $event)"
        @publication="changePublication" /></div>
      <p v-if="loaded && !visible.length" class="shelf-empty">
        {{ query.trim() ? '当前列表没有找到匹配的书。' : tabs.find(tab => tab.id === view).empty }}
      </p>
    </section>
  </main>
  <SupplementDialog v-if="reviewBook" :book="reviewBook" :busy="retries.has(reviewBook.id)" :error="reviewError"
    @close="closeReview" @retry="retry(reviewBook)" />
  <dialog ref="dialog" id="upload-dialog" class="upload-dialog" aria-labelledby="upload-title" @cancel="upload.pending && $event.preventDefault()">
    <form class="upload-form" @submit.prevent="submit">
      <div class="upload-top"><h2 id="upload-title">{{ upload.book ? '编辑书名和作者' : '添加 PDF 书籍' }}</h2>
        <button type="button" class="close-upload" aria-label="关闭" :disabled="upload.pending" @click="dialog.close()">×</button></div>
      <label v-show="!upload.book" id="pdf-drop" class="pdf-drop" :class="{ dragging: drag === 'picker' }"
        @dragover.prevent="drag = 'picker'" @dragleave="drag = ''" @drop.prevent="drop($event, 'picker')">
        <span id="file-label" class="file-label">{{ upload.file?.name || '选择或拖入 PDF' }}</span>
        <span id="file-note" class="file-note">{{ upload.fileNote }}</span>
        <input ref="picker" id="pdf-file" type="file" class="visually-hidden" accept="application/pdf,.pdf" :disabled="upload.pending || Boolean(upload.book)"
          @change="selectFile($event.target.files[0])"></label>
      <template v-if="upload.book">
        <label class="upload-field">书名<input id="upload-book-title" ref="titleInput" v-model="upload.title" maxlength="120" :disabled="upload.pending"></label>
        <label class="upload-field">作者<input id="upload-author" v-model="upload.author" maxlength="100" :disabled="upload.pending"></label>
      </template>
      <p class="metadata-note" role="status">{{ upload.note }}</p>
      <p v-if="upload.error" class="error" role="alert">{{ upload.error }}</p>
      <div class="upload-footer"><progress v-if="upload.pending && !upload.book" max="100" :value="upload.progress" aria-label="上传进度"></progress>
        <button type="submit" class="send" :disabled="upload.pending">{{ submitLabel }}</button></div>
    </form>
  </dialog>
</template>
