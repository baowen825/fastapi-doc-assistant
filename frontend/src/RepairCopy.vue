<script setup>
import { computed } from 'vue'
import { examples } from './exportSample.js'
import { pretty } from './api.js'

const props = defineProps({ result: Object, preview: Object })
defineEmits(['discard'])
const labels = { passed:'通过', invalid:'未通过', partial:'部分检查' }
const outputs = computed(() => {
  try {
    return examples(props.preview.origin, props.result.copy, props.preview.request.headers)
  } catch (err) {
    return { error:err.message }
  }
})
</script>

<template>
  <section class="copyResult">
    <div class="row">
      <h3>请求副本</h3>
      <button type="button" class="subtle" @click="$emit('discard')">丢弃副本</button>
    </div>
    <code class="route">{{result.copy.method}} {{result.copy.path}}</code>
    <div class="change" v-for="edit in result.changes" :key="JSON.stringify(edit.target)">
      <code>{{edit.target.join('.')}}</code>
      <div><del>{{edit.state === 'absent' ? '缺失' : JSON.stringify(edit.old)}}</del>
        → <strong>{{JSON.stringify(edit.value)}}</strong></div>
    </div>
    <div class="checks">
      <template v-if="result.static">
        <div class="row">
          <b>静态校验</b>
          <span>{{labels[result.static.before.status]}} → {{labels[result.static.after.status]}}</span>
        </div>
        <details :open="result.static.after.status !== 'passed'">
          <summary>错误数 {{result.static.before.issues.length}} → {{result.static.after.issues.length}}</summary>
          <div v-for="(title, key) in {before:'原请求',after:'副本'}" :key="key">
            <b>{{title}}</b>
            <span v-if="!result.static[key].issues.length"> · 未发现错误</span>
            <p v-for="(issue, i) in result.static[key].issues" :key="i">
              {{issue.field}} · {{issue.rule}} {{JSON.stringify(issue.expected)}}
            </p>
          </div>
          <p v-if="result.static.after.skipped.length">未检查 {{result.static.after.skipped.join('、')}}</p>
        </details>
      </template>
      <p v-else>未提供 OpenAPI 定义，已跳过静态校验。</p>
      <template v-if="result.replay">
        <div class="row">
          <b>本地订单复测</b>
          <strong :class="{warn:result.replay.after.status !== 200}">
            HTTP {{result.replay.before.status}} → {{result.replay.after.status}}
          </strong>
        </div>
        <p v-for="(issue, i) in result.replay.after.errors" :key="i" class="warn">
          仍需检查 {{issue.loc.join('.')}} · {{issue.type}}
        </p>
      </template>
      <small>真实接口未验证。原始请求没有改动，也没有发送到目标网址。</small>
    </div>
    <details>
      <summary>查看副本内容</summary>
      <pre>{{pretty(result.copy)}}</pre>
    </details>
    <details>
      <summary>导出请求示例</summary>
      <p v-if="outputs.error" role="alert" class="warn">{{outputs.error}}</p>
      <template v-else>
        <p>仅生成文本。执行可能产生真实写入，请先检查地址、权限和脱敏占位符。{{preview.sample ? '订单示例地址仅供展示。' : ''}}</p>
        <label v-for="(title, key) in {curl:'Bash curl',python:'Python · httpx'}" :key="key">
          {{title}}
          <textarea readonly :aria-label="key==='curl' ? 'curl 示例' : 'Python 示例'" rows="6"
            :value="outputs[key]" spellcheck="false" @focus="$event.target.select()"></textarea>
        </label>
      </template>
    </details>
  </section>
</template>

<style scoped>
.copyResult{margin-top:15px;border:1px solid #bad8ca;border-radius:9px;background:white;padding:14px;font-size:14px;overflow-wrap:anywhere}
.route{display:block;color:var(--teal);font-weight:600;margin:9px 0}
.change,.row{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px}
.change{padding:5px 0;font:13px/1.6 var(--mono)}
del,.warn{color:var(--red)}
strong{color:var(--teal)}
.checks{padding:10px 0;margin:9px 0;border-block:1px solid var(--line)}
.checks small,label{display:block;margin-top:9px}
.checks details,details+details{margin:6px 0}
details{font-size:13px}
pre{max-height:200px;overflow:auto}
textarea{margin-top:5px;font-size:12px}
</style>
