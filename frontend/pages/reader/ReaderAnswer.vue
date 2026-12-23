<script setup>
import { computed } from 'vue';
import MarkdownText from '../../shared/MarkdownText.vue';
import { pageLabel } from '../../shared/http.js';

const props = defineProps({ answer: Object, mode: String, requestId: String });
const emit = defineEmits(['source']);
const sourceItems = computed(() => props.answer.sources || []);
const analysis = computed(() => props.answer.analysis || []);
const remaining = computed(() => {
  const shown = new Set(analysis.value.flatMap(point => point.source_ids));
  return sourceItems.value.filter(source => !shown.has(source.id));
});
const sourceLabel = source => `查看引用，${source.title}，${pageLabel(source.pages)}`;
const sourcePoint = point => sourceItems.value.filter(source => point.source_ids.includes(source.id));
const sections = computed(() => [
  ['怎样理解和应用', props.answer.advice], ['情境示例', props.answer.example],
  ['适用边界', props.answer.limitations], ['接下来可以试一次', props.answer.next_step], ['试完可以想一想', props.answer.reflection],
].filter(([, text]) => text));
</script>

<template>
  <p v-if="answer.status === 'insufficient'">可以再告诉我一点具体情况吗？如果你想核对书里的内容，也可以发章节名或原文。</p>
  <template v-else-if="['clarify', 'practice_continue'].includes(answer.status)">
    <p v-if="answer.local" class="review-notice">本地练习提示</p>
    <MarkdownText v-if="answer.message" :text="answer.message" />
    <MarkdownText class="guided-question" :text="answer.question" />
  </template>
  <template v-else-if="['practice', 'practice_review'].includes(answer.status)">
    <p v-if="answer.notice" class="review-notice">{{ answer.notice }}</p>
    <MarkdownText v-if="answer.message" :text="answer.message" />
    <section v-if="answer.scenario" class="answer-section"><h3>情境练习</h3><MarkdownText :text="answer.scenario" /></section>
    <section v-if="answer.review" class="answer-section"><h3>本地练习复盘</h3><p>{{ answer.review }}</p></section>
    <p v-if="answer.review" class="guided-question">{{ answer.question }}</p>
    <MarkdownText v-else class="guided-question" :text="answer.question" />
    <div v-if="sourceItems.length" class="answer-links">
      <button v-for="source in sourceItems" :key="source.id" type="button" class="source-button"
        :aria-label="sourceLabel(source)" @click="emit('source', source.id)">{{ pageLabel(source.pages) }}</button>
    </div>
    <p v-if="answer.review && requestId" class="request-reference">请求编号 <code>{{ requestId }}</code></p>
  </template>
  <template v-else>
    <p v-if="answer.status === 'general'" class="review-notice">本轮依据对话上下文和通用知识。</p>
    <section v-if="answer.situation" class="answer-section"><h3>我们现在要处理什么</h3><MarkdownText :text="answer.situation" /></section>
    <section v-if="answer.roleplay" class="answer-section"><h3>对方可能这样回应 · 模拟</h3><MarkdownText :text="answer.roleplay" /></section>
    <section class="answer-section"><h3>{{ answer.status === 'general' ? '通用参考' : mode === 'ask' ? '先给结论' : '先说说这个思路' }}</h3>
      <MarkdownText :text="answer.principle" /></section>
    <section v-if="analysis.length" class="answer-section"><h3>书中怎么解释</h3>
      <section v-for="(point, index) in analysis" :key="index" class="answer-point">
        <h4>{{ point.title }}</h4><MarkdownText :text="point.text" />
        <div v-if="sourcePoint(point).length" class="answer-links">
          <button v-for="source in sourcePoint(point)" :key="source.id" type="button" class="source-button"
            :aria-label="sourceLabel(source)" @click="emit('source', source.id)">{{ pageLabel(source.pages) }}</button>
        </div>
      </section>
    </section>
    <section v-for="[label, text] in sections" :key="label" class="answer-section"><h3>{{ label }}</h3><MarkdownText :text /></section>
    <div v-if="remaining.length" class="answer-links">
      <button v-for="source in remaining" :key="source.id" type="button" class="source-button"
        :aria-label="sourceLabel(source)" @click="emit('source', source.id)">{{ pageLabel(source.pages) }}</button>
    </div>
  </template>
</template>
