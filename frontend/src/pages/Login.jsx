import { useState } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import api from '../services/api'

// ── Cognito helpers ───────────────────────────────────────────────────────────

// Read at call time so the module doesn't capture values before config.js loads
function getCognitoConfig() {
  const region = window.AGENT_STUDIO_CONFIG?.REGION || 'us-east-1'
  const clientId = window.AGENT_STUDIO_CONFIG?.CLIENT_ID || ''
  return { region, clientId, endpoint: `https://cognito-idp.${region}.amazonaws.com/` }
}

async function cognitoRequest(target, body) {
  const { endpoint } = getCognitoConfig()
  const res = await fetch(endpoint, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-amz-json-1.1',
      'X-Amz-Target': `AWSCognitoIdentityProviderService.${target}`,
    },
    body: JSON.stringify(body),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data.message || data.__type || 'Request failed')
  return data
}

function decodeJwtPayload(token) {
  try {
    return JSON.parse(atob(token.split('.')[1]))
  } catch {
    return {}
  }
}

// ── Shared UI atoms ───────────────────────────────────────────────────────────

function Field({ label, type = 'text', value, onChange, autoFocus }) {
  return (
    <div className="space-y-1.5">
      <label className="block text-sm text-muted">{label}</label>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoFocus={autoFocus}
        className="w-full bg-surface border border-border rounded-xl px-4 py-3 text-sm text-primary-text placeholder-faint focus:outline-none focus:border-primary focus:ring-1 focus:ring-primary/40 transition-colors"
      />
    </div>
  )
}

function SubmitButton({ loading, children }) {
  return (
    <button
      type="submit"
      disabled={loading}
      className="w-full py-3 rounded-xl bg-primary hover:bg-primary/90 disabled:opacity-50 disabled:cursor-not-allowed text-white font-semibold text-sm transition-all"
    >
      {loading ? 'Please wait…' : children}
    </button>
  )
}

function ErrorBox({ message }) {
  if (!message) return null
  return (
    <div className="px-4 py-3 rounded-xl bg-red-500/10 border border-red-500/30 text-red-400 text-sm">
      {message}
    </div>
  )
}

// ── Sign In ───────────────────────────────────────────────────────────────────

function SignIn({ onSwitch, onSuccess }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e) {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      const { clientId } = getCognitoConfig()
      const data = await cognitoRequest('InitiateAuth', {
        AuthFlow: 'USER_PASSWORD_AUTH',
        AuthParameters: { USERNAME: email, PASSWORD: password },
        ClientId: clientId,
      })
      const { IdToken, RefreshToken } = data.AuthenticationResult
      const payload = decodeJwtPayload(IdToken)
      onSuccess(IdToken, RefreshToken, payload.sub)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <Field label="Email" type="email" value={email} onChange={setEmail} autoFocus />
      <Field label="Password" type="password" value={password} onChange={setPassword} />
      <ErrorBox message={error} />
      <SubmitButton loading={loading}>Sign in</SubmitButton>
      <p className="text-center text-sm text-muted">
        No account?{' '}
        <button type="button" onClick={onSwitch} className="text-primary hover:underline">
          Create one
        </button>
      </p>
    </form>
  )
}

// ── Sign Up ───────────────────────────────────────────────────────────────────

function SignUp({ onSwitch, onNeedsVerify }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e) {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      const { clientId } = getCognitoConfig()
      await cognitoRequest('SignUp', {
        ClientId: clientId,
        Username: email,
        Password: password,
        UserAttributes: [{ Name: 'email', Value: email }],
      })
      onNeedsVerify(email)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <Field label="Email" type="email" value={email} onChange={setEmail} autoFocus />
      <Field label="Password" type="password" value={password} onChange={setPassword} />
      <p className="text-xs text-muted">Min 8 characters, uppercase, number, and symbol.</p>
      <ErrorBox message={error} />
      <SubmitButton loading={loading}>Create account</SubmitButton>
      <p className="text-center text-sm text-muted">
        Already have an account?{' '}
        <button type="button" onClick={onSwitch} className="text-primary hover:underline">
          Sign in
        </button>
      </p>
    </form>
  )
}

// ── Verify Email ──────────────────────────────────────────────────────────────

function VerifyEmail({ email, onSuccess }) {
  const [code, setCode] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [resent, setResent] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      const { clientId } = getCognitoConfig()
      await cognitoRequest('ConfirmSignUp', {
        ClientId: clientId,
        Username: email,
        ConfirmationCode: code.trim(),
      })
      // Auto sign-in after verification isn't possible without the password here,
      // so redirect back to sign-in
      onSuccess()
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  async function resendCode() {
    try {
      const { clientId } = getCognitoConfig()
      await cognitoRequest('ResendConfirmationCode', { ClientId: clientId, Username: email })
      setResent(true)
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="text-center space-y-1">
        <p className="text-sm text-muted">We sent a 6-digit code to</p>
        <p className="text-sm font-medium text-primary-text">{email}</p>
      </div>
      <Field label="Verification code" value={code} onChange={setCode} autoFocus />
      <ErrorBox message={error} />
      {resent && <p className="text-xs text-success text-center">Code resent!</p>}
      <SubmitButton loading={loading}>Verify email</SubmitButton>
      <p className="text-center text-sm text-muted">
        Didn't get it?{' '}
        <button type="button" onClick={resendCode} className="text-primary hover:underline">
          Resend
        </button>
      </p>
    </form>
  )
}

// ── Main Login page ───────────────────────────────────────────────────────────

export default function Login() {
  const location = useLocation()
  const initialMode = location.state?.mode === 'signup' ? 'signup' : 'signin'
  const [view, setView] = useState(initialMode) // 'signin' | 'signup' | 'verify'
  const [pendingEmail, setPendingEmail] = useState('')
  const navigate = useNavigate()
  const { saveSession } = useAuth()

  async function handleSuccess(idToken, refreshToken, sub) {
    // Store tokens immediately so the api interceptor can send Authorization header
    localStorage.setItem('hirenova_token', idToken)
    if (refreshToken) localStorage.setItem('hirenova_refresh_token', refreshToken)

    // Check onboarding status from the API (not from stale localStorage)
    let onboarded = false
    try {
      const res = await api.get('/dashboard/summary')
      onboarded = res.data.onboarding_completed === true
    } catch {
      // 404 / error → treat as not onboarded
    }

    saveSession(idToken, sub, onboarded)
    navigate(onboarded ? '/dashboard' : '/onboarding')
  }

  function handleNeedsVerify(email) {
    setPendingEmail(email)
    setView('verify')
  }

  const titles = {
    signin: 'Welcome back',
    signup: 'Create your account',
    verify: 'Check your email',
  }

  return (
    <div className="min-h-screen bg-bg flex items-center justify-center px-4">
      <div className="w-full max-w-sm">
        {/* Logo */}
        <div className="text-center mb-8">
          <h1 className="text-2xl font-bold text-primary-text">HireNova.ai</h1>
          <p className="text-sm text-muted mt-1">Your digital team, always on</p>
        </div>

        {/* Card */}
        <div className="bg-surface border border-border rounded-2xl p-8 shadow-xl">
          <h2 className="text-lg font-semibold text-primary-text mb-6">{titles[view]}</h2>

          {view === 'signin' && (
            <SignIn onSwitch={() => setView('signup')} onSuccess={handleSuccess} />
          )}
          {view === 'signup' && (
            <SignUp onSwitch={() => setView('signin')} onNeedsVerify={handleNeedsVerify} />
          )}
          {view === 'verify' && (
            <VerifyEmail email={pendingEmail} onSuccess={() => setView('signin')} />
          )}
        </div>
      </div>
    </div>
  )
}
