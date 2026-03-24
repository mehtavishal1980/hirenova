import { useState, useEffect, useCallback } from 'react'
import api from '../services/api'

export function useDrafts() {
  const [drafts, setDrafts] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const fetchDrafts = useCallback(async () => {
    try {
      const { data } = await api.get('/drafts?status=pending')
      const items = data.drafts ?? data
      // Newest first
      items.sort((a, b) => (b.created_at ?? b.SK ?? '').localeCompare(a.created_at ?? a.SK ?? ''))
      setDrafts(items)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchDrafts()
  }, [fetchDrafts])

  const approveDraft = useCallback(async (draftId) => {
    await api.post(`/drafts/${draftId}/approve`)
    setDrafts((prev) => prev.filter((d) => d.draft_id !== draftId))
  }, [])

  const rejectDraft = useCallback(async (draftId) => {
    await api.post(`/drafts/${draftId}/reject`)
    setDrafts((prev) => prev.filter((d) => d.draft_id !== draftId))
  }, [])

  const editDraft = useCallback(async (draftId, updatedBody) => {
    await api.post(`/drafts/${draftId}/edit`, { body: updatedBody })
    setDrafts((prev) =>
      prev.map((d) => (d.draft_id === draftId ? { ...d, body: updatedBody } : d))
    )
  }, [])

  return {
    drafts,
    loading,
    error,
    approveDraft,
    rejectDraft,
    editDraft,
    refresh: fetchDrafts,
  }
}
