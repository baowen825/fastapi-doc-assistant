<script setup>
import { nextTick, ref, watch } from 'vue'
import Icon from './Icon.vue'
import RepairPanel from './RepairPanel.vue'
import LocalDiagnosisCard from './LocalDiagnosisCard.vue'
import { fromImport } from './localDiagnosis.js'
import { savedRun } from './workflow.js'
import { pretty } from './api.js'
import { parseCurl, parseErrors } from './curlImport.js'

const props = defineProps({ fixture: Object, active: Boolean })
defineEmits(['check', 'inspect'])
const raw = ref('')
const response = ref('')
const preview = ref(null)
const sanitized = ref(null)
const error = ref('')
const sample = ref(false)
const repair = ref(null)
const card = ref(null)
const checking = ref(false)
const curlField = ref(null)
const errorField = ref(null)
let revision = 0

function clearCard() {
  revision++
  checking.value = false
  card.value = null
}
watch(() => props.active, clearCard, {flush:'sync'})

function resetPreview() {
  clearCard()
  preview.value = null
  error.value = ''
}

function clear() {
  raw.value = response.value = ''
  sanitized.value = null
  sample.value = false
  resetPreview()
}

function fillExample() {
  clear()
  const row = props.fixture.stages[1]
  raw.value = [
    'curl -X POST', "'" + 'https://orders.example.org' + row.url + "'",
    "-H 'Content-Type: application/json'", "-d '" + JSON.stringify(row.body) + "'",
  ].join(' \\\n  ')
  response.value = pretty(row.response)
  sample.value = true
}

function parse() {
  resetPreview()
  try {
    const errors = parseErrors(response.value)
    if (!raw.value.trim() && !sanitized.value && errors) {
      preview.value = { errors, sample:false }
      response.value = pretty(errors)
      return
    }
    const request = sanitized.value ?? parseCurl(raw.value)
    preview.value = { ...request, errors, sample:sample.value }
    if (!sample.value) {
      // Keep only the diagnostic fields and discard raw credential-bearing input.
      if (request.redacted) {
        sanitized.value = request
        raw.value = ''
      }
      response.value = errors ? pretty(errors) : ''
    }
  } catch (err) {
    error.value = err.message
  }
}

async function diagnose() {
  if (!props.active || checking.value || repair.value?.busy) return
  if (!preview.value) parse()
  if (!preview.value) return
  if (!preview.value.errors) {
    card.value = fromImport(null, {hasRequest:true,redacted:!!preview.value.redacted})
    return
  }
  const turn = ++revision
  checking.value = true
  try {
    await nextTick()
    if (turn === revision && props.active) await repair.value?.diagnose()
  } finally {
    if (turn === revision) checking.value = false
  }
}
</script>

<template>
  <div class="intro">
    <div>
      <p class="kicker">CURL <span>/</span> BASH</p>
      <h1>请求导入</h1>
      <p>粘贴 curl 和 422 报错，确认修改后验证请求副本。只有报错也能查看建议。</p>
      <p v-if="!preview && savedRun()" class="note">此标签页保留了工作流编号。重新导入同一份脱敏请求和定义，生成本地建议后可在高级排查中查看进度。</p>
    </div>
    <span class="local"><Icon name="shield"/>浏览器内解析 · 不执行命令</span>
  </div>
  <div class="split">
    <form class="panel importer" @submit.prevent="parse" autocomplete="off">
      <div class="row">
        <h2><Icon name="code"/><label for="curl-text">curl 命令</label></h2>
        <button type="button" v-if="fixture" class="subtle teal" @click="fillExample">填入订单示例</button>
      </div>
      <p class="note">从 Swagger 的 Curl 区域复制，请先删掉真实凭据和个人信息。</p>
      <textarea ref="curlField" id="curl-text" v-model="raw" rows="7" :required="!sanitized && !response.trim()" spellcheck="false" autocapitalize="off"
        :placeholder="sanitized ? '原命令已清空，仅保留脱敏请求。可修改 422 正文后再次预览，或粘贴新命令。' : 'curl -X GET &quot;https://example.org/items?page=1&quot;'"
        @input="sample = false; sanitized = null; resetPreview()"></textarea>
      <div class="row">
        <label for="curl-errors"><b>422 响应正文</b></label><small>选填 · Response body</small>
      </div>
      <textarea ref="errorField" id="curl-errors" v-model="response" rows="4" spellcheck="false" autocapitalize="off"
        placeholder='{"detail":[{"loc":["path","order_id"],"type":"int_parsing"}]}'
        @input="resetPreview"></textarea>
      <details>
        <summary>支持哪些格式？</summary>
        <p>支持单条 Bash curl，可用反斜杠续行。支持 -X、-H、-d、--data-raw 和 JSON 请求体。含多个查询参数的网址请加引号。每个输入框最多 10 万字符。</p>
        <p>文件、变量、管道和多条命令不支持。也可以直接去<a href="#schema">手填请求</a>。</p>
      </details>
      <p v-if="error" class="error" role="alert">{{error}}</p>
      <div class="actions">
        <button type="button" class="ghost" @click="clear">清空导入</button>
        <button class="ghost" :disabled="checking || (!sanitized && !raw.trim() && !response.trim())">解析并预览</button>
        <button type="button" class="primary" @click="diagnose"
          :disabled="checking || repair?.busy || (!sanitized && !raw.trim() && !response.trim())">
          <Icon name="scan"/>{{ checking ? '本地排查中…' : '一键本地排查' }}
        </button>
      </div>
    </form>

    <section class="panel importPreview" aria-live="polite">
      <div class="row">
        <h2><Icon name="docs"/>请求预览</h2>
        <span class="label" v-if="preview">{{preview.sample ? '订单示例' : preview.request ? '未向目标发送' : '仅报错'}}</span>
      </div>
      <div v-if="!preview" class="pending">
        <Icon name="file"/><h3>等待导入</h3>
        <p>第一次使用？填入订单示例，再点击「一键本地排查」。</p>
      </div>
      <template v-else>
        <div v-if="preview.request" class="terminal"><small>{{preview.origin}}</small>
          <strong>{{preview.method}}</strong>{{preview.path}}
        </div>
        <div class="detected" v-if="preview.errors">
          <b>422 报错位置</b>
          <div class="row" v-for="(item, i) in preview.errors.detail" :key="i">
            <code>{{item.loc.join('.')}}</code><code>{{item.type}}</code>
          </div>
        </div>
        <LocalDiagnosisCard v-if="card" :report="card" @action="errorField.focus()"/>
        <RepairPanel v-if="preview.errors" ref="repair" :preview="preview" :fixture="fixture" :active="active"
          @add-request="curlField.focus()"/>
        <div v-if="preview.request" class="parts">
          <section v-for="(title, key) in {query:'查询参数', headers:'请求头', body:'请求体'}" :key="key">
            <div class="row"><b>{{title}}</b><small>{{key}}</small></div>
            <template v-if="key==='body'">
              <pre v-if="Object.hasOwn(preview.request,'body')">{{pretty(preview.request.body)}}</pre>
              <small v-else>未提供</small>
            </template>
            <template v-else>
              <small v-if="!Object.keys(preview.request[key]).length">未提供</small>
              <div class="row" v-for="(value, name) in preview.request[key]" :key="name">
                <code>{{name}}</code><code>{{Array.isArray(value) ? JSON.stringify(value) : value || '（空）'}}</code>
              </div>
            </template>
          </section>
        </div>
        <p v-if="preview.request" class="note"><b>已隐藏 {{preview.redacted}} 处常见敏感值。</b>请自行核对网址、字段名和自定义内容。遮盖后的值仅供示意。</p>
        <p v-if="preview.request" class="note"><template v-if="preview.errors">问答只带入报错位置和类型。</template>接口校验带入脱敏请求，{{preview.sample ? '并使用示例接口定义' : '需提供对应的 OpenAPI 文件'}}。</p>
        <div class="actions">
          <button type="button" class="ghost" v-if="preview.errors" @click="$emit('inspect',{response:preview.errors})">带入排障问答</button>
          <button v-if="preview.request" type="button" class="primary" @click="$emit('check',preview)">带入接口校验 <Icon name="arrow"/></button>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
label{cursor:pointer}
.importer .note,.detected{margin-top:10px}
.importer .actions{flex-wrap:wrap;gap:8px}
@media(min-width:900px) and (min-height:720px){.importer{position:sticky;top:16px}}
.importer textarea{margin:10px 0 16px}
.importPreview .terminal{white-space:normal;margin:14px 0}
.terminal small{display:block;color:#bad6cc;margin-bottom:5px}
.parts section{padding:12px 0;border-bottom:1px solid var(--line)}
.parts small{font:13px var(--mono)}
.parts pre{background:var(--wash);color:var(--ink);margin:8px 0 0;padding:10px 13px;max-height:175px;font-size:13px}
.detected{background:#fff3ed;color:#852f19;border-radius:9px;padding:10px 14px;max-height:180px;overflow:auto}
.detected b,.parts b{font-size:14px}
.parts .row,.detected .row{flex-wrap:wrap;row-gap:3px}
.parts .row+.row,.detected .row{margin-top:5px;font-size:14px}
.parts code:last-child{color:var(--teal)}
.parts code,.detected code{min-width:0}
.parts section{max-height:220px;overflow:auto}
.importPreview .actions{flex-wrap:wrap}
@media(max-width:410px){.importPreview .actions button{flex:1 0 auto;padding-inline:9px;font-size:13px}}
</style>
