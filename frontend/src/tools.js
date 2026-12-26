// One authorization per selection. Keep this module independent of Vue and network APIs.
const FIELD = 'read_field_constraints'
const SEARCH = 'search_validation_evidence'
const exact = (row, keys) => row && typeof row === 'object' && !Array.isArray(row)
  && Object.keys(row).length === keys.length && keys.every(key => Object.hasOwn(row, key))

export function toolsPayload(original) {
  const payload = {confirm_cloud:true}
  if (original !== undefined) {
    const detail = original.detail.map(({loc, type}) => ({loc:[...loc], type}))
    payload.original = {detail}
    // Preserve omitted query/body vs {} and null. Never copy headers, host or model flags.
    for (const key of ['method','path','query','body','document']) {
      if (original[key] !== undefined) payload.original[key] = original[key]
    }
  }
  return payload
}

export function hasToolsPanel(items) {
  return items.some(item => item.state !== 'hidden' && item.action !== 'check_request'
    && item.type !== 'json_invalid')
}

export function canPoll({hidden, failed, confirming, joining, pending}) {
  return !hidden && !failed && !confirming && !joining && !pending
}

function validSteps(tool) {
  const seen = new Set()
  return Array.isArray(tool.steps) && tool.steps.length === tool.tool_calls &&
    tool.steps.every((step, index) => {
      if (!exact(step, ['n','name','error_index','paired','status']) || step.n !== index + 1 ||
          step.paired !== true || !Number.isInteger(step.error_index) ||
          step.error_index < 1 || step.error_index > 20) return false
      const pair = step.name + '/' + step.error_index
      if (seen.has(pair)) return false
      seen.add(pair)
      return (step.name === FIELD && step.status === 'ok') ||
        (step.name === SEARCH && ['ok','degraded','empty'].includes(step.status))
    })
}

function validCompleted({route, tool}) {
  return tool?.status === 'completed' && Number.isInteger(tool.tool_calls) &&
    tool.tool_calls >= 0 && tool.tool_calls <= 2 && tool.model_requests === tool.tool_calls + 1 &&
    validSteps(tool) && (route === 'clarify' ||
      (route === 'explain' && tool.steps.some(step => step.status !== 'empty')))
}

export function validReplay(data) {
  return Boolean(exact(data, ['version','run','route','tool']) && data.version === '2.5.3' &&
    data.run === 'mock' && data.route === 'explain' &&
    exact(data.tool, ['status','model_requests','tool_calls','steps']) &&
    validCompleted(data) && data.tool.tool_calls === 2 &&
    data.tool.steps.every(step => step.error_index === 1 && step.status === 'ok') &&
    data.tool.steps[0].name === FIELD && data.tool.steps[1].name === SEARCH)
}

export function newSelection() {
  return {revision:0, consent:false, pending:false, replay:false, result:null, error:''}
}

export function resetSelection(state) {
  Object.assign(state, newSelection(), {revision:state.revision + 1})
}

export function showReplay(state, data) {
  if (state.pending) return
  const open = !state.replay
  resetSelection(state)
  if (!open) return
  if (!validReplay(data)) {
    state.error = '回放格式异常，已停止展示。'
    return
  }
  state.replay = true
  state.result = {...data, answer:'示例中路径参数要求整数。请核对路径值，同名查询参数不能代替路径值。'}
}

const reasons = {
  budget:'上下文超出预算，请减少报错数量。', timeout:'核对超时，未重试。',
  protocol:'模型结果未通过格式或范围检查。', missing_key:'未配置模型密钥。',
  service:'模型服务暂不可用。', unavailable:'本次查询暂不可用。',
}

export async function requestTools(state, run, original, onBusy = () => {}, onStale = () => {}) {
  if (!state.consent || state.pending) return
  resetSelection(state)
  const revision = state.revision
  state.pending = true
  onBusy(true)
  try {
    const data = await run(toolsPayload(original))
    if (revision !== state.revision) return
    if (data?.tool?.status === 'fallback') {
      const code = data.tool.reason
      state.error = Object.hasOwn(reasons, code) ? reasons[code] : '核对未完成。'
    } else if (data && (validCompleted(data) ||
      (data.tool?.status === 'local' && ['local','clarify'].includes(data.route) &&
        data.tool.model_requests === 0 && data.tool.tool_calls === 0 && validSteps(data.tool))) &&
      typeof data.answer === 'string' && data.answer.trim() && data.answer.length <= 2000) {
      state.result = {tool:data.tool, route:data.route, answer:data.answer}
    } else {
      state.error = '核对结果格式异常。'
    }
  } catch (error) {
    if (revision !== state.revision) return
    state.error = '未能完成只读核对，请检查本机服务或重新选择。'
    if ([403,404].includes(error?.status)) onStale(error.status)
  } finally {
    if (revision === state.revision) {
      state.pending = false
      onBusy(false)
    }
  }
}
