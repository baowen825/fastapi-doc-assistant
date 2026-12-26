// Local rehearsal never submits a confirmation or retains an exportable request.
const exact = (obj, keys) => obj && typeof obj === 'object' && !Array.isArray(obj) &&
  Object.keys(obj).length === keys.length && keys.every(k => Object.hasOwn(obj, k))

export const operationNames = {
  user_draft:'本机草稿', use_same_name_query:'同名查询参数', stringify_number:'数字转字符串',
  check_request:'核对原请求', ask_user:'请补充实际值',
}
export const reasons = {
  passed:'检查通过，仍需逐项确认。', improved:'错误减少，仍有项目需要核对。',
  incomplete_sample:'请重新导入完整脱敏请求，保留实际提供的查询参数和请求体。',
  no_contract:'请附上匹配的 OpenAPI 定义。', needs_input:'缺少可用候选，请在本机填写实际值。',
  hidden:'涉及敏感字段，请在本机核对。', check_request:'无法唯一确定改动，请核对原请求。',
  route_changed:'改动后匹配的接口变化，已停止。', partial:'有约束未检查，已停止预演。',
  source_conflict:'两种检查结果不一致，请手动核对。', issue_limit:'错误超过 100 项，请缩小样本。',
  unsupported_rule:'包含无法对照的规则。', baseline_mismatch:'原样未复现所报错误，请核对样本。',
  no_new_evidence:'未发现新增错误依据，已停止。', no_alternative:'没有不同的安全候选，请手动核对。',
  no_improvement:'第二轮未能安全减少错误，请手动核对。', timeout:'预演已超时。',
  unavailable:'本机预演暂不可用。', protocol:'选择结果未通过校验。', budget:'超出本次预演预算。',
  invalid_demo:'内置订单复测返回异常。',
}
const rules = new Set(['type','required','minimum','maximum','exclusiveMinimum','exclusiveMaximum',
  'minLength','maxLength','minItems','maxItems','multipleOf','enum','const','additionalProperties'])

export function previewPayload(original, edits, demo, parseValue) {
  const input = {detail:original.detail.map(({loc,type}) => ({loc:[...loc],type}))}
  for (const key of ['method','path','query','body','document']) {
    if (original[key] !== undefined) input[key] = original[key]
  }
  const drafts = []
  edits.forEach((entry, i) => {
    if (entry.dirty) drafts.push({error_index:i+1, value:parseValue(entry)})
  })
  return {original:input, drafts, demo:demo === true}
}

export function validPreviewReplay(data) {
  const fields = ['n','op','static','new_codes','demo']
  if (!exact(data, ['version','run','rounds','stop']) || data.version !== '2.5.4' ||
      data.run !== 'mock' || data.stop !== 'await_confirmation' ||
      !Array.isArray(data.rounds) || data.rounds.length !== 2 ||
      !data.rounds.every(row => exact(row, fields) && row.demo === 'not_run' && Array.isArray(row.new_codes))) return false
  const [first, second] = data.rounds
  return first.n === 1 && first.op === 'user_draft' && first.static === 'invalid' &&
    first.new_codes.length === 1 && first.new_codes[0] === 'minLength' &&
    second.n === 2 && second.op === 'stringify_number' && second.static === 'passed' &&
    second.new_codes.length === 0
}

export function checkLabels(check) {
  const status = {passed:'通过', invalid:'未通过', partial:'部分检查'}
  return [
    ['静态检查', check ? status[check.static] : '未运行'],
    ['内置订单复测', !check || check.demo === 'not_run' ? '未运行' : 'HTTP ' + check.demo],
    ['真实业务', '未验证'],
  ]
}

function validCheck(c) {
  return exact(c,['static','demo','issues']) && ['passed','invalid','partial'].includes(c.static) &&
    ['not_run','200','422'].includes(c.demo) &&
    Number.isInteger(c.issues) && c.issues >= 0 && c.issues <= 100
}

export function validPreview(data, count) {
  if (!Number.isInteger(count) || count < 1 || count > 20 ||
      !exact(data,['status','rounds','stop_reason','review','usage']) ||
      !['review','clarify','local','fallback'].includes(data.status) ||
      typeof data.stop_reason !== 'string' || !Object.hasOwn(reasons,data.stop_reason) || !Array.isArray(data.rounds) ||
      data.rounds.length > 2 || !exact(data.review,['baseline','recommended_round','items']) ||
      !exact(data.usage,['baseline_checks','preview_checks','selector_calls'])) return false
  const {items,baseline,recommended_round:chosen} = data.review
  if (!Array.isArray(items) || (items.length && items.length !== count) ||
      (baseline !== null && !validCheck(baseline)) || data.usage.selector_calls !== 0 ||
      ![0,1].includes(data.usage.baseline_checks) || ![0,1,2].includes(data.usage.preview_checks)) return false
  const known = op => typeof op === 'string' && op !== 'user_draft' && Object.hasOwn(operationNames, op)
  const permitted = (item, op) => item?.editable && (op === 'user_draft' ||
    (['use_same_name_query','stringify_number'].includes(op) && item.allowed_ops.includes(op)))
  if (!items.every((item,i) => exact(item,['error_index','editable','allowed_ops','recommended']) &&
      item.error_index === i+1 && typeof item.editable === 'boolean' &&
      Array.isArray(item.allowed_ops) && item.allowed_ops.length > 0 && item.allowed_ops.every(known) &&
      new Set(item.allowed_ops).size === item.allowed_ops.length &&
      (item.recommended === null || permitted(item, item.recommended)))) return false
  if (!data.rounds.every((r,n) => exact(r,['n','check','steps']) && r.n === n+1 && validCheck(r.check) &&
      Array.isArray(r.steps) && r.steps.length === count &&
      r.steps.every((s,i) => exact(s,['error_index','op','new_codes']) && s.error_index === i+1 &&
        permitted(items[i], s.op) && Array.isArray(s.new_codes) && s.new_codes.every(code => rules.has(code))))) return false
  if (data.status !== 'review') return chosen === null && items.every(item => item.recommended === null)
  return baseline !== null && items.length === count && [1,2].includes(chosen) &&
    chosen === data.rounds.length && ['passed','improved'].includes(data.stop_reason) &&
    items.every((item,i) => item.recommended === data.rounds[chosen-1].steps[i].op)
}

export function previewAlternatives(data, suggestions) {
  if (data?.review.recommended_round !== 2) return []
  return data.review.items.filter((item,i) => item.editable &&
    item.allowed_ops.includes(item.recommended) && data.rounds[0].steps[i].op === 'user_draft' &&
    data.rounds[0].steps[i].new_codes.length && Object.hasOwn(suggestions[i], 'candidate'))
}

export function previewState() {
  return {revision:0, pending:false, result:null, replay:false, error:''}
}

export function clearPreview(state) {
  Object.assign(state, previewState(), {revision:state.revision+1})
}

export function togglePreviewReplay(state, example) {
  const opening = !state.replay
  clearPreview(state)
  if (!opening) return
  if (!validPreviewReplay(example)) state.error = '模拟回放格式异常。'
  else state.replay = true
}

export async function runPreview(state, send, original, edits, demo, parseValue) {
  if (state.pending) return
  clearPreview(state)
  const current = state.revision
  state.pending = true
  try {
    const data = await send('repair/preview', previewPayload(original, edits, demo, parseValue))
    if (state.revision !== current) return
    if (!validPreview(data, original.detail.length)) throw new Error('invalid preview')
    state.result = data
  } catch {
    if (state.revision === current) state.error = '预演未完成，请核对草稿格式、接口定义和脱敏请求。'
  } finally {
    if (state.revision === current) state.pending = false
  }
}
