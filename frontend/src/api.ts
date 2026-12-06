import type {
  ConfigOptions, DatasetConfig, DeterminismResult, Item, ItemDetail, ItemsPage, Manifest, ModelInfo,
  ResultsPage, RunInfo, RunState, StripeStatus, Validation,
} from './types'

export const USE_MOCK = ['1', 'true', 'yes'].includes(String(import.meta.env.VITE_USE_MOCK ?? '').toLowerCase())

export class ApiError extends Error {
  status: number
  offline: boolean
  constructor(status: number, message: string, offline = false) {
    super(message)
    this.status = status
    this.offline = offline || status === 0
  }
}

/** True when the failure means "backend unreachable" rather than "backend said no". */
export function isOffline(e: unknown): boolean {
  return e instanceof ApiError ? e.offline || e.status === 502 || e.status === 503 || e.status === 504 : e instanceof TypeError
}

type Query = Record<string, string | number | boolean | null | undefined>

function qs(q?: Query): string {
  if (!q) return ''
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  const s = p.toString()
  return s ? `?${s}` : ''
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (USE_MOCK) {
    const { mockRequest } = await import('./mock')
    return mockRequest(method, path, body) as Promise<T>
  }
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new ApiError(0, 'Backend unreachable')
  }
  const text = await res.text()
  let data: unknown = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!res.ok) {
    const detail = (data && typeof data === 'object' && 'detail' in data) ? (data as { detail: unknown }).detail : data
    const msg = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : res.statusText
    // A dev-proxy / nginx failure to reach the backend comes back as a 5xx with an empty or HTML body.
    const proxyFail = res.status >= 500 && (!text || /^\s*</.test(text))
    throw new ApiError(res.status, proxyFail ? 'Backend unreachable' : msg || `HTTP ${res.status}`, proxyFail)
  }
  return data as T
}

const enc = encodeURIComponent

export const api = {
  health: () => request<{ ok: boolean; version?: string }>('GET', '/health'),
  options: () => request<ConfigOptions>('GET', '/config/options'),

  datasets: () => request<Manifest[]>('GET', '/datasets'),
  createDataset: (cfg: DatasetConfig) => request<{ dataset_id: string; manifest: Manifest }>('POST', '/datasets', cfg),
  dataset: (id: string) => request<{ manifest: Manifest; validation: Validation | null }>('GET', `/datasets/${enc(id)}`),
  items: (id: string, q: Query) => request<ItemsPage>('GET', `/datasets/${enc(id)}/items${qs(q)}`),
  item: (id: string, itemId: string) => request<ItemDetail>('GET', `/datasets/${enc(id)}/items/${enc(itemId)}`),
  determinism: (id: string) => request<DeterminismResult>('POST', `/datasets/${enc(id)}/determinism`),

  models: () => request<ModelInfo[]>('GET', '/models'),
  runs: () => request<RunInfo[]>('GET', '/runs'),
  startRun: (body: { dataset_id: string; model: string; limit?: number }) => request<{ run_id: string }>('POST', '/runs', body),
  run: (id: string) => request<RunState>('GET', `/runs/${enc(id)}`),
  results: (id: string, q: Query) => request<ResultsPage>('GET', `/runs/${enc(id)}/results${qs(q)}`),

  stripeStatus: () => request<StripeStatus>('GET', '/stripe/status'),
  stripeDataset: (body: { seed: number; n_invoices: number }) =>
    request<{ dataset_id: string; manifest: Manifest }>('POST', '/stripe/datasets', body),
}

/** item.image is relative to the dataset dir, e.g. "images/INV000007-classic-en-indian-clean.png". */
export function imageUrl(item: Pick<Item, 'dataset_id' | 'image'>): string {
  if (USE_MOCK) return mockImageUrl(item)
  const filename = item.image.replace(/^images\//, '')
  return `/api/datasets/${enc(item.dataset_id)}/images/${filename.split('/').map(enc).join('/')}`
}

let mockImg: ((i: Pick<Item, 'dataset_id' | 'image'>) => string) | null = null
export function registerMockImage(fn: (i: Pick<Item, 'dataset_id' | 'image'>) => string) { mockImg = fn }
function mockImageUrl(item: Pick<Item, 'dataset_id' | 'image'>) { return mockImg ? mockImg(item) : '' }
