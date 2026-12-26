<script setup>
import { computed } from 'vue'
import { checkLabels, operationNames, previewAlternatives, reasons } from './repairPreview.js'
import example from './previewReplay.json'

const props = defineProps({ state:Object, disabled:Boolean, suggestions:Array })
defineEmits(['run','replay','adopt'])
const result = computed(() => props.state.result)
const alternatives = computed(() => previewAlternatives(result.value, props.suggestions))
const checks = computed(() => {
  if (props.state.replay) return example.rounds.map(row => ({
    title:row.n === 1 ? '首轮 · 草稿 “ab” 未达到最短长度 3' : '第二轮 · 把原数字 123 转为字符串 “123”',
    check:row, steps:[{...row,error_index:1}],
  }))
  if (!result.value) return []
  const {review, rounds} = result.value
  return [{title:'原样基线', check:review.baseline}, ...rounds.map(round => ({
    title:round.n === 1 ? '首轮候选' : '第二轮修正建议', ...round,
  }))]
})
</script>

<template>
  <section class="trial" :aria-busy="state.pending">
    <div class="row">
      <strong>本地预演</strong>
      <button type="button" class="ghost" :disabled="disabled || state.pending"
        @click="$emit('replay')" :aria-pressed="state.replay">
        {{state.replay ? '收起模拟回放' : '查看模拟回放'}}
      </button>
    </div>
    <p>先检查整组草稿与候选。发现新问题且有其他安全候选时，最多再试一次。不会发送业务请求或生成最终副本。</p>
    <button class="primary" type="button" :disabled="disabled || state.pending" @click="$emit('run')">
      {{state.pending ? '正在本机检查…' : '预演当前草稿与候选'}}
    </button>
    <p v-if="state.error" class="warning" role="alert">{{state.error}}</p>
    <div role="status" aria-live="polite">
      <p v-if="state.replay"><b>模拟数据，本次未联网</b> · 独立示例，不会填入当前请求。</p>
      <article v-for="row in checks" :key="row.title">
        <b>{{row.title}}</b>
        <div class="columns">
          <div v-for="[label, value] in checkLabels(row.check)" :key="label">
            <small>{{label}}</small><strong>{{value}}</strong>
          </div>
        </div>
        <small v-if="row.check?.issues">静态问题 {{row.check.issues}} 项</small>
        <p v-for="step in row.steps" :key="step.error_index">
          第 {{step.error_index}} 项 · {{operationNames[step.op]}}
          <span v-if="step.new_codes.length" class="warning">新增违反的规则 {{step.new_codes.join('、')}}</span>
        </p>
      </article>
      <template v-if="result">
        <p>{{reasons[result.stop_reason]}}</p>
        <small v-for="item in result.review.items" :key="item.error_index">
          第 {{item.error_index}} 项 · {{item.editable ? '可填草稿' : '仅核对'}} ·
          {{item.allowed_ops.map(op => operationNames[op]).join(' / ')}}
        </small>
        <p v-for="item in alternatives" :key="item.error_index">
          建议第 {{item.error_index}} 项改用本机候选 <code>{{JSON.stringify(suggestions[item.error_index-1].candidate)}}</code>
        </p>
        <button type="button" v-if="alternatives.length" class="ghost" :disabled="disabled"
          @click="$emit('adopt', alternatives)">填入第二轮建议，稍后逐项确认</button>
      </template>
    </div>
    <small>修改或勾选会清除预演结果。生成副本时会重新检查实际勾选的内容。</small>
  </section>
</template>

<style scoped>
.trial{margin:16px 0;padding:16px;background:#fff;border:1px solid #bed8d1;border-radius:12px;color:#173e42;font-size:14px;overflow-wrap:anywhere}
.trial .row{justify-content:space-between;flex-wrap:wrap;gap:8px}
.trial article{border-top:1px solid #dceae8;padding-top:12px;margin:12px 0}
.trial p{line-height:1.6;margin:8px 0}
.trial small{display:block;margin-top:8px}
.columns{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:8px 0}
.columns div{background:#f3f8f7;border-radius:8px;padding:6px 10px}
.columns small{margin:0 0 3px}
.warning{color:#8e431b}
@media(max-width:520px){.columns{grid-template-columns:1fr}.columns div{display:flex;justify-content:space-between}}
</style>
