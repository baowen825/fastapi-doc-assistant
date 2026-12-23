<script setup>
import { computed, ref } from 'vue'
import Icon from './Icon.vue'

const props = defineProps({
  items: { type: Array, required: true },
  run: { type: Function, required: true },
  example: Object,
  disabled: Boolean,
})
const available = computed(() => props.items.some(
  item => item.state !== 'hidden' && Object.keys(item.constraints).length
))
const consent = ref(false)
const pending = ref(false)
const playback = ref(false)
const result = ref(null)
const failure = ref('')
const view = computed(() => playback.value ? props.example?.tool : result.value)
const target = computed(() => props.items[view.value?.error_index - 1]?.target.join('.'))
const label = { path:'路径参数', query:'查询参数', body:'请求体' }

function replay() {
  playback.value = !playback.value
  consent.value = false
  failure.value = ''
}

async function explain() {
  if (!consent.value || pending.value || props.disabled || !available.value) return
  pending.value = true
  playback.value = consent.value = false
  failure.value = ''
  result.value = null
  try {
    const data = await props.run({ confirm_cloud: true })
    if (!data?.tool) throw new Error('请先更新本机助手。')
    result.value = data.tool
  } catch (err) {
    failure.value = err instanceof TypeError ? '连接中断，请检查本机服务。' : err.message
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <section v-if="available" class="lookup" aria-label="只读工具调用" :aria-busy="pending">
    <div class="row title">
      <strong>核对字段约束</strong>
      <button v-if="example" type="button" class="replay" :disabled="pending" @click="replay"
        :aria-pressed="playback">
        <Icon name="history"/>{{ playback ? '收起实测回放' : '查看实测回放 · 免费' }}
      </button>
    </div>
    <div role="status" aria-live="polite">
      <p v-if="pending">正在请求 DeepSeek 核对一处报错，请稍候…</p>
      <p v-else-if="failure" class="warn">{{ failure }} 已保留本地建议。</p>
      <div v-else-if="view" class="trace">
        <b v-if="playback">订单示例 · {{ example.timestamp.slice(0,10) }} 实测回放 · 本次未联网</b>
        <b v-else>{{ view.status === 'completed' ? '本次 DeepSeek 结果' : '保留本地建议' }}</b>
        <ol v-if="view.tool_calls">
          <li>模型请求查询第 {{ view.error_index }} 个报错 <code>{{ target }}</code></li>
          <li>本机返回{{ label[view.location] }}约束 <code>{{ JSON.stringify(view.constraints) }}</code></li>
          <li v-if="view.answer">{{ view.answer }}</li>
        </ol>
        <p v-if="view.reason" class="warn">{{ view.reason }}</p>
        <small>模型请求 {{ view.model_requests }} 次 · 只读查询 {{ view.tool_calls }} 次<span v-if="view.paired"> · 编号已配对</span>
          · {{ view.elapsed_ms }} ms<span v-if="view.usage"> · 输入 {{ view.usage.prompt_tokens }} / 输出 {{ view.usage.completion_tokens }} Token</span>
        </small>
      </div>
    </div>
    <details v-if="!playback" @toggle="!$event.target.open && (consent = false)">
      <summary>使用 DeepSeek 实时核对 · 可能计费</summary>
      <p>仅发送报错序号、位置类别、错误类型、字段约束及候选来源类别。字段名、原值、候选值和接口地址留在本机。只给建议，不修改或重发请求。</p>
      <div class="row consent">
        <label class="option"><input type="checkbox" v-model="consent" :disabled="pending || disabled"/>
          同意本次调用，最多 2 次模型请求</label>
        <button type="button" class="ghost" :disabled="!consent || pending || disabled" @click="explain">
          {{ pending ? '核对中…' : '开始实时核对' }}
        </button>
      </div>
    </details>
  </section>
</template>

<style scoped>
.lookup{margin:16px 0 12px;padding:14px 16px;background:#f5f8fb;border:1px solid #d5e2ed;border-radius:10px;color:#193953;font-size:14px;overflow-wrap:anywhere}
.row{gap:9px;flex-wrap:wrap}
.replay{color:var(--teal);font-weight:600;font-size:13px;min-height:30px}
.replay:hover{text-decoration:underline}
.lookup details{margin:8px 0 0}
.lookup summary{color:#38536a}
.lookup p,.trace{margin:9px 0 0;line-height:1.7}
.lookup p{font-size:13px}
.lookup .warn{color:#89361b}
.trace b{font-size:13px;color:var(--teal)}
.trace ol{padding-left:1.6em;margin:7px 0}
.trace li{padding:2px 0 3px 4px}
.trace li::marker{color:#426684;font-weight:bold}
.trace small{display:block;font-size:12px}
.trace code{color:#12354f;white-space:normal;overflow-wrap:anywhere}
.consent{margin-top:12px}
.option{margin:0;cursor:pointer;gap:7px}
input{flex-shrink:0}
.ghost{min-height:36px;padding:6px 13px;font-size:13px;background:white}
</style>
