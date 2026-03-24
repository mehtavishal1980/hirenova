import { useState, useEffect, useRef } from 'react'
import { formatDistanceToNow } from 'date-fns'

const AGENT_ICONS = {
  inbox_manager: '📧',
  lead_researcher: '🔍',
  follow_up: '🔄',
  meeting_prep: '📅',
  weekly_digest: '📊',
  invoice_watcher: '🧾',
}

const AGENT_LABELS = {
  inbox_manager: 'Inbox Manager',
  lead_researcher: 'Lead Scout',
  follow_up: 'Follow-Up Agent',
  meeting_prep: 'Meeting Prep',
  weekly_digest: 'Weekly Digest',
  invoice_watcher: 'Invoice Watcher',
}

function StatusDot({ status }) {
  if (status === 'active') {
    return (
      <span className="inline-flex items-center gap-1.5 text-success text-xs font-medium">
        <span className="w-2 h-2 rounded-full bg-success animate-pulse-slow" />
        Active
      </span>
    )
  }
  if (status === 'paused') {
    return (
      <span className="inline-flex items-center gap-1.5 text-muted text-xs font-medium">
        <span className="w-2 h-2 rounded-full bg-muted" />
        Paused
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-warning text-xs font-medium">
      <span className="w-2 h-2 rounded-full bg-warning" />
      Setup Required
    </span>
  )
}

// activities prop: full list from useActivity, passed down so the card can
// detect when a new result from THIS agent appears after triggering.
export default function AgentCard({ agent, onTriggerRun, onTogglePause, activities = [] }) {
  const [running, setRunning] = useState(false)
  const [toggling, setToggling] = useState(false)
  const [runResult, setRunResult] = useState(null)
  const triggerTimeRef = useRef(null)   // ISO timestamp of the last Run Now click
  const timeoutRef = useRef(null)

  const icon = AGENT_ICONS[agent.agent_type] ?? '🤖'
  const label = AGENT_LABELS[agent.agent_type] ?? agent.display_name ?? agent.agent_type

  const lastRun = agent.last_run_at
    ? formatDistanceToNow(new Date(agent.last_run_at), { addSuffix: true })
    : 'Never'

  // Watch the activity feed for a new item from this agent after triggering.
  useEffect(() => {
    if (!triggerTimeRef.current || !running) return

    const newItem = activities.find(
      (a) =>
        a.agent_id === agent.agent_id &&
        a.created_at &&
        new Date(a.created_at) >= triggerTimeRef.current
    )
    if (newItem) {
      setRunResult(newItem.summary)
      setRunning(false)
      clearTimeout(timeoutRef.current)
      triggerTimeRef.current = null
    }
  }, [activities, running, agent.agent_id])

  // Cleanup on unmount
  useEffect(() => () => clearTimeout(timeoutRef.current), [])

  async function handleRun() {
    setRunning(true)
    setRunResult(null)
    triggerTimeRef.current = new Date()

    // Safety net: stop spinner after 90s even if no activity arrives
    timeoutRef.current = setTimeout(() => {
      setRunning(false)
      setRunResult((prev) => prev || 'Done — see activity feed below for details')
      triggerTimeRef.current = null
    }, 90000)

    try {
      await onTriggerRun(agent.agent_id)
      // Keep running=true — the useEffect above clears it when activity arrives
    } catch (err) {
      setRunResult(`Error: ${err.message}`)
      setRunning(false)
      clearTimeout(timeoutRef.current)
      triggerTimeRef.current = null
    }
  }

  async function handleToggle() {
    setToggling(true)
    try {
      await onTogglePause(agent.agent_id, agent.status)
    } finally {
      setToggling(false)
    }
  }

  return (
    <div className="bg-surface border border-border rounded-xl px-5 py-4 hover:border-border-active transition-colors">
      <div className="flex items-center gap-4">
        <span className="text-2xl select-none">{icon}</span>

        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-3">
            <span className="font-semibold text-[#e8e8f0]">{label}</span>
            <StatusDot status={agent.status} />
          </div>
          <div className="text-xs text-muted mt-1 font-mono">
            Last run: {lastRun} &nbsp;·&nbsp; {(agent.total_runs ?? 0).toLocaleString()} runs
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={handleRun}
            disabled={running || agent.status === 'setup_required'}
            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-primary/20 text-primary hover:bg-primary/30 disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex items-center gap-1.5"
          >
            {running && (
              <span className="w-3 h-3 rounded-full border-2 border-primary border-t-transparent animate-spin" />
            )}
            {running ? 'Running…' : 'Run Now'}
          </button>
          <button
            onClick={handleToggle}
            disabled={toggling || agent.status === 'setup_required'}
            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-surface-hover border border-border hover:border-border-active disabled:opacity-40 disabled:cursor-not-allowed text-muted hover:text-[#e8e8f0] transition-colors"
          >
            {toggling ? '…' : agent.status === 'active' ? 'Pause' : 'Resume'}
          </button>
        </div>
      </div>

      {(running || runResult) && (
        <div className="mt-2 ml-10 text-xs font-mono bg-surface-hover rounded-lg px-3 py-1.5 border border-border flex items-center gap-2">
          {running && (
            <span className="w-2.5 h-2.5 rounded-full border-2 border-primary border-t-transparent animate-spin shrink-0" />
          )}
          <span className={running ? 'text-primary' : 'text-muted'}>
            {running ? 'Running — fetching results…' : runResult}
          </span>
        </div>
      )}
    </div>
  )
}
