<script setup>
import { ref, watch } from 'vue'

const errorText = ref('')
const isSubmitting = ref(false)
const requestError = ref('')
const result = ref(null)

watch(errorText, () => {
  requestError.value = ''
  result.value = null
})

const sample = {
  detail: [
    {
      loc: ['body', 'error'],
      type: 'missing',
      msg: 'Field required',
    },
  ],
}

function fillExample() {
  errorText.value = JSON.stringify(sample, null, 2)
}

async function startDiagnosis() {
  const question = errorText.value.trim()
  if (!question || isSubmitting.value) return

  isSubmitting.value = true
  requestError.value = ''
  result.value = null

  try {
    const response = await fetch('/api/ask/rag', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, use_error_hints: true }),
    })
    const data = await response.json().catch(() => null)

    if (!response.ok) {
      requestError.value = typeof data?.detail === 'string'
        ? data.detail
        : `排查请求失败（HTTP ${response.status}），请稍后重试。`
    } else if (typeof data?.answer !== 'string' || !data.answer.trim()) {
      requestError.value = '排查服务没有返回可显示的回答，请稍后重试。'
    } else {
      result.value = data
    }
  } catch {
    requestError.value = '暂时无法连接排查服务，请稍后重试。'
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <main class="workspace">
    <header class="intro">
      <span class="scope">FastAPI <span aria-hidden="true">/</span> 422</span>
      <h1>技术文档与<br />故障排查助手</h1>
      <p>粘贴 FastAPI 返回的校验错误，或载入一条缺少必填字段的示例。</p>
    </header>

    <form class="input-panel" aria-labelledby="error-label" @submit.prevent="startDiagnosis">
      <div class="input-heading">
        <label id="error-label" for="error-text">422 响应体</label>
        <button type="button" :disabled="isSubmitting" @click="fillExample">填入示例</button>
      </div>
      <textarea
        id="error-text"
        v-model="errorText"
        aria-describedby="character-count"
        placeholder="在这里粘贴报错 JSON"
        spellcheck="false"
        :readonly="isSubmitting"
      ></textarea>
      <div class="input-actions">
        <button class="submit" type="submit" :disabled="isSubmitting || !errorText.trim()">
          {{ isSubmitting ? '正在排查…' : '开始排查' }}
        </button>
        <p id="character-count" class="count">{{ errorText.length }} 个字符</p>
      </div>
      <p v-if="isSubmitting" class="feedback" role="status">正在检索文档并生成回答…</p>
      <p v-if="requestError" class="feedback request-error" role="alert">{{ requestError }}</p>
    </form>

    <section v-if="result" class="result-panel" aria-labelledby="result-heading" aria-live="polite">
      <h2 id="result-heading">排查结果</h2>
      <ul v-if="result.diagnostics?.length" class="diagnostics">
        <li v-for="(item, index) in result.diagnostics" :key="index">{{ item.summary }}</li>
      </ul>
      <p class="answer">{{ result.answer }}</p>
      <div v-if="result.sources?.length" class="sources">
        <h3>检索到的官方文档</h3>
        <ol>
          <li v-for="source in result.sources" :key="source.number">
            <a :href="source.source_url" target="_blank" rel="noopener noreferrer">
              {{ source.section || source.title }}
            </a>
          </li>
        </ol>
      </div>
    </section>
  </main>
</template>

<style>
:root {
  font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
  color: #192923;
  background: #f4f1e9;
  font-synthesis: none;
  --accent: #16634d;
  --muted: #506058;
  --line: #d4d9cc;
  --code: "Cascadia Mono", Consolas, monospace;
}

* {
  box-sizing: border-box;
}

body {
  margin: 0;
}

.workspace {
  width: min(1080px, calc(100% - 64px));
  min-height: 100svh;
  margin: 0 auto;
  padding: clamp(64px, 13vh, 132px) 0 56px;
  display: grid;
  grid-template-columns: 0.8fr 1.2fr;
  align-items: start;
  align-content: start;
  column-gap: clamp(32px, 6vw, 84px);
  row-gap: 28px;
}

.intro {
  padding-top: 8px;
}

.scope {
  border-bottom: 2px solid var(--accent);
  padding-bottom: 8px;
  color: var(--accent);
  font: 650 15px var(--code);
}

.scope span {
  color: #7d8a7b;
  margin: 0 4px;
}

h1 {
  margin: 28px 0 18px;
  font-family: "Noto Serif CJK SC", "Songti SC", SimSun, serif;
  font-size: clamp(34px, 4.2vw, 58px);
  line-height: 1.22;
  letter-spacing: -0.055em;
}

.intro p {
  max-width: 25em;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.9;
}

.input-panel {
  padding: clamp(16px, 3vw, 28px);
  background: #fbfaf5;
  border: 1px solid var(--line);
  border-top: 4px solid var(--accent);
  border-radius: 4px 4px 12px 12px;
  box-shadow: 0 10px 28px #223c2410;
  min-width: 0;
}

.input-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

label {
  font-size: 16px;
  font-weight: 700;
}

button {
  padding: 8px 12px;
  color: var(--accent);
  background: #edf2e9;
  border: 1px solid #b9ccbd;
  border-radius: 5px;
  font: inherit;
  font-size: 14px;
  cursor: pointer;
}

button:hover {
  background: #dbe9dc;
}

textarea {
  display: block;
  width: 100%;
  min-height: 292px;
  padding: 16px;
  resize: vertical;
  color: #dce9dd;
  background: #1c2b25;
  border: 1px solid #1c2b25;
  border-radius: 6px;
  font: 14px/1.6 var(--code);
}

textarea::placeholder {
  color: #b0bdb2;
}

button:focus-visible,
textarea:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

.input-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 14px;
}

.submit {
  color: #fff;
  background: var(--accent);
  border-color: var(--accent);
}

.submit:hover {
  background: #114c3b;
}

button:disabled {
  opacity: 0.6;
  cursor: default;
}

.count {
  margin: 0;
  color: var(--muted);
  font: 13px var(--code);
}

.feedback {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 14px;
}

.request-error {
  color: #9e291f;
}

.result-panel {
  grid-column: 2;
  min-width: 0;
  padding: 20px clamp(16px, 3vw, 28px);
  background: #fbfaf5;
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow-wrap: anywhere;
}

.result-panel h2 {
  margin: 0 0 16px;
  font-size: 20px;
}

.diagnostics {
  padding: 12px 16px 12px 34px;
  color: #1d4e3e;
  background: #edf2e9;
  border-left: 3px solid var(--accent);
}

.answer {
  white-space: pre-wrap;
}

.answer,
.diagnostics,
.sources {
  font-size: 15px;
  line-height: 1.75;
}

.sources {
  border-top: 1px solid var(--line);
}

.sources h3 {
  margin-bottom: 8px;
  font-size: 15px;
}

.sources ol {
  margin-top: 0;
  padding-left: 24px;
}

.sources a {
  color: var(--accent);
}

@media (max-width: 700px) {
  .workspace {
    width: calc(100% - 32px);
    grid-template-columns: 1fr;
    padding-top: 44px;
    gap: 28px;
  }

  .result-panel {
    grid-column: 1;
  }
}
</style>