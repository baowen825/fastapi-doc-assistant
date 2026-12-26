import {validPreview} from './repairPreview.js'

const slot = 'repair.workflow.run_id'
const validId = id => typeof id === 'string' && /^[0-9a-f]{40}$/.test(id)
export const states = {
  running:'执行中', awaiting_confirmation:'等待逐项确认', completed:'工作流已完成',
  cancelled:'已取消', expired:'已过期', failed:'已停止',
}
export const terminal = status => ['completed','cancelled','expired','failed'].includes(status)

export function workflowState() {
  return {id:null, row:null, epoch:0, pending:false, polling:false, consent:false,
    bound:false, selected:[], attempt:null, copy:null, error:'', replay:false}
}

// No request, credentials, confirmation or result is serialized by the browser.
export function remember(id, storage) {
  try {
    const target = storage ?? globalThis.sessionStorage
    if (id === null) target.removeItem(slot)
    else if (validId(id)) target.setItem(slot, id)
  } catch { /* Browser storage may be disabled. */ }
}

export function savedRun(storage) {
  try {
    const id = (storage ?? globalThis.sessionStorage).getItem(slot)
    return validId(id) ? id : null
  } catch { return null }
}

export function invalidateWorkflow(state) {
  const {id,row,epoch} = state
  Object.assign(state, workflowState(), {id,row,epoch:epoch+1})
}

export function acceptStatus(state, row) {
  if (!validId(row?.run_id) || (state.id && state.id !== row.run_id) ||
      !Object.hasOwn(states,row.workflow_status) || !Number.isSafeInteger(row.version) ||
      row.version < 1 || (state.row && row.version < state.row.version)) return false
  if (state.row && (terminal(state.row.workflow_status) || row.version === state.row.version) &&
      row.workflow_status !== state.row.workflow_status) return false
  if (row.workflow_status === 'awaiting_confirmation') {
    const preview = row.review?.preview
    if (preview?.status !== 'review' || !validPreview(preview, preview.review?.items?.length) ||
        !/^[a-f0-9]{64}$/.test(row.revision)) return false
  }
  const {copy_result, ...summary} = row
  state.id = row.run_id
  state.row = summary
  if (terminal(row.workflow_status)) {
    state.bound = false
    state.selected = []
    state.attempt = null
    state.consent = false
  }
  return true
}

export function outcome(row) {
  if (row?.workflow_status !== 'completed') return ''
  const checks = row.checks
  if (!checks) return '未取到副本校验结果。真实业务未验证。'
  const details = checks.demo === 'not_run' ? '内置订单未复测' : '内置订单 HTTP ' + checks.demo
  const result = checks.static === 'passed' && checks.demo !== '422'
    ? '副本静态检查通过' : '副本校验未通过或不完整，仍有项目需核对'
  return result + ' · ' + details + ' · 已选 ' + checks.selected + '/' + checks.total + ' · 真实业务未验证'
}

export async function transport(path, payload) {
  const response = await fetch('/ask/repair/workflows/' + path, {
    method:payload ? 'POST' : 'GET', cache:'no-store', credentials:'same-origin',
    headers:{'X-Assistant-UI':'1', ...(payload ? {'Content-Type':'application/json'} : {})},
    body:payload ? JSON.stringify(payload) : undefined,
  })
  if (!response.ok) throw Object.assign(new Error('workflow'), {status:response.status})
  return response.json()
}

const errors = {
  403:'当前地址未启用工作流，请检查本机访问设置。',
  404:'记录不存在或会话已失效，请清除本页编号。',
  409:'状态或输入已变化。请核对原样并重新绑定，不会自动重试。',
  410:'任务已过期，请重新开始。',
  422:'请核对脱敏输入和逐项确认。',
  429:'本机工作流繁忙，请稍后再试。',
  503:'服务暂不可用，请先刷新状态。',
}

export async function refresh(state, send=transport) {
  if (!state.id || state.pending || state.polling || state.replay) return
  const epoch = state.epoch
  state.polling = true
  try {
    const row = await send(state.id)
    if (state.epoch === epoch && acceptStatus(state,row)) state.error = ''
  } catch (err) {
    if (state.epoch === epoch) state.error = errors[err.status] || '状态读取失败，请手动刷新。'
  } finally {
    if (state.epoch === epoch) state.polling = false
  }
}

export async function act(state, action, getInput, send=transport, storage) {
  if (state.pending || state.replay) return
  const {id,row,consent} = state
  if (action === 'start' ? id : !row || terminal(row.workflow_status)) return
  if (action === 'resume' && (!state.bound || !state.selected.length ||
      row.workflow_status !== 'awaiting_confirmation')) return
  const epoch = ++state.epoch
  Object.assign(state, {pending:true,polling:false,consent:false,copy:null,error:''})
  try {
    const payload = action === 'start' ? {confirm_evidence_cloud:consent} : {expected_version:row.version}
    if (action !== 'cancel') payload.input = getInput()
    if (action === 'rebind' || action === 'resume') payload.expected_revision = row.revision
    if (action === 'resume') {
      payload.approvals = [...state.selected].sort((a,b) => a-b).map(error_index => ({error_index, confirmed:true}))
    }
    if (action !== 'rebind') {
      const tag = JSON.stringify([action,row?.version,payload.approvals,consent])
      if (state.attempt?.tag !== tag) {
        const bytes = crypto.getRandomValues(new Uint8Array(16))
        state.attempt = {tag, key:Array.from(bytes,b => b.toString(16).padStart(2,'0')).join('')}
      }
      payload.idempotency_key = state.attempt.key
    }
    const response = await send(action === 'start' ? '' : id+'/'+action, payload)
    if (state.epoch !== epoch || !acceptStatus(state,response)) return
    state.attempt = null
    if (action === 'start') remember(state.id,storage)
    if (action === 'rebind' || action === 'start') state.bound = !terminal(response.workflow_status)
    if (action === 'resume' && response.workflow_status === 'completed' &&
        response.copy_result?.copy && Array.isArray(response.copy_result.changes)) {
      state.copy = response.copy_result
    }
  } catch (err) {
    if (state.epoch !== epoch) return
    if (err.status === 409 || err.status === 410) {
      invalidateWorkflow(state)
      const current = state.epoch
      await refresh(state, send)
      if (current !== state.epoch) return
    }
    state.error = errors[err.status] || '请求未完成，请核对输入并查询状态。'
  } finally {
    if (state.epoch === epoch) state.pending = false
  }
}

export function validWorkflowReplay(data) {
  const exact = (value,keys) => value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === keys.length && keys.every(k => Object.hasOwn(value,k))
  const sequence = ['running','awaiting_confirmation','running','completed']
  return !!(exact(data,['v','mock','events']) && data.v === '2.5.5' && data.mock === true &&
    Array.isArray(data.events) && data.events.length === sequence.length &&
    data.events.every((item,i) => exact(item,['state','version']) &&
      item.state === sequence[i] && item.version === i+1))
}

export function toggleWorkflowReplay(state, example) {
  const open = !state.replay
  invalidateWorkflow(state)
  if (!open) return
  if (validWorkflowReplay(example)) state.replay = true
  else state.error = '回放格式异常。'
}
