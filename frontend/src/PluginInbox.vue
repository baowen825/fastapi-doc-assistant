<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { asQuestion, byId, createClient, expiredSelection } from './plugin.js'
import Icon from './Icon.vue'
import FieldLookup from './FieldLookup.vue'
import ToolsPanel from './ToolsPanel.vue'
import LocalDiagnosisCard from './LocalDiagnosisCard.vue'
import { fromPlugin, sameRecord } from './localDiagnosis.js'
import { canPoll } from './tools.js'
import orderRun from './orderToolRun.json'

const emit = defineEmits(['inspect','reimport'])
const api = createClient()
const projects = ref([])
const project = ref('demo')
const rows = ref([])
const query = ref('')
const detail = ref(null)
const localOpen = ref(false)
const detailsOpen = ref(false)
const card = computed(() => localOpen.value && detail.value ? fromPlugin(detail.value) : null)
const notice = ref('')
const failure = ref('')
const taskBusy = ref(false)
const lookupBusy = ref(false)
const toolsBusy = ref(false)
const busy = computed(() => taskBusy.value || lookupBusy.value || toolsBusy.value)
const joining = ref(false)
const newName = ref('')
const confirmation = ref('')
const display = ref(null)
const isDemo = computed(() => project.value === 'demo')
const visible = computed(() => byId(rows.value, query.value))
const prefix = computed(() => 'projects/' + encodeURIComponent(project.value))
watch([visible, detail], ([matches, current]) => {
  if (current && !matches.some(row => sameRecord(current, project.value, row))) detail.value = null
})
const time = timestamp => new Date(timestamp * 1000).toLocaleTimeString('zh-CN', { hour12: false })
const short = identifier => identifier.slice(0, 8)
let timer
let active = true
let revision = 0

function reset() {
  notice.value = confirmation.value = query.value = ''
  detail.value = null
  rows.value = []
}

async function task(work, silent = false) {
  if (busy.value) return
  const turn = ++revision
  if (!silent) taskBusy.value = true
  failure.value = ''
  try { await work(turn) }
  catch (error) {
    if (turn !== revision) return
    if (error.status === 403) return staleSelection(403)
    detail.value = null
    rows.value = []
    failure.value = error instanceof TypeError ? '无法连接本机助手，请检查启动窗口。' : error.message
  } finally { if (turn === revision) taskBusy.value = false }
}

async function reload(turn) {
  const result = await api(prefix.value + '/recent')
  if (turn !== revision) return
  rows.value = result
  if (detail.value && !result.some(row => sameRecord(detail.value, project.value, row))) {
    detail.value = null
    notice.value = '这条故障已过期或清空，请重新选择。'
  }
}

function connect() {
  task(async turn => {
    projects.value = await api('projects')
    if (!projects.value.includes(project.value)) {
      project.value = 'demo'
      reset()
    }
    await reload(turn)
  })
}

function changeProject(name) {
  reset()
  joining.value = false
  project.value = name
  task(reload)
}

async function read(identifier, turn, scroll = false, localOnly = false) {
  const selected = visible.value.find(row => row.diagnostic_id === identifier)
  if (!active || turn !== revision || !selected) return
  detail.value = null
  detailsOpen.value = false
  let result
  try { result = await api(prefix.value + '/recent/' + identifier) }
  catch (error) {
    if (turn !== revision) return
    if (error.status === 404) return staleSelection(404, identifier)
    throw error
  }
  if (!active || turn !== revision || !visible.value.includes(selected)) return
  if (!sameRecord(result, project.value, selected)) {
    notice.value = '故障记录已变化，请刷新后重新选择。'
    return
  }
  localOpen.value = localOnly
  detail.value = result
  await nextTick()
  if (scroll && window.innerWidth <= 760) display.value?.scrollIntoView({ block:'start' })
}

async function lookup(consent) {
  if (busy.value || !detail.value) return
  const current = detail.value
  const turn = ++revision
  lookupBusy.value = true
  let status
  try { return await api(prefix.value + '/recent/' + current.diagnostic_id + '/tool', 'POST', consent) }
  catch (error) {
    status = error.status
    throw error
  } finally {
    if (turn === revision && detail.value === current) {
      lookupBusy.value = false
      if (status) staleSelection(status, current.diagnostic_id)
    }
  }
}

function selectTools(payload) {
  return api(prefix.value + '/recent/' + detail.value.diagnostic_id + '/tools', 'POST', payload)
}

function pausePolling(pending) {
  if (pending) revision++ // Discard a silent refresh that was already in flight.
  toolsBusy.value = pending
}

function staleSelection(status, identifier = detail.value?.diagnostic_id) {
  const view = expiredSelection(status, rows.value, identifier)
  if (!view) return
  detail.value = null
  rows.value = view.rows
  notice.value = view.notice
  failure.value = view.failure
  if (status === 403) {
    projects.value = []
    joining.value = false
    confirmation.value = ''
  }
}

function openRow(identifier, localOnly = false) {
  if (busy.value) return
  confirmation.value = notice.value = ''
  task(turn => read(identifier, turn, true, localOnly))
}

function nextAction(action) {
  if (busy.value || !detail.value) return
  if (action === 'details') detailsOpen.value = true
  if (action === 'ask') emit('inspect', asQuestion(detail.value))
  if (action === 'reimport') emit('reimport')
}

function trigger() {
  task(async turn => {
    const batch = await api('demo', 'POST')
    reset()
    await reload(turn)
    notice.value = '已触发 3 次请求，原始 422 正文完全相同。选择不同记录，对比每次请求携带的编号。'
    await read(batch.ids[1], turn)
  })
}

function pair() {
  const name = newName.value.trim()
  if (!name) return
  task(async turn => {
    projects.value = await api('projects/' + encodeURIComponent(name), 'POST')
    reset()
    project.value = name
    joining.value = false
    newName.value = ''
    notice.value = '已在本机配对。请按下方步骤在项目中启用插件。'
    await reload(turn)
  })
}

function remove() {
  task(async turn => {
    if (confirmation.value === 'clear') {
      await api(prefix.value + '/recent', 'DELETE')
      reset()
      notice.value = '已清空当前项目的临时故障，排障记录不受影响。'
    } else if (confirmation.value === 'unpair') {
      projects.value = await api(prefix.value, 'DELETE')
      reset()
      project.value = 'demo'
      notice.value = '已解除配对并清空该项目的临时故障。'
      await reload(turn)
    }
  })
}

onMounted(() => {
  connect()
  timer = setInterval(() => {
    if (canPoll({hidden:document.hidden, failed:failure.value, confirming:confirmation.value,
      joining:joining.value, pending:busy.value})) task(reload, true)
  }, 5000)
})
onUnmounted(() => { active = false; revision++; clearInterval(timer) })
</script>

<template>
  <section class="inbox" aria-labelledby="plugin-heading">
    <div class="intro">
      <div>
        <p class="kicker">LOCAL <span>/</span> FASTAPI PLUGIN</p>
        <h1 id="plugin-heading">最近故障</h1>
        <p>按请求编号查看校验失败的现场。每个项目保留最近 30 分钟内的 100 条记录。</p>
      </div>
      <div class="local"><Icon name="shield"/>默认本机分析 · 云端需确认</div>
    </div>

    <div v-if="projects.length" class="controls">
      <label>当前项目
        <select aria-label="当前项目" :value="project" :disabled="busy" @change="changeProject($event.target.value)">
          <option v-for="key in projects" :key="key" :value="key">{{ key === 'demo' ? '订单演示' : key }}</option>
        </select>
      </label>
      <button class="subtle" :disabled="busy" @click="connect"><Icon name="reset"/>刷新</button>
      <button class="subtle" :aria-expanded="joining" :disabled="busy"
        @click="joining = !joining; confirmation = ''"><Icon name="plug"/>接入项目</button>
      <button v-if="!isDemo" class="subtle" :disabled="busy" @click="confirmation = 'unpair'">解除配对</button>
      <button v-if="isDemo && rows.length" class="primary repeat" :disabled="busy" @click="trigger">
        <Icon name="beaker"/>再触发 3 次故障
      </button>
    </div>

    <form v-if="joining" class="panel join" @submit.prevent="pair">
      <h2><Icon name="plug"/>配对本机 FastAPI 项目</h2>
      <p>仅在你自己的开发环境启用。配对信息保存在本机用户目录，插件默认不采集字段值。</p>
      <div class="controls">
        <input v-model="newName" aria-label="项目名称" required maxlength="32" pattern="[a-z][a-z0-9_\-]{0,31}"
          placeholder="项目名称，例如 shop" autocomplete="off"/>
        <button class="primary" :disabled="busy || !newName.trim()">确认配对</button>
        <button type="button" class="ghost" @click="joining = false">取消</button>
      </div>
      <small>使用小写字母开头，可含数字、短横线和下划线。请勿输入密钥、地址或任何个人信息。</small>
    </form>

    <div class="error" role="alert" v-if="failure">{{ failure }}
      <button :disabled="busy" @click="connect">重新连接</button> · <a href="#ask">使用普通问答</a>
    </div>
    <p v-else-if="notice" role="status" class="notice"><Icon name="check"/>{{ notice }}</p>
    <div class="failure confirm" v-if="confirmation">
      <b>{{ confirmation === 'clear' ? '清空当前项目的临时故障？' : '解除配对并清空此项目的临时故障？' }}</b>
      <button class="ghost" :disabled="busy" @click="confirmation = ''">取消</button>
      <button class="primary" :disabled="busy" @click="remove">{{ confirmation === 'clear' ? '确认清空' : '确认解除' }}</button>
    </div>

    <template v-if="!failure && projects.length">
      <div v-if="isDemo && !rows.length" class="panel intro-demo">
        <div>
          <h2>相同的 422，不同的订单</h2>
          <p>三次请求都把路径中的订单号写成了 <code>abc</code>。试着找出哪两次请求里还藏着可用的编号。</p>
          <button class="primary" :disabled="busy" @click="trigger"><Icon name="beaker"/>触发 3 次订单故障</button>
          <small>使用隔离的订单示例，不会创建真实订单。</small>
        </div>
        <div class="examples">
          <b>POST &nbsp; /orders/{order_id}</b>
          <div v-for="(suffix, i) in ['', '?order_id=123', '?order_id=456']" :key="i">
            <span>0{{ i+1 }}</span><code>/orders/<em>abc</em>{{ suffix }}</code><strong>422</strong>
          </div>
          <small>仅展示与订单编号相关的参数</small>
        </div>
      </div>

      <details v-if="!isDemo" :open="!rows.length" class="panel setup">
        <summary>在 {{ project }} 启用插件</summary>
        <p>在业务项目的虚拟环境里安装助手目录中的插件包。下面是这台电脑的安装示例。</p>
        <pre>python -m pip install C:\dev\fastapi-doc-assistant</pre>
        <p>在注册路由及自定义异常处理器后、启动服务前，加入以下代码并重启你的开发服务。</p>
        <pre>from fastapi_assistant import setup
setup(app, project="{{ project }}")</pre>
        <p>默认只发送报错位置、类型和必要约束。下次发生可采集的校验错误时，这里会自动刷新。</p>
      </details>
      <div v-if="rows.length" class="layout">
        <aside class="panel list">
          <div class="row"><h2><Icon name="history"/>故障列表 <small>{{ visible.length }} 条</small></h2>
            <button class="subtle" :disabled="busy || !!query" @click="confirmation='clear'">清空</button>
          </div>
          <input type="search" v-model="query" :disabled="busy" placeholder="按故障编号筛选" aria-label="按故障编号筛选"/>
          <div class="records">
            <p v-if="!visible.length" class="note">当前项目没有匹配的编号。</p>
            <div v-for="item in visible" :key="item.diagnostic_id" class="record"
              :class="{selected:detail?.diagnostic_id === item.diagnostic_id}">
              <button class="summary" :disabled="busy" :aria-pressed="detail?.diagnostic_id === item.diagnostic_id"
                @click="openRow(item.diagnostic_id)">
                <span class="row">
                  <b v-if="isDemo">{{ item.example ? '查询编号 ' + item.example : '未传查询编号' }}</b>
                  <b v-else>{{ item.loc.join('.') }}</b>
                  <small>{{ time(item.time) }}</small>
                </span>
                <span class="row">
                  <code>{{ item.method }} {{ item.route }}</code><small>#{{ short(item.diagnostic_id) }}</small>
                </span>
              </button>
              <button type="button" class="primary diagnose" :disabled="busy"
                @click="openRow(item.diagnostic_id,true)"><Icon name="scan"/>一键本地排查</button>
            </div>
          </div>
        </aside>
        <section ref="display" class="panel packet" aria-label="故障详情">
          <LocalDiagnosisCard v-if="card" :report="card" @action="nextAction"/>
          <template v-if="detail && (!card || detailsOpen)">
            <div class="row">
              <h2><Icon name="scan"/>故障详情</h2>
              <b class="status">{{ isDemo ? 'HTTP 422' : '校验失败' }}</b>
            </div>
            <p class="id"><code>{{ detail.method }} {{ detail.route }}</code> · {{ time(detail.time) }}</p>
            <article v-for="(item, index) in detail.suggestions" :key="index">
              <h3><code>{{ item.target.join('.') }}</code> <small>{{ item.type }}</small></h3>
              <p>{{ item.reason }}</p>
              <div v-if="item.action === 'confirm_candidate'" class="candidate">
                <b>{{ isDemo ? '请确认订单编号' : '请确认候选值' }}</b>
                <div class="change">
                  <code>{{ isDemo ? '/orders/' + item.old : JSON.stringify(item.old) }}</code>
                  <Icon name="arrow"/>
                  <code>{{ isDemo ? '/orders/' + item.candidate : JSON.stringify(item.candidate) }}</code>
                </div>
                <p v-if="item.source">候选值 <b>{{ item.candidate }}</b> 来自本次请求的 <code>{{ item.source }}</code>。</p>
                <p>{{ item.instruction }}</p>
              </div>
              <div v-else class="question">
                <p v-if="item.state === 'found'">本次输入 <code>{{ JSON.stringify(item.old) }}</code></p>
                {{ item.instruction }}
              </div>
              <small v-if="Object.keys(item.constraints).length">接口约束 <code>{{ JSON.stringify(item.constraints) }}</code></small>
            </article>
            <ToolsPanel :key="'multi/' + detail.project + '/' + detail.diagnostic_id"
              :items="detail.suggestions" :run="selectTools" :disabled="busy"
              @busy="pausePolling" @stale="staleSelection"/>
            <FieldLookup :key="detail.project + '/' + detail.diagnostic_id" :items="detail.suggestions"
              :run="lookup" :disabled="busy"
              :example="isDemo && detail.suggestions[0]?.candidate === '123' ? orderRun : undefined"/>
            <p class="id">故障编号 <code>{{ detail.diagnostic_id }}</code></p>
            <div class="foot">
              <small>仅带入位置和类型，不会修改或重发原请求。</small>
              <button class="ghost" :disabled="busy" @click="$emit('inspect', asQuestion(detail))">带入排障问答 <Icon name="arrow"/></button>
            </div>
          </template>
          <div v-else-if="!detail" class="pending"><Icon name="scan"/><h3>选择一条故障</h3><p>按时间和编号查看本次请求的线索。</p></div>
        </section>
      </div>
    </template>
    <p class="note" v-else-if="busy">正在连接本机助手…</p>
  </section>
</template>

<style scoped>
.controls,.controls label,.confirm,.foot,.notice,.change {display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.controls {margin:16px 0 20px}
.controls label {font-weight:600;gap:10px}
.controls select {background:white;min-width:150px;max-width:230px;font-size:14px}
.controls .subtle {font-size:14px}
.repeat {margin-left:auto}
.confirm,.notice,.setup,.join,.error {margin:0 0 18px}
.confirm b {margin-right:auto}
.join p,.intro-demo p,.setup p {color:var(--muted);margin:12px 0}
.join .controls {margin-bottom:8px;gap:8px}
.join input {flex:1;min-width:165px}
.notice {gap:8px;color:var(--teal);font-size:14px;flex-wrap:nowrap}
.error button {font-weight:bold;text-decoration:underline}
.intro-demo {display:grid;grid-template-columns:0.92fr 1fr;gap:42px;padding:42px;align-items:center}
.intro-demo h2 {font-size:23px}
.intro-demo p {max-width:380px;line-height:1.85;margin:12px 0 24px}
.intro-demo small {display:block;margin-top:12px}
.examples {background:var(--ink);color:white;padding:22px 24px;border-radius:12px;font:14px var(--mono)}
.examples b {color:#86edc6;display:block;margin-bottom:12px}
.examples div {display:flex;gap:14px;padding:12px 0;border-top:1px solid #ffffff26}
.examples span,.examples small {color:#abcbc0}
.examples strong {margin-left:auto;color:#ffb5a3}
.examples em {color:#ffb5a3;font-style:normal;font-weight:600}
.setup summary {font-size:16px;color:var(--teal);font-weight:bold}
.layout {display:grid;grid-template-columns:minmax(320px, 0.82fr) minmax(0,1.45fr);gap:18px;align-items:start}
.list input[type=search] {width:100%;margin:16px 0 12px}
.records {max-height:460px;overflow:auto}
.record {width:100%;display:block;text-align:left;border:1px solid var(--line);border-radius:9px;padding:13px;margin-bottom:9px}
.record .row {gap:6px;align-items:baseline}
.record b,.record code {min-width:0;overflow-wrap:anywhere}
.record code {font-size:13px;color:var(--muted)}
.record small {font:12px var(--mono);flex-shrink:0}
.record .row + .row {margin-top:6px}
.record .summary {display:block;text-align:left;width:100%;padding:0}
.diagnose {margin-top:10px;min-height:34px;padding:6px 12px;font-size:13px}
.record.selected {border-color:var(--teal);background:var(--mint);box-shadow:inset 3px 0 var(--teal)}
.record:hover {border-color:var(--teal)}
.packet {scroll-margin-top:12px}
.id {margin:9px 0 14px;font-size:13px;color:var(--muted)}
.id code {user-select:all}
article {border-block:1px solid var(--line);padding:18px 0}
article+article {border-top:0}
article h3 {margin-bottom:5px}
article h3 small {margin-left:6px;font:13px var(--mono)}
article p {color:var(--muted);font-size:14px}
.candidate,.question {padding:15px 17px;border-radius:10px;margin:14px 0 10px;background:var(--mint);color:var(--teal)}
.question {background:#fff6df;color:#755118}
.change {margin:9px 0;font-size:18px;font-weight:bold}
.change code:first-child {color:var(--red)}
.candidate p {color:#205248;line-height:1.7}
.foot {justify-content:space-between;gap:12px;align-items:center}
.foot button {flex-shrink:0}
@media(max-width:900px) {
  .intro-demo {gap:18px;padding:22px}
  .examples {font-size:13px;padding:17px}
  .examples div {gap:8px}
}
@media(max-width:760px) {
  .controls {gap:12px}
  .repeat {margin-left:0}
  .layout,.intro-demo {grid-template-columns:100%;gap:14px}
  .intro-demo {padding:18px}
  .intro-demo h2 {font-size:20px}
  .examples {padding:14px;font-size:clamp(11px,3.3vw,14px)}
  .examples div {gap:6px}
  .records {max-height:270px}
  .record {padding:10px}
}
</style>
