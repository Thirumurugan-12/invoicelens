import { useEffect } from 'react'
import { api } from '../api'
import { CIBars, Empty, ErrorState, Heatmap, KindStamp, Loading, kindOf } from '../components'
import { Link, pct, setQuery, useAsync, useLocation } from '../lib'
import type { Cell, Metrics, RunState } from '../types'

// Uses GET /api/runs/{id} for each side rather than /api/compare, whose response shape SPEC leaves open.
export default function Compare() {
  const { query } = useLocation()
  const a = query.get('a') ?? '', b = query.get('b') ?? ''
  const runs = useAsync(() => api.runs(), [])
  const models = useAsync(() => api.models().catch(() => []), [])
  useEffect(() => {
    const rs = runs.data ? [...runs.data].sort((x, y) => (y.created_at ?? '').localeCompare(x.created_at ?? '')) : []
    if (rs.length >= 2 && (!a || !b)) setQuery({ a: a || rs[1].run_id, b: b || rs[0].run_id })
  }, [runs.data, a, b])
  const sides = useAsync(async () => (a && b ? Promise.all([api.run(a), api.run(b)]) : null), [a, b])

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Compare runs</h1>
          <p>Two runs side by side. Deltas are B minus A; on the same dataset every item is shared, so differences come from the model alone.</p>
        </div>
      </div>
      {runs.error ? <div className="sheet"><ErrorState error={runs.error} retry={runs.reload} what="runs" /></div>
        : runs.data && runs.data.length < 2 ? <div className="sheet"><Empty title="Need at least two runs"><Link to="/evaluate">Start runs in Evaluate</Link></Empty></div>
        : (
          <div className="sheet">
            <div className="filters">
              {(['a', 'b'] as const).map((k) => (
                <div className="field" key={k} style={{ maxWidth: 420, flexBasis: 300 }}>
                  <label htmlFor={`cmp-${k}`}>Run {k.toUpperCase()}</label>
                  <select id={`cmp-${k}`} value={k === 'a' ? a : b} onChange={(e) => setQuery({ [k]: e.target.value })}>
                    {runs.data?.map((r) => <option key={r.run_id} value={r.run_id}>{r.model} · {r.dataset_id} · {r.run_id}</option>)}
                  </select>
                </div>
              ))}
            </div>
            {sides.loading ? <Loading rows={8} /> : sides.error ? <ErrorState error={sides.error} retry={sides.reload} what="these runs" />
              : sides.data && <Table A={sides.data[0]} B={sides.data[1]} models={models.data ?? []} />}
          </div>
        )}
    </>
  )
}

function Table({ A, B, models }: { A: RunState; B: RunState; models: { id: string; label: string; kind: 'baseline' | 'simulated' | 'live'; configured: boolean }[] }) {
  if (!A.metrics || !B.metrics) return <Empty title="One of these runs has not finished">Pick two finished runs.</Empty>
  const ma = A.metrics, mb = B.metrics
  const rows: { group?: string; label?: string; get?: (m: Metrics) => number | null | undefined; lowerBetter?: boolean }[] = [
    { group: 'Headline' },
    { label: 'Accuracy', get: (m) => m.accuracy },
    { label: 'Tamper caught', get: (m) => m.tamper?.detected_rate },
    { label: 'False alarm on clean invoices', get: (m) => m.tamper?.false_alarm_rate, lowerBetter: true },
    { label: 'Abstained correctly', get: (m) => m.abstention?.correct_abstain_rate },
    { label: 'Hallucinated on unanswerable', get: (m) => m.abstention?.hallucination_rate, lowerBetter: true },
    { label: 'Consistent across variants', get: (m) => m.consistency?.consistent_rate },
    ...section('By tier', ['extract', 'lookup', 'compute', 'verify', 'abstain'], (m) => m.by_tier),
    ...section('By task family', ['invoice', 'chart'], (m) => m.by_family, ma, mb),
    ...section('By layout / chart type', ['classic', 'modern', 'thermal', 'bar', 'hbar', 'line', 'pie', 'grouped'], (m) => m.by_layout, ma, mb),
    ...section('By scan damage', ['clean', 'light', 'medium', 'heavy'], (m) => m.by_damage, ma, mb),
    ...section('By language', ['en', 'bi'], (m) => m.by_lang, ma, mb),
    ...section('By number grouping', ['indian', 'western'], (m) => m.by_numfmt, ma, mb),
  ]
  const head = (s: RunState) => (
    <div style={{ display: 'grid', gap: 4, justifyItems: 'end' }}>
      <span>{models.find((x) => x.id === s.run.model)?.label ?? s.run.model}</span>
      <KindStamp kind={s.run.model_kind ?? kindOf(s.run.model, models)} />
      <span className="mono muted" style={{ fontSize: '0.72rem', fontWeight: 400 }}>{s.run.dataset_id}</span>
    </div>
  )
  return (
    <>
      {A.run.dataset_id !== B.run.dataset_id && <p className="err-inline" style={{ margin: 16 }}>These runs use different datasets, so deltas mix model and data effects.</p>}
      <div className="table-wrap">
        <table className="cmp">
          <thead><tr><th style={{ textAlign: 'left' }}>Metric</th><th>A · {head(A)}</th><th>B · {head(B)}</th><th>Δ (B − A)</th></tr></thead>
          <tbody>
            {rows.map((r, i) => r.group ? <tr className="group" key={i}><td colSpan={4}>{r.group}</td></tr> : (() => {
              const va = r.get!(ma), vb = r.get!(mb)
              const d = va !== null && va !== undefined && vb !== null && vb !== undefined ? vb - va : null
              const better = d === null || Math.abs(d) < 0.005 ? '' : (d > 0) !== !!r.lowerBetter ? 'delta-up' : 'delta-down'
              return (
                <tr key={i}>
                  <td>{r.label}</td>
                  <td className="num">{pct(va, 1)}</td>
                  <td className="num">{pct(vb, 1)}</td>
                  <td className={`num ${better}`}>{d === null ? '—' : `${d >= 0 ? '+' : '−'}${Math.abs(d * 100).toFixed(1)} pt`}</td>
                </tr>
              )
            })())}
          </tbody>
        </table>
      </div>
      {(ma.by_family || mb.by_family) && (
        <div className="eval-grid rule-top">
          <section><div className="panel-title">A · by task family</div><CIBars data={ma.by_family} order={['invoice', 'chart']} /></section>
          <section><div className="panel-title">B · by task family</div><CIBars data={mb.by_family} order={['invoice', 'chart']} /></section>
        </div>
      )}
      <div className="eval-grid rule-top">
        <section><div className="panel-title">A · tier × damage</div><Heatmap m={ma} /></section>
        <section><div className="panel-title">B · tier × damage</div><Heatmap m={mb} /></section>
      </div>
    </>
  )
}

function section(title: string, keys: string[], get: (m: Metrics) => Record<string, Cell> | undefined, ma?: Metrics, mb?: Metrics) {
  const present = keys.filter((k) => !ma || !mb || get(ma)?.[k] || get(mb)?.[k])
  if (!present.length) return []
  return [{ group: title }, ...present.map((k) => ({ label: k, get: (m: Metrics) => get(m)?.[k]?.acc ?? null }))]
}
