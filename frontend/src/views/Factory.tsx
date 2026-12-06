import { useEffect, useState } from 'react'
import { api } from '../api'
import { Empty, ErrorState, Loading, Stamp } from '../components'
import { Link, errMsg, navigate, useAsync, when } from '../lib'
import type { ConfigOptions, DatasetConfig, DeterminismResult, Manifest } from '../types'

const FALLBACK: DatasetConfig = {
  seed: 42, n_invoices: 40, layouts: ['classic', 'modern', 'thermal'], langs: ['en', 'bi'], numfmts: ['indian', 'western'],
  damages: ['clean', 'medium'], regime: 'gst2', anomaly_rate: 0.35, variants_per_invoice: 3, include_abstain: true, sweep: null,
  families: ['invoice', 'chart'], n_charts: 24,
}
const LABELS: Record<string, string> = {
  classic: 'Classic A4', modern: 'Modern', thermal: 'Thermal receipt', en: 'English', bi: 'English + हिन्दी',
  indian: 'Indian 1,23,456.00', western: 'Western 123,456.00', clean: 'Clean', light: 'Light', medium: 'Medium', heavy: 'Heavy',
  gst2: 'GST 2.0 slabs', legacy: 'Legacy slabs', invoice: 'Invoices', chart: 'GST analytics charts',
}

type ListKey = 'layouts' | 'langs' | 'numfmts' | 'damages' | 'families'

export default function Factory() {
  const opts = useAsync<ConfigOptions>(() => api.options().catch(() => ({})), [])
  const list = useAsync(() => api.datasets(), [])
  const [cfg, setCfg] = useState<DatasetConfig>(FALLBACK)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [made, setMade] = useState<Manifest | null>(null)

  useEffect(() => { if (opts.data?.defaults) setCfg((c) => ({ ...c, ...opts.data!.defaults })) }, [opts.data])

  const choices = (k: ListKey, fb: string[]) => (opts.data?.[k] as string[] | undefined) ?? fb
  const toggle = (k: ListKey, v: string) => setCfg((c) => {
    const cur = (c[k] ?? []) as string[]
    const next = cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]
    return { ...c, [k]: next.length ? next : cur }
  })

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setErr(null); setMade(null)
    try {
      const r = await api.createDataset(cfg)
      setMade(r.manifest)
      list.reload()
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  const chipSet = (k: ListKey, fb: string[], legend: string) => (
    <fieldset className="field">
      <legend className="label">{legend}</legend>
      <div className="chips">
        {choices(k, fb).map((v) => (
          <label className="chip" key={v}>
            <input type="checkbox" checked={((cfg[k] ?? []) as string[]).includes(v)} onChange={() => toggle(k, v)} />
            <span>{LABELS[v] ?? v}</span>
          </label>
        ))}
      </div>
    </fieldset>
  )

  const fams = cfg.families ?? ['invoice']
  const charts = fams.includes('chart')
  const estItems = (fams.includes('invoice') ? cfg.n_invoices * cfg.variants_per_invoice * 6 : 0) + (charts ? (cfg.n_charts ?? 24) * 3 * 4 : 0)

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Factory</h1>
          <p>Every knob is a metamorphic axis. Same seed, same config, same bytes: rebuild any dataset and prove it with a hash.</p>
        </div>
      </div>
      <div className="factory">
        <form className="sheet form" onSubmit={submit} aria-labelledby="cfg-h">
          <h2 id="cfg-h" style={{ fontSize: '1.15rem' }}>New dataset</h2>
          <div className="form-row">
            <div className="field"><label htmlFor="seed">Seed</label><input id="seed" type="number" value={cfg.seed} onChange={(e) => setCfg({ ...cfg, seed: Number(e.target.value) })} /></div>
            <div className="field"><label htmlFor="n">Invoices</label><input id="n" type="number" min={1} max={60} value={cfg.n_invoices} onChange={(e) => setCfg({ ...cfg, n_invoices: Math.max(1, Math.min(60, Number(e.target.value))) })} /><span className="hint">Up to 60, built synchronously</span></div>
          </div>
          <div className="form-row">
            {chipSet('families', ['invoice', 'chart'], 'Task families')}
            <div className="field">
              <label htmlFor="nch">Charts</label>
              <input id="nch" type="number" min={1} max={120} value={cfg.n_charts ?? 24} disabled={!charts} onChange={(e) => setCfg({ ...cfg, n_charts: Math.max(1, Math.min(120, Number(e.target.value))) })} />
              <span className="hint">{charts ? 'bar, hbar, line, pie, grouped' : 'Charts family is off'}</span>
            </div>
          </div>
          <p className="hint" style={{ marginTop: -8 }}>Charts plot GST collected by month, tax by state, slab share and top HSN codes, derived from the same invoice batch. Values read without data labels are scored within an axis-based tolerance.</p>
          {chipSet('layouts', ['classic', 'modern', 'thermal'], 'Invoice layouts')}
          {chipSet('langs', ['en', 'bi'], 'Language')}
          {chipSet('numfmts', ['indian', 'western'], 'Number grouping')}
          {chipSet('damages', ['clean', 'light', 'medium', 'heavy'], 'Scan damage')}
          <div className="form-row">
            <div className="field">
              <label htmlFor="regime">Tax regime</label>
              <select id="regime" value={cfg.regime} onChange={(e) => setCfg({ ...cfg, regime: e.target.value as DatasetConfig['regime'] })}>
                {((opts.data?.regimes as string[] | undefined) ?? ['gst2', 'legacy']).map((r) => <option key={r} value={r}>{LABELS[r] ?? r}</option>)}
              </select>
            </div>
            <div className="field"><label htmlFor="vpi">Variants per invoice</label><input id="vpi" type="number" min={1} max={8} value={cfg.variants_per_invoice} onChange={(e) => setCfg({ ...cfg, variants_per_invoice: Math.max(1, Math.min(8, Number(e.target.value))) })} /></div>
          </div>
          <div className="field">
            <label htmlFor="anom">Tamper rate <span className="num" style={{ float: 'right', fontWeight: 500 }}>{Math.round(cfg.anomaly_rate * 100)}%</span></label>
            <input id="anom" type="range" min={0} max={0.8} step={0.05} value={cfg.anomaly_rate} onChange={(e) => setCfg({ ...cfg, anomaly_rate: Number(e.target.value) })} />
            <span className="hint">Share of invoices with a planted total mismatch, invalid GSTIN or wrong tax split</span>
          </div>
          <label className="check"><input type="checkbox" checked={cfg.include_abstain} onChange={(e) => setCfg({ ...cfg, include_abstain: e.target.checked })} /> Include unanswerable (abstain) questions</label>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            <button className="btn" type="submit" disabled={busy}>{busy ? <><span className="spinner" /> Building…</> : 'Build dataset'}</button>
            <span className="hint">≈ {estItems.toLocaleString('en-IN')} items before gating</span>
          </div>
          {err && <div className="err-inline" role="alert">{err}</div>}
          {made && (
            <div className="det" style={{ margin: '0 -24px -24px', borderTop: '1px solid var(--rule)' }} role="status">
              <Stamp ok yes="Built" /> <span><b className="mono">{made.dataset_id}</b>: {made.n_items} items, {made.n_rejected} rejected by gates.</span>
              <Link to={`/explore/${made.dataset_id}`}>Explore</Link>
            </div>
          )}
        </form>

        <section className="sheet" aria-labelledby="ds-h">
          <div className="run-head"><h2 id="ds-h" style={{ fontSize: '1.15rem' }}>Datasets</h2><button className="btn btn--ghost btn--sm" onClick={list.reload}>Refresh</button></div>
          {list.loading && !list.data ? <Loading rows={5} /> : list.error ? <ErrorState error={list.error} retry={list.reload} what="datasets" />
            : !list.data?.length ? <Empty title="No datasets yet"><p className="muted small">Configure the knobs and build the first one.</p></Empty>
            : [...list.data].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')).map((m) => <DatasetRow key={m.dataset_id} m={m} />)}
        </section>
      </div>
    </>
  )
}

function DatasetRow({ m }: { m: Manifest }) {
  const [det, setDet] = useState<DeterminismResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const c = m.config
  const run = async () => {
    setBusy(true); setErr(null); setDet(null)
    try { setDet(await api.determinism(m.dataset_id)) } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <>
      <div className="ds-row">
        <div>
          <div className="ds-row__id">{m.dataset_id}</div>
          <div className="ds-row__cfg">
            {when(m.created_at)}{c ? ` · seed ${c.seed}${c.families?.includes('chart') ? ` · ${c.families.includes('invoice') ? 'invoices + ' : ''}${c.n_charts ?? ''} charts` : ''} · ${c.layouts?.join('/')} · ${c.langs?.join('/')} · ${c.damages?.join('/')}` : ''}
          </div>
        </div>
        <div><div className="num">{m.n_items?.toLocaleString('en-IN')}</div><div className="hint">items</div></div>
        <div><div className="num">{m.n_invoices}</div><div className="hint">invoices</div></div>
        <div><div className="num">{m.n_rejected}</div><div className="hint">rejected</div></div>
        <div className="ds-row__actions">
          <button className="btn btn--ghost btn--sm" onClick={run} disabled={busy} aria-describedby={`h-${m.dataset_id}`}>{busy ? <><span className="spinner" /> Rebuilding…</> : 'Re-run determinism check'}</button>
          <button className="btn btn--ghost btn--sm" onClick={() => navigate(`/explore/${m.dataset_id}`)}>Explore</button>
          <button className="btn btn--sm" onClick={() => navigate(`/evaluate?dataset=${m.dataset_id}`)}>Evaluate</button>
        </div>
      </div>
      {(det || err) && (
        <div className={`det ${det && !det.identical ? 'det--bad' : ''} ${err ? 'det--bad' : ''}`} role="status" id={`h-${m.dataset_id}`}>
          {err ? <span>{err}</span> : det && (
            <>
              <Stamp ok={det.identical} yes="✓ Identical" no="Mismatch" />
              <span>{det.identical ? `Rebuilt from seed ${c?.seed}: ${det.n_checked} items and image hashes match byte for byte.` : `${det.mismatches.length} of ${det.n_checked} items differ.`}</span>
              <span className="clearing" style={{ padding: '2px 8px', fontSize: '0.78rem' }}><span className="clearing__sym">⑆</span>{(det.content_hash ?? m.content_hash ?? '').slice(0, 32)}<span className="clearing__sym">⑈</span></span>
            </>
          )}
        </div>
      )}
    </>
  )
}
