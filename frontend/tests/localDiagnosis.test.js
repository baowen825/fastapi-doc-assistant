import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { clearPreview, previewState } from '../src/repairPreview.js'
import { byId, expiredSelection } from '../src/plugin.js'
import { parseCurl, parseErrors } from '../src/curlImport.js'
import { fromImport, fromPaste, fromPlugin, sameRecord } from '../src/localDiagnosis.js'

const read = name => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const secret = 'CANARY'
const extra = {old:secret, candidate:secret, source:secret, note:secret, summary:secret,
  excerpt:secret, title:secret, source_url:'https://CANARY', headers:{authorization:secret}}
const item = {...extra, target:['path',secret], type:'int_parsing', state:'found',
  constraints:{type:'integer',enum:[secret],minimum:1}, action:'confirm_candidate'}
const plan = {...extra, suggestions:[item], skipped:[secret]}
const checks = {static:'未执行', demo:'未运行', business:'未验证'}

test('the three local cards copy only closed fields and never promote a demo or workflow result', t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('network') })
  const data = {...plan, checks:{static:'passed',demo:'200'},workflow_status:'completed',
    diagnostics:[{...item, loc:item.target}], sources:[{...extra,source_type:'history'}]}
  for (const [source, adapt] of Object.entries({import:fromImport,plugin:fromPlugin,paste:fromPaste})) {
    const card = adapt(data)
    assert.deepEqual(Object.keys(card).sort(), ['checks','evidence','items','next','notices','source'])
    assert.equal(card.source, source)
    assert.deepEqual(card.checks,checks)
    assert.doesNotMatch(JSON.stringify(card), /CANARY|https?:|completed|200/)
    assert.deepEqual(card.items[0], {index:1, area:'path', typeCode:'int_parsing',
      state:source === 'paste' ? 'unknown' : 'found',
      limits:source === 'paste' ? {} : {type:'integer',minimum:1},
      action:source === 'paste' ? 'check_request' : 'confirm_candidate',
      candidateKind:source === 'paste' ? 'none' : 'same_name_query'})
  }
  assert.equal(fetch.mock.callCount(), 0)
})

test('import distinguishes missing inputs, skipped constraints and unsafe limits', () => {
  const onlyCurl = fromImport(null, {hasRequest:true,redacted:true})
  assert.deepEqual(onlyCurl.items, [])
  assert.ok(onlyCurl.notices.includes('redacted') && onlyCurl.notices.includes('need_errors'))
  assert.deepEqual(onlyCurl.next,['add_errors'])
  assert.ok(fromImport(plan).notices.includes('need_request'))
  const card = fromImport({...plan,suggestions:[item, {...item, target:['body',0,secret],
    type:'string_type',constraints:{type:secret, minLength:3, maxItems:-1, minItems:1.1,
      maxLength:1e16,minimum:NaN, maximum:Infinity, exclusiveMaximum:true,exclusiveMinimum:-5}}]},
    {hasRequest:true})
  assert.ok(card.notices.includes('skipped') && card.notices.includes('need_contract'))
  assert.deepEqual(card.items[1].limits,{minLength:3,exclusiveMinimum:-5})
  assert.equal(card.items[1].candidateKind,'converted')
  assert.equal(card.items[1].index,2)
})

test('paste ignores summary, unsupported sections, spoofed anchors and sensitive field paths', () => {
  const url = 'https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model'
  const doc = {...extra,source_type:'official_doc',source_url:url}
  const rule = {...extra,source_type:'error_rule',section:'missing'}
  const card = fromPaste({diagnostics:[{...item, type:'missing', loc:['body',0,'api_token']}],
    sources:[rule,doc,doc,{...rule,section:'constructor'}, {...rule,section:[secret]},
      {...doc,source_url:url+'-other'}, {...doc,source_url:url.replace('fastapi','CANARY')},
      {...doc,source_type:'history'}]})
  assert.equal(card.items[0].state,'unknown')
  assert.equal(card.items[0].action,'check_request')
  assert.ok(card.notices.includes('sensitive'))
  assert.deepEqual(card.evidence, [{kind:'error_rule',code:'missing'},{kind:'official_doc',code:'body_required'}])
  assert.doesNotMatch(JSON.stringify(card), /token|CANARY|https?:/)
})

test('clarify, no indexed evidence and partial recognition remain actionable', () => {
  for (const data of [{route:'clarify'}, {sources:[],answer:secret}]) {
    const card = fromPaste(data)
    assert.deepEqual(card.evidence,[])
    assert.ok(card.notices.includes('need_errors'))
  }
  const card = fromPaste({diagnostics:[{loc:[secret],type:secret}],incomplete_diagnostics:true})
  assert.ok(card.notices.includes('incomplete'))
  assert.equal(card.items[0].typeCode,'unknown')
  assert.equal(card.items[0].area,'unknown')
  assert.doesNotMatch(JSON.stringify(card),/CANARY|history/)
})

test('plugin data always warns of truncation and never enables edits, preview, workflow or copy', () => {
  const card = fromPlugin({...plan, suggestions:[item,{...item,target:['body','otp']},
    {...item, type:secret,action:secret,state:secret,target:[secret]}]})
  assert.ok(card.notices.includes('filtered'))
  assert.deepEqual(card.next,['details','ask','reimport'])
  assert.equal(card.items[1].state,'hidden')
  assert.equal(card.items[1].candidateKind,'none')
  assert.equal(card.items[2].action,'check_request')
  assert.doesNotMatch(JSON.stringify(card),/CANARY|preview|workflow|copy/)
})

test('plugin detail must still match the selected project, row and arrival time', () => {
  const row = {diagnostic_id:'one', time:0.25}
  const result = {...row,project:'a'}
  assert.ok(sameRecord(result,'a',row))
  assert.equal(sameRecord(result,'a',undefined),false)
  for (const field of ['project','diagnostic_id','time']) {
    assert.equal(sameRecord({...result,[field]:'new'},'a',row),false)
  }
})

// Run the actual setup handlers with in-memory refs and transports. Simulate one
// queued reset at the first nextTick, after an earlier cloud checkbox was cleared.
function setup(name, bindings, expose) {
  const script = read(name).split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm,'')
  let queued
  return runInNewContext(script + '\n;({' + expose + '})', {
    ref:value => ({value}), computed:get => ({get value() {return get()}}), reactive:value => value,
    defineEmits:() => () => {}, defineExpose:() => {}, defineProps:() => bindings.props,
    onBeforeUnmount:() => {}, onMounted:() => {}, onUnmounted:() => {},
    watch:(fields,reset) => {if (Array.isArray(fields)) queued = reset},
    nextTick:async () => {const reset = queued; queued = null; reset?.()},
    pretty:JSON.stringify, fromImport, fromPaste, fromPlugin, ...bindings,
  })
}

test('one click clears online consent, skips attached contracts and survives a queued reset', async () => {
  const calls = []
  const props = {active:true,form:{question:'422',attach:true}}
  const page = setup('Diagnosis.vue',{props,api:async (path,body) => {
    calls.push([path,body])
    return {route:'clarify'}
  }},'online,showHistory,submit,card,detailsOpen')
  page.online.value = page.showHistory.value = true
  const request = page.submit(true)
  assert.equal(page.showHistory.value,false)
  await request
  assert.equal(page.online.value,false)
  assert.equal(page.detailsOpen.value,false)
  assert.equal(page.card.value.source,'paste')
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[['rag',{
    question:'422',use_error_hints:true,local_only:true,budget:3000,contract:null,
  }]])
})

test('curl alone stays in the browser, 422 uses a single local repair with unchecked edits', async () => {
  const props = {active:true}
  const form = setup('CurlImport.vue',{props,parseCurl,parseErrors},'raw,diagnose,card')
  form.raw.value = 'curl https://example.org/orders'
  await form.diagnose()
  assert.deepEqual(form.card.value.next,['add_errors'])
  const calls = []
  props.preview = {errors:{detail:[{loc:item.target,type:item.type}]}}
  const panel = setup('RepairPanel.vue',{props,previewState,clearPreview,api:async (path,body) => {
    calls.push([path,body])
    return plan
  }},'model,suggest,card,advancedOpen,edits,resultRevision,nextAction')
  panel.model.value = true
  await panel.suggest(true)
  assert.equal(panel.model.value,false)
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[['repair',{...props.preview.errors,use_model:false}]])
  assert.equal(panel.card.value.source,'import')
  assert.equal(panel.edits.value[0].confirmed,false)
  assert.equal(panel.advancedOpen.value,false)
  const version = panel.resultRevision.value
  panel.nextAction('advanced')
  assert.ok(panel.advancedOpen.value)
  assert.equal(panel.resultRevision.value,version)
})

test('plugin reads only the current row, excludes competing calls and drops a late poll', async () => {
  const row = {diagnostic_id:'one',time:1}
  const calls = [], old = Promise.withResolvers(), pending = Promise.withResolvers()
  const page = setup('PluginInbox.vue',{byId,expiredSelection,sameRecord,nextTick:async () => {},
    createClient:() => async path => {
      calls.push(path)
      if (path.endsWith('/recent')) return old.promise
      if (path.endsWith('/tool')) return pending.promise
      return {...plan,...row,project:'demo'}
    }},'rows,read,card,detail,lookup,task,reload,pausePolling,busy,failure')
  page.rows.value = [row,{diagnostic_id:'two',time:2}]
  await page.read('one',0,false,true)
  assert.equal(page.card.value.source,'plugin')
  assert.deepEqual(calls,['projects/demo/recent/one'])
  const poll = page.task(page.reload,true)
  page.pausePolling(true)
  await page.lookup({})
  page.pausePolling(false)
  const lookup = page.lookup({})
  assert.equal(page.busy.value,true)
  await page.task(page.reload,true)
  old.resolve([])
  await poll
  assert.ok(page.detail.value)
  pending.reject({status:404})
  await assert.rejects(lookup)
  assert.equal(page.busy.value,false)
  assert.equal(page.card.value,null)
  assert.equal(page.rows.value.length,1)
  assert.equal(page.rows.value[0].diagnostic_id,'two')
  assert.equal(calls.length,3)
  await page.task(async () => { throw {status:403} })
  assert.match(page.failure.value,/重新连接/)
  assert.equal(page.rows.value.length,0)
})

test('advanced tools and history mount only on demand, tab changes invalidate local cards', () => {
  const repair = read('RepairPanel.vue'), ask = read('Diagnosis.vue')
  assert.match(repair,/v-if="advancedOpen"[^]*<WorkflowPanel/)
  assert.match(ask,/v-if="showHistory" :key="revision"/)
  assert.match(ask,/v-if="result.incomplete_diagnostics"[^]*v-else-if="active && fields.length"/)
  for (const component of [repair,ask,read('CurlImport.vue')]) {
    assert.match(component,/watch\(\(\) => props.active/)
    assert.match(component,/<LocalDiagnosisCard /)
  }
  assert.doesNotMatch(read('LocalDiagnosisCard.vue'),/fetch\(|api\(|Storage|v-html|\.old\b|\.target\b/)
  assert.doesNotMatch(read('PluginInbox.vue'),/WorkflowPanel|PreviewPanel|repair\/copy/)
})

test('leaving and returning before a reply never revives the previous card', async () => {
  for (const name of ['Diagnosis.vue','RepairPanel.vue']) {
    const props = {active:true,form:{question:'422'},preview:{errors:{detail:[]}}}
    const started = Promise.withResolvers(), reply = Promise.withResolvers()
    const activeWatchers = []
    const page = setup(name,{props,previewState,clearPreview,
      watch:(source,reset) => {
        if (typeof source === 'function' && source() === true) activeWatchers.push(reset)
      },
      api:() => { started.resolve(); return reply.promise },
    }, name === 'Diagnosis.vue' ? 'start:submit,card,result' : 'start:suggest,card,result')
    const request = page.start(true)
    await started.promise
    for (const active of [false,true]) {
      props.active = active
      for (const reset of activeWatchers) reset()
    }
    reply.resolve(plan)
    await request
    assert.equal(page.card.value,null)
    assert.equal(page.result.value,null)
  }
})
