<script setup>
import { rules } from './localDiagnosis.js'
import Icon from './Icon.vue'

defineProps({ report:{type:Object, required:true} })
defineEmits(['action'])
const areas = {path:'路径参数',query:'查询参数',body:'请求体',unknown:'位置未知'}
const states = {found:'已定位',absent:'未提供',unknown:'原值未知',compound:'对象或数组',hidden:'已隐藏'}
const facts = {...rules,body_required:'请求体需提供没有默认值的必填字段',query_required:'必填查询参数需随请求提供'}
const candidates = {same_name_query:'核对同名查询参数能否用作路径值。',converted:'核对数字转为字符串后是否符合业务要求。'}
const notices = {
  filtered:'插件记录可能已过滤或截断。预演或生成副本前，请重新导入完整脱敏样本。',
  redacted:'已遮盖常见敏感值，请自行核对自定义内容。',
  sensitive:'涉及敏感字段，请仅在本机核对，勿填写真实凭据。',
  need_request:'仅收到报错。补充脱敏请求后才能核对实际输入。',
  need_contract:'未附接口定义，部分路径和约束可能无法定位。',
  incomplete:'部分报错未识别，已停用历史推荐和记录保存。',
  skipped:'部分接口约束未覆盖，请手动核对。',
}
const actions = {advanced:'展开高级排查',add_errors:'补充 422',add_request:'补充请求',
  details:'查看详情',ask:'带位置和类型去问答',reimport:'重新导入完整样本'}
const checks = {static:'静态检查',demo:'内置订单复测',business:'真实业务'}
</script>

<template>
  <section aria-label="本地排查结果" class="diagnosis">
    <header class="row">
      <strong><Icon name="shield"/>本地排查</strong>
      <small>只读 · 未调用云端模型 · 0 费用</small>
    </header>
    <p v-for="code in report.notices" :key="code" class="hint">
      {{ code === 'need_errors' ? (report.source === 'import'
        ? '已在浏览器解析请求，未发送。请核对脱敏结果并补充同一次请求的 422 响应。'
        : '未能定位具体报错，请补充脱敏后的 422 响应。') : notices[code] }}
    </p>
    <ol v-if="report.items.length">
      <li v-for="item in report.items" :key="item.index">
        <div class="row">
          <b>{{ item.index }} · {{ areas[item.area] }}</b>
          <small>{{ states[item.state] }}</small>
        </div>
        <p>{{ rules[item.typeCode] || '请核对报错类型' }} <code>{{ item.typeCode }}</code></p>
        <div class="limits" v-if="Object.keys(item.limits).length">
          <code v-for="(value,key) in item.limits" :key="key">{{ key }} {{ value }}</code>
        </div>
        <p class="advice">{{ candidates[item.candidateKind] || (item.action === 'ask_user'
          ? '请在本机核对业务值，排查时使用脱敏样本。' : '请核对原请求和接口定义。') }}</p>
      </li>
    </ol>
    <div v-if="report.evidence.length" class="evidence">
      <small v-for="fact in report.evidence" :key="fact.code">
        {{ fact.kind === 'error_rule' ? '规则' : '官方文档' }} · {{ facts[fact.code] }}
      </small>
    </div>
    <small v-else-if="report.source === 'paste'">暂无可列出的规则或文档依据。</small>
    <dl>
      <div v-for="(label,key) in checks" :key="key">
        <dt>{{ label }}</dt><dd>{{ report.checks[key] }}</dd>
      </div>
    </dl>
    <div class="actions">
      <button v-for="action in report.next" type="button" :key="action"
        class="ghost" @click="$emit('action',action)">{{ actions[action] }}</button>
    </div>
  </section>
</template>

<style scoped>
.diagnosis{margin:16px 0;padding:16px;background:white;border:1px solid #b6d9cd;border-radius:12px;overflow-wrap:anywhere;font-size:14px}
header,.actions,.limits{flex-wrap:wrap;gap:8px}
strong,.limits{display:flex;align-items:center;gap:6px}
strong,.advice{color:var(--teal)}
.hint{color:#794315;background:#fff5df;border-radius:7px;padding:8px 10px;margin-top:10px}
ol{list-style:none;padding:0;margin:10px 0;max-height:330px;overflow:auto}
li{padding:10px 0;border-top:1px solid var(--line)}
li p,.limits{margin-top:5px}
code{font:12px var(--mono);color:var(--muted);background:var(--wash);padding:2px 5px;border-radius:4px}
.evidence{display:grid;gap:3px}
dl{display:grid;grid-template-columns:repeat(3,1fr);gap:4px;background:var(--wash);border-radius:8px;padding:10px 4px;text-align:center}
dt{font-size:12px;color:var(--muted)}
dd{margin:3px 0 0;font-weight:bold}
.actions{justify-content:flex-start;margin-top:10px}
.ghost{padding:6px 10px;min-height:36px;font-size:13px}
</style>
