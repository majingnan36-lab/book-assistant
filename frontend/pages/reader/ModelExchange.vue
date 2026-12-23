<script setup>
import { computed, ref } from 'vue';
import TraceJson from './TraceJson.vue';

const props = defineProps({ span: Object, spans: Array, pdfUrl: String });
const tab = ref(props.span.input.passage_ids.length ? 'evidence' : 'request');
const input = computed(() => props.span.input);
const messages = computed(() => input.value.payload.messages);
const prompt = computed(() => messages.value.find(m => m.role === 'system')?.content);
const context = computed(() => {
  try { return JSON.parse(messages.value.find(m => m.role === 'user')?.content); }
  catch { return null; }
});
const passages = computed(() => context.value?.passages ?? []);
const validation = computed(() => {
  const siblings = props.spans.filter(item => item.parent_span_id === props.span.parent_span_id);
  const next = siblings[siblings.findIndex(item => item.span_id === props.span.span_id) + 1];
  return ['qa.validate_reply', 'roundtable.check'].includes(next?.name) ? next : null;
});
const checks = computed(() => validation.value?.citation_checks ?? []);
const verified = computed(() => checks.value.filter(item => item.status === 'verified'));
const reasons = { unknown: '编号不在本次输入中', duplicate: '重复引用', short: '引文过短', mismatch: '引文与原文不符' };
const rows = computed(() => passages.value.map(p => ({
  ...p, pages: input.value.pdf_pages?.[p.id],
  source: validation.value?.output?.sources?.find(s => s.id === p.id),
  accepted: verified.value.some(s => s.id === p.id),
  rejected: checks.value.some(s => s.id === p.id && s.status !== 'verified'),
})));
const tabs = computed(() => ({
  evidence: '关联原文 ' + passages.value.length, checks: '引用核验', request: '请求报文', prompt: '系统提示词', reply: '模型回复',
}));
const number = n => n == null ? '—' : n.toLocaleString('zh-CN');
const pageText = ([a, b]) => a === b ? a : a + '–' + b;
</script>

<template>
  <section class="exchange" aria-label="模型请求与响应">
    <div class="exchange-overview">
      <strong>{{ input.payload.model }}</strong>
      <span>{{ context?.book_title }}</span>
      <p>{{ input.question }}</p>
      <dl>
        <div><dt>原文片段</dt><dd>{{ number(input.passage_ids.length) }}</dd></div>
        <div><dt>原文字符</dt><dd>{{ number(input.evidence_chars) }}</dd></div>
        <div><dt>输入 Token</dt><dd>{{ number(span.attributes.prompt_tokens) }}</dd></div>
        <div><dt>输出 Token</dt><dd>{{ number(span.attributes.completion_tokens) }}</dd></div>
      </dl>
    </div>
    <nav aria-label="模型报文视图">
      <button v-for="(label, key) in tabs" :key="key" type="button" :aria-pressed="tab === key"
        @click="tab = key">{{ label }}</button>
    </nav>
    <div :key="tab" class="exchange-body">
      <template v-if="tab === 'evidence'">
        <p v-if="!context" role="status">无法解析消息内容，请查看请求报文。</p>
        <p v-else-if="!rows.length">本次请求未附带原文片段。</p>
        <template v-else>
          <p>按发送顺序排列，展开查看原文。{{ Object.keys(input.pdf_pages || {}).length ? '页码来自本地索引。' : '历史记录未保存页码。' }}</p>
          <details v-for="row in rows" :key="row.id" class="exchange-row">
            <summary>
              <code>{{ row.id }}</code>
              <span>{{ row.chapter || row.section }}</span>
              <b v-if="row.accepted">核验通过</b>
              <b v-else-if="row.rejected" class="exchange-warn">未通过</b>
              <small v-else>{{ number(Array.from(row.text).length) }} 字符</small>
            </summary>
            <div class="exchange-text">{{ row.text }}</div>
            <a v-if="pdfUrl && row.pages" :href="pdfUrl + '#page=' + row.pages[0]" target="_blank"
              rel="noopener">PDF 第 {{ pageText(row.pages) }} 页 ↗</a>
          </details>
        </template>
      </template>
      <template v-else-if="tab === 'checks'">
        <p v-if="!validation || validation.status === 'running'">{{ span.status === 'running' || validation?.status === 'running'
          ? '等待模型回复和原文核验…' : '本次调用没有对应的核验记录。' }}</p>
        <template v-else>
          <p v-if="validation.status === 'error'" class="exchange-warn">本次回答未通过整体校验。以下仅显示引文匹配结果。</p>
          <p v-if="!checks.length">本次没有进入核验的引文。</p>
          <template v-else>
            <strong>提交 {{ checks.length }} 条 · 核验通过 {{ verified.length }} 条</strong>
            <p>仅核对引文与片段的文字是否一致，忽略空白差异。</p>
            <div v-for="(item, index) in checks" :key="index" class="exchange-check">
              <code>{{ item.id }}</code>
              <b :class="{ 'exchange-warn': item.status !== 'verified' }">{{ reasons[item.status] || '核验通过' }}</b>
              <template v-if="item.status === 'verified'">
                <blockquote v-if="rows.find(r => r.id === item.id)?.source">{{ rows.find(r => r.id === item.id).source.quote }}</blockquote>
                <a v-if="pdfUrl && input.pdf_pages?.[item.id]" :href="pdfUrl + '#page=' + input.pdf_pages[item.id][0]"
                  target="_blank" rel="noopener">PDF 第 {{ pageText(input.pdf_pages[item.id]) }} 页 ↗</a>
              </template>
            </div>
          </template>
        </template>
      </template>
      <template v-else-if="tab === 'request'">
        <p>发送的 JSON 请求体，敏感凭据已隐藏。包含对话与书籍内容，复制时请留意隐私。</p>
        <TraceJson :value="input.payload" label="完整请求报文" />
      </template>
      <TraceJson v-else-if="tab === 'prompt'" :value="prompt" label="系统提示词" plain />
      <template v-else>
        <template v-if="span.partial_reply">
          <p class="exchange-warn">调用中断，以下为已收到的部分正文。</p>
          <TraceJson :value="span.partial_reply" label="部分模型正文" plain />
        </template>
        <p v-else-if="span.output?.reply">按流式返回顺序拼接的模型正文，未经回答解析。</p>
        <TraceJson v-if="span.output?.reply" :value="span.output.reply" label="模型原始正文" plain />
        <TraceJson v-else-if="span.output" :value="span.output" label="调用结果" />
        <p v-else>{{ span.status === 'running' ? '正在等待模型返回完整正文…' : '未收到模型正文。' }}</p>
      </template>
    </div>
  </section>
</template>
