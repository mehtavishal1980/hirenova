import { useState, useEffect } from 'react'

/**
 * Minimal auth state hook.
 * In production this wraps the Cognito SDK (amazon-cognito-identity-js).
 * For now it reads the token that gets written to localStorage after login.
 */
export function useAuth() {
  const [token, setToken] = useState(() => localStorage.getItem('hirenova_token'))
  const [userId, setUserId] = useState(() => localStorage.getItem('hirenova_user_id'))
  const [onboardingCompleted, setOnboardingCompleted] = useState(
    () => localStorage.getItem('hirenova_onboarding_completed') === 'true'
  )

  function saveSession(idToken, uid, onboarded = false) {
    localStorage.setItem('hirenova_token', idToken)
    localStorage.setItem('hirenova_user_id', uid)
    localStorage.setItem('hirenova_onboarding_completed', String(onboarded))
    setToken(idToken)
    setUserId(uid)
    setOnboardingCompleted(onboarded)
  }

  function markOnboardingComplete() {
    localStorage.setItem('hirenova_onboarding_completed', 'true')
    setOnboardingCompleted(true)
  }

  function logout() {
    localStorage.removeItem('hirenova_token')
    localStorage.removeItem('hirenova_refresh_token')
    localStorage.removeItem('hirenova_user_id')
    localStorage.removeItem('hirenova_onboarding_completed')
    setToken(null)
    setUserId(null)
    setOnboardingCompleted(false)
  }

  const isAuthenticated = Boolean(token)

  return {
    token,
    userId,
    isAuthenticated,
    onboardingCompleted,
    saveSession,
    markOnboardingComplete,
    logout,
  }
}
