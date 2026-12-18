'use client'

import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { RefreshCw } from 'lucide-react'
import type { OrderRunView } from '@/lib/types'
import { type Check, createIntegrationLoader, INTEGRATION_REFRESH_S, type IntegrationSnapshot, overallState,
  readinessChecks } from '@/lib/integration'
import { useOrderSnapshot } from '@/hooks/use-order-snapshot'
import { CheckList } from '@/components/integration-checks'
import { IntegrationOrders } from '@/components/integration-orders'
import { IntegrationOutbound } from '@/components/integration-outbound'
import { OrderDetailDialog } from '@/components/order-detail-dialog'
import { OrderDispatchNotice } from '@/components/order-dispatch-notice'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

const TITLES = {
  ok: 'ERP-Anbindung bereit',
  warning: 'ERP-Anbindung eingeschränkt',
  error: 'ERP-Anbindung gestört',
}

/** Fasst die Prüfpunkte so zusammen, dass der erste Grund ohne Aufklappen lesbar ist. */
function ReadinessSummary({ snapshot, checks }: { snapshot: IntegrationSnapshot; checks: Check[] }) {
  const sections = [snapshot.orders, snapshot.queue, snapshot.input]
  const unreachable = sections.every(section => section.data === null && section.error !== null)
  const state = unreachable ? 'error' : overallState(checks)
  const findings = checks.filter(check => check.state !== 'ok' && check.state !== 'info')
  return <div role="status" data-state={state} className={cn('rounded-sm border px-5 py-4 text-sm',
    state === 'error' ? 'border-destructive/50 bg-destructive/5' : state === 'warning' ? 'border-status-waiting/50 bg-card' : 'border-border bg-card')}>
    <p className={cn('font-semibold', state === 'error' && 'text-destructive')}>{unreachable ? 'MES-Backend nicht erreichbar' : TITLES[state]}</p>
    {unreachable ? <p className="mt-1 [overflow-wrap:anywhere]">{snapshot.orders.error}</p> : findings.length === 0 ?
      <p className="mt-1 text-muted-foreground">Die Annahme ist verfügbar, der Auftragsworker läuft und die SPS meldet aktuelle Daten.</p> :
      <ul className="mt-1 flex flex-col gap-0.5">{findings.map(check =>
        <li key={check.id} className="[overflow-wrap:anywhere]">{check.label}: {check.summary}</li>)}</ul>}
  </div>
}

export default function IntegrationPage() {
  const router = useRouter()
  const [load] = useState(() => createIntegrationLoader())
  const { data, loading, reload, checkedAt } = useOrderSnapshot('integration', load)
  const [detail, setDetail] = useState<OrderRunView | null>(null)
  const checks = data ? readinessChecks(data, checkedAt) : []

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 p-5 md:p-8 lg:p-10">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-border pb-5">
        <div><p className="mb-2 text-xs text-muted-foreground">Fertigungssteuerung / Vernetzung</p>
          <h1 className="text-2xl font-semibold tracking-tight">Vernetzung</h1>
          <p className="mt-1.5 text-sm text-muted-foreground">ERP-Anbindung aus Sicht des MES: Bereitschaft, eingegangene Aufträge und ausgehende Meldungen. Nur lesend.</p></div>
        <div className="flex flex-col items-start gap-2 sm:items-end">
          <Button variant="outline" onClick={reload}><RefreshCw size={14} strokeWidth={1.5} aria-hidden="true" />Aktualisieren</Button>
          <p className="text-xs text-muted-foreground">{data ? `Zuletzt aktualisiert: ${new Date(checkedAt).toLocaleTimeString('de-DE')}` : 'Wird geladen…'}
            {' '}· automatisch alle {INTEGRATION_REFRESH_S} s</p>
        </div>
      </header>
      {loading && <div role="status" aria-label="Lade Vernetzungsdaten"><Skeleton className="h-24 w-full rounded-sm" /></div>}
      {data && <>
        <section aria-labelledby="readiness-title" className="flex flex-col gap-3">
          <h2 id="readiness-title" className="text-base font-semibold">Bereitschaft für ERP-Aufträge</h2>
          <ReadinessSummary snapshot={data} checks={checks} />
          <CheckList label="Prüfpunkte der Auftragsannahme" checks={checks} />
          {data.orders.data && data.orders.data.reviews.length > 0 && <OrderDispatchNotice dispatch={data.orders.data.dispatch} reviews={data.orders.data.reviews} />}
        </section>
        <IntegrationOrders section={data.orders} checkedAt={checkedAt} onDetail={setDetail} />
        <IntegrationOutbound storage={data.storage} webhooks={data.webhooks} eventTypes={data.eventTypes} checkedAt={checkedAt} />
      </>}
      {detail && <OrderDetailDialog key={detail.run_id} order={detail} onClose={() => setDetail(null)}
        onReview={order => router.push(`/${order.order_type === 'production' ? 'production-orders' : 'delivery-orders'}#run-${order.run_id}`)} />}
    </div>
  )
}
