import { formatDistanceToNow } from 'date-fns'

const ACTION_ICONS = {
  email_classified: '📧',
  draft_created: '✍️',
  lead_researched: '🔍',
  follow_up_identified: '🔄',
  meeting_prepped: '📅',
  digest_sent: '📊',
  invoice_tracked: '🧾',
}

const STATUS_COLORS = {
  completed: 'text-success',
  pending_approval: 'text-warning',
  approved: 'text-accent',
  rejected: 'text-danger',
}

function ActivityItem({ activity }) {
  const icon = ACTION_ICONS[activity.action_type] ?? '⚡'
  const timeAgo = activity.created_at
    ? formatDistanceToNow(new Date(activity.created_at), { addSuffix: true })
    : ''
  const statusColor = STATUS_COLORS[activity.status] ?? 'text-muted'

  return (
    <div className="flex items-start gap-3 py-3 border-b border-border last:border-0 animate-fade-in">
      <span className="text-base mt-0.5 select-none">{icon}</span>
      <div className="flex-1 min-w-0">
        <p className="text-sm text-[#e8e8f0] leading-snug">{activity.summary}</p>
        <div className="flex items-center gap-2 mt-1">
          <span className="text-xs text-faint font-mono">{timeAgo}</span>
          {activity.status && activity.status !== 'completed' && (
            <span className={`text-xs font-medium ${statusColor}`}>
              {activity.status.replace(/_/g, ' ')}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}

export default function ActivityFeed({ activities, loading }) {
  if (loading) {
    return (
      <div className="space-y-3">
        {[...Array(4)].map((_, i) => (
          <div key={i} className="h-12 bg-surface-hover rounded-lg animate-pulse" />
        ))}
      </div>
    )
  }

  if (!activities.length) {
    return (
      <p className="text-sm text-muted text-center py-8">
        No activity yet — your agents are warming up.
      </p>
    )
  }

  return (
    <div>
      {activities.map((a) => (
        <ActivityItem key={a.activity_id ?? a.SK ?? `${a.created_at}-${a.action_type}`} activity={a} />
      ))}
    </div>
  )
}
