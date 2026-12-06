import { useMemo, useRef, useState } from 'react'
import type { Cell, Metrics, ModelInfo } from './types'
import { ci, errMsg, pct } from './lib'
import { isOffline } from './api'

/** Guilloche rosette: the security-print mark found on cheques and stamp paper. Authored, not an icon. */
export function Guilloche({ size = 32, stroke = 'currentColor', loops = 3, className, strokeWidth = 0.6, opacity = 1 }: { size?: number; stroke?: string; loops?: number; className?: string; strokeWidth?: number; opacity?: number }) {
  const paths = useMemo(() => {
    const out: string[] = []
    for (let l = 0; l < loops; l++) {
      const R = 46 - l * 9, r = 7 + l * 2.2, d = 18 - l * 3
      let p = ''
      for (let i = 0; i <= 720; i++) {
        const t = (i / 720) * Math.PI * 2 * r
        const x = 50 + (R - r) * Math.cos(t) + d * Math.cos(((R - r) / r) * t)
        const y = 50 + (R - r) * Math.sin(t) - d * Math.sin(((R - r) / r) * t)
        p += `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`
      }
      out.push(p)
    }
    return out
  }, [loops])
  return (
    <svg viewBox="0 0 100 100" width={size} height={size} className={className} aria-hidden="true" style={{ opacity }}>
      {paths.map((d, i) => <path key={i} d={d} fill="none" stroke={stroke} strokeWidth={strokeWidth} />)}
    </svg>
  )
}

export function KindStamp({ kind, configured = true }: { kind: ModelInfo['kind'] | undefined; configured?: boolean }) {
  if (!configured) return <span className="stamp stamp--off">Not configured</span>
  if (kind === 'simulated') return <span className="stamp stamp--sim" title="Deterministic noisy simulator. Not a real model.">Simulated</span>
  if (kind === 'live') return <span className="stamp stamp--live">Live model</span>
  if (kind === 'baseline') return <span className="stamp stamp--base">Baseline</span>
  return null
}

/** Guess a run's model kind when run.json doesn't carry it. */
export function kindOf(modelId: string, models?: ModelInfo[]): ModelInfo['kind'] | undefined {
  const m = models?.find((x) => x.id === modelId)
  if (m) return m.kind
  if (modelId === 'mock') return 'simulated'
  if (modelId === 'oracle' || modelId === 'blind') return 'baseline'
  return 'live'
}

export function Stamp({ ok, yes = 'Pass', no = 'Fail' }: { ok: boolean | null | undefined; yes?: string; no?: string }) {
  if (ok === null || ok === undefined) return <span className="stamp stamp--off">n/a</span>
  return ok ? <span className="stamp stamp--pass">{yes}</span> : <span className="stamp stamp--fail">{no}</span>
}

export function TierTag({ tier }: { tier: string }) {
  return <span className={`tag tag--tier-${tier}`}>{tier}</span>
}

export function Loading({ label = 'Loading', rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div className="pad" role="status" aria-label={label} style={{ display: 'grid', gap: 10 }}>
      {Array.from({ length: rows }, (_, i) => <div key={i} className="skeleton" style={{ height: 18, width: `${90 - i * 14}%` }} />)}
    </div>
  )
}

export function ErrorState({ error, retry, what = 'this' }: { error: unknown; retry?: () => void; what?: string }) {
  const off = isOffline(error)
  return (
    <div className="state state--error" role="alert">
      <h3>{off ? 'Backend is not reachable' : `Could not load ${what}`}</h3>
      <p className="muted">{off ? 'Start the API on port 8000 (uvicorn invoicelens.api:app), or run the UI with VITE_USE_MOCK=1 for demo fixtures.' : errMsg(error)}</p>
      {retry && <button className="btn btn--ghost btn--sm" onClick={retry}>Try again</button>}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return <div className="state"><Guilloche size={56} stroke="var(--guilloche)" /><h3>{title}</h3>{children && <div>{children}</div>}</div>
}

export function Rate({ label, value, tone, note }: { label: string; value: number | null | undefined; tone?: 'good' | 'bad'; note?: string }) {
  return (
    <div className={`rate ${tone ? `rate--${tone}` : ''}`}>
      <span className="small">{label}{note && <span className="muted"> · {note}</span>}</span>
      <span className="num small">{pct(value, 1)}</span>
      <div className="rate__bar"><div className="rate__fill" style={{ width: `${Math.max(0, Math.min(1, value ?? 0)) * 100}%` }} /></div>
    </div>
  )
}

/** Sequential ink-density ramp for accuracy; text flips to white once the fill is dark. */
function heatColor(v: number) {
  const l = 96 - v * 70 // lightness 96 → 26
  const c = 0.015 + v * 0.1
  return { background: `oklch(${l}% ${c} 268)`, color: l < 58 ? '#fff' : 'var(--ink)' }
}

export function Heatmap({ m }: { m: Metrics }) {
  const h = m.heatmap
  const rows = h.row_labels ?? ['extract', 'lookup', 'compute', 'verify', 'abstain'].slice(0, h.cells.length)
  const cols = h.col_labels ?? ['clean', 'light', 'medium', 'heavy'].slice(0, h.cells[0]?.length ?? 0)
  const val = (x: number | null | Cell) => (x === null || x === undefined ? null : typeof x === 'number' ? x : x.acc)
  const nOf = (x: number | null | Cell) => (x && typeof x === 'object' ? x.n : undefined)
  return (
    <div>
      <div className="heatmap" style={{ gridTemplateColumns: `auto repeat(${cols.length}, minmax(52px, 1fr))` }} role="table" aria-label={`Accuracy by ${h.rows} and ${h.cols}`}>
        <div className="heatmap__corner" role="columnheader">{h.rows} \ {h.cols}</div>
        {cols.map((c) => <div key={c} className="heatmap__col" role="columnheader">{c}</div>)}
        {rows.map((r, i) => (
          <div key={r} role="row" style={{ display: 'contents' }}>
            <div className="heatmap__row" role="rowheader">{r}</div>
            {cols.map((c, j) => {
              const cell = h.cells[i]?.[j] ?? null
              const v = val(cell)
              const n = nOf(cell)
              return v === null
                ? <div key={c} className="heatmap__cell heatmap__cell--empty" role="cell" title="No items">none</div>
                : <div key={c} className="heatmap__cell" role="cell" style={heatColor(v)} title={`${r} × ${c}: ${pct(v, 1)}${n ? ` (n=${n})` : ''}`}>{pct(v)}</div>
            })}
          </div>
        ))}
      </div>
      <div className="legend"><span>0%</span><span className="legend__ramp" style={{ background: 'linear-gradient(to right, oklch(96% 0.015 268), oklch(26% 0.115 268))' }} /><span>100% accuracy</span></div>
    </div>
  )
}

export function CIBars({ data, order }: { data: Record<string, Cell> | undefined; order?: string[] }) {
  if (!data || !Object.keys(data).length) return <p className="muted small">No data for this breakdown.</p>
  const keys = order ? order.filter((k) => k in data).concat(Object.keys(data).filter((k) => !order.includes(k))) : Object.keys(data)
  return (
    <div className="cibars">
      {keys.map((k) => {
        const c = data[k]
        const [lo, hi] = ci(c)
        const acc = c.acc ?? 0
        return (
          <div className="cibar" key={k} title={`${k}: ${pct(acc, 1)}, 95% CI ${pct(lo, 0)}–${pct(hi, 0)}, n=${c.n}`}>
            <span className="cibar__label">{k}</span>
            <div className="cibar__track" role="img" aria-label={`${k} accuracy ${pct(acc, 1)}, 95% confidence interval ${pct(lo)} to ${pct(hi)}, ${c.n} items`}>
              <div className="cibar__fill" style={{ width: `${acc * 100}%`, opacity: 0.85 }} />
              <div className="cibar__ci" style={{ left: `${lo * 100}%`, width: `${Math.max(0.5, (hi - lo) * 100)}%` }} />
            </div>
            <span className="cibar__val">{pct(acc)}<small>n={c.n}</small></span>
          </div>
        )
      })}
    </div>
  )
}

/** Zoomable document viewer: click to zoom to the clicked point, buttons for steps. */
export function ZoomImage({ src, alt }: { src: string; alt: string }) {
  const [scale, setScale] = useState(1)
  const [failed, setFailed] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const zoomTo = (s: number, cx?: number, cy?: number) => {
    const el = box.current
    if (!el) return setScale(s)
    const fx = cx ?? 0.5, fy = cy ?? 0
    setScale(s)
    requestAnimationFrame(() => setTimeout(() => {
      el.scrollLeft = fx * el.scrollWidth - el.clientWidth / 2
      el.scrollTop = fy * el.scrollHeight - el.clientHeight / 2
    }, 30))
  }
  return (
    <div>
      <div className="zoom__bar">
        <span className="grow">Click the document to inspect at 2.5×</span>
        <button className="btn btn--ghost btn--sm" onClick={() => zoomTo(Math.max(1, scale - 0.5))} disabled={scale <= 1} aria-label="Zoom out">−</button>
        <span className="num" style={{ minWidth: 44, textAlign: 'center' }}>{Math.round(scale * 100)}%</span>
        <button className="btn btn--ghost btn--sm" onClick={() => zoomTo(Math.min(4, scale + 0.5))} disabled={scale >= 4} aria-label="Zoom in">+</button>
        <button className="btn btn--ghost btn--sm" onClick={() => zoomTo(1)} disabled={scale === 1}>Fit</button>
        <a className="btn btn--ghost btn--sm" href={src} target="_blank" rel="noreferrer">Open</a>
      </div>
      <div ref={box} className={`zoom ${scale > 1 ? 'zoom--in' : ''}`}
        onClick={(e) => {
          const img = e.currentTarget.querySelector('img')
          if (!img) return
          const r = img.getBoundingClientRect()
          if (scale > 1) zoomTo(1)
          else zoomTo(2.5, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height)
        }}>
        {failed
          ? <div className="state"><h3>Image unavailable</h3><p className="muted small">The backend did not return this PNG.</p></div>
          : <img src={src} alt={alt} style={{ width: `${scale * 100}%`, maxWidth: scale === 1 ? '100%' : 'none', maxHeight: scale === 1 ? '100%' : 'none', objectFit: 'contain', height: scale === 1 ? '100%' : 'auto' }} onError={() => setFailed(true)} />}
      </div>
    </div>
  )
}

export function Thumb({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState(false)
  if (failed || !src) return <div style={{ height: '100%', display: 'grid', placeItems: 'center' }} className="muted small">no image</div>
  return <img src={src} alt={alt} loading="lazy" onError={() => setFailed(true)} />
}
