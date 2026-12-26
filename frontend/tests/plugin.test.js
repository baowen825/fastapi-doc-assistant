import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createClient, asQuestion, byId, expiredSelection } from '../src/plugin.js'
import { canPoll, newSelection, requestTools } from '../src/tools.js'
import { readFileSync } from 'node:fs'

test('session stays in a header and stale sessions require an explicit reconnect', async () => {
  const requests = []
  const client = createClient(async (url, options) => {
    requests.push([url, options])
    if (url.endsWith('/session')) return Response.json({ session: 'secret-session' })
    if (url.endsWith('/projects')) return Response.json(['demo'])
    return Response.json({detail:'会话失效'}, {status:403})
  })
  assert.deepEqual(await client('projects'), ['demo'])
  assert.equal(requests[0][0], '/ask/plugin/session')
  assert.equal(requests[0][1].headers['X-Assistant-UI'], '1')
  assert.equal(requests[1][1].headers['X-Assistant-Session'], 'secret-session')
  assert.equal(requests[1][1].cache, 'no-store')
  assert.equal(requests[1][0], '/ask/plugin/projects')
  await assert.rejects(client('demo', 'POST'), /会话失效/)
  assert.equal(requests.length, 3)
})

test('the standard question contains no values, route, id, constraints, or suggestions', () => {
  const source = { diagnostic_id:'id', route:'/orders/{order_id}', suggestions:[
    { target:['path','order_id'], type:'int_parsing', candidate:'123', old:'abc', constraints:{type:'integer'} },
    { target:['body','code'], type:'missing' },
  ] }
  assert.deepEqual(asQuestion(source), { response:{detail:[
    { loc:['path','order_id'], type:'int_parsing' },
    { loc:['body','code'], type:'missing' },
  ]}})
})

test('filter by id, never guess a row from a similar message', () => {
  const rows = [{diagnostic_id:'ab1201'}, {diagnostic_id:'cd1202'}]
  assert.deepEqual(byId(rows, ' AB12 '), [rows[0]])
  assert.deepEqual(byId(rows, '120'), rows)
  assert.deepEqual(byId(rows, '0000'), [])
  assert.deepEqual(byId(rows, ''), rows)
})

test('tool errors preserve status, 403 stops polling, 404 removes only the expired row', async () => {
  const rows = [{diagnostic_id:'one'}, {diagnostic_id:'two'}]
  for (const status of [403,404]) {
    let view
    const state = {...newSelection(),consent:true}
    await requestTools(state, async () => { throw {status} }, undefined, undefined,
      code => { view = expiredSelection(code, rows, 'two') })
    assert.deepEqual(view.rows, status === 403 ? [] : [rows[0]])
    assert.equal(canPoll({failed:view.failure}), status === 404)
    assert.match(view.failure || view.notice, status === 403 ? /重新连接/ : /过期/)
    assert.equal(state.pending, false)
  }
  assert.equal(expiredSelection(500, rows, 'two'), null)
  assert.equal(rows.length, 2)
})

test('single and multi tool calls lock both controls and invalidate background refreshes', () => {
  const read = name => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
  const inbox = read('PluginInbox.vue')
  assert.match(inbox, /taskBusy\.value \|\| lookupBusy\.value \|\| toolsBusy\.value/)
  assert.match(inbox, /pending:busy\.value/)
  assert.match(inbox, /async function lookup[\s\S]*?\+\+revision[\s\S]*?finally[\s\S]*?turn === revision && detail\.value === current/)
  assert.match(inbox, /<ToolsPanel[^>]+:disabled="busy"/)
  assert.match(inbox, /<FieldLookup[^>]+:disabled="busy"/)
  assert.match(read('ToolsPanel.vue'), /emit\('stale', status\)/)
})

test('tool lookup sends one-time confirmation only after the session opens', async () => {
  const requests = []
  const client = createClient(async (url, options) => {
    requests.push([url, options])
    if (url.endsWith('/session')) return Response.json({ session:'local-key' })
    return Response.json({tool:{status:'completed'}})
  })
  await client('projects/demo/recent/one/tool', 'POST', {confirm_cloud:true})
  assert.equal(requests.length, 2)
  assert.equal(requests[0][1].body, undefined)
  const [path, request] = requests[1]
  assert.equal(path, '/ask/plugin/projects/demo/recent/one/tool')
  assert.equal(request.headers['X-Assistant-Session'], 'local-key')
  assert.equal(request.headers['Content-Type'], 'application/json')
  assert.deepEqual(JSON.parse(request.body), {confirm_cloud:true})
})
