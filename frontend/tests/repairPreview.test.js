import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { checkLabels, clearPreview, previewAlternatives, previewPayload, previewState,
  runPreview, togglePreviewReplay, validPreview, validPreviewReplay } from '../src/repairPreview.js'

const read = name => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const example = JSON.parse(read('previewReplay.json'))
const detail = [{loc:['body','code'], type:'string_type'}]
const input = {detail, body:{code:123}, query:{}, path:'/test', method:'POST'}
const edits = [{dirty:true, text:'ab', confirmed:true, target:'CANARY'}]
const parse = entry => entry.text
const invalid = {static:'invalid', demo:'not_run', issues:1}
const passed = {static:'passed', demo:'not_run', issues:0}
const step = (op,new_codes=[]) => ({error_index:1, op, new_codes})
const item = {error_index:1, editable:true, allowed_ops:['stringify_number','ask_user','check_request'],
  recommended:'stringify_number'}
const result = {
  status:'review', stop_reason:'passed',
  rounds:[{n:1, check:invalid, steps:[step('user_draft',['minLength'])]},
          {n:2, check:passed, steps:[step('stringify_number')]}],
  review:{baseline:invalid, recommended_round:2, items:[item]},
  usage:{baseline_checks:1, preview_checks:2, selector_calls:0},
}

test('preview sends only original whitelisted fields and dirty drafts, never confirmation', () => {
  const original = {...input, detail:[{...detail[0], msg:'CANARY', input:'CANARY'}], host:'CANARY',
    headers:{secret:'CANARY'}, use_model:true, confirm_cloud:true, confirmed:true, allow_history:true}
  assert.deepEqual(previewPayload(original, edits, true, parse), {original:input, demo:true,
    drafts:[{error_index:1, value:'ab'}]})
  const clean = previewPayload({detail, query:undefined, body:null}, [{dirty:false}], 'true',
    () => assert.fail('untouched machine candidate read as draft'))
  assert.deepEqual(clean, {original:{detail, body:null}, demo:false, drafts:[]})
  assert.deepEqual(previewPayload({detail}, [], false, parse).original, {detail})
})

test('a successful preview only submits to preview and cannot generate a copy', async () => {
  const state = previewState(), calls = []
  await runPreview(state, async (route,payload) => {
    calls.push(route)
    assert.equal(payload.drafts[0].error_index, 1)
    return result
  }, input, edits, false, parse)
  assert.deepEqual(calls, ['repair/preview'])
  assert.equal(state.result, result)
  assert.equal(state.pending, false)
  assert.equal(Object.hasOwn(state,'copy'), false)
  const panel = read('PreviewPanel.vue')
  assert.doesNotMatch(panel, /repair\/copy|confirm_cloud|DeepSeek|RepairCopy|fetch\(/)
  const parent = read('RepairPanel.vue')
  assert.match(parent, /confirmed:false/)
  assert.match(parent, /!entry\.editable \|\| !entry\.confirmed/)
  assert.match(parent, /current === trial.revision && props.active && data\?\.copy/)
  assert.match(parent, /v-if="copy && active"/)
  assert.match(parent, /props\.active, discard/)
  assert.match(parent, /props\.preview, spec, model/)
  assert.match(parent, /@change="invalidate"/)
  assert.doesNotMatch(read('PluginInbox.vue'), /repair\/preview|PreviewPanel/)
})

test('invalidating a preview keeps the tools panel mounted on the same suggestion revision', () => {
  const parent = read('RepairPanel.vue')
  const key = parent.match(/<ToolsPanel\b[^>]*:key="([^"]+)"/)?.[1]
  const invalidate = parent.match(/function invalidate\(\) \{([^}]*)\}/)?.[1]
  assert.deepEqual([key, invalidate?.includes('resultRevision')], ['resultRevision', false])
})

test('revision invalidation drops stale successes and failures, without clearing new pending state', async () => {
  for (const error of [false,true]) {
    const state = previewState()
    let finish, next
    const old = runPreview(state, () => new Promise((resolve,reject) => {
      finish = () => error ? reject(new Error('CANARY')) : resolve(result)
    }), input, edits, false, parse)
    const current = state.revision
    await runPreview(state, () => assert.fail('duplicate send'), input, edits, false, parse)
    assert.equal(state.revision, current)
    clearPreview(state)
    const latest = runPreview(state, () => new Promise(resolve => { next = resolve }), input, edits, false, parse)
    assert.ok(state.revision > current)
    finish()
    await old
    assert.equal(state.pending, true)
    assert.equal(state.error, '')
    assert.equal(state.result, null)
    next(result)
    await latest
    assert.equal(state.result, result)
    clearPreview(state)
    assert.deepEqual(state, {...previewState(), revision:state.revision})
  }
})

test('only an editable failed draft with server-permitted replacement can be adopted', () => {
  const candidates = [{candidate:'123'}]
  assert.equal(validPreview(result, 1), true)
  assert.deepEqual(previewAlternatives(result, candidates), [item])
  assert.deepEqual(previewAlternatives(result, [{}]), [])
  for (const fields of [{editable:false},{allowed_ops:['ask_user']},{recommended:null}]) {
    const changed = structuredClone(result)
    Object.assign(changed.review.items[0], fields)
    assert.equal(validPreview(changed, 1), false)
    assert.deepEqual(previewAlternatives(changed, candidates), [])
  }
  const first = structuredClone(result)
  first.rounds[0].steps[0] = step('stringify_number')
  assert.deepEqual(previewAlternatives(first, candidates), [])
})

test('rejects extra keys, unsafe steps, unknown outcomes and unapproved calls', async () => {
  for (const modify of [
    r => { r.copy = {} }, r => { r.rounds[0].steps[0].value = 'CANARY' },
    r => { r.review.items[0].allowed_ops.push('user_draft') },
    r => { r.rounds[1].steps[0].op = 'use_same_name_query' },
    r => { r.rounds[1].steps[0].new_codes.push('CANARY') },
    r => { r.usage.selector_calls = 1 }, r => { r.status = 'fixed' },
    r => { r.stop_reason = 'CANARY' }, r => { r.review.recommended_round = 1 },
    r => { r.rounds[1].check.demo = '201' }, r => { r.rounds.push(r.rounds[0]) },
  ]) {
    const bad = structuredClone(result)
    modify(bad)
    assert.equal(validPreview(bad, 1), false)
    const state = previewState()
    await runPreview(state, async () => bad, input, edits, false, parse)
    assert.equal(state.result, null)
    assert.ok(state.error && !state.error.includes('CANARY'))
  }
})

test('mock playback validates exact two-step structure, makes zero requests and clears prior data', () => {
  const original = globalThis.fetch
  let calls = 0
  globalThis.fetch = () => { calls++; throw new Error('network') }
  try {
    const state = {...previewState(), result}
    assert.ok(validPreviewReplay(example))
    togglePreviewReplay(state, example)
    assert.equal(state.result, null)
    assert.equal(state.replay, true)
    togglePreviewReplay(state, example)
    assert.equal(state.replay, false)
    for (const key of ['call_id','value','candidate','target','field','url','project','note','confirmed','copy']) {
      const bad = structuredClone(example)
      bad.rounds[0][key] = 'CANARY'
      assert.equal(validPreviewReplay(bad), false)
      togglePreviewReplay(state, bad)
      assert.ok(!state.replay && state.error)
    }
    assert.equal(validPreviewReplay({...example, extra:true}), false)
    assert.equal(validPreviewReplay({...example, rounds:[...example.rounds].reverse()}), false)
    assert.equal(validPreviewReplay({...example, stop:'fixed'}), false)
    assert.match(read('PreviewPanel.vue'), /模拟数据，本次未联网/)
    assert.match(read('PreviewPanel.vue'), /“ab”[\s\S]*123[\s\S]*“123”/)
    assert.equal(calls, 0)
  } finally {
    globalThis.fetch = original
  }
})

test('static check, sandbox replay and unverified business result remain separate', () => {
  assert.deepEqual(checkLabels(null), [['静态检查','未运行'],['内置订单复测','未运行'],['真实业务','未验证']])
  assert.deepEqual(checkLabels({...passed,demo:'200'}), [
    ['静态检查','通过'],['内置订单复测','HTTP 200'],['真实业务','未验证']])
  assert.deepEqual(checkLabels({...invalid,demo:'422'}), [
    ['静态检查','未通过'],['内置订单复测','HTTP 422'],['真实业务','未验证']])
  assert.equal(checkLabels({static:'partial',demo:'not_run'})[0][1], '部分检查')
  assert.match(read('PreviewPanel.vue'), /checkLabels\(row.check\)/)
})
