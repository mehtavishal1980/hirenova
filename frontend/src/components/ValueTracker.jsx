export default function ValueTracker({ stats }) {
  const metrics = [
    {
      label: 'Hours Saved',
      value: stats.hours_saved ?? 0,
      sub: 'this month',
      color: 'text-primary',
    },
    {
      label: 'Emails Handled',
      value: stats.emails_handled ?? 0,
      sub: 'all time',
      color: 'text-accent',
    },
    {
      label: 'Leads Found',
      value: stats.leads_found ?? 0,
      sub: 'all time',
      color: 'text-warning',
    },
  ]

  return (
    <div className="grid grid-cols-3 gap-4">
      {metrics.map((m) => (
        <div
          key={m.label}
          className="bg-surface rounded-xl border border-border px-6 py-5 flex flex-col gap-1"
        >
          <span className={`text-3xl font-bold ${m.color}`}>
            {m.value.toLocaleString()}
          </span>
          <span className="text-sm font-medium text-[#e8e8f0]">{m.label}</span>
          <span className="text-xs text-muted">{m.sub}</span>
        </div>
      ))}
    </div>
  )
}
