import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, refreshSession, setAccessToken, setActiveOrganizationId, setSessionExpiredHandler } from '../api/client.js'

const AuthContext = createContext(null)

function readPreferredOrganization() {
  try { return localStorage.getItem('peopleops.activeOrganizationId') } catch { return null }
}

function rememberOrganization(id) {
  try { localStorage.setItem('peopleops.activeOrganizationId', id) } catch { /* The active context still lives in memory. */ }
}

function clearRememberedOrganization() {
  try { localStorage.removeItem('peopleops.activeOrganizationId') } catch { /* Clearing in-memory session state is still sufficient. */ }
}

export function AuthProvider({ children }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState(null)
  const [organizations, setOrganizations] = useState([])
  const [activeOrganization, setActiveOrganization] = useState(null)
  const [loading, setLoading] = useState(true)

  const clearSession = useCallback(() => {
    setAccessToken(null)
    setActiveOrganizationId(null)
    setUser(null)
    setOrganizations([])
    setActiveOrganization(null)
    clearRememberedOrganization()
    queryClient.clear()
  }, [queryClient])

  useEffect(() => { setSessionExpiredHandler(clearSession) }, [clearSession])

  const loadOrganizations = useCallback(async (preferredId) => {
    const result = await api.request('/organizations')
    setOrganizations(result)
    const remembered = preferredId || readPreferredOrganization()
    const selected = result.find((item) => item.id === remembered) || result[0] || null
    if (selected) {
      const context = await api.request(`/organizations/${selected.id}/switch`, { method: 'POST' })
      setActiveOrganization(context)
      setActiveOrganizationId(context.id)
      rememberOrganization(context.id)
    } else {
      setActiveOrganization(null)
      setActiveOrganizationId(null)
    }
    return result
  }, [])

  useEffect(() => {
    let mounted = true
    refreshSession().then(async (session) => {
      if (!mounted) return
      setUser(session.user)
      await loadOrganizations()
    }).catch(() => {
      setAccessToken(null)
      if (mounted) clearSession()
    }).finally(() => { if (mounted) setLoading(false) })
    return () => { mounted = false }
  }, [clearSession, loadOrganizations])

  const authenticate = useCallback(async (path, values) => {
    const session = await api.request(path, { method: 'POST', body: values })
    setAccessToken(session.access_token)
    setUser(session.user)
    await loadOrganizations()
  }, [loadOrganizations])

  const login = useCallback((values) => authenticate('/auth/login', values), [authenticate])
  const register = useCallback((values) => authenticate('/auth/register', values), [authenticate])

  const logout = useCallback(async () => {
    try { await api.logout() } finally { clearSession() }
  }, [clearSession])

  const switchOrganization = useCallback(async (id) => {
    if (!organizations.some((item) => item.id === id)) throw new Error('You do not belong to that organization.')
    const context = await api.request(`/organizations/${id}/switch`, { method: 'POST' })
    setActiveOrganization(context)
    setActiveOrganizationId(context.id)
    rememberOrganization(context.id)
    queryClient.clear()
    await loadOrganizations(context.id)
  }, [loadOrganizations, organizations, queryClient])

  const refreshOrganizations = useCallback(() => loadOrganizations(activeOrganization?.id), [activeOrganization?.id, loadOrganizations])

  const value = useMemo(() => ({ user, organizations, activeOrganization, loading, login, register, logout, switchOrganization, refreshOrganizations }),
    [user, organizations, activeOrganization, loading, login, register, logout, switchOrganization, refreshOrganizations])
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider')
  return context
}
