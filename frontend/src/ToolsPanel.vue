<script setup>
import { onBeforeUnmount, reactive, watch } from 'vue'
import { hasToolsPanel, newSelection, requestTools, resetSelection, showReplay } from './tools.js'
import example from './toolsReplay.json'

const props = defineProps({
  items: {type:Array, required:true}, run: {type:Function, required:true},
  original:Object, disabled:Boolean,
})
const emit = defineEmits(['busy','stale'])
const state = reactive(newSelection())
const names = {read_field_constraints:'核对字段约束', search_validation_evidence:'查找规则与文档'}
const labels = {ok:'已找到依据', degraded:'仅使用可用资料', empty:'没有可引用的依据'}
function reset() {
  if (state.pending) emit('busy', false)
  resetSelection(state)
}
function submit() {
  if (!props.disabled) requestTools(state, props.run, props.original,
    flag => emit('busy', flag), status => emit('stale', status))
}
watch([() => props.items, () => props.original], reset, {flush:'sync'})
onBeforeUnmount(reset)
</script>

<template>
  <section v-if="hasToolsPanel(items)" class="tools" :aria-busy="state.pending">
    <div class="row">
      <strong>多工具只读排查</strong>
      <button class="ghost" type="button" :disabled="disabled || state.pending"
        @click="showReplay(state, example)" :aria-pressed="state.replay">
        {{state.replay ? '收起模拟回放' : '订单模拟回放 · 免费'}}
      </button>
    </div>
    <div role="status" aria-live="polite">
      <p v-if="state.pending">正在核对，超时后将停止等待并保留本地建议。</p>
      <p v-else-if="state.error" class="warn">{{state.error}} 已保留本地建议。</p>
      <template v-else-if="state.result">
        <b>{{state.replay ? '独立订单示例 · 模拟数据 · 本次未联网' :
          state.result.tool.status === 'local' ? '本机分析' : '本机根据模型选择整理'}}</b>
        <ol v-if="state.result.tool.steps.length">
          <li v-for="step in state.result.tool.steps" :key="step.n">
            第 {{step.error_index}} 项 · {{names[step.name]}} · {{labels[step.status]}}
          </li>
        </ol>
        <p>{{state.result.answer}}</p>
        <small>{{state.replay ? '模拟流程' : '本次'}} · 模型 {{state.result.tool.model_requests}} 次
          · 工具 {{state.result.tool.tool_calls}} 次</small>
      </template>
    </div>
    <details v-if="!state.replay" @toggle="!$event.target.open && (state.consent = false)">
      <summary>让 DeepSeek 选择查询步骤 · 可能计费</summary>
      <p>仅发送报错序号、位置类别、错误码、标量约束、候选来源类别及规则和文档事实码。字段名、实际值、地址和笔记留在本机。不会修改或重发业务请求。</p>
      <label class="option"><input type="checkbox" v-model="state.consent" :disabled="disabled || state.pending"/>
        同意本次最多 3 次模型请求、2 次只读查询，20 秒截止，不重试</label>
      <button class="primary" type="button" :disabled="!state.consent || state.pending || disabled"
        @click="submit">开始多工具排查</button>
      <small>切换页面不会撤回已发出的请求。</small>
    </details>
  </section>
</template>

<style scoped>
.tools{margin:16px 0;padding:14px 16px;border:1px solid #bbdcd9;border-radius:10px;background:#f4faf9;color:#173e42;font-size:14px;overflow-wrap:anywhere}
.tools .row{justify-content:space-between;gap:8px;flex-wrap:wrap}
.tools p,.tools ol,.tools details{margin:10px 0;line-height:1.65;white-space:pre-line}
.tools ol{padding-left:20px}
.tools .warn{color:#8e431b}
.tools small{display:block;margin-top:8px}
.tools input{flex-shrink:0;width:16px;height:16px}
.tools .option{margin:10px 0}
</style>
