import test from 'node:test'
import assert from 'node:assert/strict'
import * as importer from '../src/curlImport.js'

const { parseCurl, parseErrors } = importer
const rejected = e => e instanceof Error && /[\u4e00-\u9fff]/.test(e.message) && !e.message.includes('PRIVATE')
const orders = 'https://service.example.org/orders/abc'
const fields = { loc: ['path', 'order_id'], type: 'int_parsing' }

test('Swagger Bash continuation keeps the path distinct from a query parameter of the same name', () => {
  const text = [
    "curl -X 'POST'", "'" + orders + "?page=1&order_id=123&note=%E4%B8%AD+%26+abc'",
    "-H 'accept: application/json'", "-H 'Content-Type: application/json'",
    "-d '{\n  \"qty\":2,\"items\":[\"中文\",\"x & y\"]\n}'",
  ].join(' \\\r\n  ')
  const parsed = parseCurl(text)
  assert.equal(parsed.method, 'POST')
  assert.equal(parsed.origin, 'https://service.example.org')
  assert.equal(parsed.path, '/orders/abc')
  assert.deepEqual(parsed.request, {
    query: {page:'1',order_id:'123',note:'中 & abc'},
    headers: {accept:'application/json','Content-Type':'application/json'},
    body: {qty:2,items:['中文','x & y']},
  })
  assert.equal(parsed.redacted, 0)
})

test('GET preserves empty and repeated values, with no invented body', () => {
  const parsed = parseCurl("curl 'http://localhost:8000/?q=&tag=a&tag=b&zero=0'")
  assert.equal(parsed.method,'GET')
  assert.equal(parsed.path,'/')
  assert.deepEqual(parsed.request, {query:{q:'',tag:['a','b'],zero:'0'},headers:{}})
})

test('JSON data implies POST. Explicit method, header colons and quoted apostrophes survive', () => {
  assert.equal(parseCurl("curl " + orders + " --data-raw 'null'").method,'POST')
  const parsed = parseCurl("curl --request PATCH --header 'X-Test: a:b' --data-raw '{\"x\":\"it'\\''s ok\"}' " + orders)
  assert.equal(parsed.method,'PATCH')
  assert.deepEqual(parsed.request.body, {x:"it's ok"})
  assert.equal(parsed.request.headers['X-Test'],'a:b')
  assert.deepEqual(parseCurl('curl ' + orders + ' -d "{\\"a\\":true}"').request.body,{a:true})
})

test('credential headers, decoded query keys and nested sensitive values never enter the preview', () => {
  const parsed = parseCurl("curl '" + orders + "?api%5Fkey=PRIVATE1&tag=ok' " +
    "-H 'aUtHoRiZaTiOn: Bearer PRIVATE2' -H 'Cookie: id=PRIVATE3' -H 'X-Api-Key: PRIVATE4' " +
    "-d '{\"users\":[{\"userPassword\":\"PRIVATE5\",\"access_token\":\"PRIVATE6\",\"email\":\"PRIVATE7\"}],\"qty\":2}'")
  assert.doesNotMatch(JSON.stringify(parsed), /PRIVATE/)
  assert.equal(parsed.redacted,7)
  assert.equal(parsed.request.query.tag,'ok')
  assert.equal(parsed.request.body.qty,2)
})

test('JSON numbers, depth, URL syntax and input length are bounded, errors never echo pasted values', () => {
  for (const raw of [
    'curl https://u:PRIVATE@example.org', 'curl file:///PRIVATE',
    'curl https://example.org/../PRIVATE', "curl 'https://example.org/?x=%ZZPRIVATE'",
    "curl " + orders + " -d 'PRIVATE'", "curl " + orders + " -d '{\"id\":9007199254740993}'",
    'curl ' + orders + " -d '" + '['.repeat(80)+'1'+']'.repeat(80)+"'",
    'curl ' + orders + '?x=' + 'a'.repeat(100001),
  ]) assert.throws(() => parseCurl(raw), rejected)
})

test('unsupported shell syntax, ambiguous input, file references and other curl flags fail closed', () => {
  for (const suffix of [
    ' ; echo hi', ' | echo hi', ' && echo hi', '\n echo hi', ' > result', ' --config config',
    ' -H @headers', ' -d @file.json', ' --data-raw @file', ' -d "$(echo 1)"', ' -H "X: $VAR"',
    ' -H "X: ' + String.fromCharCode(96) + 'cmd' + String.fromCharCode(96) + '"',
    " -H 'a: 1' -H 'A: 2'", " -H 'Bad header'", " -H 'X: a\nX-other: b'",
    " -d '{}' -d '{}'", ' -X GET -X POST', " -X TRACE", " --unknown", " 'second",
    ' https://second.example.org', ' -o file', ' --next', ' -k',
  ]) assert.throws(() => parseCurl('curl ' + orders + suffix), rejected, suffix)
  for (const raw of ['', 'curl -d 1', 'wget ' + orders, 'curl ' + orders + '?a=b&c=d']) {
    assert.throws(() => parseCurl(raw), rejected)
  }
})

test('422 preview keeps only complete location arrays and error codes, dropping input and messages', () => {
  const more={loc:['body','lines',0,'qty'],type:'missing'}
  const raw=JSON.stringify({detail:[{...fields,input:'PRIVATE',msg:'PRIVATE',ctx:{token:'PRIVATE'}},more]})
  assert.deepEqual(parseErrors(raw),{detail:[fields,more]})
  assert.equal(parseErrors('   '),null)
  for(const text of ['422','[]','{"detail":[]}',JSON.stringify({detail:[fields,{}]}),
    '{"detail":[{"loc":["header","x"],"type":"missing"}]}']) {
    assert.throws(()=>parseErrors(text), rejected)
  }
})

test('ambiguous URL ranges and too-long encoded paths do not silently change the target', () => {
  for(const raw of ["curl 'https://demo.example.org/users/[1-3]'", "curl "+orders+'/'.padEnd(300,'字')]) {
    assert.throws(()=>parseCurl(raw),rejected)
  }
})

test('common credential aliases and personal information stay out of note and sample fields', () => {
  const parsed=parseCurl("curl '" + orders + "?client_secret=PRIVATE&auth_code=PRIVATE' " +
    "-H 'X-Auth: PRIVATE' -d '{\"full_name\":\"PRIVATE\",\"user_phone\":\"PRIVATE\",\"id_card_number\":\"PRIVATE\"}'")
  assert.doesNotMatch(JSON.stringify(parsed), /PRIVATE/)
})
