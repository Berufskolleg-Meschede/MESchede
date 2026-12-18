'use client'

import { useRef, useState } from 'react'
import Link from 'next/link'
import { api } from '@/lib/api'
import type { OrderRunView } from '@/lib/types'
import { orderLabel, productLabel, quantity } from '@/lib/order-format'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Empty, EmptyDescription } from '@/components/ui/empty'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

/** Zeigt MES-Aufträge in globaler Reihenfolge, getrennt von der Produktqueue. */
export function WaitingOrders({ orders, showType = false, onDetail, onDeleted }: {
  orders: OrderRunView[]; showType?: boolean; onDetail?: (order: OrderRunView) => void
  onDeleted?: (order: OrderRunView) => void
}) {
  const [selected, setSelected] = useState<OrderRunView | null>(null)
  const [deleted, setDeleted] = useState<OrderRunView | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const waiting = orders.filter(order => order.run_id !== deleted?.run_id)

  async function remove() {
    if (!selected || deleting || !onDeleted) { return }
    setDeleting(true)
    setError(null)
    try {
      await api.deleteQueued(selected.order_type, selected.order_id, selected.run_id)
      setDeleted(selected)
      setSelected(null)
      onDeleted(selected)
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Der Auftrag konnte nicht gelöscht werden.')
    } finally {
      setDeleting(false)
    }
  }

  return <section aria-labelledby="waiting-title" className="overflow-hidden rounded-sm border border-border bg-card">
    <div className="border-b border-border px-5 py-4"><h2 ref={heading} tabIndex={-1} id="waiting-title" className="text-base font-semibold">Wartende MES-Aufträge</h2>
      <p className="mt-1 text-xs text-muted-foreground">Globale Annahmereihenfolge für Produktion und Lieferung. Die Position zählt beide Bereiche.</p></div>
    {deleted && <p role="status" className="px-5 py-2 text-sm">Auftrag {orderLabel(deleted.order_id)} wurde aus der Warteschlange gelöscht.</p>}
    {waiting.length === 0 ? <Empty className="py-6"><EmptyDescription>Keine wartenden Aufträge.</EmptyDescription></Empty> :
      <Table><TableHeader><TableRow className="bg-secondary/35"><TableHead className="px-5">Position</TableHead><TableHead>Auftrag</TableHead>
        {showType && <TableHead>Bereich</TableHead>}<TableHead>Produkte</TableHead><TableHead className="text-right">Sollmenge</TableHead>
        {onDeleted && <TableHead className="text-right">Debug</TableHead>}</TableRow></TableHeader>
        <TableBody>{waiting.map(order => <TableRow key={order.run_id}>
          <TableCell className="px-5 tabular-nums">{order.queue_position}</TableCell>
          <TableCell>{onDetail ? <Button variant="link" className="h-auto p-0 font-mono" onClick={() => onDetail(order)}>{orderLabel(order.order_id)}</Button> :
            <Link href={order.order_type === 'production' ? '/production-orders' : '/delivery-orders'} className="font-mono text-xs underline underline-offset-4">{orderLabel(order.order_id)}</Link>}</TableCell>
          {showType && <TableCell>{order.order_type === 'production' ? 'Produktion' : 'Lieferung'}</TableCell>}
          <TableCell>{productLabel(order)}</TableCell><TableCell className="text-right tabular-nums">{quantity(order.planned_quantity)}</TableCell>
          {onDeleted && <TableCell className="text-right">
            <Button size="sm" variant="outline" aria-label={`Auftrag ${orderLabel(order.order_id)} aus Warteschlange löschen`}
              onClick={event => {
                trigger.current = event.currentTarget
                setError(null)
                setSelected(order)
              }}>Löschen</Button>
          </TableCell>}
        </TableRow>)}</TableBody>
      </Table>}
    <Dialog open={selected !== null} onOpenChange={open => { if (!open && !deleting) { setSelected(null) } }}>
      <DialogContent showCloseButton={false}
        onOpenAutoFocus={event => { event.preventDefault(); cancel.current?.focus() }}
        onCloseAutoFocus={event => {
          event.preventDefault()
          if (trigger.current?.isConnected) { trigger.current.focus() } else { heading.current?.focus() }
        }}>
        <DialogHeader>
          <DialogTitle>Wartenden Auftrag löschen?</DialogTitle>
          <DialogDescription>Auftrag {selected && orderLabel(selected.order_id)} wird dauerhaft aus dem MES gelöscht.</DialogDescription>
        </DialogHeader>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button ref={cancel} type="button" variant="outline" disabled={deleting} onClick={() => setSelected(null)}>Abbrechen</Button>
          <Button type="button" variant="destructive" disabled={deleting || !onDeleted} onClick={() => void remove()}>
            {deleting ? 'Wird gelöscht …' : 'Auftrag löschen'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </section>
}
