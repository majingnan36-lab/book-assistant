<script setup>
import { computed, nextTick, onMounted, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { releases, topics } from './releases.js';

const topic = ref('');
const oldestFirst = ref(false);
const filters = [['', '全部'], ...Object.entries(topics)];
const dateLabel = date => `${Number(date.slice(5, 7))} 月 ${Number(date.slice(8))} 日`;
const days = computed(() => {
  const all = releases.map(day => ({
    ...day, entries: day.entries.filter(([key]) => !topic.value || key === topic.value),
  })).filter(day => day.entries.length);
  return oldestFirst.value ? all : all.reverse();
});
const total = computed(() => days.value.reduce((sum, day) => sum + day.entries.length, 0));

function selectTopic(key) {
  topic.value = key;
  if (location.hash) history.replaceState(history.state, '', location.pathname + location.search);
}

onMounted(async () => {
  if (!location.hash) return;
  await nextTick();
  document.getElementById(location.hash.slice(1))?.scrollIntoView();
});
</script>

<template>
  <BookHeader><nav class="bookmark-nav" aria-label="快捷导航"><a class="bookmark-link" href="/"><span>返回书架</span></a></nav></BookHeader>
  <main class="updates-wrap">
    <section class="updates-hero" aria-labelledby="updates-title">
      <div>
        <p class="updates-period"><time :datetime="releases[0].date">{{ releases[0].date.replaceAll('-', '.') }}</time>
          <span aria-hidden="true"></span>
          <time :datetime="releases.at(-1).date">{{ releases.at(-1).date.replaceAll('-', '.') }}</time></p>
        <h1 id="updates-title">更新历程</h1>
        <p class="updates-description">从一本书的问答，到可加工的书架、多书圆桌与模型观测。</p>
      </div>
      <div class="updates-art" aria-hidden="true">
        <div class="updates-folio"><i></i><i></i><i></i></div>
        <div class="updates-ribbon"><i></i><i></i><i></i><i></i><i></i></div>
      </div>
    </section>
    <div class="updates-controls">
      <div class="updates-filters" role="group" aria-label="按功能筛选">
        <button v-for="[key, name] in filters" :key="key" type="button"
          :aria-pressed="topic === key" @click="selectTopic(key)">{{ name }}</button>
      </div>
      <div class="updates-view">
        <span role="status">{{ total }} 项更新</span>
        <button type="button" :aria-pressed="oldestFirst" @click="oldestFirst = !oldestFirst">
          <span class="updates-sort-mark" aria-hidden="true">{{ oldestFirst ? '↑' : '↓' }}</span> 最早优先
        </button>
      </div>
    </div>
    <div class="updates-layout">
      <nav class="updates-index" aria-label="按日期跳转">
        <p>按日期跳转</p>
        <ol>
          <li v-for="day in days" :key="day.date"><a :href="`#day-${day.date}`">
            <time :datetime="day.date">{{ dateLabel(day.date) }}</time>
            <span>{{ day.entries.length }} 项</span>
          </a></li>
        </ol>
      </nav>
      <div class="updates-track">
        <section v-for="day in days" :id="`day-${day.date}`" :key="day.date" class="updates-day"
          :aria-labelledby="`title-${day.date}`">
          <header class="updates-day-head">
            <time :datetime="day.date">{{ dateLabel(day.date) }}</time>
            <h2 :id="`title-${day.date}`">{{ day.title }}</h2>
          </header>
          <ol class="updates-entries">
            <li v-for="[key, title, description] in oldestFirst ? day.entries : [...day.entries].reverse()" :key="title"
              :data-topic="key">
              <span class="updates-topic">{{ topics[key] }}</span>
              <div><h3>{{ title }}</h3><p>{{ description }}</p></div>
            </li>
          </ol>
        </section>
      </div>
    </div>
    <footer class="updates-end">
      <p>按北京时间记载，早期条目依据项目记录整理。</p>
      <a href="/">返回书架</a>
    </footer>
  </main>
</template>
