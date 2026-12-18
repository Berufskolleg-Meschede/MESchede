import type { OrderPageData, OrderOverview, OrderType, RunReview, ReviewResult, OrderStatus, OrderDetailView,
  OrderInputContext, OrderPayload, OrderAdmission } from './types'

export class OrderApiError extends Error {
  constructor(message: string, public readonly status: number,
    public readonly fieldErrors: { loc: (string | number)[]; msg: string }[] = []) {
    super(message)
    this.name = 'OrderApiError'
  }
}

/** Transportiert ausschließlich echte Auftragsdaten; ein Quellenfehler aktiviert keine Demodaten. */
export class OrderApiClient {
  constructor(
    private readonly baseUrl = '/api/mes',
    private readonly transport: typeof fetch = (...args) => fetch(...args),
  ) {}

  private async fetchResponse(path: string, options: RequestInit = {}): Promise<Response> {
    const response = await this.transport(`${this.baseUrl}${path}`, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...options.headers },
      cache: 'no-store',
    })
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      const fields = Array.isArray(body?.detail) ? body.detail : []
      const detail = typeof body?.detail === 'string' ? body.detail :
        response.status === 422 ? 'Die Angaben sind ungültig. Bitte die markierten Felder prüfen.' :
        'Die Auftragsdaten konnten nicht geladen werden. Bitte erneut versuchen.'
      throw new OrderApiError(detail, response.status, fields)
    }
    return response
  }

  private async request<T>(path: string, options?: RequestInit): Promise<T> {
    const response = await this.fetchResponse(path, options)
    return response.json()
  }

  list(
    type: OrderType,
    options: { offset?: number; search?: string; status?: OrderStatus | 'all' } = {},
    signal?: AbortSignal,
  ): Promise<OrderPageData> {
    const parameters = new URLSearchParams({
      offset: String(options.offset ?? 0), limit: '50', search: options.search ?? '',
    })
    if (options.status && options.status !== 'all') { parameters.set('status', options.status) }
    return this.request(`/${type === 'production' ? 'productionorder' : 'deliveryorder'}/?${parameters}`, { signal })
  }

  overview(signal?: AbortSignal): Promise<OrderOverview> {
    return this.request('/orders/overview', { signal })
  }

  detail(type: OrderType, orderId: string, signal?: AbortSignal): Promise<OrderDetailView> {
    return this.request(`/${type === 'production' ? 'productionorder' : 'deliveryorder'}/${encodeURIComponent(orderId)}`, { signal })
  }

  async deleteQueued(type: OrderType, orderId: string, runId: string): Promise<void> {
    const resource = type === 'production' ? 'productionorder' : 'deliveryorder'
    const query = new URLSearchParams({ run_id: runId })
    await this.fetchResponse(`/${resource}/${encodeURIComponent(orderId)}?${query}`, { method: 'DELETE' })
  }

  inputContext(type: OrderType, signal?: AbortSignal): Promise<OrderInputContext> {
    return this.request(`/orders/input-context?order_type=${type}`, { signal })
  }

  synchronizeCatalog(type: OrderType): Promise<OrderInputContext> {
    return this.request(`/orders/catalog/sync?order_type=${type}`, { method: 'POST' })
  }

  create(type: OrderType, data: OrderPayload): Promise<OrderAdmission> {
    return this.request(`/${type === 'production' ? 'productionorder' : 'deliveryorder'}/`, {
      method: 'POST', body: JSON.stringify(data),
    })
  }

  review(runId: string, data: RunReview): Promise<ReviewResult> {
    return this.request(`/orders/runs/${encodeURIComponent(runId)}/reviews`, {
      method: 'POST', body: JSON.stringify(data),
    })
  }
}

export const api = new OrderApiClient()
