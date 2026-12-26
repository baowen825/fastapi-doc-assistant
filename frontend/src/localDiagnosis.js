import { isPrivateKey } from './curlImport.js'

// Keep the rule codes aligned with retrieval.RULE_TEXT and tool_protocol.ANCHORS.
export const rules = Object.freeze({
  missing:'缺少必填项', string_type:'需要字符串', int_type:'需要整数',
  int_parsing:'无法解析为整数', float_parsing:'无法解析为浮点数',
  bool_parsing:'无法解析为布尔值', list_type:'需要列表',
  greater_than_equal:'低于允许下限', less_than_equal:'高于允许上限',
  string_too_short:'字符串过短', extra_forbidden:'存在额外字段', literal_error:'不在允许的取值中',
})
const documents = new Map([
  ['https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model','body_required'],
  ['https://fastapi.tiangolo.com/tutorial/query-params/#required-query-parameters','query_required'],
])
const list = value => Array.isArray(value) ? value : []
const rule = code => typeof code === 'string' && Object.hasOwn(rules,code) ? code : 'unknown'

function limits(raw) {
  const safe = {}
  if (['integer','string','number','boolean','object','array','null'].includes(raw?.type)) safe.type = raw.type
  for (const name of ['minimum','maximum','exclusiveMinimum','exclusiveMaximum']) {
    const value = raw?.[name]
    if (Number.isFinite(value) && Math.abs(value) <= 1e15) safe[name] = value
  }
  for (const name of ['minLength','maxLength','minItems','maxItems']) {
    const value = raw?.[name]
    if (Number.isInteger(value) && value >= 0 && value <= 1e15) safe[name] = value
  }
  return safe
}

function project(row, index, paste, notices) {
  const loc = list(paste ? row?.loc : row?.target)
  const area = ['path','query','body'].includes(loc[0]) ? loc[0] : 'unknown'
  const typeCode = rule(row?.type)
  const sensitive = loc.slice(1).some(key => typeof key === 'string' && isPrivateKey(key))
    || (!paste && row?.state === 'hidden')
  if (sensitive) notices.add('sensitive')
  if (paste) return {index,area,typeCode,state:'unknown',limits:{},
    action:!sensitive && typeCode === 'missing' ? 'ask_user' : 'check_request',candidateKind:'none'}

  const state = sensitive ? 'hidden' :
    ['found','absent','compound'].includes(row?.state) ? row.state : 'unknown'
  let action = !sensitive && row?.action === 'ask_user' ? 'ask_user' : 'check_request'
  let candidateKind = 'none'
  if (state === 'found' && row.action === 'confirm_candidate') {
    if (area === 'path' && typeCode === 'int_parsing') candidateKind = 'same_name_query'
    if (area === 'body' && typeCode === 'string_type') candidateKind = 'converted'
    if (candidateKind !== 'none') action = 'confirm_candidate'
  }
  return {index,area,typeCode,state,limits:sensitive ? {} : limits(row?.constraints),action,candidateKind}
}

function card(source, data, notices, next) {
  const paste = source === 'paste'
  const rows = list(paste ? data?.diagnostics : data?.suggestions)
  const items = rows.map((row,i) => project(row,i+1,paste,notices))
  const facts = new Map()
  if (paste) {
    for (const entry of list(data?.sources)) {
      if (entry?.source_type === 'error_rule') {
        const code = rule(entry.section)
        if (code !== 'unknown') facts.set(code,'error_rule')
      } else if (entry?.source_type === 'official_doc') {
        const code = documents.get(entry.source_url)
        if (code) facts.set(code,'official_doc')
      }
    }
  } else {
    for (const {typeCode} of items) if (typeCode !== 'unknown') facts.set(typeCode,'error_rule')
  }
  const evidence = Array.from(facts, ([code,kind]) => ({kind,code}))
  if (list(data?.skipped).length) notices.add('skipped')
  // A suggestion is never a validation receipt, even for a preloaded demo.
  return {source,items,evidence,checks:{static:'未执行',demo:'未运行',business:'未验证'},
    notices:[...notices],next}
}

export function fromImport(plan, {hasRequest=false, hasDocument=false, redacted=false} = {}) {
  const notices = new Set()
  if (redacted) notices.add('redacted')
  if (!plan) {
    notices.add('need_errors')
    return card('import',null,notices,['add_errors'])
  }
  if (!hasRequest) notices.add('need_request')
  else if (!hasDocument) notices.add('need_contract')
  return card('import',plan,notices,hasRequest ? ['advanced'] : ['add_request','advanced'])
}

export function fromPaste(data) {
  const notices = new Set()
  if (data?.route === 'clarify' || !list(data?.diagnostics).length) notices.add('need_errors')
  if (data?.incomplete_diagnostics) notices.add('incomplete')
  return card('paste',data,notices,['details','reimport'])
}

export function fromPlugin(detail) {
  return card('plugin',detail,new Set(['filtered']),['details','ask','reimport'])
}

export function sameRecord(detail, project, row) {
  return !!row && detail?.project === project && detail.diagnostic_id === row.diagnostic_id &&
    Number.isFinite(row.time) && detail.time === row.time
}
