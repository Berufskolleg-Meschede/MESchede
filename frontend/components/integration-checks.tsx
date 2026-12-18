import type { Check, CheckState } from '@/lib/integration'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'

const CHECK_STATES: Record<CheckState, { dot: string; label: string }> = {
  ok: { dot: 'bg-status-success', label: 'In Ordnung' },
  warning: { dot: 'bg-status-waiting', label: 'Warnung' },
  error: { dot: 'bg-destructive', label: 'Störung' },
  unknown: { dot: 'bg-muted-foreground', label: 'Unbekannt' },
  info: { dot: 'bg-muted-foreground', label: 'Hinweis' },
}

export function CheckBadge({ state }: { state: CheckState }) {
  const config = CHECK_STATES[state]
  return (
    <Badge variant="status">
      <span aria-hidden="true" className={cn('size-1.5 shrink-0 rounded-full', config.dot)} />
      {config.label}
    </Badge>
  )
}

/** Listet Prüfpunkte mit Zustand, Kurzbefund und dem unveränderten Grund aus dem Backend. */
export function CheckList({ checks, label }: { checks: Check[]; label: string }) {
  return (
    <ul aria-label={label} className="divide-y divide-border overflow-hidden rounded-sm border border-border bg-card">
      {checks.map(check => (
        <li key={check.id} data-check={check.id}
          className="grid gap-x-4 gap-y-1 px-5 py-3 text-sm md:grid-cols-[15rem_7rem_minmax(0,1fr)] md:items-baseline">
          <span className="font-medium">{check.label}</span>
          <CheckBadge state={check.state} />
          <div className="min-w-0 [overflow-wrap:anywhere]">
            <p className={cn(check.state === 'error' && 'text-destructive')}>{check.summary}</p>
            {check.detail && <p className="mt-0.5 text-xs text-muted-foreground">{check.detail}</p>}
          </div>
        </li>
      ))}
    </ul>
  )
}
