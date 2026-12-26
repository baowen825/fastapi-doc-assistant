<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { api, casesApi, contract, pretty } from './api.js'
import PreviousFixes from './PreviousFixes.vue'
import LocalDiagnosisCard from './LocalDiagnosisCard.vue'
import { fromPaste } from './localDiagnosis.js'

const props = defineProps({ form: Object, active: Boolean })
const emit = defineEmits(['reimport'])
const card = ref(null)
const detailsOpen = ref(false)
const sample = pretty({ detail:[{ loc:['body','error'],type:'missing',msg:'Field required' }] })
const routes = { rules:'错误码规则', mixed:'规则与文档', hybrid:'关键词与向量', clarify:'补充信息' }
const online = ref(false)
const budget = ref(3000)
const busy = ref(false)
const failure = ref('')
const result = ref(null)
const confirming = ref(false)
const saving = ref(false)
const saved = ref(null)
const saveError = ref('')
const fields = computed(() => (result.value?.diagnostics || []).map(({type, loc}) => ({type, loc})))
const record = computed(() => ({
  title: '422 · ' + (result.value?.diagnostics?.[0]?.loc?.join('.') || '参数校验'),
  error: pretty({detail: fields.value}),
}))
function clearSaved() {
  saved.value = null
  saveError.value = ''
  confirming.value = false
}
async function save() {
  const current = result.value
  if (!confirming.value || saving.value || !current?.diagnostics?.length) return
  saving.value = true
  saveError.value = ''
  try {
    const data = await casesApi('', record.value)
    if (result.value === current) saved.value = data.id
  } catch {
    if (result.value === current) saveError.value = '保存失败，请确认已初始化本地数据库。'
  } finally {
    saving.value = false
    confirming.value = false
  }
}
let revision = 0
const showHistory = ref(false)
function clearResult() {
  revision++
  showHistory.value = false
  card.value = null
  detailsOpen.value = false
  clearSaved()
  result.value = null
  failure.value = ''
}
watch(() => props.active, () => {
  online.value = false
  clearResult()
}, {flush:'sync'})
watch([() => props.form.question, () => props.form.attach, () => props.form.spec,
       () => props.form.path, () => props.form.method, online, budget], clearResult)
watch(() => props.form.question, () => { online.value = false })
function nextAction(action) {
  if (action === 'details') detailsOpen.value = true
  if (action === 'reimport') emit('reimport')
}
async function submit(localOnly = false) {
  if (busy.value || !props.active || !props.form.question.trim()) return
  busy.value = true
  clearResult()
  if (localOnly) {
    online.value = false
    props.form.attach = false
    await nextTick()
    if (!props.active) {
      busy.value = false
      return
    }
  }
  const rev = revision
  try {
    const data = await api('rag', {
      question: props.form.question.trim(), use_error_hints: true, local_only: localOnly || !online.value,
      budget: budget.value, contract: !localOnly && props.form.attach ? contract(props.form) : null,
    })
    if (rev !== revision || !props.active) return
    result.value = data
    if (localOnly) card.value = fromPaste(data)
    else detailsOpen.value = true
  } catch (err) { if (rev === revision) failure.value = err.message }
  finally { busy.value = false }
}
</script>

<template>
  <div class="intro"><div><p class="kicker">FASTAPI <span>/</span> 诊断</p>
    <h1>排障问答</h1><p>粘贴脱敏后的 422 响应，或直接提问。默认只在本机检索依据。</p>
  </div></div>
  <div class="split">
    <form class="panel" @submit.prevent="submit()">
      <div class="row"><h2><Icon name="code"/>问题或报错</h2><small>{{ form.question.length }} 字符</small></div>
      <div class="chips">
        <button type="button" @click="form.question=sample" :disabled="busy">缺少必填字段</button>
        <button type="button" @click="form.question='查询参数怎么设置为可选，省略时用 None？'" :disabled="busy">文档检索示例</button>
        <button type="button" @click="form.question='422'" :disabled="busy">只有 422</button>
      </div>
      <textarea aria-label="问题或报错" rows="9" v-model="form.question" maxlength="100000"
        placeholder="粘贴 FastAPI 错误响应，或输入一个问题…" :readonly="busy" spellcheck="false"></textarea>
      <div class="row option"><label for="budget">输入预算（估算 Token）</label>
        <select id="budget" v-model.number="budget" :disabled="busy">
          <option v-for="n in [800,1500,3000,6000,12000]" :key="n" :value="n">{{ n }}</option>
        </select>
      </div>
      <label class="option" v-if="form.spec"><input type="checkbox" v-model="form.attach" :disabled="busy"/>附上接口约束 · {{ form.method }} {{ form.path }}</label>
      <label class="option"><input type="checkbox" v-model="online" :disabled="busy"/>用 DeepSeek 生成回答</label>
      <p v-if="online" class="error">将把问题、检索资料及勾选的接口约束发给 DeepSeek，可能产生费用。请先脱敏。</p>
      <div class="actions"><button type="button" class="ghost" :disabled="busy" @click="form.question=''">清空</button>
        <button class="ghost" :disabled="!form.question.trim() || busy">{{ online?'发送给 DeepSeek':'本地分析' }}</button>
        <button type="button" class="primary" :disabled="!form.question.trim() || busy" @click="submit(true)">
          <Icon name="scan"/>一键本地排查
        </button>
      </div>
    </form>
    <section class="panel" aria-live="polite">
      <div class="row"><h2><Icon name="docs"/>排查结果</h2>
        <b class="label" v-if="result?.route">{{ routes[result.route] }}</b>
      </div>
      <div v-if="busy" class="pending"><Icon name="pulse"/><h3>正在查找依据…</h3><p>首次载入本地向量模型可能需要一点时间。</p></div>
      <p v-else-if="failure" role="alert" class="error">{{ failure }}</p>
      <LocalDiagnosisCard v-else-if="card" :report="card" @action="nextAction"/>
      <template v-if="result && detailsOpen">
        <p class="answer">{{ result.answer }}</p>
        <p v-if="result.incomplete_diagnostics" class="note">部分报错未能识别。为避免误匹配，已跳过记录保存和历史推荐。</p>
        <template v-else-if="active && fields.length">
          <button class="ghost" type="button" :aria-expanded="showHistory" @click="showHistory = !showHistory">
            {{showHistory ? '收起本机记录' : '查看本机已复测记录'}}
          </button>
          <PreviousFixes v-if="showHistory" :key="revision" :fields="fields"/>
        </template>
        <p v-if="result.endpoint" class="note">所选接口 {{ result.endpoint }}</p>
        <p v-if="result.skipped?.length" class="note">未处理 {{ result.skipped.join('、') }}</p>
        <div v-if="result.context" class="metrics">
          <span>估算用量 <b>{{ result.context.estimated_tokens }} / {{ result.context.budget }}</b></span>
          <span>检索 <b>{{ result.timing_ms.retrieval }} ms</b></span>
          <span>截短 <b>{{ result.context.truncated }}</b> · 省略 <b>{{ result.context.omitted }}</b></span>
          <span v-if="result.context.compacted">已精简原报错，保留字段信息</span>
          <span v-if="result.usage">实耗 Token · 输入 {{ result.usage.prompt_tokens }} / 输出 {{ result.usage.completion_tokens }}</span>
        </div>
        <div v-for="source in result.sources" :key="source.number" class="source">
          <a :href="source.source_url" target="_blank" rel="noopener">[{{source.number}}] {{ source.section || source.title }} <Icon name="link"/></a>
          <small v-if="source.ranks">BM25 排名 {{source.ranks.bm25 || '—'}} · 向量排名 {{source.ranks.vector || '—'}}</small>
          <p v-if="source.source_type==='error_rule'">{{ source.excerpt }}</p>
          <details v-else><summary>查看文档片段</summary><pre>{{ source.excerpt }}</pre></details>
        </div>
        <div v-if="fields.length && !result.incomplete_diagnostics" class="savePanel">
          <p v-if="saveError" class="error">{{saveError}}</p>
          <p v-if="saved" class="note">已保存到本机 · 记录 #{{saved}} <a :href="'#history/'+saved">查看记录</a></p>
          <template v-else-if="confirming">
            <p class="note">仅保存下面的字段位置和错误类型。请确认没有敏感字段名。</p>
            <pre>{{ record.error }}</pre>
            <div class="actions">
              <button type="button" class="ghost" @click="confirming=false" :disabled="saving">取消</button>
              <button type="button" class="primary" @click="save" :disabled="saving">确认保存</button>
            </div>
          </template>
          <div v-else class="actions"><button type="button" class="ghost" @click="confirming=true">保存排障记录</button></div>
        </div>
      </template>
      <div v-else-if="!card && !busy && !failure" class="pending"><Icon name="scan"/><h3>等待分析</h3><p>选择示例或输入问题，查看出错字段和对应文档。</p></div>
    </section>
  </div>
</template>

<style scoped>
form .actions{flex-wrap:wrap;gap:8px}
</style>
