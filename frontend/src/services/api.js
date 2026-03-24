import axios from 'axios'

// baseURL is resolved lazily per-request so it's never captured before config.js runs
const api = axios.create({ timeout: 15000 })
api.interceptors.request.use((config) => {
  if (!config.baseURL && !config.url?.startsWith('http')) {
    config.baseURL =
      window.AGENT_STUDIO_CONFIG?.API_URL || import.meta.env.VITE_API_URL || '/api'
  }
  return config
})

// Attach JWT on every request
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('hirenova_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// ── 401 token refresh + retry ────────────────────────────────────────────────

let _refreshing = null  // shared promise so concurrent requests wait on the same refresh

async function refreshCognitoToken() {
  const refreshToken = localStorage.getItem('hirenova_refresh_token')
  if (!refreshToken) throw new Error('No refresh token')

  const region = window.AGENT_STUDIO_CONFIG?.REGION || 'us-east-1'
  const clientId = window.AGENT_STUDIO_CONFIG?.CLIENT_ID || ''
  const endpoint = `https://cognito-idp.${region}.amazonaws.com/`

  const res = await fetch(endpoint, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-amz-json-1.1',
      'X-Amz-Target': 'AWSCognitoIdentityProviderService.InitiateAuth',
    },
    body: JSON.stringify({
      AuthFlow: 'REFRESH_TOKEN_AUTH',
      AuthParameters: { REFRESH_TOKEN: refreshToken },
      ClientId: clientId,
    }),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data.message || data.__type || 'Token refresh failed')

  const newIdToken = data.AuthenticationResult.IdToken
  localStorage.setItem('hirenova_token', newIdToken)
  return newIdToken
}

api.interceptors.response.use(
  (res) => res,
  async (err) => {
    const original = err.config
    if (err.response?.status === 401 && !original._retried) {
      original._retried = true
      try {
        if (!_refreshing) {
          _refreshing = refreshCognitoToken().finally(() => { _refreshing = null })
        }
        const newToken = await _refreshing
        original.headers.Authorization = `Bearer ${newToken}`
        return api(original)
      } catch {
        // Refresh failed — clear session and redirect to login
        localStorage.removeItem('hirenova_token')
        localStorage.removeItem('hirenova_refresh_token')
        localStorage.removeItem('hirenova_user_id')
        localStorage.removeItem('hirenova_onboarding_completed')
        window.location.href = '/login'
        return Promise.reject(err)
      }
    }
    const message = err.response?.data?.message || err.message || 'Request failed'
    return Promise.reject(new Error(message))
  }
)

export default api
