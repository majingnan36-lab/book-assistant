// Apply a saved palette before the page's styles are painted.
try {
  const saved = localStorage.getItem('book-assistant.reading-theme');
  if (['lamplight', 'forest', 'vellum', 'ink'].includes(saved)) {
    document.documentElement.dataset.readingTheme = saved;
  }
} catch {
  // The current page can still change themes when browser storage is unavailable.
}
