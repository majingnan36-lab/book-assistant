import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  base: '/assets/dist/',
  plugins: [vue()],
  build: {
    emptyOutDir: false,
    modulePreload: { polyfill: false },
    rollupOptions: {
      input: 'src/main.js',
      output: {
        entryFileNames: 'book-ui.js',
        chunkFileNames: 'chunks/[name]-[hash].js',
        // Lazy pages must not import the application bootstrap a second time.
        manualChunks: { 'vue-runtime': ['vue'] },
      },
    },
  },
});
