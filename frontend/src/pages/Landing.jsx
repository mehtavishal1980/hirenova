import { useNavigate } from 'react-router-dom'

const agents = [
  {
    icon: '📧',
    name: 'Inbox Manager',
    description: 'Classifies every email, drafts smart replies for leads and support — runs every 5 minutes.',
    color: 'from-primary/20 to-primary/5',
    border: 'border-primary/30',
  },
  {
    icon: '🔍',
    name: 'Lead Scout',
    description: 'Researches new contacts and scores their fit against your ideal customer profile.',
    color: 'from-accent/20 to-accent/5',
    border: 'border-accent/30',
  },
  {
    icon: '🔄',
    name: 'Follow-Up Agent',
    description: 'Spots conversations that went cold and drafts personalised follow-ups twice a day.',
    color: 'from-primary/20 to-primary/5',
    border: 'border-primary/30',
  },
  {
    icon: '📅',
    name: 'Meeting Prep',
    description: 'Compiles attendee research and talking points one hour before every calendar event.',
    color: 'from-accent/20 to-accent/5',
    border: 'border-accent/30',
  },
  {
    icon: '📊',
    name: 'Weekly Digest',
    description: 'Delivers a Monday morning summary of everything your agents accomplished.',
    color: 'from-primary/20 to-primary/5',
    border: 'border-primary/30',
  },
  {
    icon: '🧾',
    name: 'Invoice Watcher',
    description: 'Tracks every invoice, extracts amounts and due dates, and flags overdue payments.',
    color: 'from-accent/20 to-accent/5',
    border: 'border-accent/30',
  },
]

const steps = [
  {
    number: '01',
    title: 'Connect your email',
    description: 'One-click Gmail OAuth. No credentials stored, no forwarding rules — just a secure read/write token.',
    icon: '🔗',
  },
  {
    number: '02',
    title: 'Answer 5 questions',
    description: 'Tell us your business name, what you do, who you sell to, and your communication style. Takes 90 seconds.',
    icon: '✍️',
  },
  {
    number: '03',
    title: 'Agents start in 60 seconds',
    description: 'Your digital team spins up immediately. Inbox Manager runs its first scan while you watch the dashboard light up.',
    icon: '⚡',
  },
]

const plans = [
  {
    name: 'Free',
    price: '$0',
    period: 'forever',
    description: 'Try it out, no card required.',
    highlight: false,
    cta: 'Get started free',
    features: [
      '2 agents active',
      '100 runs / month',
      '50 emails / day',
      '10 lead researches / month',
      '30-day agent memory',
    ],
    missing: [
      'Meeting Prep',
      'Weekly Digest',
      'Invoice Watcher',
      'Autonomy mode',
      'Priority execution',
    ],
  },
  {
    name: 'Pro',
    price: '$29',
    period: '/month',
    description: 'Everything a solo builder needs.',
    highlight: true,
    badge: 'Most popular',
    cta: 'Start Pro trial',
    features: [
      '5 agents active',
      '2,000 runs / month',
      '500 emails / day',
      '100 lead researches / month',
      '1-year agent memory',
      'Meeting Prep agent',
      'Weekly Digest agent',
      'Autonomy mode',
    ],
    missing: [
      'Invoice Watcher',
      'Priority execution',
    ],
  },
  {
    name: 'Business',
    price: '$79',
    period: '/month',
    description: 'Unlimited power for your whole team.',
    highlight: false,
    cta: 'Start Business trial',
    features: [
      'Unlimited agents',
      'Unlimited runs',
      'Unlimited email processing',
      'Unlimited lead research',
      'Unlimited agent memory',
      'All 6 agents',
      'Autonomy mode',
      'Priority execution',
    ],
    missing: [],
  },
]

function CheckIcon() {
  return (
    <svg className="w-4 h-4 text-success flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
    </svg>
  )
}

function XIcon() {
  return (
    <svg className="w-4 h-4 text-faint flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
      <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
    </svg>
  )
}

export default function Landing() {
  const navigate = useNavigate()

  return (
    <div className="min-h-screen bg-[#0a0a0f] text-[#e8e8f0]">

      {/* ── Nav ── */}
      <nav className="fixed top-0 inset-x-0 z-50 border-b border-[#1f1f30] bg-[#0a0a0f]/80 backdrop-blur-md">
        <div className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-gradient-to-br from-primary to-accent flex items-center justify-center text-sm">
              ✦
            </div>
            <span className="font-semibold text-[#e8e8f0] tracking-tight">HireNova.ai</span>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => navigate('/login')}
              className="text-sm text-muted hover:text-[#e8e8f0] transition-colors px-3 py-1.5"
            >
              Log in
            </button>
            <button
              onClick={() => navigate('/login', { state: { mode: 'signup' } })}
              className="text-sm font-medium bg-primary hover:bg-primary/90 text-white px-4 py-1.5 rounded-lg transition-colors"
            >
              Sign up free
            </button>
          </div>
        </div>
      </nav>

      {/* ── Hero ── */}
      <section className="relative pt-40 pb-32 px-6 overflow-hidden">
        {/* Background glow */}
        <div className="absolute top-0 left-1/2 -translate-x-1/2 w-[800px] h-[500px] bg-primary/10 rounded-full blur-[120px] pointer-events-none" />
        <div className="absolute top-20 left-1/2 -translate-x-1/2 translate-x-20 w-[400px] h-[300px] bg-accent/8 rounded-full blur-[100px] pointer-events-none" />

        <div className="relative max-w-4xl mx-auto text-center">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-primary/30 bg-primary/10 text-primary text-xs font-medium mb-8 animate-fade-in">
            <span className="w-1.5 h-1.5 rounded-full bg-primary animate-pulse-slow" />
            6 AI agents. Always working. No salary required.
          </div>

          <h1 className="text-5xl sm:text-6xl lg:text-7xl font-bold tracking-tight leading-[1.05] mb-6 animate-fade-in">
            Your Digital Team,{' '}
            <span className="bg-gradient-to-r from-primary via-accent to-primary bg-clip-text text-transparent">
              Always On
            </span>
          </h1>

          <p className="text-lg sm:text-xl text-muted max-w-2xl mx-auto leading-relaxed mb-10 animate-fade-in">
            AI employees that manage your inbox, research leads, chase follow-ups, and prep your meetings —
            24/7, for less than a part-time hire.
          </p>

          <div className="flex flex-col sm:flex-row items-center justify-center gap-3 animate-fade-in">
            <button
              onClick={() => navigate('/login', { state: { mode: 'signup' } })}
              className="w-full sm:w-auto px-8 py-3.5 rounded-xl bg-primary hover:bg-primary/90 text-white font-semibold text-base transition-all hover:shadow-[0_0_30px_rgba(108,92,231,0.4)] active:scale-[0.98]"
            >
              Start for free — no card needed
            </button>
            <button
              onClick={() => {
                document.getElementById('how-it-works')?.scrollIntoView({ behavior: 'smooth' })
              }}
              className="w-full sm:w-auto px-8 py-3.5 rounded-xl border border-[#3b3b5c] hover:border-primary/50 text-muted hover:text-[#e8e8f0] font-medium text-base transition-all"
            >
              See how it works
            </button>
          </div>

          {/* Social proof */}
          <p className="mt-8 text-sm text-faint animate-fade-in">
            Built for solo builders and small teams · Free tier, no credit card
          </p>
        </div>

        {/* Dashboard preview mock */}
        <div className="relative max-w-4xl mx-auto mt-20">
          <div className="rounded-2xl border border-[#1f1f30] bg-[#12121a] overflow-hidden shadow-2xl shadow-black/60">
            {/* Window chrome */}
            <div className="flex items-center gap-2 px-4 py-3 border-b border-[#1f1f30] bg-[#0e0e18]">
              <div className="w-3 h-3 rounded-full bg-[#ff6b6b]/60" />
              <div className="w-3 h-3 rounded-full bg-[#fdcb6e]/60" />
              <div className="w-3 h-3 rounded-full bg-[#00b894]/60" />
              <div className="flex-1 mx-4 h-5 rounded-md bg-[#1a1a28] flex items-center px-3">
                <span className="text-faint text-xs">app.hirenovai.ai</span>
              </div>
            </div>
            {/* Mock dashboard */}
            <div className="p-6 space-y-4">
              {/* Stats row */}
              <div className="grid grid-cols-3 gap-3">
                {[
                  { label: 'Hours saved', value: '47', unit: 'this month' },
                  { label: 'Emails handled', value: '234', unit: 'total' },
                  { label: 'Leads found', value: '12', unit: 'this week' },
                ].map((stat) => (
                  <div key={stat.label} className="rounded-xl bg-[#0e0e18] border border-[#1f1f30] p-4">
                    <div className="text-2xl font-bold text-[#e8e8f0]">{stat.value}</div>
                    <div className="text-xs text-muted mt-0.5">{stat.label}</div>
                    <div className="text-xs text-faint">{stat.unit}</div>
                  </div>
                ))}
              </div>
              {/* Agent list */}
              <div className="rounded-xl bg-[#0e0e18] border border-[#1f1f30] divide-y divide-[#1f1f30]">
                {[
                  { icon: '📧', name: 'Inbox Manager', status: 'Active', last: '3 min ago', dot: 'bg-success' },
                  { icon: '🔍', name: 'Lead Scout', status: 'Active', last: '1 hr ago', dot: 'bg-success' },
                  { icon: '🔄', name: 'Follow-Up Agent', status: 'Active', last: '2 hrs ago', dot: 'bg-success' },
                ].map((agent) => (
                  <div key={agent.name} className="flex items-center justify-between px-4 py-3">
                    <div className="flex items-center gap-3">
                      <span className="text-lg">{agent.icon}</span>
                      <div>
                        <div className="text-sm font-medium text-[#e8e8f0]">{agent.name}</div>
                        <div className="text-xs text-faint">Last run: {agent.last}</div>
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <div className={`w-1.5 h-1.5 rounded-full ${agent.dot}`} />
                      <span className="text-xs text-success">{agent.status}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
          {/* Glow under screenshot */}
          <div className="absolute -bottom-10 inset-x-10 h-20 bg-primary/20 blur-3xl rounded-full pointer-events-none" />
        </div>
      </section>

      {/* ── Meet Your Team ── */}
      <section className="py-28 px-6">
        <div className="max-w-6xl mx-auto">
          <div className="text-center mb-16">
            <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
              Meet Your Team
            </h2>
            <p className="text-muted text-lg max-w-xl mx-auto">
              Six specialised AI employees, each with a single job — and the context to do it well.
            </p>
          </div>

          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {agents.map((agent) => (
              <div
                key={agent.name}
                className={`relative rounded-2xl border ${agent.border} bg-gradient-to-br ${agent.color} p-6 hover:border-opacity-60 transition-all group`}
              >
                <div className="text-3xl mb-4">{agent.icon}</div>
                <h3 className="font-semibold text-[#e8e8f0] mb-2 group-hover:text-white transition-colors">
                  {agent.name}
                </h3>
                <p className="text-sm text-muted leading-relaxed">{agent.description}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* ── How It Works ── */}
      <section id="how-it-works" className="py-28 px-6 relative overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-b from-transparent via-primary/5 to-transparent pointer-events-none" />

        <div className="relative max-w-5xl mx-auto">
          <div className="text-center mb-16">
            <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
              Up and running in 60 seconds
            </h2>
            <p className="text-muted text-lg max-w-xl mx-auto">
              No complex setup, no engineering required. Three steps and your team is live.
            </p>
          </div>

          <div className="grid sm:grid-cols-3 gap-6 relative">
            {/* Connector line (desktop) */}
            <div className="hidden sm:block absolute top-10 left-[calc(16.67%+1rem)] right-[calc(16.67%+1rem)] h-px bg-gradient-to-r from-primary/40 via-accent/40 to-primary/40" />

            {steps.map((step, i) => (
              <div key={step.number} className="relative text-center">
                {/* Step number circle */}
                <div className="relative inline-flex items-center justify-center w-20 h-20 rounded-2xl bg-[#12121a] border border-[#1f1f30] mb-6 mx-auto">
                  <span className="text-2xl">{step.icon}</span>
                  <div className="absolute -top-2 -right-2 w-6 h-6 rounded-full bg-primary flex items-center justify-center">
                    <span className="text-white text-[10px] font-bold">{i + 1}</span>
                  </div>
                </div>
                <h3 className="font-semibold text-[#e8e8f0] mb-2 text-lg">{step.title}</h3>
                <p className="text-sm text-muted leading-relaxed max-w-xs mx-auto">{step.description}</p>
              </div>
            ))}
          </div>

          {/* Bottom CTA */}
          <div className="mt-16 text-center">
            <button
              onClick={() => navigate('/login', { state: { mode: 'signup' } })}
              className="px-10 py-4 rounded-xl bg-gradient-to-r from-primary to-accent text-white font-semibold text-base transition-all hover:shadow-[0_0_40px_rgba(108,92,231,0.5)] active:scale-[0.98]"
            >
              Connect my email →
            </button>
          </div>
        </div>
      </section>

      {/* ── Pricing ── */}
      <section className="py-28 px-6">
        <div className="max-w-5xl mx-auto">
          <div className="text-center mb-16">
            <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
              Less than a part-time hire
            </h2>
            <p className="text-muted text-lg max-w-xl mx-auto">
              A VA costs $15–30/hour. Your HireNova team works for a flat monthly rate and never takes a day off.
            </p>
          </div>

          <div className="grid sm:grid-cols-3 gap-5 items-start">
            {plans.map((plan) => (
              <div
                key={plan.name}
                className={`relative rounded-2xl border p-6 transition-all ${
                  plan.highlight
                    ? 'border-primary bg-gradient-to-b from-primary/15 to-primary/5 shadow-[0_0_50px_rgba(108,92,231,0.2)]'
                    : 'border-[#1f1f30] bg-[#12121a]'
                }`}
              >
                {plan.badge && (
                  <div className="absolute -top-3 left-1/2 -translate-x-1/2 px-3 py-1 rounded-full bg-primary text-white text-xs font-semibold">
                    {plan.badge}
                  </div>
                )}

                <div className="mb-5">
                  <div className="text-sm text-muted font-medium mb-1">{plan.name}</div>
                  <div className="flex items-baseline gap-1">
                    <span className="text-4xl font-bold text-[#e8e8f0]">{plan.price}</span>
                    <span className="text-muted text-sm">{plan.period}</span>
                  </div>
                  <p className="text-sm text-faint mt-1">{plan.description}</p>
                </div>

                <button
                  onClick={() => navigate('/login', { state: { mode: 'signup' } })}
                  className={`w-full py-2.5 rounded-xl font-medium text-sm transition-all mb-6 ${
                    plan.highlight
                      ? 'bg-primary hover:bg-primary/90 text-white'
                      : 'border border-[#3b3b5c] hover:border-primary/50 text-muted hover:text-[#e8e8f0]'
                  }`}
                >
                  {plan.cta}
                </button>

                <div className="space-y-2.5">
                  {plan.features.map((f) => (
                    <div key={f} className="flex items-center gap-2.5 text-sm text-[#e8e8f0]">
                      <CheckIcon />
                      <span>{f}</span>
                    </div>
                  ))}
                  {plan.missing.map((f) => (
                    <div key={f} className="flex items-center gap-2.5 text-sm text-faint">
                      <XIcon />
                      <span>{f}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* ── Value Props ── */}
      <section className="py-20 px-6">
        <div className="max-w-5xl mx-auto grid sm:grid-cols-3 gap-6">
          {[
            {
              icon: '🛡️',
              title: 'Draft-first by default',
              body: 'Every agent action goes through your approval queue before anything is sent. Autonomy mode is opt-in — you stay in control.',
            },
            {
              icon: '🧠',
              title: 'Agents learn over time',
              body: 'HireNova builds a persistent memory of your business, writing style, and contacts. Your team gets smarter every week.',
            },
            {
              icon: '👁️',
              title: 'Full transparency',
              body: 'Every action is logged and surfaced in your dashboard. You always know exactly what your agents are doing.',
            },
          ].map((vp) => (
            <div key={vp.title} className="rounded-2xl border border-[#1f1f30] bg-[#12121a] p-6">
              <div className="text-2xl mb-3">{vp.icon}</div>
              <h3 className="font-semibold text-[#e8e8f0] mb-2">{vp.title}</h3>
              <p className="text-sm text-muted leading-relaxed">{vp.body}</p>
            </div>
          ))}
        </div>
      </section>

      {/* ── Final CTA ── */}
      <section className="py-28 px-6 relative overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-b from-transparent via-accent/5 to-transparent pointer-events-none" />
        <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[300px] bg-primary/10 rounded-full blur-[100px] pointer-events-none" />

        <div className="relative max-w-2xl mx-auto text-center">
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            Your team is waiting.
          </h2>
          <p className="text-muted text-lg mb-10 leading-relaxed">
            Stop doing manually what a digital employee can handle on autopilot.
            Sign up free and have your first agent running in under a minute.
          </p>
          <button
            onClick={() => navigate('/login', { state: { mode: 'signup' } })}
            className="px-12 py-4 rounded-xl bg-gradient-to-r from-primary to-accent text-white font-semibold text-lg transition-all hover:shadow-[0_0_50px_rgba(108,92,231,0.5)] active:scale-[0.98]"
          >
            Hire your team — it's free
          </button>
          <p className="mt-4 text-sm text-faint">No credit card required. Free tier, forever.</p>
        </div>
      </section>

      {/* ── Footer ── */}
      <footer className="border-t border-[#1f1f30] py-10 px-6">
        <div className="max-w-6xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded-md bg-gradient-to-br from-primary to-accent flex items-center justify-center text-xs">
              ✦
            </div>
            <span className="text-sm font-medium text-[#e8e8f0]">HireNova.ai</span>
          </div>
          <p className="text-xs text-faint text-center">
            © {new Date().getFullYear()} HireNova.ai · Your digital team, always on.
          </p>
          <button
            onClick={() => navigate('/login', { state: { mode: 'signup' } })}
            className="text-sm text-muted hover:text-[#e8e8f0] transition-colors"
          >
            Sign up →
          </button>
        </div>
      </footer>
    </div>
  )
}
