import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { isPrivateKey, parseCurl, parseErrors } from '../src/curlImport.js'
import { toolsPayload, newSelection, requestTools, resetSelection, validReplay,
  showReplay, canPoll, hasToolsPanel } from '../src/tools.js'

const read = name => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const replay = JSON.parse(read('toolsReplay.json'))
const result = {...replay, answer:'请核对路径值。'}
const selection = () => ({...newSelection(), consent:true})

test('plugin accepts consent only; import preserves omitted values and filters top-level input', () => {
  const original = {detail:[{loc:['body','qty'], type:'missing', input:'CANARY', msg:'CANARY'}],
    headers:{key:'CANARY'}, host:'CANARY', allow_history:true, use_model:true, query:undefined}
  assert.deepEqual(toolsPayload(), {confirm_cloud:true})
  assert.deepEqual(toolsPayload(original), {confirm_cloud:true, original:{
    detail:[{loc:['body','qty'], type:'missing'}]}})
  assert.deepEqual(toolsPayload({...original, query:{}, body:null}).original.query, {})
  assert.equal(toolsPayload({...original, body:null}).original.body, null)
})

test('no consent, no call; one click consumes permission including on failure', async () => {
  let count = 0
  const send = async payload => {
    count++
    assert.deepEqual(payload, {confirm_cloud:true})
    throw new Error('CANARY')
  }
  const state = newSelection()
  await requestTools(state, send)
  assert.equal(count, 0)
  state.consent = true
  await requestTools(state, send)
  await requestTools(state, send)
  assert.equal(count, 1)
  assert.equal(state.consent, false)
  assert.doesNotMatch(state.error, /CANARY/)
  assert.equal(state.result, null)
})

test('revision prevents a prior project, event or import from overwriting a new selection', async () => {
  const state = selection()
  const first = Promise.withResolvers(), second = Promise.withResolvers()
  const pending = requestTools(state, () => first.promise)
  resetSelection(state)
  assert.equal(state.consent, false)
  state.consent = true
  const current = requestTools(state, () => second.promise)
  first.resolve(result)
  await pending
  assert.equal(state.result, null)
  assert.equal(state.pending, true)
  second.resolve({...result,answer:'第二条'})
  await current
  assert.equal(state.result.answer, '第二条')
  assert.equal(state.pending, false)
  resetSelection(state)
  assert.equal(state.result, null)
  assert.equal(state.consent, false)
})

test('polling pauses during selection and resumes on settlement, double click does not submit', async () => {
  const state = selection()
  const pending = Promise.withResolvers()
  const polls = []
  const task = requestTools(state, () => pending.promise, undefined,
    busy => polls.push(canPoll({pending:busy})))
  assert.deepEqual(polls, [false])
  state.consent = true
  let calls = 0
  await requestTools(state, () => calls++)
  assert.equal(calls, 0)
  pending.resolve(result)
  await task
  assert.deepEqual(polls, [false,true])
  assert.equal(canPoll({hidden:true}), false)
  assert.equal(canPoll({confirming:true}), false)
})

test('a revoked session or expired row invalidates the display', async () => {
  for (const status of [403,404]) {
    const state = selection()
    let expired = false
    await requestTools(state, async () => {throw {status}}, undefined, () => {}, () => {expired=true})
    assert.equal(expired, true)
    assert.equal(state.result, null)
  }
})

test('mock trace has a closed schema and toggling it clears consent without network activity', t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => {throw Error('network')})
  const state = selection()
  assert.equal(validReplay(replay), true)
  showReplay(state, replay)
  assert.ok(state.replay && state.result)
  assert.equal(state.consent, false)
  showReplay(state, replay)
  assert.equal(state.result, null)
  assert.equal(fetch.mock.callCount(), 0)
  for (const key of ['id','call.id','tool_call_id','note','case_id','project','suggestions',
    'field','value','candidate','url','loc','diagnostic_id','answer']) {
    for (const pick of [d => d, d => d.tool, d => d.tool.steps[0]]) {
      const bad = structuredClone(replay)
      pick(bad)[key] = 'CANARY'
      assert.equal(validReplay(bad), false)
    }
  }
  for (const key of ['status','name','n','error_index','paired']) {
    const bad = structuredClone(replay)
    bad.tool.steps[0][key] = 'CANARY'
    assert.equal(validReplay(bad), false)
  }
})

test('malformed response, fallback, empty evidence and over-limit trace are not successes', async () => {
  for (const bad of [null, {}, {...result,answer:''}, {...result,route:'other'},
    ...[{model_requests:4},{status:'fallback'},{steps:[]},{tool_calls:0},
        {steps:replay.tool.steps.map(s => ({...s, status:'empty'}))}]
      .map(fields => ({...result, tool:{...result.tool,...fields}}))]) {
    const state = selection()
    await requestTools(state, async () => bad)
    assert.equal(state.result, null)
    assert.ok(state.error)
  }
})

test('import without a contract remains available; history only mounts on user action', () => {
  assert.equal(hasToolsPanel([{state:'unknown',type:'missing',action:'ask_user',constraints:{}}]), true)
  assert.equal(hasToolsPanel([{state:'hidden',type:'missing'}]), false)
  assert.equal(hasToolsPanel([{state:'found',action:'check_request'}]), false)
  assert.doesNotMatch(read('RepairPanel.vue'), /&& original\?\.document/)
  assert.match(read('Diagnosis.vue'), /<PreviousFixes v-if="showHistory" :key="revision"/)
  assert.match(read('Diagnosis.vue'), /@click="showHistory = !showHistory"/)
  assert.match(read('PreviousFixes.vue'), /用户确认复测，可能来自不同接口/)
  assert.match(read('PluginInbox.vue'), /if \(pending\) revision\+\+/)
})

test('sensitive keys are redacted in query, body and headers, without hiding shipping', () => {
  for (const key of ['private_key','creditCard','address','credential','bearer','passphrase',
    'pinCode','security_code','pin','otp','cvv','ssn','username','realname','customer_ssn','otp_code',
    'userPin','csrf_token']) {
    assert.equal(isPrivateKey(key), true, key)
    const parsed = parseCurl("curl 'https://example.test/?" + key + "=CANARY' -H '" + key +
      ": CANARY' -d '" + JSON.stringify({[key]:'CANARY'}) + "'")
    assert.doesNotMatch(JSON.stringify(parsed), /CANARY/)
    assert.equal(parsed.redacted, 3)
  }
  assert.equal(isPrivateKey('shipping'), false)
})

test('negative array indices are rejected and zero is preserved', () => {
  const detail = index => JSON.stringify({detail:[{type:'int_type',loc:['body','a',index]}]})
  assert.throws(() => parseErrors(detail(-1)))
  assert.equal(parseErrors(detail(0)).detail[0].loc[2], 0)
})
