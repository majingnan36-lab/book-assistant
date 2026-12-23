export const processingSteps = [
  { key: 'validate', name: '检查 PDF', stages: ['validate'] },
  { key: 'extract', name: '提取正文与 OCR', stages: ['metadata', 'extract', 'ocr', 'ocr_backup', 'ocr_local'] },
  { key: 'structure', name: '整理章节', stages: ['structure'] },
  { key: 'chunk', name: '切分原文', stages: ['chunk'] },
  { key: 'cards', name: '生成知识卡片', stages: ['cards'] },
  { key: 'quality', name: '质检与索引', stages: ['quality', 'index'] },
];

export const reviewPagesHint = 'OCR 未能补充文字的页面可能是照片、插图等纯图片页。可先查看原 PDF，确认有需要收录的文字再补录。';

export function isProcessing(book) {
  return ['queued', 'processing'].includes(book?.status);
}

export function processingFailed(book) {
  return Boolean(book && (book.status === 'failed' || (book.status === 'ready' && book.stage !== 'ready' && book.error)));
}

export function processingLabel(book) {
  const ocr = { ocr: '默认 OCR', ocr_backup: '备用 OCR', ocr_local: '本机 OCR' }[book.stage];
  if (ocr) return `正在用${ocr}识别第 ${book.pages_done + 1} 页`;
  return { queued: '等待后台处理', validate: '检查 PDF', metadata: '识别书名和作者', extract: '逐页提取正文',
    structure: '整理章节和页码', chunk: '按设置切分原文', cards: '生成知识卡片',
    quality: '核对字符和页码', index: '建立问答索引' }[book.stage] || '';
}

export function stepMeasurement(book) {
  const unit = { cards: '张', structure: '页', chunk: '段', quality: '项' }[book.stage];
  if (unit && book.step_total) return { done: book.step_done, total: book.step_total, unit };
  if (processingSteps[1].stages.includes(book.stage) && book.pages_total) {
    return { done: book.pages_done, total: book.pages_total, unit: '页' };
  }
  return null;
}
