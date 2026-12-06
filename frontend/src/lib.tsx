import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { Cell, Family, Item, Validation, Manifest } from './types'

// ---------- tiny history router ----------
const listeners = new Set<() => void>()
function subscribe(fn: () => void) {
  listeners.add(fn)
  window.addEventListener('popstate', fn)
  return () => { listeners.delete(fn); window.removeEventListener('popstate', fn) }
}
export function navigate(to: string, replace = false) {
  if (to === location.pathname + location.search) return
  if (replace) history.replaceState(null, '', to)
  else history.pushState(null, '', to)
  listeners.forEach((l) => l())
  if (!replace) window.scrollTo({ top: 0 })
}
export function useLocation() {
  const href = useSyncExternalStore(subscribe, () => location.pathname + location.search)
  const url = new URL(href, location.origin)
  return { path: url.pathname, query: url.searchParams }
}
/** Update one or more query params without adding history entries. */
export function setQuery(patch: Record<string, string | null | undefined>, push = false) {
  const p = new URLSearchParams(location.search)
  for (const [k, v] of Object.entries(patch)) { if (v === null || v === undefined || v === '') p.delete(k); else p.set(k, v) }
  const s = p.toString()
  navigate(location.pathname + (s ? `?${s}` : ''), !push)
}
export function Link({ to, children, className, ...rest }: { to: string; children: React.ReactNode; className?: string } & React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  return (
    <a href={to} className={className} {...rest}
      onClick={(e) => {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        e.preventDefault()
        navigate(to)
      }}>
      {children}
    </a>
  )
}

// ---------- async ----------
export interface Async<T> { data: T | undefined; error: unknown; loading: boolean; reload: () => void }
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): Async<T> {
  const [state, setState] = useState<{ data: T | undefined; error: unknown; loading: boolean }>({ data: undefined, error: null, loading: true })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let live = true
    setState((s) => ({ ...s, loading: true, error: null }))
    fn().then((data) => live && setState({ data, error: null, loading: false }), (error) => live && setState({ data: undefined, error, loading: false }))
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])
  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { ...state, reload }
}

export function useInterval(fn: () => void, ms: number | null) {
  const ref = useRef(fn)
  ref.current = fn
  useEffect(() => {
    if (ms === null) return
    const id = setInterval(() => ref.current(), ms)
    return () => clearInterval(id)
  }, [ms])
}

// ---------- formatting ----------
export const pct = (x: number | null | undefined, digits = 0) => (x === null || x === undefined || Number.isNaN(x) ? '—' : `${(x * 100).toFixed(digits)}%`)
export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))
export function when(iso?: string) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
export function wilson(acc: number, n: number): [number, number] {
  if (!n) return [0, 1]
  const z = 1.96, d = 1 + (z * z) / n
  const c = (acc + (z * z) / (2 * n)) / d
  const h = (z * Math.sqrt((acc * (1 - acc)) / n + (z * z) / (4 * n * n))) / d
  return [Math.max(0, c - h), Math.min(1, c + h)]
}
export function ci(cell: Cell): [number, number] {
  if (typeof cell.lo === 'number' && typeof cell.hi === 'number') return [cell.lo, cell.hi]
  return wilson(cell.acc ?? 0, cell.n)
}

// ---------- validation gates (validation.json is loosely specified; normalise defensively) ----------
export const GATES: { id: string; name: string; what: string }[] = [
  { id: 'dual_calc', name: 'dual_calc', what: 'A second calculator (Fraction/Decimal, separate code path) reproduces every number in the answer.' },
  { id: 'gstin', name: 'gstin', what: 'Printed GSTIN checksums are valid, or invalid exactly where a tamper was planted.' },
  { id: 'visible', name: 'visible', what: 'Every field the answer needs sits inside the image, unoccluded, at least 9 px tall after damage.' },
  { id: 'unique', name: 'unique', what: 'Argmax questions need a 5% winning margin; text answers must be unambiguous on the page.' },
  { id: 'blind', name: 'blind', what: 'A no-image majority baseline per template. Templates it answers above 60% are flagged as leaky.' },
  { id: 'determinism', name: 'determinism', what: 'Rebuilding from the same seed gives byte-identical items and image SHA-256 hashes.' },
]

export interface GateStat { passed: number | null; total: number | null; ok: boolean | null; note?: string }

export function gateStats(v: Validation | null | undefined, m?: Manifest): Record<string, GateStat> {
  const out: Record<string, GateStat> = {}
  const src = (v?.gates ?? v ?? {}) as Record<string, unknown>
  const reasons = v?.rejected_by_reason ?? {}
  for (const g of GATES) {
    const raw = src[g.id] ?? (v as Record<string, unknown> | undefined)?.[g.id]
    let s: GateStat = { passed: null, total: null, ok: null }
    if (typeof raw === 'boolean') s = { passed: null, total: null, ok: raw }
    else if (typeof raw === 'number') s = raw <= 1 ? { passed: null, total: null, ok: raw >= 0.999, note: `${(raw * 100).toFixed(1)}%` } : { passed: raw, total: null, ok: true }
    else if (raw && typeof raw === 'object') {
      const o = raw as Record<string, unknown>
      const passed = num(o.passed ?? o.pass ?? o.n_passed)
      const failed = num(o.failed ?? o.fail ?? o.n_failed)
      const total = num(o.total ?? o.n ?? o.n_checked) ?? (passed !== null && failed !== null ? passed + failed : null)
      const okField = o.ok ?? o.identical ?? o.passed_all
      s = { passed, total, ok: typeof okField === 'boolean' ? okField : passed !== null && total !== null ? passed === total : null, note: typeof o.note === 'string' ? o.note : undefined }
      if (g.id === 'blind' && Array.isArray(o.flagged)) s.note = `${o.flagged.length} template(s) flagged`
    } else if (m && ['dual_calc', 'visible', 'unique', 'gstin'].includes(g.id)) {
      const total = m.n_items + m.n_rejected
      const failed = typeof reasons[g.id] === 'number' ? reasons[g.id] : null
      if (failed !== null) s = { passed: total - failed, total, ok: failed === 0 }
    }
    if (g.id === 'blind' && v?.blind?.flagged_templates && !s.note) s.note = `${v.blind.flagged_templates.length} template(s) flagged`
    if (g.id === 'determinism' && v?.determinism && s.ok === null) s.ok = !!v.determinism.identical
    out[g.id] = s
  }
  return out
}
function num(x: unknown): number | null { return typeof x === 'number' && Number.isFinite(x) ? x : null }

export function answerText(a: { type: string; value: unknown; display?: string; tolerance?: number | null }) {
  if (a.type === 'unanswerable') return 'Abstain (CANNOT_DETERMINE)'
  if (a.type === 'bool') return a.value ? 'Yes' : 'No'
  const base = a.display ?? String(a.value)
  return hasTolerance(a) ? `${base} ± ${fmtTol(a.tolerance!)}` : base
}
export const hasTolerance = (a: { type: string; tolerance?: number | null }) => a.type === 'number' && typeof a.tolerance === 'number' && a.tolerance > 0
export const fmtTol = (t: number) => (Number.isInteger(t) ? t.toLocaleString('en-IN') : t.toLocaleString('en-IN', { maximumFractionDigits: 2 }))

// ---------- task families (ADDENDUM A) ----------
/** Older datasets carry no family field: missing means "invoice". */
export function familyOf(it: Pick<Item, 'family' | 'variant'>): Family {
  return it.family ?? it.variant?.family ?? 'invoice'
}
/** Does this dataset contain (or was it configured for) chart items? */
export function hasCharts(m?: Manifest | null): boolean {
  if (!m) return false
  if (m.counts?.by_family) return (m.counts.by_family.chart ?? 0) > 0
  return !!m.config?.families?.includes('chart')
}
/** Short human description of an item's variant. */
export function variantText(it: Pick<Item, 'family' | 'variant'>): string {
  const v = it.variant
  if (familyOf(it) === 'chart') return [v.layout, v.palette && `${v.palette} palette`, v.labels === undefined ? null : v.labels ? 'labels' : 'no labels', v.numfmt, v.damage].filter(Boolean).join(' · ')
  return `${v.layout} · ${v.lang} · ${v.numfmt} · ${v.damage}`
}
