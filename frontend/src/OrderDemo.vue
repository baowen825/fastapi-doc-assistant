<script setup>
import { computed, ref } from 'vue'
import { api, pretty } from './api.js'
import Icon from './Icon.vue'

const props = defineProps({ stages: { type: Array, required: true } })
defineEmits(['inspect','check'])
const titles = ['原始请求', '误改查询参数', '修正路径']
const fields = [
  ['order_id', '路径', '订单编号'], ['query_id', '查询', '附加编号'],
  ['price', '查询', '价格'], ['size', '查询', '每页数量'], ['code', '请求体', '商品编码'],
]
const tips = {
  'path.order_id': '路径里需要整数，请将订单编号改成 123 等整数。',
  'query.price': '价格应是数字，例如 12.5。',
  'query.size': '每页数量应在 1 至 100 之间。',
  'body.code': '商品编码至少需要 3 个字符，例如 ABC。',
}
const chosen = ref(0)
const row = ref(props.stages[0])
const draft = ref({ ...row.value.fields })
const busy = ref(false)
const failure = ref('')
const dirty = computed(() => fields.some(([key]) => draft.value[key] !== row.value.fields[key]))
const modified = computed(() => fields.some(([key]) => draft.value[key] !== props.stages[chosen.value].fields[key]))
const changes = computed(() => fields.filter(([key]) =>
  props.stages[0].fields[key] !== row.value.fields[key]))
const misplaced = computed(() => row.value.fields.query_id && row.value.errors.some(e => e.field === 'path.order_id'))
const pathPreview = computed(() => {
  const { order_id, query_id, price, size } = draft.value
  const params = new URLSearchParams({page: '1', price, size})
  if (query_id) params.set('order_id',query_id)
  return '/orders/' + encodeURIComponent(order_id) + '?' + params.toString()
})
function select(i) {
  chosen.value = i
  row.value = props.stages[i]
  draft.value = { ...row.value.fields }
  failure.value = ''
}
async function run() {
  busy.value = true
  failure.value = ''
  try { row.value = await api('demo', draft.value) }
  catch (error) { failure.value = error.message }
  finally { busy.value = false }
}
</script>

<template>
  <div class="intro">
    <div><p class="kicker">CASE 27 <span>/</span> 订单接口</p>
      <h1>订单请求复测</h1>
      <p>同一笔请求，改了订单编号为什么还报 422？对比三次请求，也可以自己改值复测。</p>
    </div>
    <span class="local"><Icon name="shield"/>本地模拟接口 · 不写入订单</span>
  </div>
  <div class="timeline" aria-label="三次复测结果">
    <button type="button" v-for="(stage, i) in stages" :key="i" @click="select(i)" :disabled="busy"
        :aria-pressed="chosen === i && !modified">
      <span class="step">0{{ i+1 }}</span><b>{{ titles[i] }}</b>
      <span :class="['status',{ok:stage.status===200}]">{{ stage.status }}</span>
    </button>
  </div>
  <div class="split">
    <form class="panel" @submit.prevent="run">
      <div class="row">
        <h2><Icon name="edit"/>请求参数</h2>
        <button type="button" class="subtle" @click="select(chosen)" :disabled="busy"><Icon name="reset"/>重置</button>
      </div>
      <div class="terminal"><strong>POST</strong> {{ pathPreview }}</div>
      <div class="fieldlist">
        <label v-for="[key, kind, label] in fields" :key="key" class="field">
          <span class="place">{{ kind }}</span>
          <span class="fieldName">{{ label }} <code>{{ key === 'query_id' ? 'order_id' : key }}</code></span>
          <input v-model="draft[key]" :aria-label="label" :placeholder="key==='query_id'?'未传入':''"
            :disabled="busy" :required="key === 'order_id'" :maxlength="key==='code'?80:40"
            spellcheck="false" autocomplete="off"/>
        </label>
      </div>
      <div class="actions">
        <button class="ghost" type="button" :disabled="busy || dirty" @click="$emit('check',row)">查看接口约束</button>
        <button class="primary" :disabled="busy"><Icon name="send"/>{{ busy ? '复测中…' : '复测请求' }}</button>
      </div>
      <p v-if="failure" role="alert" class="error">{{ failure }}</p>
    </form>
    <article class="panel results" aria-live="polite">
      <div class="row">
        <h2><Icon name="scan"/>复测结果</h2>
        <span v-if="!dirty" :class="['status',{ok:row.status===200}]">HTTP {{ row.status }}</span>
      </div>
      <div v-if="dirty" class="pending"><Icon name="edit"/><h3>请求参数已修改</h3><p>点击「复测请求」获取本次结果。</p></div>
      <template v-else>
        <div v-if="row.status===200" class="success">
          <Icon name="check"/><div><h3>请求通过校验</h3><p>本次请求通过了本地订单接口的校验。真实业务服务仍需单独验证。</p></div>
        </div>
        <template v-else>
          <div class="failure">
            <h3>{{ row.errors.length }} 处校验失败</h3>
            <p v-if="misplaced">查询参数 order_id={{ row.fields.query_id }} 无法替代路径中的 {{ row.fields.order_id }}。请改动 /orders/ 后面的值。</p>
            <p v-else>点击字段右侧的规则名称，可以核对 Pydantic 官方说明。</p>
          </div>
          <div class="problem" v-for="e in row.errors" :key="e.field">
            <div class="row"><code>{{ e.field }}</code>
              <a v-if="e.source" :href="e.source" target="_blank" rel="noopener">{{ e.type }}<Icon name="link"/></a>
            </div>
            <p>{{ tips[e.field] || e.text }}</p>
          </div>
        </template>
        <div v-if="changes.length" class="diff">
          <h3>与原始请求对比</h3>
          <div v-for="[key,kind,label] in changes" :key="key">
            <span>{{kind}} · {{label}}</span>
            <code>{{stages[0].fields[key] || '未传入'}}</code>
            <Icon name="arrow"/><code>{{row.fields[key] || '未传入'}}</code>
          </div>
        </div>
        <div class="bottom">
          <details><summary>查看原始请求体和响应</summary>
            <pre>{{ pretty(row.body) }}</pre><pre>{{ pretty(row.response) }}</pre>
          </details>
          <button v-if="row.errors.length" type="button" class="subtle teal" @click="$emit('inspect', row)">分析报错<Icon name="arrow"/></button>
        </div>
      </template>
    </article>
  </div>
</template>
