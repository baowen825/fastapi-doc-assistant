import test from 'node:test'
import assert from 'node:assert/strict'
import {parseCurl} from '../src/curlImport.js'
import * as exporter from '../src/exportSample.js'

test('curl and httpx examples encode the same URL and JSON as the confirmed copy', () => {
  const request = {method:'POST',path:'/orders/123',query:{page:'1',tag:['中 文','a&b']},
    body:{title:"user's book",qty:1, flag:true}}
  const headers = {'Content-Type':'application/json','Authorization':'[已隐藏]','X-Test':'A:B'}
  const out = exporter.examples('https://example.org',request,headers)
  assert.match(out.python,/import httpx/)
  assert(!out.python.includes('Authorization') && !out.curl.includes('Authorization'))
  assert.equal(out.url, 'https://example.org/orders/123?page=1&tag=%E4%B8%AD+%E6%96%87&tag=a%26b')
  assert(out.python.includes(out.url))
  const parsed = parseCurl(out.curl)
  assert.equal(parsed.method,'POST')
  assert.equal(parsed.path,request.path)
  assert.deepEqual(parsed.request,{body:request.body,query:request.query,headers:{'Content-Type':'application/json','X-Test':'A:B'}})
})

test('GET without JSON omits body and transport headers, explicit null remains JSON', () => {
  const get={path:'/x',method:'GET',query:{}}
  const out=exporter.examples('http://localhost:8000',get,{'Host':'ignored','content-length':'123'})
  assert(!out.curl.includes('ignored') && !out.curl.includes('123'))
  assert(!out.curl.includes('--data-raw') && !out.python.includes('content='))
  const post=exporter.examples('https://example.org',{...get,method:'POST',body:null},{})
  assert.equal(parseCurl(post.curl).request.body,null)
})

test('export has no command substitutions or literal CR LF in header data',()=>{
  for(const [origin,request,headers] of [
    ['file:///tmp',{method:'GET',path:'/x'},{}],
    ['https://example.org',{method:'POST',path:'//other'},{}],
    ['https://example.org',{method:'POST',path:'/x'},{'X-Id':'a\nb'}],
  ]) assert.throws(()=>exporter.examples(origin,request,headers),/示例/)
})
