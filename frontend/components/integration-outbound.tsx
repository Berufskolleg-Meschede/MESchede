import type { StorageStatus, WebhookEventTypeInfo } from '@/lib/types'
import { formatTime, inboundCheck, outboundCheck, plcStorageCheck, type Section, type WebhookTarget } from '@/lib/integration'
import { CheckBadge, CheckList } from '@/components/integration-checks'
import { StatusBadge } from '@/components/status-badge'
import { Empty, EmptyDescription } from '@/components/ui/empty'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

function WebhookDeliveries({ target }: { target: WebhookTarget }) {
  const { deliveries } = target
  if (deliveries.data === null) {
    return <p className="px-5 py-3 text-sm text-destructive">Zustellungen nicht abrufbar: {deliveries.error}</p>
  }
  if (deliveries.data.length === 0) {
    return <Empty className="py-6"><EmptyDescription>Noch keine Zustellungen an dieses Ziel.</EmptyDescription></Empty>
  }
  return <>
    {deliveries.error && <p className="px-5 pt-3 text-xs text-destructive">Aktualisierung fehlgeschlagen: {deliveries.error}</p>}
    <Table><TableHeader><TableRow className="bg-secondary/35"><TableHead className="px-5">Ereignis</TableHead><TableHead>Zeitpunkt</TableHead>
      <TableHead>Zustellung</TableHead><TableHead className="text-right">Versuche</TableHead><TableHead className="text-right">HTTP</TableHead>
      <TableHead>Letzter Fehler</TableHead></TableRow></TableHeader>
    <TableBody>{deliveries.data.map(delivery => <TableRow key={delivery.event_id}>
      <TableCell className="px-5"><span className="font-mono text-xs">{delivery.event_type}</span>
        <span className="block font-mono text-xs text-muted-foreground">{delivery.event_id}</span></TableCell>
      <TableCell className="whitespace-nowrap tabular-nums">{formatTime(delivery.occurred_at)}</TableCell>
      <TableCell><StatusBadge status={delivery.state} /></TableCell>
      <TableCell className="text-right tabular-nums">{delivery.attempt_count}</TableCell>
      <TableCell className="text-right tabular-nums">{delivery.last_http_status ?? '—'}</TableCell>
      <TableCell className="min-w-48 text-xs whitespace-normal [overflow-wrap:anywhere]">{delivery.last_error ?? '—'}</TableCell>
    </TableRow>)}</TableBody></Table>
  </>
}

function Webhooks({ webhooks, eventTypes }: { webhooks: Section<WebhookTarget[]>; eventTypes: Section<WebhookEventTypeInfo[]> }) {
  const types = eventTypes.data?.map(type => type.type).join(', ')
  let notice: { text: string; detail?: string; error?: boolean } | null = null
  if (webhooks.error && webhooks.status === 404) {
    notice = { text: 'Nicht verfügbar', detail: 'Diese Backendversion bietet keine Webhook-Schnittstelle.' }
  } else if (webhooks.data === null) {
    notice = { text: 'Nicht abrufbar', detail: webhooks.error ?? undefined, error: true }
  } else if (webhooks.data.length === 0) {
    notice = { text: 'Nicht konfiguriert', detail: webhooks.error ? `Aktualisierung fehlgeschlagen: ${webhooks.error}` :
      'MES_WEBHOOK_TARGETS ist leer; es werden keine Webhooks gesendet.', error: webhooks.error !== null }
  }
  return <section aria-labelledby="webhooks-title" className="flex flex-col gap-3">
    <div><h3 id="webhooks-title" className="text-sm font-semibold">Webhooks (Auftragsereignisse)</h3>
      {types && <p className="mt-1 text-xs text-muted-foreground">Ereignistypen: <span className="font-mono">{types}</span></p>}</div>
    {notice ? <div className="rounded-sm border border-border bg-card px-5 py-4 text-sm">
      <p className={notice.error ? 'text-destructive' : undefined}>{notice.text}</p>
      {notice.detail && <p className="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]">{notice.detail}</p>}
    </div> : <>
      {webhooks.error && <p role="alert" className="text-sm text-destructive">Webhooks nicht aktualisiert: {webhooks.error}</p>}
      {webhooks.data!.map(target => <div key={target.subscription.target_id} className="overflow-hidden rounded-sm border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
          <p className="text-sm">Ziel <span className="font-mono">{target.subscription.target_id}</span></p>
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            <CheckBadge state={target.subscription.enabled ? 'ok' : 'info'} />
            <span>{target.subscription.enabled ? 'Abo aktiv' : 'Abo inaktiv'}</span>
            <span className="font-mono">{target.subscription.event_types.join(', ') || 'keine Ereignisse'}</span>
          </div>
        </div>
        <WebhookDeliveries target={target} />
      </div>)}
    </>}
  </section>
}

/** Zeigt, was das MES an das ERP meldet: RabbitMQ-Lagerbewegungen und Webhooks. */
export function IntegrationOutbound({ storage, webhooks, eventTypes, checkedAt }: {
  storage: Section<StorageStatus>; webhooks: Section<WebhookTarget[]>; eventTypes: Section<WebhookEventTypeInfo[]>; checkedAt: number
}) {
  const outbound = storage.data?.outbound
  return <section aria-labelledby="outbound-title" className="flex flex-col gap-4">
    <div><h2 id="outbound-title" className="text-base font-semibold">Ausgehende Meldungen</h2>
      <p className="mt-1 text-xs text-muted-foreground">Bestandsänderungen der SPS-Lager über RabbitMQ und Auftragsereignisse per Webhook.</p></div>
    <CheckList label="RabbitMQ-Zustand" checks={[plcStorageCheck(storage, checkedAt), outboundCheck(storage, checkedAt), inboundCheck(storage)]} />
    <dl className="grid grid-cols-1 gap-4 rounded-sm border border-border bg-card px-5 py-4 text-sm sm:grid-cols-3">
      {[['Offene Ausgangsereignisse', outbound ? outbound.pending_count ?? 'nicht lesbar' : '—'],
        ['Ältestes offenes Ereignis', outbound ? formatTime(outbound.oldest_pending_at, 'keines') : '—'],
        ['Letzte Veröffentlichung', outbound ? formatTime(outbound.last_published_at, 'seit Backendstart keine') : '—']].map(([label, value]) =>
        <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="mt-1 text-base tabular-nums">{value}</dd></div>)}
    </dl>
    <Webhooks webhooks={webhooks} eventTypes={eventTypes} />
  </section>
}
