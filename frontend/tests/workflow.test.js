import { test } from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {acceptStatus, act, invalidateWorkflow, outcome, refresh, remember, savedRun,
  toggleWorkflowReplay, transport, validWorkflowReplay, workflowState} from '../src/workflow.js'

const read = name => readFileSync(new URL('../src/'+name,import.meta.url),'utf8')
const replay = JSON.parse(read('workflowReplay.json'))
const id = 'a'.repeat(40)
const input = () => ({original:{detail:[{loc:['body','code'],type:'string_type'}]},drafts:[],demo:false})
const preparing = {run_id:id, workflow_status:'running',phase:'preparing',version:1}
const check = {static:'passed',demo:'not_run',issues:0}
const item = {error_index:1,editable:true,allowed_ops:['stringify_number'],recommended:'stringify_number'}
const preview = {status:'review',stop_reason:'passed',
  rounds:[{n:1,check,steps:[{error_index:1,op:'stringify_number',new_codes:[]}]}],
  review:{baseline:{static:'invalid',demo:'not_run',issues:1},recommended_round:1,items:[item]},
  usage:{baseline_checks:1,preview_checks:1,selector_calls:0}}
const waiting = {...preparing,version:2,workflow_status:'awaiting_confirmation',phase:'awaiting_confirmation',
  revision:'f'.repeat(64),review:{preview}}
const completed = {run_id:id,workflow_status:'completed',phase:'completed',version:4,
  checks:{static:'invalid',demo:'422',selected:1,total:2}}
const selected = () => ({...workflowState(),id,row:waiting,bound:true,selected:[1]})

test('session storage has only the random run id and never persists a request or consent', async () => {
  const map = new Map()
  const storage = {getItem:key=>map.get(key), setItem:(key,v)=>map.set(key,v),removeItem:key=>map.delete(key)}
  const state = workflowState()
  state.consent = true
  await act(state,'start',input,async (path,payload) => {
    assert.equal(path,'')
    assert.equal(payload.confirm_evidence_cloud,true)
    assert.equal(state.consent,false)
    assert.equal('selector' in payload,false)
    return preparing
  },storage)
  assert.deepEqual([...map.values()],[id])
  assert.equal(savedRun(storage),id)
  remember('CANARY',storage)
  assert.deepEqual([...map.values()],[id])
  remember(null,storage)
  assert.equal(savedRun(storage),null)
  assert.equal(savedRun({getItem(){throw Error()}}),null)
})

test('rejects stale versions, foreign runs, late polls and invalidated confirmation results', async () => {
  const s = selected()
  assert.equal(acceptStatus(s,preparing),false)
  assert.equal(acceptStatus(s,{...completed,run_id:'b'.repeat(40)}),false)
  let finish
  const old = refresh(s,() => new Promise(resolve => {finish = resolve}))
  invalidateWorkflow(s)
  finish(completed)
  await old
  assert.equal(s.row,waiting)
  assert.deepEqual(s.selected,[])
  assert.equal(s.bound,false)
  const current = selected()
  const result = act(current,'resume',input,() => new Promise(resolve => {finish = resolve}))
  invalidateWorkflow(current)
  finish({...completed,copy_result:{copy:{},changes:[]}})
  await result
  assert.equal(current.copy,null)
  assert.equal(current.row,waiting)
})

test('409 only refreshes status, never retries or calls /copy', async () => {
  const s = selected()
  const paths = []
  await act(s,'resume',input,async (path,payload) => {
    paths.push(path)
    if (payload) throw Object.assign(Error('CANARY'),{status:409})
    return completed
  })
  assert.deepEqual(paths,[id+'/resume',id])
  assert.equal(s.bound,false)
  assert.equal(s.copy,null)
  assert.doesNotMatch(s.error,/CANARY/)
})

test('double click is locked, explicit retry after lost response reuses the same key', async () => {
  const s = selected()
  const seen = []
  let fail
  const send = (path,payload) => {
    assert.equal(path,id+'/resume')
    seen.push(payload)
    if (seen.length === 1) return new Promise((_,reject) => {fail = reject})
    return completed
  }
  const first = act(s,'resume',input,send)
  await act(s,'resume',input,send)
  assert.equal(seen.length,1)
  fail(Error('CANARY'))
  await first
  await act(s,'resume',input,send)
  assert.equal(seen.length,2)
  assert.ok(seen[0].idempotency_key)
  assert.deepEqual(seen[0],seen[1])
  assert.deepEqual(seen[0].approvals,[{error_index:1,confirmed:true}])
  assert.equal(seen[0].expected_version,2)
  assert.equal(seen[0].expected_revision,waiting.revision)
  assert.equal(s.copy,null)
})

test('binding does not confirm anything and the final subset checks are separate from completion', async () => {
  const s = {...workflowState(),id,row:waiting}
  let calls = 0
  await act(s,'rebind',input,async (path,body) => {
    calls++
    assert.equal(path,id+'/rebind')
    assert.equal('approvals' in body,false)
    return waiting
  })
  assert.equal(s.bound,true)
  await act(s,'resume',input,() => { calls++ })
  assert.equal(calls,1)
  s.selected = [1]
  const copy = {copy:{},changes:[]}
  await act(s,'resume',input,async () => ({...completed,copy_result:copy}))
  assert.equal(s.copy,copy)
  assert.equal('copy_result' in s.row,false)
  assert.match(outcome(s.row),/副本校验未通过.*422.*1\/2.*未验证/)
  assert.match(read('WorkflowPanel.vue'),/RepairCopy v-if="state.copy"/)
  assert.doesNotMatch(read('WorkflowPanel.vue'),/repair\/copy|localStorage/)
})

test('mock workflow is closed and requires no network or real identifiers', async () => {
  const original = globalThis.fetch
  let requests = 0
  globalThis.fetch = () => { requests++; throw Error() }
  try {
    assert.ok(validWorkflowReplay(replay))
    for (const key of ['run_id','value','target','approved','cookie','note','copy','thread_id','idempotency_key']) {
      const bad = structuredClone(replay)
      bad.events[0][key] = 'CANARY'
      assert.equal(validWorkflowReplay(bad),false)
    }
    assert.equal(validWorkflowReplay({...replay,extra:true}),false)
    assert.equal(validWorkflowReplay({...replay,events:[...replay.events].reverse()}),false)
    const s = selected()
    s.consent = true
    toggleWorkflowReplay(s,replay)
    assert.equal(s.consent,false)
    assert.equal(s.replay,true)
    await refresh(s)
    await act(s,'resume',input)
    assert.equal(requests,0)
    assert.match(read('WorkflowPanel.vue'),/模拟数据，本次未联网/)
  } finally { globalThis.fetch = original }
})

test('transport stays on same-origin workflow routes and uses no-store', async () => {
  const old = globalThis.fetch
  globalThis.fetch = async (path,options) => {
    assert.equal(path,'/ask/repair/workflows/'+id+'/cancel')
    assert.equal(options.credentials,'same-origin')
    assert.equal(options.cache,'no-store')
    assert.equal(options.headers['X-Assistant-UI'],'1')
    return {ok:false,status:409}
  }
  try {
    await assert.rejects(transport(id+'/cancel',{}),{status:409})
  } finally { globalThis.fetch = old }
})
