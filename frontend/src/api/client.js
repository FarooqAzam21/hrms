const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1'
let accessToken = null
let activeOrganizationId = null
let onSessionExpired = () => {}
let refreshPromise = null

export class ApiError extends Error {
  constructor(status, body) {
    const detail = body?.detail
    const message = detail?.message || body?.error?.message || (Array.isArray(detail) ? detail.map((item) => item.msg).join(', ') : detail)
    super(typeof message === 'string' ? message : 'Request failed')
    this.name = 'ApiError'
    this.status = status
    this.code = body?.detail?.code || body?.error?.code
    this.body = body
  }
}

export function setAccessToken(value) { accessToken = value }
export function setActiveOrganizationId(value) { activeOrganizationId = value || null }
export function setSessionExpiredHandler(handler) { onSessionExpired = handler }

function csrfCookie() {
  return document.cookie.split('; ').find((part) => part.startsWith('peopleops_csrf='))?.split('=').slice(1).join('=') || ''
}

async function parseResponse(response) {
  if (response.status === 204) return null
  const text = await response.text()
  try { return text ? JSON.parse(text) : null } catch { return { detail: text || 'Invalid server response' } }
}

async function rawRequest(path, options = {}) {
  const headers = new Headers(options.headers || {})
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: 'include',
    body: options.body && typeof options.body !== 'string' && !(options.body instanceof FormData) ? JSON.stringify(options.body) : options.body,
  })
  const body = await parseResponse(response)
  if (!response.ok) throw new ApiError(response.status, body)
  return body
}

export async function refreshSession() {
  if (!refreshPromise) {
    refreshPromise = rawRequest('/auth/refresh', {
      method: 'POST', headers: { 'X-CSRF-Token': csrfCookie() },
    }).then((result) => {
      accessToken = result.access_token
      return result
    }).finally(() => { refreshPromise = null })
  }
  return refreshPromise
}

async function request(path, options = {}, canRefresh = true) {
  const headers = new Headers(options.headers || {})
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  if (activeOrganizationId && !path.startsWith('/organizations')) headers.set('X-Organization-ID', activeOrganizationId)
  try {
    return await rawRequest(path, { ...options, headers })
  } catch (error) {
    if (error.status === 401 && canRefresh && !path.startsWith('/auth/')) {
      try {
        await refreshSession()
        return request(path, options, false)
      } catch (refreshError) {
        accessToken = null
        onSessionExpired()
        throw refreshError
      }
    }
    throw error
  }
}

export const api = {
  request,
  async download(path) {
    const fetchFile = async () => {
      const headers = new Headers()
      if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
      if (activeOrganizationId && !path.startsWith('/organizations')) headers.set('X-Organization-ID', activeOrganizationId)
      return fetch(`${API_BASE}${path}`, { headers, credentials: 'include' })
    }
    let response = await fetchFile()
    if (response.status === 401) {
      try { await refreshSession(); response = await fetchFile() }
      catch (error) { accessToken = null; onSessionExpired(); throw error }
    }
    if (!response.ok) throw new ApiError(response.status, await parseResponse(response))
    return response.blob()
  },
  async logout() {
    return rawRequest('/auth/logout', { method: 'POST', headers: { 'X-CSRF-Token': csrfCookie() } })
  },
}
