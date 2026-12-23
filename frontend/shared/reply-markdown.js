import { MarkdownIt, katex } from '../vendor/markdown-math.js';

const markdown = new MarkdownIt({ html: false, breaks: true }).use(katex, {
  delimiters: 'all',
  mathFence: true,
  throwOnError: false,
  trust: false,
  maxSize: 20,
  maxExpand: 500,
});

// Display image descriptions without fetching images named in a model reply.
markdown.renderer.rules.image = (tokens, index) => markdown.utils.escapeHtml(tokens[index].content);

export function renderMarkdown(text, className = '') {
  const body = document.createElement('div');
  body.className = className ? `reply-markdown ${className}` : 'reply-markdown';
  try {
    body.innerHTML = markdown.render(text);
  } catch {
    body.textContent = text;
    body.classList.add('reply-markdown-plain');
    return body;
  }

  for (const table of body.querySelectorAll('table')) {
    const scroll = document.createElement('div');
    scroll.className = 'reply-table';
    table.before(scroll);
    scroll.append(table);
  }
  return body;
}
