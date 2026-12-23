<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import BookHeader from '../../shared/BookHeader.vue';
import { fetchJson, jsonOptions } from '../../shared/http.js';

const endpoint = '/api/model-settings';
const question = ref('请用一句话说说，怎样把读到的知识用在生活里？');
const data = ref(null);
const editing = ref(null);
const category = ref('text');
const ocrSelected = ref('primary');
const ocrKey = ref('');
const ocrDraft = reactive({});
const ocrResult = ref(null);
const draft = reactive({});
const working = ref('');
const output = ref(null);
const notice = ref('');
const problem = ref('');
const stamp = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' });
const active = computed(() => data.value?.profiles.find(profile => profile.id === data.value.active_id));
const profile = computed(() => data.value?.profiles.find(item => item.id === editing.value));
const categories = [
  { id: 'text', label: '文本模型', description: '问答、导览与圆桌' },
  { id: 'voice', label: '语音模型', description: '语音识别与合成' },
  { id: 'generation', label: '多模态生成模型', description: '图像与视频生成' },
  { id: 'understanding', label: '多模态理解模型', description: '扫描页 OCR' },
];
const currentCategory = computed(() => categories.find(item => item.id === category.value));
const ocr = computed(() => data.value?.ocr?.services.find(item => item.id === ocrSelected.value));
const ocrDirty = computed(() => Boolean(ocrKey.value.trim()) ||
  Object.entries(ocr.value?.connection || {}).some(([key, value]) => ocrDraft[key] !== value));
const keySources = {
  saved: '本页保存的 OCR 密钥',
  READER_OCR_API_KEY: '环境变量 READER_OCR_API_KEY',
  READER_OCR_BACKUP_API_KEY: '环境变量 READER_OCR_BACKUP_API_KEY',
  primary: '共用主识别接口的密钥',
};
const categoryCount = id => id === 'text' ? data.value.profiles.length
  : id === 'understanding' ? data.value.ocr?.services.length || 0 : 0;

function selectCategory(id) {
  category.value = id;
  problem.value = '';
  notice.value = '';
  if (id === 'understanding' && ocr.value) editOCR();
}

function selectOCR(id) {
  ocrSelected.value = id;
  editOCR();
  problem.value = '';
  notice.value = '';
}

function editOCR() {
  Object.assign(ocrDraft, ocr.value.connection);
  ocrKey.value = '';
  ocrResult.value = null;
}

function ocrStatus(item) {
  if (data.value.ocr.local_only) return '仅本机 OCR';
  if (!item.connection.enabled) return '已停用';
  return item.enabled ? '密钥已配置' : '待配置密钥';
}

function editable(provider, row) {
  const { label, model, base_url, token_field, token_limit, include_usage, json_mode } = row;
  return { provider, label, model, base_url, token_field, token_limit, include_usage, json_mode, api_key: '' };
}

const clean = computed(() => profile.value && JSON.stringify(draft) ===
  JSON.stringify(editable(profile.value.provider, profile.value)));
const keyHint = computed(() => {
  if (profile.value?.base_url === draft.base_url && profile.value?.has_key && profile.value.provider === draft.provider) {
    return profile.value.uses_environment_key ? '正在使用启动环境的默认密钥，留空继续使用。' : '密钥已保存，留空保留现有密钥。';
  }
  return '云端服务使用 API 密钥，本机服务可留空。';
});

function options(method, body) {
  const request = jsonOptions(method, body);
  request.headers['X-Book-Settings'] = 'model';
  return request;
}

function edit(row) {
  editing.value = row?.id || null;
  const preset = row?.provider || 'openai';
  Object.assign(draft, editable(preset, row || data.value.presets[preset]));
  output.value = null;
  problem.value = '';
  notice.value = '';
}

function changeProvider(event) {
  const provider = event.target.value;
  Object.assign(draft, editable(provider, data.value.presets[provider]));
  output.value = null;
}

async function run(action, task) {
  working.value = action;
  problem.value = '';
  notice.value = '';
  try {
    await task();
  } catch (error) {
    problem.value = error instanceof TypeError ? '本地服务未连接，请刷新重试。' : error.message;
  } finally {
    working.value = '';
  }
}

function load() {
  return run('load', async () => {
    data.value = await fetchJson(endpoint, { cache: 'no-store' });
    edit(active.value);
  });
}

function save() {
  return run('save', async () => {
    const url = editing.value ? `${endpoint}/${editing.value}` : endpoint;
    const payload = { ...draft, label: draft.label.trim(), model: draft.model.trim(), api_key: draft.api_key.trim() || null };
    const saved = await fetchJson(url, options(editing.value ? 'PUT' : 'POST', payload),
      '配置未能保存，请检查接口地址、模型 ID 和高级选项。');
    data.value.profiles = [...data.value.profiles.filter(item => item.id !== saved.id), saved];
    edit(saved);
    notice.value = saved.configured ? '配置已保存，可以试问模型。' : '配置已保存，请填写 API 密钥后再测试。';
  });
}

function saveOCR(restore = false) {
  const apiKey = restore ? null : ocrKey.value.trim();
  if (working.value) return;
  return run('ocr', async () => {
    const url = `${endpoint}/ocr/${ocrSelected.value}`;
    const payload = restore ? { api_key: null } : { ...ocrDraft, api_key: apiKey || null };
    data.value.ocr = await fetchJson(restore ? `${url}/credential` : url, options('PUT', payload),
      '无法保存 OCR 配置，请检查地址和密钥后重试。');
    editOCR();
    notice.value = restore ? '已移除此接口保存的密钥。' : 'OCR 配置已保存，新启动的 PDF 加工任务会使用此配置。';
  });
}

function testOCR() {
  return run('ocr-test', async () => {
    ocrResult.value = null;
    ocrResult.value = await fetchJson(`${endpoint}/ocr/${ocrSelected.value}/test`, options('POST'),
      'OCR 测试未能完成，请检查配置后重试。');
  });
}

function test() {
  return run('test', async () => {
    output.value = null;
    const result = await fetchJson(`${endpoint}/${editing.value}/test`, options('POST', { question: question.value.trim() }));
    output.value = result;
    profile.value.tested_at = result.tested_at;
  });
}

function activate() {
  return run('activate', async () => {
    const chosen = await fetchJson(`${endpoint}/${editing.value}/active`, options('PUT'));
    data.value.active_id = chosen.id;
    notice.value = `已启用 ${chosen.label}，下一轮问答或圆桌将使用此模型。`;
  });
}

onMounted(load);
</script>

<template>
  <BookHeader :shortcut="['/model-observation', '模型调用观测']" />
  <main class="settings-wrap">
    <header class="settings-banner">
      <div><h1>模型配置</h1><p>按能力查看模型，以及问答与扫描页识别使用的接口。</p></div>
      <div v-if="active?.configured" class="current-model">
        <span>当前问答模型</span><strong>{{ active.label }}</strong><small>{{ active.model }}</small>
      </div>
      <p v-else-if="data" class="current-model">当前没有可用的问答模型</p>
    </header>
    <p v-if="problem" class="settings-notice settings-error" role="alert">{{ problem }}</p>
    <p v-if="notice" class="settings-notice" role="status">{{ notice }}</p>
    <p v-if="working === 'load'" role="status">正在读取模型配置…</p>
    <button v-else-if="!data" type="button" class="quiet-button" @click="load">重新读取</button>
    <div v-if="data">
      <nav class="model-categories" aria-label="模型分类">
        <button v-for="item in categories" :key="item.id" type="button" class="model-category"
          :aria-pressed="category === item.id" :disabled="Boolean(working)" @click="selectCategory(item.id)">
          <span>{{ item.label }}</span><small>{{ item.description }}</small>
          <span class="model-category-count" :aria-label="`${categoryCount(item.id)} 个配置`">{{ categoryCount(item.id) }}</span>
        </button>
      </nav>
      <div v-if="category === 'text'" class="settings-grid">
      <aside class="model-library" aria-label="已保存的文本模型">
        <div class="model-library-head"><h2>已保存的模型</h2>
          <button type="button" class="quiet-button" :disabled="Boolean(working)" @click="edit()">添加模型</button></div>
        <ul class="model-list">
          <li v-for="item in data.profiles" :key="item.id">
            <button type="button" class="model-tab" :aria-pressed="editing === item.id" :disabled="Boolean(working)" @click="edit(item)">
              <span><strong>{{ item.label }}</strong><small>{{ item.model }}</small></span>
              <span v-if="active?.id === item.id && item.configured" class="model-tag">使用中</span>
              <span v-else-if="item.tested_at && item.configured" class="model-tag">已测试</span>
            </button>
          </li>
        </ul>
      </aside>
      <section class="model-editor" aria-label="模型连接设置">
        <form class="model-form" @submit.prevent="save">
          <h2>{{ editing ? '连接设置' : '添加模型' }}</h2>
          <fieldset :disabled="Boolean(working)">
            <div class="model-fields">
              <label>服务商<select :value="draft.provider" :disabled="editing === 'default_chat'" @change="changeProvider">
                <option v-for="(preset, name) in data.presets" :key="name" :value="name">{{ preset.label }}</option>
              </select></label>
              <label>显示名称<input v-model="draft.label" required maxlength="100"></label>
            </div>
            <label>接口地址<input v-model.trim="draft.base_url" type="url" spellcheck="false" required maxlength="512"
              placeholder="https://服务地址/v1"></label>
            <label>模型 ID<input v-model.trim="draft.model" spellcheck="false" required maxlength="160"
              placeholder="填写服务商提供的完整模型 ID"></label>
            <label>API 密钥<input v-model="draft.api_key" type="password" maxlength="4096" autocomplete="new-password"
              aria-describedby="key-hint" placeholder="输入新的 API 密钥">
              <small id="key-hint">{{ keyHint }}</small>
            </label>
            <details class="model-advanced">
              <summary>高级兼容选项</summary>
              <div class="model-fields">
                <label>输出长度参数<select v-model="draft.token_field">
                  <option value="max_tokens">max_tokens</option>
                  <option value="max_completion_tokens">max_completion_tokens</option>
                  <option value="default">使用服务默认值</option>
                </select></label>
                <label v-if="draft.token_field !== 'default'">最大输出 Token<input v-model.number="draft.token_limit"
                  type="number" min="256" max="131072" required></label>
              </div>
              <label class="model-check"><input v-model="draft.include_usage" type="checkbox">请求流式 Token 用量</label>
              <label class="model-check"><input v-model="draft.json_mode" type="checkbox">问答启用 JSON 输出模式</label>
            </details>
          </fieldset>
          <div class="model-form-actions">
            <button class="send" type="submit" :disabled="Boolean(working) || clean">{{ working === 'save' ? '正在保存…' : '保存配置' }}</button>
            <button v-if="profile && active?.id !== profile.id" type="button" class="quiet-button"
              :disabled="Boolean(working) || !clean || !profile.configured" @click="activate">设为当前模型</button>
          </div>
        </form>
        <form class="model-test" @submit.prevent="test">
          <h2>连通性测试</h2>
          <p v-if="profile?.tested_at && clean" class="model-last-test">上次通过 {{ stamp.format(new Date(profile.tested_at)) }}（北京时间）</p>
          <label for="test-question">试问一个简单的问题</label>
          <textarea id="test-question" v-model="question" rows="2" maxlength="500" :disabled="Boolean(working)" required></textarea>
          <p v-if="!clean || !profile?.configured" class="model-last-test">保存可用的配置后即可测试。</p>
          <button type="submit" class="quiet-button" :disabled="Boolean(working) || !clean || !profile?.configured || !question.trim()">
            {{ working === 'test' ? '正在等待模型回复…' : '测试连通性' }}
          </button>
          <div v-if="output && clean" class="test-reply" role="status">
            <strong>已收到模型回复</strong><span>{{ (output.duration_ms / 1000).toFixed(2) }} 秒</span><p>{{ output.answer }}</p>
          </div>
        </form>
      </section>
      </div>
      <div v-else-if="category === 'understanding' && ocr" class="settings-grid">
        <aside class="model-library" aria-label="多模态理解模型">
          <div class="model-library-head"><h2>远程服务 · OCR</h2></div>
          <ul class="model-list">
            <li v-for="item in data.ocr.services" :key="item.id">
              <button type="button" class="model-tab" :aria-pressed="ocrSelected === item.id"
                :disabled="Boolean(working)" @click="selectOCR(item.id)">
                <span><strong>{{ item.label }}</strong><small>{{ ocrStatus(item) }}</small></span>
                <span class="model-tag">{{ item.role }}</span>
              </button>
            </li>
          </ul>
        </aside>
        <section class="model-editor" aria-labelledby="ocr-title">
          <form class="model-form" @submit.prevent="saveOCR()">
            <div class="ocr-heading"><h2 id="ocr-title">{{ ocr.label }}</h2><span class="model-tag">{{ ocr.role }}</span></div>
            <p class="model-last-test">{{ ocr.purpose }}</p>
            <dl class="ocr-facts">
              <div><dt>服务商</dt><dd>{{ ocr.provider }}</dd></div>
              <div><dt>配置状态</dt><dd>{{ ocrStatus(ocr) }}</dd></div>
            </dl>
            <fieldset :disabled="Boolean(working)">
              <label>请求地址（POST）<input v-model.trim="ocrDraft.url" type="url" maxlength="512" required spellcheck="false"></label>
              <label v-if="ocr.id === 'primary'">结果查询地址（GET）
                <input v-model.trim="ocrDraft.result_url" type="url" maxlength="512" required spellcheck="false">
              </label>
              <label>密钥来源
                <select v-model="ocrDraft.key_mode" @change="ocrKey = ''">
                  <option value="auto">自动</option>
                  <option value="environment">使用环境变量</option>
                  <option value="saved">使用本页保存的密钥</option>
                  <option v-if="ocr.id === 'backup'" value="primary">共用主接口密钥</option>
                </select>
                <small>当前生效来源：{{ keySources[ocr.key_source] || '尚未配置' }}</small>
              </label>
              <label v-if="ocrDraft.key_mode === 'saved'">OCR API 密钥
                <input v-model="ocrKey" type="password" autocomplete="new-password" maxlength="4096"
                  :placeholder="ocr.has_saved_key ? '留空保留当前服务的已保存密钥' : '输入 OCR API 密钥'">
              </label>
              <label class="model-check"><input v-model="ocrDraft.enabled" type="checkbox">用于新启动的 PDF 加工任务</label>
            </fieldset>
            <p v-if="data.ocr.local_only" class="settings-notice">BOOK_OCR_MODE=local 已启用，当前仅使用本机 OCR。</p>
            <div class="model-form-actions">
              <button type="submit" class="send" :disabled="Boolean(working) || !ocrDirty">{{ working === 'ocr' ? '正在保存…' : '保存 OCR 配置' }}</button>
              <button v-if="ocr.has_saved_key" type="button" class="quiet-button" :disabled="Boolean(working) || ocrDirty" @click="saveOCR(true)">
                移除已保存密钥
              </button>
            </div>
          </form>
          <form class="model-test" @submit.prevent="testOCR">
            <h2>OCR 连通性测试</h2>
            <p class="model-last-test">使用已保存的配置识别一张内置示例图。{{ ocrDirty ? '请先保存修改。' : '' }}</p>
            <button type="submit" class="quiet-button" :disabled="Boolean(working) || ocrDirty || !ocr.configured || data.ocr.local_only">
              {{ working === 'ocr-test' ? '正在识别示例图…' : '测试 OCR 连通性' }}
            </button>
            <div v-if="ocrResult && !ocrDirty" class="test-reply" role="status">
              <strong>{{ ocrResult.answer }}</strong><span>{{ (ocrResult.duration_ms / 1000).toFixed(2) }} 秒</span>
            </div>
          </form>
        </section>
      </div>
      <section v-else class="model-editor model-form" :aria-label="currentCategory.label">
        <h2>{{ currentCategory.label }}</h2>
        <p class="model-last-test">{{ category === 'understanding' ? '当前版本未加载 OCR 配置。' : '暂无已接入的模型。' }}</p>
      </section>
    </div>
  </main>
</template>
