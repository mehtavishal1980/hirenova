import { useState } from 'react'

const DRAFT_TYPE_LABELS = {
  email_reply: 'Email Reply',
  follow_up_email: 'Follow-Up',
  meeting_brief: 'Meeting Brief',
}

export default function DraftCard({ draft, onApprove, onReject, onEdit }) {
  const [mode, setMode] = useState('view') // 'view' | 'edit' | 'loading'
  const [editedBody, setEditedBody] = useState(draft.body ?? '')
  const [error, setError] = useState(null)

  const typeLabel = DRAFT_TYPE_LABELS[draft.draft_type] ?? draft.draft_type

  async function handleApprove() {
    setMode('loading')
    setError(null)
    try {
      await onApprove(draft.draft_id)
    } catch (err) {
      setError(err.message)
      setMode('view')
    }
  }

  async function handleReject() {
    setMode('loading')
    setError(null)
    try {
      await onReject(draft.draft_id)
    } catch (err) {
      setError(err.message)
      setMode('view')
    }
  }

  async function handleSaveEdit() {
    setMode('loading')
    setError(null)
    try {
      await onEdit(draft.draft_id, editedBody)
      setMode('view')
    } catch (err) {
      setError(err.message)
      setMode('edit')
    }
  }

  return (
    <div className="bg-surface border border-border rounded-xl p-5 space-y-4 animate-fade-in">
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-primary/20 text-primary">
              {typeLabel}
            </span>
          </div>
          <p className="mt-2 font-semibold text-[#e8e8f0] text-sm leading-snug">
            {draft.subject}
          </p>
          <p className="text-xs text-muted mt-0.5">To: {draft.recipient}</p>
        </div>
      </div>

      {/* Body */}
      {mode === 'edit' ? (
        <textarea
          className="w-full bg-surface-hover border border-border rounded-lg px-3 py-2.5 text-sm text-[#e8e8f0] font-mono resize-none focus:outline-none focus:border-primary transition-colors"
          rows={6}
          value={editedBody}
          onChange={(e) => setEditedBody(e.target.value)}
        />
      ) : (
        <p className="text-sm text-[#e8e8f0] whitespace-pre-wrap leading-relaxed bg-surface-hover rounded-lg px-3 py-2.5 font-mono max-h-40 overflow-y-auto">
          {draft.body}
        </p>
      )}

      {error && <p className="text-xs text-danger">{error}</p>}

      {/* Actions */}
      <div className="flex items-center gap-2">
        {mode === 'edit' ? (
          <>
            <button
              onClick={handleSaveEdit}
              className="px-4 py-2 text-sm font-medium rounded-lg bg-primary text-white hover:bg-primary/90 transition-colors"
            >
              Save &amp; Approve
            </button>
            <button
              onClick={() => { setMode('view'); setEditedBody(draft.body) }}
              className="px-4 py-2 text-sm font-medium rounded-lg border border-border text-muted hover:text-[#e8e8f0] hover:border-border-active transition-colors"
            >
              Cancel
            </button>
          </>
        ) : (
          <>
            <button
              onClick={handleApprove}
              disabled={mode === 'loading'}
              className="px-4 py-2 text-sm font-medium rounded-lg bg-success/20 text-success hover:bg-success/30 disabled:opacity-40 transition-colors"
            >
              {mode === 'loading' ? '…' : 'Approve'}
            </button>
            <button
              onClick={() => setMode('edit')}
              disabled={mode === 'loading'}
              className="px-4 py-2 text-sm font-medium rounded-lg bg-primary/20 text-primary hover:bg-primary/30 disabled:opacity-40 transition-colors"
            >
              Edit
            </button>
            <button
              onClick={handleReject}
              disabled={mode === 'loading'}
              className="px-4 py-2 text-sm font-medium rounded-lg bg-danger/20 text-danger hover:bg-danger/30 disabled:opacity-40 transition-colors"
            >
              Reject
            </button>
          </>
        )}
      </div>
    </div>
  )
}
