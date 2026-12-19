<script setup>
import { ref, watch } from 'vue'
import { parseJSON, contract, api } from './api.js'
import Icon from './Icon.vue'
const props = defineProps({ form: Object, fixture: Object })
defineEmits(['sample'])
const checked = ref(null)
const failure = ref('')
const busy = ref(false)
const rules = { required:'必填',type:'类型',enum:'允许值',minimum:'最小值',maximum:'最大值',minLength:'最短长度',maxLength:'最大长度',additionalProperties:'额外字段' }
let revision = 0
watch(() => [props.form.method, props.form.path, props.form.spec, props.form.request], () => {
  revision++
  checked.value = null
  failure.value = ''
  props.form.attach = false
})
async function readFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  event.target.value = ''
  failure.value = ''
  try {
    if (file.size > 1000000) throw new Error('请使用 1 MB 以内的 OpenAPI JSON。')
    const raw = await file.text()
    parseJSON(raw, '文件')
    props.form.spec = raw
  } catch(err) { failure.value = err.message }
}
function useForQuestion() {
  props.form.attach = true
  location.hash = 'ask'
}
async function verify() {
  const rev = revision
  failure.value = ''
  checked.value = null
  busy.value = true
  try {
    const out = await api('check', {contract:contract(props.form), request:parseJSON(props.form.request, '请求样本')})
    if (rev === revision) checked.value = out
  } catch(err) { if (rev === revision) failure.value = err.message }
  finally { busy.value = false }
}
</script>

<template>
  <div class="intro"><div><p class="kicker">OPENAPI <span>/</span> 3.x</p>
    <h1>接口校验</h1><p>对照接口定义检查一份请求。使用脱敏 JSON，字段约束只在本地校验。</p>
  </div><span class="local"><Icon name="shield"/>不会请求真实服务</span></div>
  <form class="split" @submit.prevent="verify">
    <div class="panel">
      <div class="row"><h2><Icon name="file"/>接口定义</h2>
        <button class="subtle teal" type="button" v-if="fixture" @click="$emit('sample',fixture.stages[0])">载入订单示例</button>
      </div>
      <input type="file" aria-label="导入 OpenAPI" accept=".json,application/json" @change="readFile"/>
      <textarea v-model="form.spec" placeholder="粘贴 openapi.json 全文，或在上方选择文件…" aria-label="OpenAPI 定义" rows="8" spellcheck="false" required></textarea>
      <div class="endpoint">
        <select v-model="form.method" aria-label="请求方法"><option v-for="m in ['POST','GET','PUT','PATCH','DELETE','HEAD','OPTIONS']" :key="m">{{m}}</option></select>
        <input type="text" v-model="form.path" required aria-label="请求路径" placeholder="/orders/123"/>
      </div>
      <details class="advanced"><summary>查看支持范围</summary>
        <p>支持本文件 components 引用、基本类型、必填字段、枚举、数值范围、字符串长度等。路径里填写实际值。暂不检查正则、格式、自定义校验器、鉴权或业务逻辑。</p>
      </details>
    </div>
    <div class="panel">
      <div class="row"><h2><Icon name="code"/>请求样本</h2>
        <button type="button" class="subtle teal" v-if="fixture" @click="$emit('sample',fixture.stages[2])">载入修正示例</button>
      </div>
      <p class="note">用 query、headers 和 body 分别填写查询参数、请求头和请求体。勿填真实密钥。</p>
      <textarea v-model="form.request" required rows="9" spellcheck="false" aria-label="请求样本" placeholder='{"query":{"page":"1"},"body":{}}'></textarea>
      <div class="actions">
        <button v-if="checked" class="ghost" type="button" @click="useForQuestion">用于问答</button>
        <button class="primary" :disabled="busy"><Icon name="shield"/>{{busy?'校验中…':'本地校验'}}</button>
      </div>
      <p class="error" role="alert" v-if="failure">{{failure}}</p>
      <section v-if="checked" class="checkResults" aria-live="polite">
        <h3>{{checked.status==='passed'?'已通过支持项检查':checked.status==='partial'?'已检查部分约束': '发现 ' + checked.issues.length + ' 处问题'}}</h3>
        <p class="note">{{checked.endpoint}} · 静态校验</p>
        <p class="note">这里只检查声明的约束。FastAPI 可能自动转换类型，例如将数字字符串转为整数。请以实际复测为准。</p>
        <p v-if="checked.skipped.length" class="note">未检查 {{checked.skipped.join('、')}}</p>
        <div class="row issue" v-for="(item,i) in checked.issues" :key="i">
          <code>{{item.field}}</code><span>{{rules[item.rule] || item.rule}} {{item.rule==='required' ? '' : item.rule==='additionalProperties' ? '不允许' : JSON.stringify(item.expected)}}</span>
        </div>
      </section>
    </div>
  </form>
</template>
