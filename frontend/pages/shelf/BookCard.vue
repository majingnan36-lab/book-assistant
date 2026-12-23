<script setup>
import { computed, ref } from 'vue';
import { isProcessing, processingFailed, processingLabel, stepMeasurement } from '../../shared/book-processing.js';

const props = defineProps({ book: { type: Object, required: true }, busy: Boolean, publishing: Boolean });
const emit = defineEmits(['edit', 'review', 'publication']);
const readable = computed(() => props.book.can_read && (props.book.published ?? true));
const readyToPublish = computed(() => props.book.shelf_state === 'pending' && props.book.can_publish);
const imageLoaded = ref(false);
const imageFailed = ref(false);
const colors = [
  ['#d9e9df', '#eef1d7', '#59816a'], ['#e4eaf3', '#eaf0fb', '#587596'], ['#f0e8db', '#fbf1db', '#987a56'],
  ['#e9e7f0', '#f3e9f1', '#846d91'], ['#dcebee', '#ebf5f4', '#5a8790'],
];
const color = computed(() => {
  const index = props.book.id === 'carnegie' ? 0 : 1 + parseInt(props.book.id.slice(0, 3), 16) % (colors.length - 1);
  const [tile, jacket, spine] = colors[index];
  return { '--tile': tile, '--jacket': jacket, '--spine': spine };
});
const reviewCount = computed(() => props.book.review_pages.length);
const running = computed(() => isProcessing(props.book));
const failed = computed(() => processingFailed(props.book));
const label = computed(() => processingLabel(props.book));
const measured = computed(() => stepMeasurement(props.book));
const management = ref(null);

function closeManagement() {
  management.value.open = false;
}

function dismissManagement(event) {
  if (!management.value.contains(event.relatedTarget)) closeManagement();
}

function escapeManagement(event) {
  if (!management.value.open) return;
  event.stopPropagation();
  management.value.querySelector('summary').focus();
  closeManagement();
}
</script>

<template>
  <article class="shelf-item" :data-book="book.id">
    <component :is="readable ? 'a' : 'div'" :href="readable ? book.reader_url : undefined"
      class="shelf-jacket" :class="{ 'shelf-link': readable }" :aria-label="readable ? `打开《${book.title}》问答` : undefined">
      <div class="shelf-visual" :style="color" aria-hidden="true">
        <div class="spine-book" :class="{ 'has-image': imageLoaded }">
          <span class="spine-title">{{ book.title }}</span>
          <img v-if="book.cover_url && book.can_read && !imageFailed" :src="book.cover_url" alt="" loading="lazy"
            @load="imageLoaded = true" @error="imageFailed = true">
        </div>
      </div>
    </component>
    <h2 class="shelf-title" :title="book.title"><span>{{ book.title }}</span></h2>
    <p class="shelf-author" :title="book.author || undefined">{{ book.author }}</p>
    <div class="shelf-facts">
      <span v-if="book.pages_total">{{ book.pages_total }} 页</span>
      <span v-if="book.ocr_pages" class="shelf-ocr" :title="`${book.ocr_pages} 页已通过 OCR 识别`">OCR {{ book.ocr_pages }} 页</span>
    </div>
    <button v-if="reviewCount" type="button" class="shelf-review" aria-haspopup="dialog"
      @click="emit('review', book.id, $event.currentTarget)">
      <span class="shelf-review-dot" :class="{ running }" aria-hidden="true"></span>
      <span>{{ busy || running ? '补录中' : failed ? '补录待重试' : `${reviewCount} 页待补录` }}</span>
      <span class="shelf-review-arrow" aria-hidden="true">↗</span>
    </button>
    <p v-else-if="book.status === 'uploaded'" class="shelf-state awaiting">已上传，等待加工</p>
    <template v-else-if="failed">
      <p class="shelf-state failed">{{ book.can_read ? '本次加工失败' : '加工失败' }}</p><p class="shelf-meta">{{ book.error }}</p>
      <p class="shelf-meta">图书编号 {{ book.id.slice(0, 12) }}</p>
    </template>
    <div v-else-if="running" class="import-status">
      <div class="import-status-line"><p class="shelf-state">{{ label }}</p>
        <span v-if="measured" class="import-page-count">{{ measured.done }}/{{ measured.total }} {{ measured.unit }}</span></div>
      <progress :aria-label="label" :max="measured?.total" :value="measured?.done"></progress>
    </div>
    <p v-else-if="readyToPublish" class="shelf-state awaiting">加工完成，等待上架</p>
    <div class="shelf-item-actions">
      <a v-if="readable" class="send shelf-read" :href="book.reader_url">开始问答 <span aria-hidden="true">›</span></a>
      <button v-else-if="readyToPublish" class="send shelf-read" type="button" :disabled="publishing" @click="emit('publication', book)">
        {{ publishing ? '正在上架…' : '上架并启用问答' }}
      </button>
      <a v-else class="send shelf-read" :href="book.pdf_url" target="_blank" rel="noopener">打开原书 <span aria-hidden="true">↗</span></a>
      <button v-if="reviewCount && running" type="button" class="book-processing" aria-haspopup="dialog"
        @click="emit('review', book.id, $event.currentTarget)">
        <span>查看进度</span><span class="book-processing-arrow" aria-hidden="true">↗</span>
      </button>
      <a v-else class="book-processing" :href="`${book.reader_url}/processing`">
        <span>{{ running ? '查看进度' : book.status === 'uploaded' ? '设置加工' : failed ? '查看并重试' : '加工详情' }}</span>
        <span class="book-processing-arrow" aria-hidden="true">↗</span>
      </a>
      <details ref="management" class="book-management" @focusout="dismissManagement" @keydown.esc="escapeManagement">
        <summary><span>管理</span><span aria-hidden="true">⋯</span></summary>
        <div class="book-management-actions">
          <button type="button" @click="closeManagement(); emit('edit', book)">编辑书名和作者</button>
          <button v-if="reviewCount" type="button" aria-haspopup="dialog"
            @click="closeManagement(); emit('review', book.id, management.querySelector('summary'))">补录扫描页</button>
          <button v-if="book.published || (book.shelf_state === 'unlisted' && book.can_publish)" type="button" :disabled="publishing"
            @click="closeManagement(); emit('publication', book)">
            {{ publishing ? '正在保存…' : book.published ? '下架' : '重新上架' }}
          </button>
        </div>
      </details>
    </div>
  </article>
</template>
