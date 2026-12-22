<script setup>
import { onMounted, ref } from 'vue'
import { casesApi } from './api.js'

const props = defineProps({ fields: Array })
const matches = ref([])
const failed = ref(false)

// Local notes are displayed separately. Only the field paths and codes cross this API.
onMounted(async () => {
  try {
    const data = await casesApi('/matches', { detail: props.fields })
    matches.value = data.items
  } catch {
    failed.value = true
  }
})
</script>

<template>
  <p v-if="failed" class="note">本机记录暂时无法读取，本次排查结果仍可查看。</p>
  <section v-else-if="matches.length" class="previous">
    <h3>上次的修复方法</h3>
    <p>错误位置和类型相同。不同接口的约束可能不同，请复测确认。</p>
    <div v-for="match in matches" :key="match.id">
      <p>{{match.note}}</p>
      <div class="row">
        <small>手动确认复测 · {{new Date(match.verified_at).toLocaleDateString('zh-CN')}}</small>
        <a :href="'#history/' + match.id">查看记录 #{{match.id}}</a>
      </div>
    </div>
  </section>
</template>

<style scoped>
.previous{margin:16px 0;padding:15px 17px;border-radius:10px;background:#f2f9f5;border:1px solid #d0e6d9}
h3{font-size:15px;color:var(--teal)}
h3+p{font-size:13px;color:var(--muted);margin-top:4px}
section>div{margin-top:12px;padding-top:10px;border-top:1px solid #d0e6d9}
div p{white-space:pre-wrap}
.row{font-size:13px;flex-wrap:wrap;gap:6px;margin-top:7px}
</style>
