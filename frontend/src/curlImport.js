// A small, literal subset of Bash curl. No process, network or file access.
const methods = new Set(['GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS'])
const maxChars = 100000

function fail(message) {
  // Never put a pasted value or a native parser's error message in the UI.
  throw new Error(message)
}

function words(input) {
  if (input.length > maxChars) fail('curl 超过 10 万字符，请缩小请求。')
  const text = input.trim().replace(/\r\n/g, '\n')
  if (/[\x00-\x08\x0b-\x1f\x7f]|\x60|\$\(/.test(text)) fail('不支持控制字符或命令替换。')
  let word = '', quote = '', started = false
  const args = []
  function finish() {
    if (started) args.push(word)
    word = ''
    started = false
  }
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quote !== "'" && c === '\\') {
      const next = text[++i]
      if (next === undefined) fail('命令末尾的反斜杠缺少续行内容。')
      if (next === '\n') continue
      if (quote === '"' && !/["\\$]/.test(next)) word += '\\'
      word += next
      started = true
    } else if (quote !== "'" && c === '$') {
      fail('不支持变量或命令替换，请粘贴字面值。')
    } else if (quote) {
      if (c === quote) quote = ''
      else word += c
    } else if (c === "'" || c === '"') {
      quote = c
      started = true
    } else if (c === ' ' || c === '\t') {
      finish()
    } else {
      if (/[\n;&|<>()#{}*~]/.test(c)) fail('请只粘贴一条 Bash curl，用单引号包住网址和 JSON。')
      word += c
      started = true
    }
  }
  if (quote) fail('引号没有配对，请检查复制的内容。')
  finish()
  if (args.shift() !== 'curl') fail('请输入以 curl 开头的单条 Bash 命令。')
  return args
}

function readOptions(args) {
  let method, url, data
  const headers = new Map()
  const names = new Set()
  for (let i = 0; i < args.length; i++) {
    const flag = args[i]
    if (!flag.startsWith('-')) {
      if (url !== undefined) fail('只能导入一个网址。')
      url = flag
      continue
    }
    if (!['-X','--request','-H','--header','-d','--data','--data-raw'].includes(flag)) {
      fail('不支持此 curl 选项。请只保留网址、请求方法、请求头和 JSON 请求体。')
    }
    const value = args[++i]
    if (!value) fail('curl 选项缺少参数。')
    if (value.trimStart().startsWith('@')) fail('不支持从文件读取内容，请直接粘贴 JSON。')
    if (flag === '-X' || flag === '--request') {
      if (method || !methods.has(value)) fail('请指定一种受支持的大写 HTTP 方法。')
      method = value
    } else if (flag === '-H' || flag === '--header') {
      const colon = value.indexOf(':')
      const key = value.slice(0, colon)
      if (colon < 1 || !/^[A-Za-z0-9_-]+$/.test(key) || /[\r\n]/.test(value)) {
        fail('请求头格式有误，请用单行的「名称: 值」。')
      }
      if (names.has(key.toLowerCase())) fail('不支持同名请求头，请先核对。')
      names.add(key.toLowerCase())
      headers.set(key, value.slice(colon + 1).trim())
    } else {
      if (data !== undefined) fail('请只提供一个 JSON 请求体。')
      data = value
    }
  }
  return { method: method || (data === undefined ? 'GET' : 'POST'), url, headers, data }
}

function readURL(raw) {
  if (!/^https?:\/\/[^/?#]/i.test(raw || '') || /[\s\\#{}]/.test(raw)) {
    fail('请填写完整的 HTTP 或 HTTPS 网址，去掉片段和模板。')
  }
  if (/^https?:\/\/[^/?]*@/i.test(raw)) fail('请删除网址中的登录信息。')
  let url
  try {
    url = new URL(raw)
    decodeURIComponent(raw)
  } catch {
    fail('网址或百分号编码有误，请检查后再试。')
  }
  const path = raw.split('?')[0].replace(/^https?:\/\/[^/]+/i, '')
  if (/\[[^\]]*-[^\]]*\]/.test(raw)) fail('只支持一个网址，请去掉 curl 范围表达式。')
  if (path.startsWith('//') || url.pathname.length > 1024 || /(^|\/)\.{1,2}(\/|$)/.test(decodeURIComponent(path))) {
    fail('请使用明确的路径，去掉相对路径并检查长度。')
  }
  const params = new Map()
  for (const [key, value] of url.searchParams) {
    if (!params.has(key)) params.set(key, [])
    params.get(key).push(value)
  }
  const query = Object.fromEntries(Array.from(params, ([key, values]) =>
    [key, values.length === 1 ? values[0] : values]))
  return { origin:url.origin, path:url.pathname, query }
}

function json(text, name) {
  try { return JSON.parse(text) }
  catch { fail(name + '需要合法的 JSON，请检查引号和逗号。') }
}

export function isPrivateKey(key) {
  const words = key.replace(/([a-z0-9])([A-Z])/g, "$1_$2")
  const normalized = key.toLowerCase().replace(/[-_.\s]/g, '')
  return /authorization|authcode|authkey|cookie|apikey|accesskey|token|password|passwd|secret|session|signature|email|phone|mobile|fullname|idcard|privatekey|creditcard|address|credential|bearer|passphrase|pincode|securitycode|username|realname|csrf|xsrf|身份证|密码|手机|邮箱|姓名/.test(normalized)
    || /^(auth|xauth|key|pwd|pass|jwt|tel|sid|pin|otp|cvv|ssn)$/.test(normalized)
    || /(?:^|[^a-z0-9])(?:pin|otp|cvv|ssn)(?:$|[^a-z0-9])/i.test(words)
}

export function parseCurl(input) {
  const { method, url, headers, data } = readOptions(words(input))
  const { origin, path, query } = readURL(url)
  let redacted = 0
  function clean(value, key, depth) {
    if (depth > 32) fail('JSON 嵌套过深，请简化请求。')
    if (isPrivateKey(key) || (typeof value === 'string' && /^(bearer|basic)\s+/i.test(value))) {
      redacted++
      return '[已隐藏]'
    }
    if (Array.isArray(value)) return value.map(item => clean(item, '', depth + 1))
    if (value !== null && typeof value === 'object') {
      return Object.fromEntries(Object.entries(value).map(([k,v]) => [k, clean(v,k,depth+1)]))
    }
    if (typeof value === 'number' && (!Number.isFinite(value) ||
        (Number.isInteger(value) && !Number.isSafeInteger(value)))) {
      fail('数值超出浏览器能准确处理的范围，请手动核对。')
    }
    return value
  }
  const sample = {query, headers:Object.fromEntries(headers)}
  if (data !== undefined) sample.body = json(data, '请求体')
  const request = clean(sample, '', 0)
  return { method, origin, path, request, redacted }
}

export function parseErrors(text) {
  if (text.length > maxChars) fail('422 响应超过 10 万字符，请缩小内容。')
  if (!text.trim()) return null
  const items = json(text,'422 响应')?.detail
  if (!Array.isArray(items) || !items.length) fail('请粘贴包含 detail 数组的 422 响应正文。')
  const detail = items.map(item => {
    const {loc, type} = item ?? {}
    if (!Array.isArray(loc) || !['path','body','query'].includes(loc[0]) ||
        !loc.every(x => typeof x === 'string' || (Number.isSafeInteger(x) && x >= 0)) ||
        typeof type !== 'string' || !type.trim()) {
      fail('请核对每一项的 loc 和 type。目前支持 path、query 和 body。')
    }
    return {loc, type}
  })
  return {detail}
}
