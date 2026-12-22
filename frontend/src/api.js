export function api(path, payload) {
  return request('/ask/' + path, payload)
}

export function casesApi(path, payload, method) {
  return request('/cases' + path, payload, method)
}

async function request(url, payload, method = 'POST') {
  const res = await fetch(url, payload === undefined ? {cache:'no-store'} : {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data) {
    const detail = data?.detail
    if (typeof detail === 'string') throw new Error(detail)
    if (Array.isArray(detail)) {
      const item = detail[0]
      throw new Error(item.loc.join('.') + ' · ' + item.msg)
    }
    throw new Error('服务没有返回有效结果，请确认后端已启动。')
  }
  return data
}

export function parseJSON(text, label) {
  try { return JSON.parse(text) }
  catch { throw new Error(label + ' 的 JSON 格式有误，请检查引号和逗号。') }
}

export function contract(form) {
  if (!form.path.trim()) throw new Error('请填写实际请求路径。')
  return { document: parseJSON(form.spec, 'OpenAPI 文件'), method: form.method, path: form.path.trim() }
}

export const pretty = value => JSON.stringify(value, null, 2)
