import { ref } from 'vue';

export const readingThemes = [
  { id: 'classic', title: '书页原色', description: '保留各页面的原有配色' },
  { id: 'lamplight', title: '夜灯书阁', description: '靛蓝夜色与暖金灯光' },
  { id: 'forest', title: '林间书房', description: '薄荷绿与自然纸白' },
  { id: 'vellum', title: '羊皮书页', description: '暖米色与旧书棕' },
  { id: 'ink', title: '青墨书笺', description: '雾蓝纸面与青墨笔迹' },
];

const storageKey = 'book-assistant.reading-theme';
const root = document.documentElement;
const chrome = document.querySelector('meta[name="theme-color"]');
const defaultChrome = chrome?.content;
export const activeTheme = ref('classic');

function applyTheme(value) {
  const id = readingThemes.some(theme => theme.id === value) ? value : 'classic';
  if (id === 'classic') delete root.dataset.readingTheme;
  else root.dataset.readingTheme = id;
  activeTheme.value = id;
  if (chrome) chrome.content = id === 'classic' ? defaultChrome : getComputedStyle(root).getPropertyValue('--read-cover').trim();
}

function restoreTheme() {
  try {
    applyTheme(localStorage.getItem(storageKey));
  } catch {
    applyTheme(root.dataset.readingTheme);
  }
}

export function selectReadingTheme(id) {
  applyTheme(id);
  try {
    localStorage.setItem(storageKey, activeTheme.value);
  } catch {
    // Palette selection remains active for this page.
  }
}

restoreTheme();
window.addEventListener('storage', event => {
  if (event.key === storageKey || event.key === null) restoreTheme();
});
window.addEventListener('pageshow', event => {
  if (event.persisted) restoreTheme();
});
