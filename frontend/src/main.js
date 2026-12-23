import { createApp } from 'vue';

const pages = {
  'session-observation': () => import('../pages/session-observation/SessionPage.vue'),
  shelf: () => import('../pages/shelf/ShelfPage.vue'),
  updates: () => import('../pages/updates/UpdatesPage.vue'),
  'book-processing': () => import('../pages/book-processing/BookProcessingPage.vue'),
  reader: () => import('../pages/reader/ReaderPage.vue'),
  roundtable: () => import('../pages/roundtable/RoundtablePage.vue'),
  'model-observation': () => import('../pages/model-observation/ModelObservationPage.vue'),
  'model-settings': () => import('../pages/model-settings/ModelSettingsPage.vue'),
};

const root = document.querySelector('#book-app');
const load = pages[root?.dataset.page];
if (load) {
  load().then(({ default: Page }) => createApp(Page).mount(root)).catch(error => {
    console.error(error);
    root.textContent = '页面加载失败，请刷新重试。';
  });
}
