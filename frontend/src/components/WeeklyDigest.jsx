import { useState, useEffect } from 'react'
import { formatDistanceToNow } from 'date-fns'
import api from '../services/api'

// ── Stat pill ─────────────────────────────────────────────────────────────────

function StatPill({ value, label, color = 'text-[#e8e8f0]' }) {
  return (
    <div className="flex flex-col items-center gap-0.5 px-4 py-3 bg-surface-hover rounded-lg border border-border min-w-[72px]">
      <span className={`text-xl font-bold ${color}`}>{value}</span>
      <span className="text-[10px] text-faint uppercase tracking-wider">{label}</span>
    </div>
  )
}

// ── Loading skeleton ──────────────────────────────────────────────────────────

function DigestSkeleton() {
  return (
    <div className="space-y-3 animate-pulse">
      <div className="h-5 bg-surface-hover rounded w-2/3" />
      <div className="h-3 bg-surface-hover rounded w-full" />
      <div className="h-3 bg-surface-hover rounded w-5/6" />
      <div className="h-3 bg-surface-hover rounded w-4/5" />
    </div>
  )
}

// ── Empty state ───────────────────────────────────────────────────────────────

function DigestEmpty() {
  return (
    <div className="text-center py-6">
      <p className="text-sm text-muted">
        Your first weekly digest will arrive Monday at 7 AM.
      </p>
      <p className="text-xs text-faint mt-1">
        Run the Weekly Digest agent manually to generate one now.
      </p>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function WeeklyDigest() {
  const [digest, setDigest] = useState(null)
  const [loading, setLoading] = useState(true)
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    api.get('/digest/latest')
      .then(({ data }) => setDigest(data))
      .catch(() => setDigest(null))
      .finally(() => setLoading(false))
  }, [])

  if (loading) return <DigestSkeleton />
  if (!digest) return <DigestEmpty />

  const stats = digest.stats || {}
  const hoursStr = parseFloat(digest.hours_saved || 0).toFixed(1)
  const timeAgo = digest.created_at
    ? formatDistanceToNow(new Date(digest.created_at), { addSuffix: true })
    : ''

  return (
    <div className="space-y-4">
      {/* Header row: hours saved + meta */}
      <div className="flex items-end justify-between gap-4">
        <div>
          <span className="text-3xl font-bold text-primary">{hoursStr}</span>
          <span className="text-sm text-muted ml-1.5">hrs saved last week</span>
        </div>
        {timeAgo && (
          <span className="text-xs text-faint font-mono">{timeAgo}</span>
        )}
      </div>

      {/* Stat pills */}
      <div className="flex gap-2 flex-wrap">
        <StatPill value={stats.emails_handled ?? 0}       label="Emails"    color="text-accent" />
        <StatPill value={stats.leads_researched ?? 0}     label="Leads"     color="text-warning" />
        <StatPill value={stats.follow_ups_identified ?? 0} label="Follow-Ups" color="text-primary" />
        <StatPill value={stats.meetings_prepped ?? 0}     label="Meetings"  color="text-success" />
        <StatPill value={stats.drafts_created ?? 0}       label="Drafts"    />
      </div>

      {/* Narrative */}
      {digest.narrative && (
        <div>
          <p
            className={[
              'text-sm text-[#e8e8f0] leading-relaxed',
              !expanded ? 'line-clamp-4' : '',
            ].join(' ')}
          >
            {digest.narrative}
          </p>
          {digest.narrative.length > 200 && (
            <button
              onClick={() => setExpanded((v) => !v)}
              className="text-xs text-primary hover:text-primary/80 mt-1.5 transition-colors"
            >
              {expanded ? 'Show less' : 'Read more'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
