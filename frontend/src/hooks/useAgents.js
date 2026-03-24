import { useState, useEffect, useCallback } from 'react'
import api from '../services/api'

export function useAgents() {
  const [agents, setAgents] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const fetchAgents = useCallback(async () => {
    try {
      const { data } = await api.get('/agents')
      setAgents(data.agents ?? data)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchAgents()
  }, [fetchAgents])

  const triggerRun = useCallback(async (agentId) => {
    // 120s timeout — agent runs involve Gmail API + LLM calls.
    // The backend invokes the agent Lambda asynchronously and returns 202
    // immediately, so the request usually completes in < 2s, but we set a
    // generous client-side timeout as a safety net.
    const { data } = await api.post(`/agents/${agentId}/run`, undefined, { timeout: 120000 })
    // Poll after 5 s to give the async agent time to update last_run_at
    setTimeout(fetchAgents, 5000)
    return data
  }, [fetchAgents])

  const togglePause = useCallback(async (agentId, currentStatus) => {
    const newStatus = currentStatus === 'active' ? 'paused' : 'active'
    await api.put(`/agents/${agentId}`, { status: newStatus })
    setAgents((prev) =>
      prev.map((a) => (a.agent_id === agentId ? { ...a, status: newStatus } : a))
    )
  }, [])

  return { agents, loading, error, triggerRun, togglePause, refresh: fetchAgents }
}
