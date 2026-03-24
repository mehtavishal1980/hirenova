import { useState, useEffect, useCallback, useRef } from 'react'
import api from '../services/api'

const POLL_INTERVAL = 30_000 // 30 seconds

export function useActivity(limit = 20) {
  const [activities, setActivities] = useState([])
  const [stats, setStats] = useState({ hours_saved: 0, emails_handled: 0, leads_found: 0 })
  const [loading, setLoading] = useState(true)
  const intervalRef = useRef(null)

  const fetchActivity = useCallback(async () => {
    try {
      const [actRes, statsRes] = await Promise.all([
        api.get(`/activity?limit=${limit}`),
        api.get('/activity/stats'),
      ])
      setActivities(actRes.data.activities ?? actRes.data)
      setStats(statsRes.data)
    } catch {
      // non-fatal — keep stale data
    } finally {
      setLoading(false)
    }
  }, [limit])

  useEffect(() => {
    fetchActivity()
    intervalRef.current = setInterval(fetchActivity, POLL_INTERVAL)
    return () => clearInterval(intervalRef.current)
  }, [fetchActivity])

  return { activities, stats, loading, refresh: fetchActivity }
}
