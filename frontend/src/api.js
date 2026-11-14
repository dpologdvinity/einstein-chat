// The public demo keeps each browser's conversations apart with a random visitor id, and each visitor brings their
// own Gemini key. Both live only in this browser's localStorage; the key is sent only with messages.
const VISITOR_KEY = 'einstein-visitor-id'
const GEMINI_KEY = 'einstein-gemini-key'

// localStorage, or memory for this page when the browser blocks storage (e.g. in some embedded frames).
const memory = new Map()
export const storage = {
  get(key) {
    try { return window.localStorage.getItem(key) } catch { return memory.get(key) ?? null }
  },
  set(key, value) {
    try { window.localStorage.setItem(key, value) } catch { memory.set(key, value) }
  },
  remove(key) {
    try { window.localStorage.removeItem(key) } catch { memory.delete(key) }
  },
}

function visitorId() {
  let id = storage.get(VISITOR_KEY)
  if (!/^[0-9a-f]{32}$/.test(id || '')) {
    // 32 lowercase hex characters, as the server expects. getRandomValues also works over plain HTTP, where
    // crypto.randomUUID does not exist.
    id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
    storage.set(VISITOR_KEY, id)
  }
  return id
}

export const getGeminiKey = () => storage.get(GEMINI_KEY) || ''
export function setGeminiKey(key) {
  if (key) storage.set(GEMINI_KEY, key)
  else storage.remove(GEMINI_KEY)
}

async function request(path, options = {}, extraHeaders = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { 'Content-Type': 'application/json', 'X-Visitor-Id': visitorId(), ...extraHeaders },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      if (body.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      // non-JSON error body
    }
    const error = new Error(detail)
    error.status = res.status // 401: missing or rejected Gemini key; 429: its quota is spent
    throw error
  }
  return res.json()
}

export const getConfig = () => request('/api/config')
export const listConversations = () => request('/api/conversations')
export const createConversation = (settings = {}) =>
  request('/api/conversations', { method: 'POST', body: JSON.stringify(settings) })
export const getNotes = () => request('/api/memory')
export const saveNotes = (notes) => request('/api/memory', { method: 'PUT', body: JSON.stringify({ notes }) })
export const getConversation = (id) => request(`/api/conversations/${id}`)
// replaceFrom: when editing, the index of the user's message this one replaces (the server drops it and what
// followed only after the new reply succeeds)
export const sendMessage = (id, message, replaceFrom = null) =>
  request(`/api/conversations/${id}/messages`, {
    method: 'POST',
    body: JSON.stringify({ message, replace_from: replaceFrom }),
  }, getGeminiKey() ? { 'X-Gemini-Key': getGeminiKey() } : {})
export const updateConversation = (id, changes) =>
  request(`/api/conversations/${id}`, { method: 'PATCH', body: JSON.stringify(changes) })
export const deleteConversation = (id) => request(`/api/conversations/${id}`, { method: 'DELETE' })
export const rewind = (id, turn) =>
  request(`/api/conversations/${id}/rewind`, { method: 'POST', body: JSON.stringify({ turn }) })
export const branch = (id, turn) =>
  request(`/api/conversations/${id}/branch`, { method: 'POST', body: JSON.stringify({ turn }) })
