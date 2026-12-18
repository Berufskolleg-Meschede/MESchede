import type { DispatchStatus, OrderInputContext, OrderPageData, OrderRunView, QueueStatus, SourceStatus,
  StoragePlcWatchStatus, StorageStatus, WebhookDelivery, WebhookEventTypeInfo, WebhookSubscription } from './types'

/** Präfix, mit dem das ERP Fertigungsaufträge an das MES übergibt (`ERP-FA-{id}` oder `ERP-FA-{id}-{n}`). */
export const ERP_ORDER_PREFIX = 'ERP-FA-'
/** Höchstzahl je Listenabruf laut Backend (`limit` ≤ 200). */
export const ERP_ORDER_LIMIT = 200
export const INTEGRATION_REFRESH_S = 5
export const WEBHOOK_DELIVERY_LIMIT = 10
/** Ab diesem Alter gilt ein noch nicht veröffentlichtes RabbitMQ-Ereignis als Rückstau. */
export const OUTBOX_BACKLOG_AFTER_S = 60
/** Ab diesem Alter gilt die letzte Lesung der SPS-Lager als veraltet (Standardintervall 2 s). */
export const PLC_STORAGE_STALE_AFTER_S = 60

/** Ergebnis eines einzelnen Endpunkts; `data` bleibt bei einem späteren Fehler der letzte bekannte Stand. */
export interface Section<T> {
  data: T | null
  error: string | null
  status: number | null
}

export interface ErpOrders {
  /** ERP-Aufträge, neueste Annahme zuerst. */
  orders: OrderRunView[]
  matched: number
  allProductionOrders: number
  truncated: boolean
  dispatch: DispatchStatus
  source: SourceStatus
  reviews: OrderRunView[]
  stale_after_s: number
}

export interface WebhookTarget {
  subscription: WebhookSubscription
  deliveries: Section<WebhookDelivery[]>
}

export interface IntegrationSnapshot {
  orders: Section<ErpOrders>
  queue: Section<QueueStatus>
  input: Section<OrderInputContext>
  storage: Section<StorageStatus>
  eventTypes: Section<WebhookEventTypeInfo[]>
  webhooks: Section<WebhookTarget[]>
  refresh_interval_s: number
}

export class IntegrationRequestError extends Error {
  constructor(message: string, public readonly status: number | null) {
    super(message)
    this.name = 'IntegrationRequestError'
  }
}

/** Liest einen Endpunkt ausschließlich lesend und übernimmt die Backendmeldung unverändert. */
async function getJson<T>(transport: typeof fetch, url: string, signal: AbortSignal): Promise<T> {
  let response: Response
  try {
    response = await transport(url, { cache: 'no-store', signal })
  } catch (error) {
    if (signal.aborted) { throw error }
    throw new IntegrationRequestError('Keine Antwort vom Frontend-Server.', null)
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`
    throw new IntegrationRequestError(detail, response.status)
  }
  return response.json()
}

export function isErpOrder(orderId: string) {
  return orderId.startsWith(ERP_ORDER_PREFIX)
}

/** Lädt die neuesten ERP-Aufträge; die API sortiert aufsteigend nach Annahme. */
async function loadErpOrders(transport: typeof fetch, signal: AbortSignal): Promise<ErpOrders> {
  const url = (offset: number) => `/api/mes/productionorder/?${new URLSearchParams({
    search: ERP_ORDER_PREFIX, limit: String(ERP_ORDER_LIMIT), offset: String(offset),
  })}`
  let page = await getJson<OrderPageData>(transport, url(0), signal)
  if (page.filtered_total > page.offset + page.orders.length) {
    page = await getJson<OrderPageData>(transport, url(page.filtered_total - ERP_ORDER_LIMIT), signal)
  }
  const orders = page.orders.filter(order => isErpOrder(order.order_id)).reverse()
  return {
    orders, matched: page.filtered_total, allProductionOrders: page.total,
    truncated: page.filtered_total > page.orders.length, dispatch: page.dispatch, source: page.source,
    reviews: page.reviews, stale_after_s: page.stale_after_s,
  }
}

async function loadWebhooks(transport: typeof fetch, signal: AbortSignal,
  previous: WebhookTarget[] | null): Promise<WebhookTarget[]> {
  const subscriptions = await getJson<WebhookSubscription[]>(transport, '/api/webhooks/subscriptions', signal)
  return Promise.all(subscriptions.map(async subscription => {
    const last = previous?.find(target => target.subscription.target_id === subscription.target_id)?.deliveries ?? null
    const deliveries = await settle(getJson<WebhookDelivery[]>(transport,
      `/api/webhooks/subscriptions/${encodeURIComponent(subscription.target_id)}/deliveries?limit=${WEBHOOK_DELIVERY_LIMIT}`,
      signal), last)
    return { subscription, deliveries }
  }))
}

async function settle<T>(request: Promise<T>, previous: Section<T> | null): Promise<Section<T>> {
  try {
    return { data: await request, error: null, status: 200 }
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') { throw error }
    const message = error instanceof Error ? error.message : 'Unbekannter Fehler.'
    const status = error instanceof IntegrationRequestError ? error.status : null
    return { data: previous?.data ?? null, error: message, status }
  }
}

/** Erzeugt einen Loader, der je Endpunkt den letzten erfolgreichen Stand bei einem Fehler behält. */
export function createIntegrationLoader(transport: typeof fetch = (...args) => fetch(...args)) {
  let previous: IntegrationSnapshot | null = null
  return async (signal: AbortSignal): Promise<IntegrationSnapshot> => {
    const [orders, queue, input, storage, eventTypes, webhooks] = await Promise.all([
      settle(loadErpOrders(transport, signal), previous?.orders ?? null),
      settle(getJson<QueueStatus>(transport, '/api/mes/productionorder/queue-status', signal), previous?.queue ?? null),
      settle(getJson<OrderInputContext>(transport, '/api/mes/orders/input-context?order_type=production', signal),
        previous?.input ?? null),
      settle(getJson<StorageStatus>(transport, '/api/storage/status', signal), previous?.storage ?? null),
      settle(getJson<WebhookEventTypeInfo[]>(transport, '/api/webhooks/event-types', signal), previous?.eventTypes ?? null),
      settle(loadWebhooks(transport, signal, previous?.webhooks.data ?? null), previous?.webhooks ?? null),
    ])
    previous = { orders, queue, input, storage, eventTypes, webhooks, refresh_interval_s: INTEGRATION_REFRESH_S }
    return previous
  }
}

export type CheckState = 'ok' | 'warning' | 'error' | 'unknown' | 'info'

export interface Check {
  id: string
  label: string
  state: CheckState
  summary: string
  detail?: string
}

export const WORKER_PHASES: Record<string, string> = {
  stopped: 'Gestoppt', starting: 'Startet', failed: 'Abgebrochen', waiting_for_leadership: 'Wartet auf Leader-Sperre',
  observing_plc: 'Liest SPS-Zustand', dispatching: 'Verteilt Aufträge', waiting_for_poll: 'Wartet auf nächsten Abruf',
}

export function formatTime(value: string | null, fallback = 'Unbekannt') {
  return value === null ? fallback : new Date(value).toLocaleString('de-DE')
}

/** Relativer Abstand zu einem Bezugszeitpunkt, z. B. „vor 3 Min.“. */
export function ago(value: string | null, now: number) {
  if (value === null) { return null }
  const seconds = Math.max(0, Math.round((now - Date.parse(value)) / 1000))
  if (seconds < 60) { return `vor ${seconds} s` }
  if (seconds < 3600) { return `vor ${Math.floor(seconds / 60)} Min.` }
  if (seconds < 86400) { return `vor ${Math.floor(seconds / 3600)} Std.` }
  const days = Math.floor(seconds / 86400)
  return `vor ${days} ${days === 1 ? 'Tag' : 'Tagen'}`
}

/** Dauer zwischen zwei beobachteten Zeitpunkten; ohne beide Werte bleibt sie unbekannt. */
export function duration(from: string | null, to: string | null) {
  if (from === null || to === null) { return null }
  const seconds = Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 1000))
  if (seconds < 60) { return `${seconds} s` }
  if (seconds < 3600) { return `${Math.floor(seconds / 60)} Min. ${seconds % 60} s` }
  return `${Math.floor(seconds / 3600)} Std. ${Math.floor((seconds % 3600) / 60)} Min.`
}

function unavailable(id: string, label: string, section: Section<unknown>): Check {
  return { id, label, state: 'unknown', summary: 'Nicht abrufbar', detail: section.error ?? undefined }
}

function workerCheck(section: Section<QueueStatus>): Check {
  const label = 'Auftragsworker'
  if (!section.data || section.error) { return unavailable('worker', label, section) }
  const queue = section.data
  const phase = WORKER_PHASES[queue.worker_phase] ?? queue.worker_phase
  const context = [`Phase: ${phase}`, `Wartend: ${queue.queue_size}`,
    queue.current_order_id ? `Aktiver Auftrag: ${queue.current_order_id}` : null].filter(Boolean).join(' · ')
  if (!queue.worker_running) {
    return { id: 'worker', label, state: 'error', summary: 'Läuft nicht', detail: queue.last_error ?? context }
  }
  if (queue.last_error) {
    return { id: 'worker', label, state: 'warning', summary: `Läuft, letzter Fehler: ${queue.last_error}`, detail: context }
  }
  return { id: 'worker', label, state: 'ok', summary: 'Läuft', detail: context }
}

function plcCheck(section: Section<ErpOrders>, now: number): Check {
  const label = 'SPS-Verbindung'
  if (!section.data || section.error) { return unavailable('plc', label, section) }
  const { source, stale_after_s: staleAfter } = section.data
  const last = `Letzte Rückmeldung: ${formatTime(source.last_success_at, 'noch keine')}`
  if (source.connection_status === 'disconnected') {
    return { id: 'plc', label, state: 'error', summary: 'Verbindung unterbrochen', detail: [source.error, last].filter(Boolean).join(' · ') }
  }
  const old = source.last_success_at !== null && now - Date.parse(source.last_success_at) > staleAfter * 1000
  if (source.freshness === 'unknown' || source.connection_status === 'unknown') {
    return { id: 'plc', label, state: 'warning', summary: 'Noch keine bestätigten Daten', detail: [source.error, last].filter(Boolean).join(' · ') }
  }
  if (old || source.freshness === 'stale') {
    return { id: 'plc', label, state: 'warning', summary: 'Daten veraltet', detail: [source.error, last].filter(Boolean).join(' · ') }
  }
  return { id: 'plc', label, state: 'ok', summary: 'Verbunden, Daten aktuell', detail: last }
}

function catalogCheck(section: Section<OrderInputContext>): Check {
  const label = 'Auftragsannahme (Produktkatalog)'
  if (!section.data || section.error) { return unavailable('catalog', label, section) }
  const context = section.data
  const stand = `Stand: ${formatTime(context.observed_at, 'kein Katalogstand')}`
  const products = `${context.products.length} Produkte · Kapazität: ${context.capacity ?? 'unbekannt'} Einheiten`
  if (!context.available) {
    return { id: 'catalog', label, state: 'error', summary: context.error ?? 'Nicht verfügbar',
      detail: `Das ERP sendet nur, wenn die Annahme verfügbar ist. ${products} · ${stand}` }
  }
  return { id: 'catalog', label, state: 'ok', summary: 'Verfügbar', detail: `${products} · ${stand}` }
}

function dispatchCheck(section: Section<ErpOrders>): Check {
  const label = 'Auftragsstart'
  if (!section.data || section.error) { return unavailable('dispatch', label, section) }
  const { dispatch, reviews } = section.data
  if (dispatch.reason) {
    const detail = reviews.length > 0 ? `${reviews.length} Lauf/Läufe mit offener Prüfung` : undefined
    return { id: 'dispatch', label, state: 'warning', summary: `Gesperrt: ${dispatch.reason}`, detail }
  }
  if (dispatch.active_run_id) {
    return { id: 'dispatch', label, state: 'ok', summary: 'Ein Lauf ist aktiv; weitere Aufträge warten.' }
  }
  return { id: 'dispatch', label, state: 'ok', summary: 'Frei für neue Starts' }
}

/** Bewertet die Voraussetzungen, unter denen ERP-Aufträge angenommen und gestartet werden. */
export function readinessChecks(snapshot: IntegrationSnapshot, now: number): Check[] {
  return [catalogCheck(snapshot.input), workerCheck(snapshot.queue), plcCheck(snapshot.orders, now), dispatchCheck(snapshot.orders)]
}

export function outboundCheck(section: Section<StorageStatus>, now: number): Check {
  const label = 'RabbitMQ-Ausgang (Lagerereignisse)'
  if (!section.data || section.error) { return unavailable('outbound', label, section) }
  const outbound = section.data.outbound
  const published = `Letzte Veröffentlichung: ${formatTime(outbound.last_published_at, 'seit Backendstart keine')}`
  if (outbound.last_error) {
    return { id: 'outbound', label, state: 'error', summary: outbound.last_error, detail: published }
  }
  if (outbound.pending_count === null) {
    return { id: 'outbound', label, state: 'warning', summary: 'Rückstau nicht lesbar', detail: published }
  }
  if (outbound.pending_count > 0 && outbound.oldest_pending_at !== null &&
    now - Date.parse(outbound.oldest_pending_at) > OUTBOX_BACKLOG_AFTER_S * 1000) {
    return { id: 'outbound', label, state: 'warning',
      summary: `${outbound.pending_count} Ereignisse warten seit ${formatTime(outbound.oldest_pending_at)}`, detail: published }
  }
  return { id: 'outbound', label, state: 'ok',
    summary: outbound.pending_count === 0 ? 'Keine offenen Ereignisse' : `${outbound.pending_count} Ereignisse in Zustellung`, detail: published }
}

/** Bewertet die Lagerbeobachtung, aus der die ausgehenden Lagerereignisse entstehen (ab #107). */
export function plcStorageCheck(section: Section<StorageStatus>, now: number): Check {
  const label = 'SPS-Lagerbeobachtung'
  if (!section.data || section.error) { return unavailable('plc-storage', label, section) }
  const watch = section.data.plc_storage as StoragePlcWatchStatus | undefined
  if (!watch) {
    return { id: 'plc-storage', label, state: 'info', summary: 'Nicht verfügbar',
      detail: 'Diese Backendversion meldet keinen Zustand der Lagerbeobachtung.' }
  }
  const detail = `Letzte Lesung: ${formatTime(watch.last_observed_at, 'keine')} · Letzte Änderung: ${formatTime(watch.last_change_at, 'seit Backendstart keine')}`
  if (watch.last_error) {
    return { id: 'plc-storage', label, state: 'error', summary: watch.last_error, detail }
  }
  if (watch.last_observed_at === null) {
    return { id: 'plc-storage', label, state: 'warning', summary: 'Noch kein Lagerstand gelesen', detail }
  }
  if (now - Date.parse(watch.last_observed_at) > PLC_STORAGE_STALE_AFTER_S * 1000) {
    return { id: 'plc-storage', label, state: 'warning', summary: 'Letzte Lesung veraltet', detail }
  }
  return { id: 'plc-storage', label, state: 'ok', summary: 'Lagerstände werden gelesen', detail }
}

export function inboundCheck(section: Section<StorageStatus>): Check {
  const label = 'RabbitMQ-Eingang (Lagerbestand)'
  if (!section.data || section.error) { return unavailable('inbound', label, section) }
  const inbound = section.data.inbound
  const received = `Letzte Nachricht: ${formatTime(inbound.last_message_at, 'keine')}`
  if (!inbound.configured) {
    return { id: 'inbound', label, state: 'info', summary: 'Nicht konfiguriert',
      detail: 'Benötigt RABBITMQ_URL und eine eigene RABBITMQ_STORAGE_INBOUND_QUEUE.' }
  }
  const queue = `Queue: ${inbound.queue ?? 'unbekannt'}`
  if (!inbound.connected) {
    return { id: 'inbound', label, state: 'error', summary: inbound.last_error ?? 'Nicht verbunden', detail: `${queue} · ${received}` }
  }
  if (inbound.rejected_count > 0) {
    return { id: 'inbound', label, state: 'warning',
      summary: `${inbound.rejected_count} Nachrichten abgewiesen (zuletzt ${formatTime(inbound.last_rejected_at)})`,
      detail: `${queue} · Dead-Letter: ${inbound.dead_letter_queue ?? 'unbekannt'} · ${received}` }
  }
  return { id: 'inbound', label, state: 'ok', summary: 'Verbunden', detail: `${queue} · ${received}` }
}

/** Fasst den Gesamtzustand zusammen: Störung vor Einschränkung vor Bereitschaft. */
export function overallState(checks: Check[]): 'ok' | 'warning' | 'error' {
  if (checks.some(check => check.state === 'error')) { return 'error' }
  if (checks.some(check => check.state === 'warning' || check.state === 'unknown')) { return 'warning' }
  return 'ok'
}
