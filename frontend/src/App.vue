<script setup>
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import OrderDemo from './OrderDemo.vue'
import PluginInbox from './PluginInbox.vue'
import Diagnosis from './Diagnosis.vue'
import CaseHistory from './CaseHistory.vue'
import CurlImport from './CurlImport.vue'
import ContractPanel from './ContractPanel.vue'
import Icon from './Icon.vue'
import { api, pretty } from './api.js'
import './workbench.css'

const pages = {
  demo: ['故障复测', 'beaker'], import: ['请求导入', 'file'], ask: ['排障问答', 'scan'],
  schema: ['接口校验', 'code'], history: ['排障记录', 'history'], plugin: ['最近故障', 'plug'],
}
const caseId = ref('')
const inspection = ref(0)
const importRevision = ref(0)
const tab = ref('demo')
const fixture = ref(null)
const loadError = ref('')
const form = reactive({ spec: '', path: '', method: 'POST', request: '', question: '', attach: false })

function navigate() {
  const history = location.hash.match(/^#history\/([1-9]\d*)$/)
  caseId.value = history ? history[1] : ''
  const key = history ? 'history' : location.hash.slice(1)
  tab.value = Object.hasOwn(pages, key) ? key : 'demo'
  window.scrollTo(0, 0)
}

function setSample(row) {
  form.method = 'POST'
  form.path = row.url.split('?')[0]
  form.request = pretty({ query: row.query, body: row.body })
  form.spec = pretty(fixture.value.document)
  form.attach = false
}

function checkExample(row) {
  setSample(row)
  location.hash = 'schema'
}

function checkImport(preview) {
  form.method = preview.method
  form.path = preview.path
  form.request = pretty(preview.request)
  // Never apply the built-in order constraints to a different service.
  if (preview.sample) form.spec = pretty(fixture.value.document)
  else if (fixture.value && form.spec === pretty(fixture.value.document)) form.spec = ''
  form.attach = false
  location.hash = 'schema'
}

function inspect(row) {
  inspection.value++
  form.question = pretty(row.response)
  form.attach = false
  location.hash = 'ask'
}

function reimport() {
  // Never merge a partial plugin event with a previous import.
  importRevision.value++
  location.hash = 'import'
}

async function loadDemo() {
  loadError.value = ''
  try { fixture.value = await api('demo') }
  catch { loadError.value = '未能加载本地演示，请检查 FastAPI 服务。' }
}
onMounted(() => {
  navigate()
  window.addEventListener('hashchange', navigate)
  loadDemo()
})
onUnmounted(() => window.removeEventListener('hashchange', navigate))
</script>

<template>
  <header class="top"><div class="shell bar">
    <a href="#demo" class="brand"><span class="logo"><Icon name="pulse"/></span>FastAPI <b>排障助手</b></a>
    <nav aria-label="工作区">
      <a v-for="([title, icon], key) in pages" :key="key" :href="'#'+key"
        :aria-current="tab === key ? 'page' : undefined"><Icon :name="icon"/>{{ title }}</a>
    </nav>
    <a href="/docs" target="_blank" rel="noopener" class="muted docs">API 文档 <Icon name="link"/></a>
  </div></header>
  <main class="shell">
    <section v-show="tab === 'demo'">
      <OrderDemo v-if="fixture" :stages="fixture.stages" @inspect="inspect"
        @check="checkExample" />
      <div v-else-if="loadError" class="error" role="alert">{{ loadError }} <button @click="loadDemo">重试</button></div>
      <p v-else class="note" role="status">正在本地复现订单请求…</p>
    </section>
    <section v-show="tab === 'import'">
      <CurlImport :key="importRevision" :fixture="fixture" :active="tab === 'import'" @check="checkImport" @inspect="inspect"/>
    </section>
    <section v-show="tab === 'ask'"><Diagnosis :key="inspection" :form="form" :active="tab === 'ask'" @reimport="reimport"/></section>
    <section v-show="tab === 'schema'"><ContractPanel :form="form" :fixture="fixture" @sample="setSample"/></section>
    <PluginInbox v-if="tab === 'plugin'" @inspect="inspect" @reimport="reimport"/>
    <p class="note" v-if="tab === 'plugin'">插件记录可能已过滤或截断。如需本地预演，请到<a href="#import" @click.prevent="reimport">空白请求导入页</a>重新提供完整脱敏请求、422 和接口定义。</p>
    <CaseHistory v-if="tab === 'history'" :key="caseId" :case-id="caseId" @inspect="inspect"/>
  </main>
</template>
