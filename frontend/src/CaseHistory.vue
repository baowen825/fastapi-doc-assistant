<script>
// Kept in this tab only. No database write until the user explicitly saves.
import { reactive } from 'vue'
const drafts = reactive(new Map())
</script>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { casesApi } from './api.js'

const props = defineProps({ caseId: String })
const emit = defineEmits(['inspect'])
const records = ref([])
const current = ref(null)
const before = ref(null)
const loading = ref(false)
const saving = ref(false)
const loadError = ref('')
const saveError = ref('')
const message = ref('')
const note = ref('')
const verified = ref(false)
const changed = computed(() => current.value && (
  note.value.trim() !== current.value.note || verified.value !== Boolean(current.value.verified_at)
))

watch([note, verified], () => {
  if (!current.value) return
  const id = current.value.id
  if (changed.value) drafts.set(id, { note: note.value, verified: verified.value })
  else drafts.delete(id)
})

function select(record) {
  if (saving.value || current.value?.id === record.id) return
  current.value = record
  const draft = drafts.get(record.id)
  note.value = draft?.note ?? record.note
  verified.value = draft?.verified ?? Boolean(record.verified_at)
  message.value = saveError.value = ''
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const params = new URLSearchParams()
    if (props.caseId) params.set('case_id', props.caseId)
    if (before.value) params.set('before', before.value)
    const data = await casesApi('?' + params)
    records.value.push(...data.items)
    before.value = data.next_before
    if (!current.value && records.value.length) select(records.value[0])
  } catch {
    loadError.value = '暂时读不到本机记录，请检查后端服务和数据库。'
  } finally {
    loading.value = false
  }
}

function edit() {
  // A different solution needs its own confirmation.
  verified.value = false
  message.value = saveError.value = ''
}

async function save() {
  if (!changed.value || !note.value.trim() || saving.value) return
  saving.value = true
  saveError.value = message.value = ''
  try {
    const data = await casesApi('/' + current.value.id + '/resolution',
      { note: note.value.trim(), verified: verified.value }, 'PUT')
    note.value = current.value.note = data.note
    current.value.verified_at = data.verified_at
    drafts.delete(current.value.id)
    if (!data.verified_at) message.value = '已保存，复测通过后再确认。'
    else message.value = current.value.detail.length
      ? '已保存，下次遇到相同报错时会显示此方法。' : '已保存。这条记录只供手动查阅。'
  } catch {
    saveError.value = '保存失败。内容仍在输入框里，可以重试。'
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="intro">
    <div><p class="kicker">FASTAPI <span>/</span> 本机</p>
      <h1>排障记录</h1>
      <p>记下怎么修好的。下次遇到相同字段和错误类型时，可以直接查阅复测过的方法。</p>
    </div>
    <span class="local"><Icon name="shield"/>修复笔记不发给模型</span>
  </div>
  <p v-if="loadError" role="alert" class="error">{{ loadError }}
    <button type="button" class="teal" @click="load">重新加载</button></p>
  <section v-if="!current && !loadError" class="panel pending">
    <Icon name="history"/>
    <h2 v-if="loading">正在读取记录…</h2>
    <template v-else-if="caseId">
      <h2>找不到这条记录</h2><a href="#history">查看全部记录</a>
    </template>
    <template v-else>
      <h2>还没有排障记录</h2>
      <p>分析一段 422 报错后，点「保存排障记录」并确认保存。</p>
      <a href="#ask" class="ghost">去分析报错 <Icon name="arrow"/></a>
    </template>
  </section>
  <div v-if="current" class="caseLayout">
    <aside class="panel notebook">
      <div class="row">
        <h2><Icon name="history"/>{{ caseId ? '当前记录' : '最近保存' }}</h2>
        <a v-if="caseId" href="#history" class="subtle">全部记录</a>
      </div>
      <div class="caseList">
        <button type="button" v-for="item in records" :key="item.id"
          :aria-pressed="current.id === item.id" @click="select(item)" :disabled="saving">
          <span class="row"><small>#{{item.id}}</small>
            <span :class="['caseState',{confirmed:item.verified_at && !drafts.has(item.id)}]">
              {{ drafts.has(item.id) ? '未保存' : item.verified_at ? '已复测' : item.note ? '待复测' : '未记录方法' }}
            </span>
          </span>
          <strong>{{ item.title }}</strong>
          <small v-if="item.detail.length">{{item.detail[0].type}} · {{item.detail.length}} 处报错</small>
          <small v-else>文本记录</small>
        </button>
      </div>
      <button v-if="before" class="subtle" :disabled="loading" @click="load">
        {{ loading ? '读取中…' : '加载更早的记录' }}
      </button>
    </aside>
    <form class="panel notebook" @submit.prevent="save">
      <div class="row">
        <h2>记录 #{{current.id}}</h2>
        <button v-if="current.detail.length" type="button" class="subtle teal"
          :disabled="saving || changed" @click="emit('inspect', {response: {detail: current.detail}})">
          重新分析 <Icon name="arrow"/>
        </button>
      </div>
      <h3>{{ current.title }}</h3>
      <div v-if="current.detail.length" class="caseFields">
        <div class="row" v-for="(item, i) in current.detail" :key="i">
          <code>{{item.loc.join('.')}}</code><code>{{item.type}}</code>
        </div>
      </div>
      <p v-else class="note">这条记录缺少结构化的 422 字段，只供手动查阅。
        <a :href="'/cases/' + current.id" target="_blank" rel="noopener">查看原记录 <Icon name="link"/></a>
      </p>
      <div class="row">
        <label for="fix-note"><b>修复方法</b></label><small>{{ note.length }} / 800</small>
      </div>
      <textarea id="fix-note" v-model="note" @input="edit" :disabled="saving" rows="5" maxlength="800"
        placeholder="例如，把订单编号从查询参数移到路径中，改为整数后返回 200。"></textarea>
      <p class="note">请勿填写密钥、账号或真实订单信息。修改笔记后需要重新确认复测结果。</p>
      <label class="option">
        <input type="checkbox" v-model="verified" :disabled="saving || !note.trim()"
          @change="message = saveError = ''"/>我已复测，确认这个方法有效
      </label>
      <div class="actions">
        <small v-if="changed">尚未保存</small>
        <small v-else-if="current.verified_at">确认于 {{new Date(current.verified_at).toLocaleString('zh-CN')}}</small>
        <button class="primary" :disabled="!note.trim() || saving || !changed">
          {{saving ? '保存中…' : '保存修改'}}
        </button>
      </div>
      <p v-if="message" class="note teal" role="status">{{message}}</p>
      <p v-if="saveError" class="error" role="alert">{{saveError}}</p>
    </form>
  </div>
</template>

<style scoped>
.caseLayout{display:grid;grid-template-columns:minmax(280px, 2fr) minmax(0, 3fr);gap:20px;align-items:start}
.notebook{display:grid;gap:16px}
.caseList{display:grid;gap:8px;max-height:510px;overflow:auto;padding:6px;margin:-6px}
.caseList button{display:grid;text-align:left;justify-content:stretch;gap:4px;padding:13px 16px;border:1px solid var(--line);border-radius:10px}
.caseList button:hover,.caseList button[aria-pressed=true]{background:#f5fcf8;border-color:var(--teal)}
.caseList button[aria-pressed=true]{box-shadow:inset 3px 0 var(--teal)}
.caseState{font-size:12px;border-radius:5px;padding:2px 8px;color:var(--muted);background:#edf1ee}
.confirmed{color:var(--teal);background:var(--mint)}
.caseFields{padding:8px 14px;background:var(--wash);border-radius:8px;max-height:180px;overflow:auto}
.caseFields .row{flex-wrap:wrap;padding:4px 0;color:var(--teal);font-size:14px}
.caseFields code:last-child{color:var(--muted)}
.notebook textarea{font:inherit;margin:0}
.notebook .actions,.notebook p,.notebook .option{margin:0}
.pending h2{justify-content:center}
.pending a{margin-top:18px}
.pending a .icon{width:16px;height:16px;margin:0}
@media(max-width:760px){
  .caseLayout{grid-template-columns:100%;gap:14px}
  .caseList{max-height:205px}
  .notebook{gap:12px}
}
</style>
