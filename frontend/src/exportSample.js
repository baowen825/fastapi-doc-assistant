// Produce inert examples from the same confirmed snapshot. Never submit them.
const quoted = value => "'" + value.replaceAll("'", "'\\''") + "'"

export function examples(origin, req, headers) {
  if (!/^https?:\/\/[^/?#\s@]+$/i.test(origin) || !/^\/(?!\/)/.test(req.path)
      || /[\\\s?#{}]/.test(req.path) || !/^(POST|GET|PUT|PATCH|DELETE|HEAD|OPTIONS)$/.test(req.method)) {
    throw new Error('网址不适合生成示例。')
  }
  const params = new URLSearchParams()
  for (const [key,value] of Object.entries(req.query || {})) {
    for (const item of [value].flat()) params.append(key,item)
  }
  const url = origin + req.path + (params.size ? '?' + params : '')
  const body = Object.hasOwn(req,'body') ? JSON.stringify(req.body) : undefined
  const kept = Object.entries(headers).filter(([k,v]) =>
    !/^(host|content-length|transfer-encoding|authorization|proxy-authorization|cookie|x-api-key)$/i.test(k)
    && v !== '[已隐藏]')
  if (kept.some(([name,value]) => !/^[A-Za-z0-9_-]+$/.test(name) || /[\r\n\0]/.test(value))) {
    throw new Error('请检查请求头后再生成示例。')
  }
  if (body !== undefined && !kept.some(([name])=>name.toLowerCase()==='content-type')) {
    kept.push(['Content-Type','application/json'])
  }
  const curl = ['curl -X ' + req.method, quoted(url),
    ...kept.map(([name,value]) => '-H ' + quoted(name + ': ' + value))]
  if (body !== undefined) curl.push('--data-raw ' + quoted(body))
  const python = ['import httpx', '', 'response = httpx.request(',
    '    ' + JSON.stringify(req.method) + ', ' + JSON.stringify(url) + ',',
    '    headers=' + JSON.stringify(Object.fromEntries(kept)) + ',']
  if (body !== undefined) python.push('    content=' + JSON.stringify(body) + '.encode("utf-8"),')
  python.push('    timeout=10,', ')', 'print(response.status_code, response.text)')
  return {url, curl:curl.join(' \\\n  '), python:python.join('\n')}
}
