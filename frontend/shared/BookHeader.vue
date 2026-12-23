<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import ReadingThemePicker from './ReadingThemePicker.vue';

const props = defineProps({ shortcut: Array, shortcuts: Array });
const links = computed(() => {
  const actions = props.shortcuts ?? (props.shortcut ? [props.shortcut] : []);
  return actions.length ? [['/', '返回书架'], ...actions] : [];
});
const opening = ref('');
const header = ref(null);
let sizeObserver;
let navigationTimer;

function openBookmark(event, href) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  event.preventDefault();
  if (opening.value) return;
  opening.value = href;
  navigationTimer = setTimeout(() => {
    opening.value = '';
    window.location.assign(href);
  }, 180);
}

onMounted(() => {
  const element = header.value;
  const syncHeight = () => {
    document.documentElement.style.setProperty('--book-header-height', `${element.offsetHeight}px`);
  };
  sizeObserver = new ResizeObserver(syncHeight);
  sizeObserver.observe(element);
  syncHeight();
});

onBeforeUnmount(() => {
  clearTimeout(navigationTimer);
  sizeObserver?.disconnect();
  document.documentElement.style.removeProperty('--book-header-height');
});
</script>

<template>
  <header ref="header" class="topbar">
    <div class="topbar-inner">
      <div class="topbar-brand-group">
        <a class="brand" href="/">
          <span class="brand-mark" aria-hidden="true"><i></i><i></i></span>
          <span>书页问答</span>
        </a>
        <ReadingThemePicker />
      </div>
      <slot />
      <nav v-if="links.length" class="bookmark-nav" aria-label="快捷导航">
        <a v-for="[href, label] in links" :key="href" :href="href" class="bookmark-link"
          :class="{ 'bookmark-opening': opening === href }" @click="openBookmark($event, href)">
          <span>{{ label }}</span>
        </a>
      </nav>
    </div>
  </header>
</template>
