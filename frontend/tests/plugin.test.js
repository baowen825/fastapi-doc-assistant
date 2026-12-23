import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createClient, asQuestion, byId } from '../src/plugin.js'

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
