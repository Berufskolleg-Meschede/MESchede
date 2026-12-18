'use client'

import { useState } from 'react'
import type { OrderRunView, OrderStatus } from '@/lib/types'
import { ago, duration, ERP_ORDER_LIMIT, type ErpOrders, formatTime, type Section } from '@/lib/integration'
import { PHASE_LABELS, productLabel, quantity, STATUS_LABELS } from '@/lib/order-format'
import { StatCard } from '@/components/stat-card'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Empty, EmptyDescription } from '@/components/ui/empty'
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

function matches(order: OrderRunView, search: string, status: OrderStatus | 'all') {
  const term = search.trim().toLocaleLowerCase('de-DE')
  const text = `${order.order_id} ${order.plc_order_number} ${productLabel(order)}`.toLocaleLowerCase('de-DE')
  return (status === 'all' || order.status === status) && (term === '' || text.includes(term))
}

function TimeCell({ value, note }: { value: string | null; note: string | null }) {
  return <TableCell className="whitespace-nowrap tabular-nums">
    {value === null ? <span className="text-muted-foreground">—</span> : formatTime(value)}
    {note && <span className="block text-xs text-muted-foreground">{note}</span>}
  </TableCell>
}

function ErpOrderRows({ orders, onDetail }: { orders: OrderRunView[]; onDetail: (order: OrderRunView) => void }) {
  return <Table><TableHeader><TableRow className="bg-secondary/35">
    <TableHead className="px-5">Auftrag</TableHead><TableHead>Eingang im MES</TableHead><TableHead>Start beobachtet</TableHead>
    <TableHead>Ende beobachtet</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Soll</TableHead>
    <TableHead className="text-right">Gut</TableHead><TableHead className="text-right">Fehler</TableHead><TableHead>Hinweis</TableHead>
  </TableRow></TableHeader>
  <TableBody>{orders.map(order => {
    const waited = duration(order.accepted_at, order.started_at)
    const ran = duration(order.started_at, order.ended_at)
    return <TableRow key={order.run_id}>
      <TableCell className="px-5 align-top">
        <Button variant="link" className="h-auto p-0 font-mono text-xs" aria-label={`Details zu Auftrag ${order.order_id}`}
          onClick={() => onDetail(order)}>{order.order_id}</Button>
        <span className="block max-w-56 truncate text-xs text-muted-foreground" title={productLabel(order)}>{productLabel(order)}</span>
        <span className="block text-xs text-muted-foreground">SPS-Auftrag {order.plc_order_number}</span>
      </TableCell>
      <TimeCell value={order.accepted_at} note={null} />
      <TimeCell value={order.started_at} note={waited && `${waited} nach Eingang`} />
      <TimeCell value={order.ended_at} note={ran && `Laufzeit ${ran}`} />
      <TableCell className="align-top"><StatusBadge status={order.status} />
        <span className="block text-xs text-muted-foreground">{PHASE_LABELS[order.run_phase] ?? order.run_phase}</span></TableCell>
      <TableCell className="text-right tabular-nums whitespace-nowrap">{quantity(order.planned_quantity)}</TableCell>
      <TableCell className="text-right tabular-nums whitespace-nowrap">{quantity(order.good_quantity)}</TableCell>
      <TableCell className="text-right tabular-nums whitespace-nowrap">{quantity(order.error_quantity)}</TableCell>
      <TableCell className="min-w-48 text-xs [overflow-wrap:anywhere] whitespace-normal">
        {order.review_reason ?? (order.queue_position !== null ? `Warteposition ${order.queue_position}` : '—')}</TableCell>
    </TableRow>
  })}</TableBody></Table>
}

/** Zeigt die vom ERP übergebenen Fertigungsaufträge mit Eingang, Fortschritt und Ergebnis. */
export function IntegrationOrders({ section, checkedAt, onDetail }: {
  section: Section<ErpOrders>; checkedAt: number; onDetail: (order: OrderRunView) => void
}) {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<OrderStatus | 'all'>('all')
  const data = section.data
  const orders = data?.orders ?? []
  const visible = orders.filter(order => matches(order, search, status))
  const latest = orders[0] ?? null
  const count = (states: OrderStatus[]) => data ? orders.filter(order => states.includes(order.status)).length : '—'

  return <section aria-labelledby="erp-orders-title" className="flex flex-col gap-4">
    <div className="flex flex-col gap-1">
      <h2 id="erp-orders-title" className="text-base font-semibold">Aufträge vom ERP</h2>
      <p className="text-xs text-muted-foreground">Fertigungsaufträge mit der Kennung ERP-FA-…, neueste zuerst.
        Das MES speichert keine Abrufe des ERP; als letzter Kontakt gilt deshalb nur der Eingang des neuesten ERP-Auftrags.</p>
    </div>
    {section.error && <p role="alert" className="rounded-sm border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
      Aufträge nicht abrufbar: {section.error}{data && ' Die zuletzt geladenen Aufträge bleiben sichtbar.'}</p>}
    <div className="rounded-sm border border-border bg-card px-5 py-4">
      <p className="text-sm text-muted-foreground">Letzter Eingang vom ERP</p>
      {data === null ? <p className="mt-2 text-2xl font-semibold">—</p> : latest === null ?
        <p className="mt-2 text-base font-semibold">Noch kein Auftrag vom ERP eingegangen</p> :
        <p className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-2xl font-semibold tabular-nums leading-none">{formatTime(latest.accepted_at)}</span>
          <span className="text-sm text-muted-foreground">{ago(latest.accepted_at, checkedAt)} · <span className="font-mono">{latest.order_id}</span></span>
        </p>}
      {data && <p className="mt-2 text-xs text-muted-foreground">
        {data.matched} ERP-Aufträge · {data.allProductionOrders} Fertigungsaufträge insgesamt im MES
        {data.truncated && ` · angezeigt werden die neuesten ${ERP_ORDER_LIMIT}`}</p>}
    </div>
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-sm border border-border bg-border md:grid-cols-5 [&>div:last-child]:col-span-2 md:[&>div:last-child]:col-span-1">
      <StatCard label="Wartend" value={count(['pending'])} /><StatCard label="In Bearbeitung" value={count(['in_progress'])} />
      <StatCard label="Prüfung erforderlich" value={count(['review_required'])} /><StatCard label="Fehler" value={count(['error'])} />
      <StatCard label="Abgeschlossen" value={count(['completed'])} />
    </div>
    <FieldGroup className="flex-row flex-wrap items-end gap-3">
      <Field className="w-full gap-2 sm:max-w-sm"><FieldLabel htmlFor="erp-order-search">ERP-Aufträge filtern</FieldLabel>
        <Input id="erp-order-search" value={search} maxLength={200} onChange={event => setSearch(event.target.value)} placeholder="Auftrag, SPS-Nummer oder Produkt" /></Field>
      <Field className="w-auto gap-2"><FieldLabel htmlFor="erp-status-filter">Status</FieldLabel>
        <select id="erp-status-filter" value={status} onChange={event => setStatus(event.target.value as OrderStatus | 'all')}
          className="h-9 rounded-sm border border-input bg-card px-3 text-sm focus-visible:outline-2 focus-visible:outline-ring">
          <option value="all">Alle Status</option>{Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
    </FieldGroup>
    <p aria-live="polite" className="text-xs text-muted-foreground">{data ? `${visible.length} von ${orders.length} ERP-Aufträgen` : 'Keine Daten verfügbar'}</p>
    <div className="overflow-hidden rounded-sm border border-border bg-card">{visible.length > 0 ?
      <ErpOrderRows orders={visible} onDetail={onDetail} /> :
      <Empty><EmptyDescription>{data === null ? 'Keine aktuellen Daten verfügbar.' : orders.length === 0 ?
        'Keine Aufträge vom ERP vorhanden.' : 'Keine ERP-Aufträge für diesen Filter gefunden.'}</EmptyDescription></Empty>}</div>
  </section>
}
