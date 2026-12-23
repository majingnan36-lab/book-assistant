<script setup>
import { ref } from 'vue';
import { pageLabel } from '../../shared/http.js';

defineProps({ guide: Object, failed: Boolean, practice: Boolean });
const emit = defineEmits(['retry', 'topic', 'overview', 'experience']);
const dialog = ref(null);
const visit = ref(0);

function show() {
  if (dialog.value.open) return;
  visit.value += 1;
  dialog.value.showModal();
}

defineExpose({ show, close: () => dialog.value.close() });
</script>

<template>
  <dialog id="reading-guide" ref="dialog" aria-labelledby="guide-heading">
    <header class="guide-header"><h2 id="guide-heading">{{ practice ? '选一个方法练习' : '认识这本书' }}</h2>
      <button type="button" class="quiet-button" @click="dialog.close()">关闭</button></header>
    <div :key="visit" class="guide-content">
      <template v-if="failed"><p>暂时无法读取导览。</p><button type="button" class="idea" @click="emit('retry')">重试</button></template>
      <p v-else-if="!guide">正在读取书籍导览…</p>
      <template v-else>
        <template v-if="!practice">
          <p class="guide-overview">{{ guide.summary }}</p>
          <section v-if="guide.use"><h3>什么时候读它</h3><p>{{ guide.use }}</p></section>
          <section v-if="guide.limits"><h3>阅读时留意</h3><p>{{ guide.limits }}</p></section>
          <h3 class="guide-path-label">入门学习路径</h3>
        </template>
        <ol v-if="guide.topics.length" class="guide-path">
          <li v-for="topic in guide.topics" :key="topic.id">
            <details class="guide-topic"><summary>{{ topic.title }}</summary>
              <div class="guide-topic-body">
                <section class="answer-section"><h3>{{ guide.from_chapters ? '原文节选' : '先认识这个方法' }}</h3><p>{{ topic.intro }}</p></section>
                <div class="answer-links guide-topic-actions">
                  <button type="button" class="idea" @click="emit('topic', practice ? 'practice' : 'learn', topic)">{{ practice ? '开始练习' : '和助手一起学' }}</button>
                  <button type="button" class="idea" @click="emit('topic', practice ? 'learn' : 'practice', topic)">{{ practice ? '先了解这个主题' : '练习这个方法' }}</button>
                </div>
                <template v-for="[label, text] in [['可以从这些困惑聊起', topic.daily], ['先想一个问题', topic.clarification],
                  ['前置与关联概念', topic.connections], ['情境练习', topic.exercise], ['练习后想一想', topic.reflection]]" :key="label">
                  <section v-if="text" class="answer-section"><h3>{{ label }}</h3><p>{{ text }}</p></section>
                </template>
                <div class="guide-originals"><a v-for="source in topic.sources" :key="source.id" class="source-button"
                  :href="source.url" target="_blank" rel="noopener">读原文 · {{ pageLabel(source.pages) }}</a></div>
              </div>
            </details>
          </li>
        </ol>
        <div class="answer-links">
          <button v-if="!practice" type="button" class="idea" @click="emit('overview')">请助手介绍全书</button>
          <button type="button" class="idea" @click="emit('experience')">从自己的经历开始</button>
        </div>
      </template>
    </div>
  </dialog>
</template>
