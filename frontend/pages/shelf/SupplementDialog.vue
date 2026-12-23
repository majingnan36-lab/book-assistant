<script setup>
import { computed, onMounted, ref } from 'vue';
import { isProcessing, processingFailed, processingLabel, processingSteps, reviewPagesHint, stepMeasurement } from '../../shared/book-processing.js';

const props = defineProps({ book: { type: Object, required: true }, busy: Boolean, error: String });
const emit = defineEmits(['close', 'retry']);
const dialog = ref(null);
const running = computed(() => isProcessing(props.book));
const failed = computed(() => processingFailed(props.book));
const pages = computed(() => props.book.review_pages);
const complete = computed(() => props.book.stage === 'ready' && !pages.value.length);
const canRetry = computed(() => pages.value.length && ['ready', 'failed'].includes(props.book.status));
const label = computed(() => props.busy ? '正在提交任务' : running.value ? processingLabel(props.book) || '正在处理'
  : failed.value ? '补录未完成' : complete.value ? '补录完成' : '等待补录');
const measured = computed(() => running.value ? stepMeasurement(props.book) : null);
const activeStep = computed(() => processingSteps.findIndex(step => step.stages.includes(props.book.stage)));
const ranges = computed(() => {
  const result = [];
  for (const page of [...new Set(pages.value)].sort((left, right) => left - right)) {
    const last = result.at(-1);
    if (last?.[1] === page - 1) last[1] = page;
    else result.push([page, page]);
  }
  return result;
});

onMounted(() => dialog.value.showModal());
</script>

<template>
  <dialog ref="dialog" class="supplement-dialog" aria-labelledby="supplement-title"
    @close="emit('close')" @click.self="dialog.close()">
    <header class="supplement-head">
      <div class="supplement-scan" aria-hidden="true"><i></i><i></i><i></i><b v-if="running"></b></div>
      <div class="supplement-heading">
        <h2 id="supplement-title">扫描页补录</h2>
        <p>{{ book.title }}</p>
      </div>
      <button type="button" class="supplement-close" aria-label="关闭补录详情" autofocus @click="dialog.close()">×</button>
    </header>
    <div class="supplement-body">
      <section class="supplement-status" aria-label="补录进度">
        <div class="supplement-status-line" role="status">
          <strong><i :class="{ running, failed }" aria-hidden="true"></i>{{ label }}</strong>
          <span v-if="measured">{{ measured.done }} / {{ measured.total }} {{ measured.unit }}</span>
        </div>
        <progress v-if="running" :max="measured?.total || 1" :value="measured?.done ?? null" aria-label="当前步骤进度"></progress>
        <ol v-if="running && activeStep >= 0" class="supplement-steps" aria-label="加工步骤">
          <li v-for="(step, index) in processingSteps" :key="step.key" :data-complete="index < activeStep"
            :aria-current="index === activeStep ? 'step' : undefined">{{ step.name }}</li>
        </ol>
        <p v-if="error" class="supplement-warning" role="alert">{{ error }}</p>
        <p v-else-if="book.error && !running" class="supplement-warning"><strong>上次加工</strong> {{ book.error }}</p>
        <p v-else-if="complete">待补录页面已全部处理，问答索引已更新。</p>
      </section>
      <section v-if="ranges.length" class="supplement-pages" aria-labelledby="supplement-pages-title">
        <div class="supplement-pages-title">
          <h3 id="supplement-pages-title">{{ pages.length }} 页待补录</h3>
          <span>点击页码查看原 PDF</span>
        </div>
        <p class="supplement-pages-hint">{{ reviewPagesHint }}</p>
        <ul>
          <li v-for="[first, last] in ranges" :key="first">
            <a :href="`${book.pdf_url}#page=${first}`" target="_blank" rel="noopener">
              第 {{ first === last ? first : `${first}–${last}` }} 页 <span aria-hidden="true">↗</span>
            </a>
          </li>
        </ul>
      </section>
    </div>
    <footer class="supplement-footer">
      <a class="supplement-workshop" :href="`${book.reader_url}/processing`">查看加工详情 <span aria-hidden="true">↗</span></a>
      <button v-if="canRetry && !running" class="send" type="button" :disabled="busy" @click="emit('retry')">
        {{ busy ? '正在提交…' : '开始补录' }}
      </button>
      <a v-else-if="book.can_read && book.published" class="send" :href="book.reader_url">继续问答</a>
    </footer>
  </dialog>
</template>
