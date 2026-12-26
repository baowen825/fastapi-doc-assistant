// Keep the local session in memory. Never put it in a URL or persistent storage.
export function createClient(send = (...args) => fetch(...args)) {
  let token
  async function request(path, method = 'GET', payload) {
    const headers = { 'X-Assistant-UI': '1' }
    if (token) headers['X-Assistant-Session'] = token
    const options = { method, headers, cache: 'no-store' }
    if (payload !== undefined) {
      headers['Content-Type'] = 'application/json'
      options.body = JSON.stringify(payload)
    }
    const result = await send('/ask/plugin/' + path, options)
    const data = await result.json().catch(() => null)
    if (!result.ok || !data) {
      if (result.status === 403) token = undefined
      const message = data?.detail
      const error = new Error(typeof message === 'string' && message !== 'Not Found'
        ? message : '本机插件尚未连接，请用 start_plugin_demo.cmd 启动。')
      error.status = result.status
      throw error
    }
    return data
  }
  return async (path, method, payload) => {
    if (!token) token = (await request('session')).session
    return request(path, method, payload)
  }
}

export function asQuestion(event) {
  return { response: { detail: event.suggestions.map(({ target, type }) => ({ loc: target, type })) } }
}

export function byId(rows, query) {
  const value = query.trim().toLowerCase()
  return rows.filter(row => row.diagnostic_id.includes(value))
}

export function expiredSelection(status, rows, identifier) {
  if (status === 403) return {rows:[], failure:'本机会话已失效，请手动重新连接。', notice:''}
  if (status === 404 && identifier) return {
    rows:rows.filter(row => row.diagnostic_id !== identifier),
    failure:'', notice:'这条故障已过期或清空，请重新选择。',
  }
  return null
}
