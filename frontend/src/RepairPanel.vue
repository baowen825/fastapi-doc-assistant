<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api, parseJSON } from './api.js'
import Icon from './Icon.vue'
import FieldLookup from './FieldLookup.vue'
import ToolsPanel from './ToolsPanel.vue'
import RepairCopy from './RepairCopy.vue'
import PreviewPanel from './PreviewPanel.vue'
import WorkflowPanel from './WorkflowPanel.vue'
import LocalDiagnosisCard from './LocalDiagnosisCard.vue'
import { fromImport } from './localDiagnosis.js'
import example from './previewReplay.json'
import { clearPreview, previewPayload, previewState, runPreview, togglePreviewReplay } from './repairPreview.js'

const props = defineProps({ preview: Object, fixture: Object, active: Boolean })
const emit = defineEmits(['add-request'])
const card = ref(null)
const advancedOpen = ref(false)
const advanced = ref(null)
const toolsBusy = ref(false)
const trial = reactive(previewState())
const model = ref(false)
const spec = ref('')
const result = ref(null)
const resultRevision = ref(0)
const original = ref(null)
const edits = ref([])
const copy = ref(null)
const summary = ref(null)
const output = ref(null)

async function reveal(element) {
  await nextTick()
  element.value?.scrollIntoView({ block:'nearest' })
}
const copyError = ref('')
const copyPending = ref(false)
const failure = ref('')
const pending = ref(false)
const busy = computed(() => pending.value || trial.pending || copyPending.value || toolsBusy.value)
defineExpose({diagnose:() => suggest(true), busy})
const modes = { local:'本地规则', model:'DeepSeek 选择 · 格式已校验', fallback:'本地回退' }
const actions = { ask_user:'需补充', confirm_candidate:'待确认', check_request:'请核对' }
const states = { absent:'未提供', unknown:'无法定位', hidden:'已隐藏', compound:'对象或数组' }
const labels = { type:'类型', minimum:'最小值', maximum:'最大值', minLength:'最短长度',
  maxLength:'最长长度', minItems:'最少项数', maxItems:'最多项数', exclusiveMinimum:'大于', exclusiveMaximum:'小于' }

function clearResult() {
  card.value = null
  advancedOpen.value = false
  original.value = null
  result.value = null
  failure.value = ''
}
watch([() => props.preview, spec, model], () => {
  resultRevision.value++
  discard()
  clearResult()
}, {flush:'sync'})
watch(() => props.active, discard, {flush:'sync'})
watch(() => props.active, () => {
  model.value = false
  clearResult()
}, {flush:'sync'})
onBeforeUnmount(discard)

function nextAction(action) {
  if (action === 'add_request') emit('add-request')
  if (action === 'advanced') {
    advancedOpen.value = true
    reveal(advanced)
  }
}

async function suggest(localOnly = false) {
  if (busy.value || !props.active) return
  pending.value = true
  if (localOnly) {
    model.value = false
    await nextTick()
    if (!props.active) {
      pending.value = false
      return
    }
  }
  resultRevision.value++
  discard()
  clearResult()
  const current = trial.revision
  try {
    const { request, method, path, errors, sample } = props.preview
    const document = sample ? props.fixture.document :
      (request && spec.value.trim() ? parseJSON(spec.value, 'OpenAPI 定义') : undefined)
    // No headers, host, raw curl or original error values. Omitted fields stay unknown.
    const source = { method, path, query:request?.query, body:request?.body, detail:errors.detail, document }
    const data = await api('repair', { ...source, use_model:localOnly ? false : model.value })
    if (current === trial.revision && props.active) {
      original.value = source
      edits.value = data.suggestions.map(editorFor)
      result.value = data
      if (localOnly) card.value = fromImport(data, {
        hasRequest:!!request, hasDocument:!!document, redacted:!!props.preview.redacted,
      })
      else advancedOpen.value = true
      await reveal(localOnly ? summary : advanced)
    }
  } catch (err) {
    if (current === trial.revision) failure.value = err.message
  } finally {
    pending.value = false
  }
}

function lookup(consent) {
  return api('repair/tool', { original: original.value, ...consent })
}

function selectTools(payload) {
  return api('repair/tools', payload)
}

function editorFor(item, _, all) {
  const key = JSON.stringify(item.target)
  const editable = ['found','absent'].includes(item.state) && item.action !== 'check_request' &&
    item.target.length > 1 && all.filter(s => JSON.stringify(s.target) === key).length === 1
  return {
    editable, text:item.candidate ?? '', confirmed:false, dirty:false,
    format:item.target[0] === 'body' &&
      (['integer','number','boolean'].includes(item.constraints.type) || item.type === 'int_parsing') ? 'literal' : 'text',
  }
}

function clearCopy() {
  copy.value = null
  copyError.value = ''
}

function invalidate() {
  clearCopy()
  clearPreview(trial)
}

function clearApprovals() {
  clearCopy()
  edits.value.forEach(entry => entry.confirmed = false)
}

function discard() {
  clearApprovals()
  clearPreview(trial)
}

function changed(entry) {
  entry.dirty = true
  entry.confirmed = false
  invalidate()
}

function rehearse() {
  if (!props.active || !original.value || trial.pending || copyPending.value || toolsBusy.value) return
  clearApprovals()
  return runPreview(trial, api, original.value, edits.value, props.preview.sample, parseValue)
}

function workflowInput() {
  return previewPayload(original.value, edits.value, props.preview.sample, parseValue)
}

function showExample() {
  clearApprovals()
  togglePreviewReplay(trial, example)
}

function adopt(rows) {
  for (const { error_index } of rows) {
    const i = error_index - 1
    edits.value[i] = editorFor(result.value.suggestions[i], i, result.value.suggestions)
  }
  discard()
}

function parseValue(entry) {
  if (entry.format === 'text') return entry.text
  const value = parseJSON(entry.text, '新值')
  if (typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value) &&
       (!Number.isInteger(value) || Number.isSafeInteger(value)))) return value
  throw new Error('请提供有效的 JSON 数字、true 或 false。')
}

async function verify() {
  if (trial.pending || copyPending.value || !edits.value.some(entry => entry.confirmed)) return
  const current = trial.revision
  copyPending.value = true
  copyError.value = ''
  copy.value = null
  try {
    const changes = []
    edits.value.forEach((entry,index) => {
      if (!entry.editable || !entry.confirmed) return
      const { target, state, old } = result.value.suggestions[index]
      changes.push({ target, state, old:old ?? null, value:parseValue(entry), confirmed:true })
    })
    const data = await api('repair/copy', { original:original.value, changes, demo:props.preview.sample })
    if (current === trial.revision && props.active && data?.copy && Array.isArray(data.changes)) {
      copy.value = data
      await reveal(output)
    }
  } catch (err) {
    if (current === trial.revision) copyError.value = err.message
  } finally {
    copyPending.value = false
  }
}
</script>

<template>
  <section class="repairPanel">
    <div class="row">
      <h3>修复建议</h3>
      <small v-if="preview.request">{{preview.sample ? '已附订单接口定义' : spec.trim() ? '已填写接口定义' : '仅按报错与样本判断'}}</small>
    </div>
    <p class="note" v-if="!preview.request">仅按报错位置和类型分析。补充原始 curl 后才能修改副本。</p>
    <details v-else-if="!preview.sample">
      <summary>附上 OpenAPI 定义（选填）</summary>
      <p>自定义路径参数需要接口定义才能定位。请移除真实地址、密钥和隐私信息。</p>
      <textarea v-model="spec" aria-label="修复建议的 OpenAPI 定义" rows="4" maxlength="1000000"
        spellcheck="false" placeholder="粘贴脱敏后的 openapi.json"></textarea>
    </details>
    <p v-if="preview.request" class="note">将脱敏样本和选填的接口定义交给本机后端，不发送请求头，不访问目标网址。</p>
    <div class="row controls" v-if="!card || advancedOpen">
      <label class="option"><input type="checkbox" v-model="model" :disabled="busy"/>DeepSeek 辅助选择</label>
      <button class="primary" type="button" :disabled="busy" @click="suggest()">
        <Icon name="scan"/>{{ pending ? '整理建议中…' : '生成修复建议' }}
      </button>
    </div>
    <p class="note caution" v-if="model">将把错误类别、位置类别、约束摘要和可选操作发给 DeepSeek，可能计费。不会发送字段原值、候选值或整份接口定义。</p>
    <p v-if="failure" role="alert" class="error">{{failure}}</p>
    <div v-if="card" ref="summary">
      <LocalDiagnosisCard :report="card" @action="nextAction"/>
    </div>
    <div v-if="advancedOpen" class="repairResult" ref="advanced">
      <div class="row"><b>{{ modes[result.mode] }}</b><code v-if="result.endpoint">{{result.endpoint}}</code></div>
      <p v-if="result.warning" class="caution">{{result.warning}}</p>
      <article v-for="(item,index) in result.suggestions" :key="index">
        <div class="row">
          <strong>{{item.target.join('.')}}</strong>
          <span class="label">{{actions[item.action]}}</span>
        </div>
        <div class="values">
          <span>原值 <code>{{ item.state === 'found' ? JSON.stringify(item.old) : states[item.state] }}</code></span>
          <template v-if="Object.hasOwn(item,'candidate')">
            <Icon name="arrow"/><span>候选值 <code>{{JSON.stringify(item.candidate)}}</code></span>
          </template>
        </div>
        <p class="instruction">{{item.instruction}}</p>
        <p><a v-if="item.rule_url" :href="item.rule_url" rel="noopener" target="_blank">{{item.type}} <Icon name="link"/></a>
          <code v-else>{{item.type}}</code> · {{item.reason}}</p>
        <div class="bounds" v-if="Object.keys(item.constraints).length">
          <span v-for="(value,key) in item.constraints" :key="key">{{labels[key] || key}} {{value}}</span>
        </div>
        <div v-if="edits[index].editable" class="changeEditor">
          <div class="row">
            <label :for="'edit-'+index">新值</label>
            <input :id="'edit-'+index" :aria-label="'新值 '+item.target.join('.')" type="text" maxlength="4000"
              autocomplete="off" placeholder="填写脱敏后的值" :disabled="copyPending"
              v-model="edits[index].text" @input="changed(edits[index])"/>
            <select v-if="item.target[0]==='body'" :aria-label="'值类型 '+item.target.join('.')"
              v-model="edits[index].format" :disabled="copyPending" @change="changed(edits[index])">
              <option value="text">文本</option>
              <option value="literal">数字 / 布尔</option>
            </select>
          </div>
          <label class="option">
            <input type="checkbox" v-model="edits[index].confirmed" :aria-label="'确认修改 '+item.target.join('.')"
              :disabled="copyPending || !edits[index].text.trim()" @change="invalidate"/>
            确认修改 {{item.target.join('.')}}
          </label>
        </div>
        <small v-else>请先核对原请求，此项无法直接修改。</small>
      </article>
      <PreviewPanel v-if="active && result.mode === 'local'" :suggestions="result.suggestions"
        :state="trial" :disabled="pending || copyPending || toolsBusy"
        @run="rehearse" @replay="showExample" @adopt="adopt"/>
      <WorkflowPanel v-if="active && preview.request && result.mode === 'local'" :key="'workflow-'+resultRevision"
        :preview="preview" :suggestions="result.suggestions" :get-input="workflowInput"
        :revision="trial.revision" :disabled="pending || copyPending || trial.pending || toolsBusy"/>
      <ToolsPanel v-if="active && result.mode === 'local'" :key="resultRevision" :items="result.suggestions"
        :run="selectTools" :original="original" :disabled="pending || copyPending" @busy="toolsBusy = $event"/>
      <FieldLookup v-if="result.mode === 'local'" :items="result.suggestions"
        :run="lookup" :disabled="pending || copyPending || toolsBusy"/>
      <p v-if="result.skipped.length">未检查 {{result.skipped.join('、')}}</p>
      <template v-if="edits.some(entry => entry.editable)">
        <div class="row controls">
          <small>仅修改勾选项 · 保留原请求</small>
          <button type="button" class="primary" @click="verify"
            :disabled="trial.pending || copyPending || !edits.some(entry => entry.confirmed)">
            {{copyPending ? '验证中…' : '生成副本并验证'}}
          </button>
        </div>
        <p v-if="copyError" role="alert" class="error">{{copyError}}</p>
        <div v-if="copy && active" ref="output">
          <RepairCopy :result="copy" :preview="preview" @discard="discard"/>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.repairPanel{margin:14px 0;background:#f6fbf8;border:1px solid #cde3d8;border-radius:10px;padding:15px}
.repairPanel .row,.values,.bounds{flex-wrap:wrap;gap:7px}
.option,.controls{margin:0}
.controls{padding-top:12px}
.primary{padding:8px 13px;min-height:37px}
.repairPanel p,details{font-size:13px;color:var(--muted);margin-top:7px}
.repairPanel .caution,.repairPanel .error{color:#852f19}
.repairResult{margin-top:12px}
.repairResult>.row{font-size:13px;color:var(--teal)}
article{padding-top:12px;margin-top:12px;border-top:1px solid #cde3d8}
.values,.bounds{display:flex;align-items:center;font-size:13px;margin-top:9px;color:var(--muted)}
.values code{font-weight:bold;font-size:14px;color:var(--red)}
.values span:last-child:not(:first-child) code{color:var(--teal)}
.repairPanel .instruction{font-size:14px;color:var(--ink);line-height:1.65}
.bounds span{padding:2px 7px;border-radius:5px;background:#e7f1eb}
.repairPanel .icon{width:15px;height:15px}
.changeEditor{margin-top:12px;font-size:13px}
.changeEditor .option{margin-top:10px;cursor:pointer;color:var(--ink)}
.changeEditor input[type=text]{flex:1 1 105px;width:100%}
.changeEditor input[type=checkbox]{flex-shrink:0}
.changeEditor select{font-size:13px;padding-inline:5px}
.repairPanel{overflow-wrap:anywhere}
</style>
