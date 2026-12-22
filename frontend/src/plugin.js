// Keep the local session in memory. Never put it in a URL or persistent storage.
export function createClient(send = (...args) => fetch(...args)) {
  let token
  async function request(path, method = 'GET') {
    const headers = { 'X-Assistant-UI': '1' }
    if (token) headers['X-Assistant-Session'] = token
    const result = await send('/ask/plugin/' + path, { method, headers, cache: 'no-store' })
    const data = await result.json().catch(() => null)
    if (!result.ok || !data) {
      if (result.status === 403) token = undefined
      const message = data?.detail
      throw new Error(typeof message === 'string' && message !== 'Not Found'
        ? message : '本机插件尚未连接，请用 start_plugin_demo.cmd 启动。')
    }
    return data
  }
  return async (path, method) => {
    if (!token) token = (await request('session')).session
    return request(path, method)
  }
}

export function asQuestion(event) {
  return { response: { detail: event.suggestions.map(({ target, type }) => ({ loc: target, type })) } }
}

export function byId(rows, query) {
  const value = query.trim().toLowerCase()
  return rows.filter(row => row.diagnostic_id.includes(value))
}
