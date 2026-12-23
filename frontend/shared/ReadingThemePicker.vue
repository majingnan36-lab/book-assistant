<script setup>
import { ref } from 'vue';
import { activeTheme, readingThemes, selectReadingTheme } from './reading-preferences.js';

const dialog = ref(null);

function openThemes() {
  dialog.value.showModal();
  dialog.value.querySelector('[aria-pressed="true"]')?.focus();
}

function choose(id) {
  selectReadingTheme(id);
  dialog.value.close();
}
</script>

<template>
  <button type="button" class="reading-theme-trigger" aria-haspopup="dialog" @click="openThemes">
    <span class="reading-theme-icon" aria-hidden="true"></span><span>主题</span>
  </button>
  <Teleport to="body">
    <dialog ref="dialog" class="reading-theme-dialog" aria-labelledby="reading-theme-title">
      <div class="reading-theme-heading">
        <h2 id="reading-theme-title">阅读主题</h2>
        <form method="dialog"><button type="submit" class="quiet-button">关闭</button></form>
      </div>
      <div class="reading-theme-options">
        <button v-for="theme in readingThemes" :key="theme.id" type="button" class="reading-theme-option"
          :class="{ 'reading-theme-original': theme.id === 'classic' }" :aria-pressed="activeTheme === theme.id"
          @click="choose(theme.id)">
          <span class="reading-theme-preview" :data-theme-preview="theme.id" aria-hidden="true"><i></i><i></i><i></i></span>
          <span><strong>{{ theme.title }}</strong><small>{{ theme.description }}</small></span>
          <span v-if="activeTheme === theme.id" class="reading-theme-check" aria-hidden="true">✓</span>
        </button>
      </div>
    </dialog>
  </Teleport>
</template>
