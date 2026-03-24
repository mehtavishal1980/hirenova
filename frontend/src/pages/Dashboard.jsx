import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import ValueTracker from '../components/ValueTracker'
import AgentCard from '../components/AgentCard'
import ActivityFeed from '../components/ActivityFeed'
import DraftCard from '../components/DraftCard'
import WeeklyDigest from '../components/WeeklyDigest'
import { useAgents } from '../hooks/useAgents'
import { useActivity } from '../hooks/useActivity'
import { useDrafts } from '../hooks/useDrafts'

// ── Topbar ────────────────────────────────────────────────────────────────────

function Topbar({ onRefresh }) {
  const navigate = useNavigate()
  const { logout } = useAuth()
  const [refreshing, setRefreshing] = useState(false)

  function handleLogout() {
    logout()
    navigate('/')
  }

  async function handleRefresh() {
    setRefreshing(true)
    await onRefresh()
    setTimeout(() => setRefreshing(false), 600)
  }

  return (
    <header className="sticky top-0 z-10 bg-[#0a0a0f]/80 backdrop-blur border-b border-border">
      <div className="max-w-5xl mx-auto px-6 h-14 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-lg font-bold text-[#e8e8f0] tracking-tight">
            HireNova
          </span>
          <span className="text-xs text-muted font-mono">.ai</span>
        </div>
        <div className="flex items-center gap-3">
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="text-xs text-muted hover:text-[#e8e8f0] transition-colors flex items-center gap-1 disabled:opacity-40"
            title="Refresh dashboard"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 20 20"
              fill="currentColor"
              className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`}
            >
              <path
                fillRule="evenodd"
                d="M15.312 11.424a5.5 5.5 0 01-9.201 2.466l-.312-.311h2.433a.75.75 0 000-1.5H3.989a.75.75 0 00-.75.75v4.242a.75.75 0 001.5 0v-2.43l.31.31a7 7 0 0011.712-3.138.75.75 0 00-1.449-.389zm1.23-3.723a.75.75 0 00.219-.53V2.929a.75.75 0 00-1.5 0V5.36l-.31-.31A7 7 0 003.239 8.188a.75.75 0 101.448.389A5.5 5.5 0 0113.89 6.11l.311.31h-2.432a.75.75 0 000 1.5h4.243a.75.75 0 00.53-.219z"
                clipRule="evenodd"
              />
            </svg>
            Refresh
          </button>
          <button
            onClick={() => navigate('/settings')}
            className="text-xs text-muted hover:text-[#e8e8f0] transition-colors"
          >
            Settings
          </button>
          <button
            onClick={handleLogout}
            className="text-xs text-muted hover:text-danger transition-colors"
          >
            Logout
          </button>
          <div className="w-8 h-8 rounded-full bg-primary/30 border border-primary/50 flex items-center justify-center text-xs font-medium text-primary">
            V
          </div>
        </div>
      </div>
    </header>
  )
}

// ── Section header ────────────────────────────────────────────────────────────

function SectionHeader({ title, badge, children }) {
  return (
    <div className="flex items-center justify-between mb-3">
      <div className="flex items-center gap-2">
        <h2 className="text-sm font-semibold uppercase tracking-widest text-muted">
          {title}
        </h2>
        {badge != null && (
          <span className="inline-flex items-center justify-center w-5 h-5 rounded-full bg-primary text-white text-xs font-bold">
            {badge}
          </span>
        )}
      </div>
      {children}
    </div>
  )
}

// ── Empty / error states ──────────────────────────────────────────────────────

function EmptyState({ message }) {
  return (
    <p className="text-sm text-muted text-center py-8 bg-surface rounded-xl border border-border">
      {message}
    </p>
  )
}

function ErrorBanner({ message }) {
  return (
    <div className="text-xs text-danger bg-danger/10 border border-danger/20 rounded-lg px-3 py-2">
      {message}
    </div>
  )
}

// ── Agents section ────────────────────────────────────────────────────────────

function AgentsSection({ agents, loading, error, triggerRun, togglePause, activities }) {
  if (loading) {
    return (
      <div className="space-y-2">
        {[...Array(3)].map((_, i) => (
          <div key={i} className="h-16 bg-surface rounded-xl border border-border animate-pulse" />
        ))}
      </div>
    )
  }

  if (error) return <ErrorBanner message={error} />

  if (!agents.length) {
    return <EmptyState message="No agents configured yet." />
  }

  return (
    <div className="space-y-2">
      {agents.map((agent) => (
        <AgentCard
          key={agent.agent_id}
          agent={agent}
          onTriggerRun={triggerRun}
          onTogglePause={togglePause}
          activities={activities}
        />
      ))}
    </div>
  )
}

// ── Drafts section ────────────────────────────────────────────────────────────

function DraftsSection({ drafts, loading, error, approveDraft, rejectDraft, editDraft }) {
  const [showAll, setShowAll] = useState(false)

  if (loading) {
    return (
      <div className="space-y-3">
        {[...Array(2)].map((_, i) => (
          <div key={i} className="h-40 bg-surface rounded-xl border border-border animate-pulse" />
        ))}
      </div>
    )
  }

  if (error) return <ErrorBanner message={error} />

  if (!drafts.length) {
    return <EmptyState message="No pending drafts — all clear!" />
  }

  const visible = showAll ? drafts : drafts.slice(0, 3)

  return (
    <div className="space-y-3">
      {visible.map((draft) => (
        <DraftCard
          key={draft.draft_id ?? draft.SK}
          draft={draft}
          onApprove={approveDraft}
          onReject={rejectDraft}
          onEdit={editDraft}
        />
      ))}
      {drafts.length > 3 && (
        <button
          onClick={() => setShowAll((v) => !v)}
          className="w-full text-xs text-muted hover:text-[#e8e8f0] py-2 border border-border rounded-xl hover:border-border-active transition-colors"
        >
          {showAll ? 'Show less' : `Show ${drafts.length - 3} more`}
        </button>
      )}
    </div>
  )
}

// ── Dashboard page ────────────────────────────────────────────────────────────

export default function Dashboard() {
  const { activities, stats, loading: activityLoading, refresh: refreshActivity } = useActivity(20)
  const { agents, loading: agentsLoading, error: agentsError, triggerRun: _triggerRun, togglePause, refresh: refreshAgents } = useAgents()

  // Wrap triggerRun to aggressively refresh the activity feed after firing.
  // Polls every 3s for the first 30s (fast agents finish in ~5-10s),
  // then less frequently up to 90s for slow agents (lead scout, weekly digest).
  const triggerRun = async (agentId) => {
    const result = await _triggerRun(agentId)
    const delays = [3000, 6000, 9000, 12000, 15000, 20000, 25000, 30000, 45000, 60000, 90000]
    delays.forEach((delay) =>
      setTimeout(() => { refreshActivity(); refreshAgents(); refreshDrafts() }, delay)
    )
    return result
  }
  const { drafts, loading: draftsLoading, error: draftsError, approveDraft, rejectDraft, editDraft, refresh: refreshDrafts } = useDrafts()

  async function refreshAll() {
    await Promise.all([refreshActivity(), refreshAgents(), refreshDrafts()])
  }

  return (
    <div className="min-h-screen bg-[#0a0a0f]">
      <Topbar onRefresh={refreshAll} />

      <main className="max-w-5xl mx-auto px-6 py-8 space-y-10">
        {/* Value Tracker */}
        <ValueTracker stats={stats} />

        {/* Weekly Digest */}
        <div>
          <SectionHeader title="Last Week's Digest" />
          <div className="bg-surface border border-border rounded-xl px-5 py-5">
            <WeeklyDigest />
          </div>
        </div>

        {/* Agents + Pending Approvals side by side on wide screens */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          {/* Your Agents */}
          <div>
            <SectionHeader title="Your Agents" />
            <AgentsSection
              agents={agents}
              loading={agentsLoading}
              error={agentsError}
              triggerRun={triggerRun}
              togglePause={togglePause}
              activities={activities}
            />
          </div>

          {/* Pending Approvals */}
          <div>
            <SectionHeader
              title="Pending Approvals"
              badge={drafts.length || null}
            />
            <DraftsSection
              drafts={drafts}
              loading={draftsLoading}
              error={draftsError}
              approveDraft={approveDraft}
              rejectDraft={rejectDraft}
              editDraft={editDraft}
            />
          </div>
        </div>

        {/* Activity Feed */}
        <div>
          <SectionHeader title="Recent Activity">
            <span className="text-xs text-faint">auto-refreshes every 30s</span>
          </SectionHeader>
          <div className="bg-surface border border-border rounded-xl px-5 py-1">
            <ActivityFeed activities={activities} loading={activityLoading} />
          </div>
        </div>
      </main>
    </div>
  )
}
