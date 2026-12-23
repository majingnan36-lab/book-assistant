export const states = { running: '运行中', ok: '成功', error: '失败', cancelled: '已中断', unknown: '历史摘要', partial: '部分完成' };
export const labels = {
  'browser.ask': '浏览器提交问答',
  'http.request': '处理问答请求',
  'legacy.request': '历史调用摘要',
  'roundtable.discuss': '组织圆桌讨论',
  'roundtable.agent': '书籍发言',
  'roundtable.retrieve': '检索本书原文',
  'roundtable.check': '核对发言引用',
  'roundtable.moderate': '主持人总结',
  'qa.retrieve': '检索书中原文',
  'model.chat': '调用默认模型',
  'model.fallback': '切换备用模型',
  'qa.validate_reply': '解析回答与核对引用',
};
export const phases = {
  'roundtable.discuss': '讨论', 'roundtable.agent': '发言', 'roundtable.retrieve': '检索',
  'roundtable.check': '核对', 'roundtable.moderate': '总结', 'legacy.request': '历史',
  'browser.ask': '提交',
  'http.request': '接收', 'qa.retrieve': '检索',
  'model.chat': '推理', 'model.fallback': '推理', 'qa.validate_reply': '核对',
};
export function title(span) {
  if (span.legacy) return labels[span.name];
  if (span.business === 'roundtable') return '处理圆桌请求';
  if (span.business === 'model_test') return '模型配置试问';
  if (span.name === 'roundtable.agent' && span.input) return (span.input.stage === 'opening' ? '发言 · ' : '回应 · ') + span.input.title;
  const label = labels[span.name] || span.name;
  if (span.name !== 'model.chat') return label;
  const input = span.input;
  const name = input && input.provider !== 'default_chat' ? `调用 ${input.model || '模型'}` : label;
  return span.attributes.attempt ? `${name} · 第 ${span.attributes.attempt} 次` : name;
}

export function elapsed(ms) {
  if (ms == null) return '—';
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(2)} s`;
}

export function duration(span, now) {
  return span.duration_ms ?? Math.max(0, now - span.start_unix_ms);
}
