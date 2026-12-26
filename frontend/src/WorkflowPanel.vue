<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, watch } from 'vue'
import RepairCopy from './RepairCopy.vue'
import { checkLabels, operationNames, reasons } from './repairPreview.js'
import { act, invalidateWorkflow, outcome, refresh, remember, savedRun, states, terminal,
  toggleWorkflowReplay, workflowState } from './workflow.js'
import replay from './workflowReplay.json'

const props = defineProps({
  getInput:Function, preview:Object, suggestions:Array, revision:Number, disabled:Boolean,
})
const state = reactive(workflowState())
const status = computed(() => state.row?.workflow_status)
const report = computed(() => state.row?.review?.preview)
const steps = computed(() => report.value?.review.items ?? [])
const check = computed(() => report.value?.rounds.at(-1)?.check)
const tools = {read_field_constraints:'字段约束', search_validation_evidence:'规则与文档'}
const findings = {ok:'已找到依据', degraded:'仅使用现有资料', empty:'未找到依据'}
const messages = {interrupted:'服务中断，请核对后新建任务。', input:'请核对输入、敏感项及未检查的接口约束。',
  preview:'预演未通过。', evidence:'取证未完成，请核对授权或缺失信息。', checkpoint:'暂停记录不完整。',
  copy:'生成副本时校验失败。', capacity:'本机执行名额不足。'}
let timer
function submit(action) {
  return act(state, action, props.getInput)
}
function forget() {
  remember(null)
  invalidateWorkflow(state)
  state.id = state.row = null
}
function candidate(item) {
  if (item.recommended !== 'user_draft') return props.suggestions[item.error_index-1]?.candidate
  return props.getInput().drafts.find(row => row.error_index === item.error_index)?.value
}
watch(() => props.revision, () => invalidateWorkflow(state), {flush:'sync'})
onMounted(() => {
  state.id = savedRun()
  if (state.id) refresh(state)
  timer = setInterval(() => {
    if (status.value === 'running' && !state.error && !document.hidden) refresh(state)
  }, 1200)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  invalidateWorkflow(state)
})
</script>

<template>
  <section class="workflow" aria-label="可恢复工作流" :aria-busy="state.pending">
    <div class="row">
      <strong>可恢复工作流</strong>
      <button type="button" class="ghost" :disabled="state.pending"
        :aria-pressed="state.replay" @click="toggleWorkflowReplay(state,replay)">
        {{state.replay ? '返回工作流' : '查看模拟回放'}}
      </button>
    </div>
    <p>预演后暂停，30 分钟内可继续。刷新后请在同一标签页、地址和端口重新导入相同内容。换端口或清理浏览器数据会丢失入口。</p>
    <template v-if="state.replay">
      <b>模拟数据，本次未联网</b>
      <ol><li v-for="event in replay.events" :key="event.version">{{states[event.state]}}</li></ol>
      <p>示例中仅确认一项，副本仍有错误。真实业务未验证。</p>
    </template>
    <template v-else-if="!state.id">
      <label class="option">
        <input type="checkbox" v-model="state.consent" :disabled="disabled || state.pending"/>
        仅本次允许 DeepSeek 只读取证（最多 3 次请求，可能计费）
      </label>
      <p>默认仅本机预演。取证仅发送错误类别、位置类别、约束与规则事实码，不发送原值或完整接口定义。</p>
      <button type="button" class="primary" :disabled="disabled || state.pending" @click="submit('start')">
        {{state.pending ? '正在启动…' : '启动工作流'}}
      </button>
    </template>
    <template v-else>
      <div class="row">
        <b role="status">{{states[status] || '正在读取状态'}}{{state.row?.phase === 'finalizing' ? ' · 正在复核副本' : ''}}</b>
        <button type="button" class="ghost" :disabled="state.pending || state.polling" @click="refresh(state)">刷新状态</button>
      </div>
      <p v-if="state.row && !terminal(status)">截止 {{new Date(state.row.expires_at*1000).toLocaleTimeString()}}</p>
      <template v-if="status === 'awaiting_confirmation'">
        <p v-if="state.row.review.evidence">取证已结束 · 模型请求 {{state.row.review.evidence.model_requests}} 次 · 工具 {{state.row.review.evidence.tool_calls}} 次</p>
        <p v-for="step in state.row.review.evidence?.steps" :key="step.name + step.error_index">
          第 {{step.error_index}} 项 · {{tools[step.name]}} · {{findings[step.status]}}
        </p>
        <p v-if="!state.bound">请先还原原始请求、接口定义和草稿，再核对输入。重新绑定不会调用模型或重复预演。</p>
        <button v-if="!state.bound" type="button" class="ghost" :disabled="state.pending || disabled"
          @click="submit('rebind')">核对并重新绑定</button>
        <template v-else>
          <p>整组预演 · {{checkLabels(check).map(pair => pair.join(' ')).join(' · ')}}</p>
          <p>副本导出会使用当前导入的地址和已过滤的请求头，请重新核对。</p>
          <label class="choice" v-for="item in steps" :key="item.error_index">
            <input type="checkbox" v-model="state.selected" :value="item.error_index"
              :disabled="state.pending || !item.editable"/>
            确认修改 {{suggestions[item.error_index-1]?.target.join('.')}} ·
            {{operationNames[item.recommended]}} → <code>{{JSON.stringify(candidate(item))}}</code>
          </label>
          <p class="warn" v-if="state.selected.length !== steps.length">只提交勾选项。整组预演结论不适用于子集，生成副本时会重新检查。</p>
          <button class="primary" type="button" :disabled="disabled || state.pending || !state.selected.length"
            @click="submit('resume')">确认所选并生成副本</button>
        </template>
      </template>
      <button v-if="status === 'awaiting_confirmation' || state.row?.phase === 'preparing'"
        type="button" class="ghost" :disabled="state.pending" @click="submit('cancel')">取消工作流</button>
      <template v-if="status === 'completed'">
        <p class="checks" :class="{warn:state.row.checks?.static !== 'passed' || state.row.checks?.demo === '422'}">
          {{outcome(state.row)}}
        </p>
        <RepairCopy v-if="state.copy" :result="state.copy" :preview="preview" @discard="state.copy = null"/>
        <p v-else>仅保留完成回执，副本只在首次确认成功时下发。</p>
      </template>
      <p class="warn" v-if="status === 'failed'">{{messages[state.row.reason] || reasons[state.row.reason] || '请检查输入后重开任务。'}}</p>
      <button v-if="terminal(status) || (!state.row && state.error)" type="button"
        :disabled="state.pending" class="ghost" @click="forget">清除本页编号并返回</button>
    </template>
    <p v-if="state.error" class="warn" role="alert">{{state.error}}</p>
  </section>
</template>

<style scoped>
.workflow{margin:16px 0;border:1px solid #a9cacc;border-radius:12px;background:#fff;padding:16px;font-size:14px;overflow-wrap:anywhere}
.workflow .row{justify-content:space-between;flex-wrap:wrap;gap:8px}
.workflow p{margin:9px 0;line-height:1.6}
.workflow button{margin:4px 6px 4px 0}
.choice{display:block;margin:8px 0;padding:9px;background:#eef7f6;border-radius:8px}
.checks{padding:10px;border-left:3px solid currentColor;font-weight:600}
.warn{color:#8c3816}
</style>
