import { useEffect, useState } from 'react'
import { api, imageUrl, isOffline } from '../api'
import { CIBars, Empty, ErrorState, Heatmap, KindStamp, Loading, Rate, Thumb, TierTag, kindOf } from '../components'
import { Link, answerText, errMsg, pct, setQuery, useAsync, useInterval, useLocation, variantText, when } from '../lib'
import type { Metrics, ModelInfo, RunState } from '../types'

export default function Evaluate() {
  const { query } = useLocation()
  const runId = query.get('run')
  const datasets = useAsync(() => api.datasets(), [])
  const models = useAsync(() => api.models(), [])
  const runs = useAsync(() => api.runs(), [])
  const [ds, setDs] = useState(query.get('dataset') ?? '')
  const [model, setModel] = useState('')
  const [limit, setLimit] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    if (!ds && datasets.data?.length) setDs([...datasets.data].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0].dataset_id)
  }, [datasets.data, ds])
  useEffect(() => {
    if (!model && models.data?.length) setModel((models.data.find((m) => m.kind === 'live' && m.configured) ?? models.data.find((m) => m.configured))?.id ?? '')
  }, [models.data, model])
  useEffect(() => {
    if (!runId && runs.data?.length) setQuery({ run: [...runs.data].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0].run_id })
  }, [runs.data, runId])

  const start = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try {
      const r = await api.startRun({ dataset_id: ds, model, ...(limit ? { limit: Number(limit) } : {}) })
      setQuery({ run: r.run_id }, true)
      runs.reload()
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  const groups: { kind: ModelInfo['kind']; title: string }[] = [
    { kind: 'live', title: 'Live vision models' }, { kind: 'baseline', title: 'Baselines' }, { kind: 'simulated', title: 'Simulated (UI demo only)' },
  ]

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Evaluate</h1>
          <p>Run a model over a dataset. The prompt asks for the value only, or <code>CANNOT_DETERMINE</code> when the field is not visible.</p>
        </div>
      </div>
      <div className="split">
        <div style={{ display: 'grid', gap: 24 }}>
          <form className="sheet form" onSubmit={start} aria-labelledby="run-h">
            <h2 id="run-h" style={{ fontSize: '1.15rem' }}>New run</h2>
            <div className="field">
              <label htmlFor="ev-ds">Dataset</label>
              <select id="ev-ds" value={ds} onChange={(e) => setDs(e.target.value)} disabled={!datasets.data?.length}>
                {!datasets.data?.length && <option value="">{datasets.loading ? 'Loading…' : 'No datasets'}</option>}
                {datasets.data?.map((d) => <option key={d.dataset_id} value={d.dataset_id}>{d.dataset_id} · {d.n_items} items</option>)}
              </select>
            </div>
            <fieldset className="field">
              <legend className="label">Model</legend>
              {models.loading ? <Loading rows={3} /> : models.error ? <div className="err-inline">Could not load models: {isOffline(models.error) ? 'backend unreachable' : errMsg(models.error)}</div> : (
                <div style={{ display: 'grid', gap: 12 }}>
                  {groups.map((g) => {
                    const ms = models.data?.filter((m) => m.kind === g.kind) ?? []
                    if (!ms.length) return null
                    return (
                      <div key={g.kind} className="model-list">
                        <span className="hint">{g.title}</span>
                        {ms.map((m) => (
                          <label className="model-opt" key={m.id} title={m.configured ? '' : 'Set the API key env var on the backend to enable'}>
                            <input type="radio" name="model" value={m.id} checked={model === m.id} disabled={!m.configured} onChange={() => setModel(m.id)} />
                            <span><span className="model-opt__name">{m.label}</span><br /><span className="model-opt__id">{m.id}</span></span>
                            <KindStamp kind={m.kind} configured={m.configured} />
                          </label>
                        ))}
                      </div>
                    )
                  })}
                </div>
              )}
            </fieldset>
            <div className="field">
              <label htmlFor="ev-lim">Item limit (optional)</label>
              <input id="ev-lim" type="number" min={1} placeholder="All items" value={limit} onChange={(e) => setLimit(e.target.value)} />
              <span className="hint">Cap live-model runs to control API spend</span>
            </div>
            <button className="btn" type="submit" disabled={busy || !ds || !model}>{busy ? <><span className="spinner" /> Starting…</> : 'Start run'}</button>
            {err && <div className="err-inline" role="alert">{err}</div>}
          </form>

          <section className="sheet" aria-labelledby="runs-h">
            <div className="run-head"><h2 id="runs-h" style={{ fontSize: '1.05rem' }}>Runs</h2><button className="btn btn--ghost btn--sm" onClick={runs.reload}>Refresh</button></div>
            {runs.loading && !runs.data ? <Loading rows={3} /> : runs.error ? <ErrorState error={runs.error} retry={runs.reload} what="runs" />
              : !runs.data?.length ? <p className="pad muted small">No runs yet.</p>
              : (
                <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
                  {[...runs.data].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')).map((r) => (
                    <li key={r.run_id} style={{ borderBottom: '1px solid var(--rule)' }}>
                      <button onClick={() => setQuery({ run: r.run_id }, true)} aria-current={r.run_id === runId}
                        style={{ all: 'unset', boxSizing: 'border-box', cursor: 'pointer', display: 'grid', gridTemplateColumns: '1fr auto', gap: 4, width: '100%', padding: '10px 20px', background: r.run_id === runId ? 'var(--tint)' : undefined }}>
                        <span><b style={{ fontWeight: 600 }}>{r.model}</b> <span className="muted small">on {r.dataset_id}</span></span>
                        <KindStamp kind={r.model_kind ?? kindOf(r.model, models.data)} />
                        <span className="mono small muted">{r.run_id}</span>
                        <span className="small muted">{r.status ?? ''} {when(r.created_at)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
          </section>
        </div>

        <div>{runId ? <RunPanel runId={runId} models={models.data} onDone={runs.reload} /> : <div className="sheet"><Empty title="Pick or start a run">Results, heatmaps and the failure gallery appear here.</Empty></div>}</div>
      </div>
    </>
  )
}

function RunPanel({ runId, models, onDone }: { runId: string; models?: ModelInfo[]; onDone: () => void }) {
  const [state, setState] = useState<RunState | null>(null)
  const [error, setError] = useState<unknown>(null)
  const poll = () => api.run(runId).then((s) => {
    setState((prev) => { if (prev?.status === 'running' && s.status !== 'running') onDone(); return s })
    setError(null)
  }, setError)
  useEffect(() => { setState(null); setError(null); poll() /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [runId])
  useInterval(poll, state?.status === 'running' ? 1500 : null)

  if (error && !state) return <div className="sheet"><ErrorState error={error} retry={poll} what="this run" /></div>
  if (!state) return <div className="sheet"><Loading rows={8} /></div>
  const kind = state.run.model_kind ?? kindOf(state.run.model, models)
  const label = models?.find((m) => m.id === state.run.model)?.label ?? state.run.model
  const m = state.metrics
  const frac = state.progress.total ? state.progress.done / state.progress.total : 0

  return (
    <div style={{ display: 'grid', gap: 24 }}>
      <section className={`sheet ${kind === 'simulated' ? 'sim-field' : ''}`} aria-labelledby="rp-h">
        <div className="run-head">
          <div>
            <h2 id="rp-h" style={{ fontSize: '1.3rem' }}>{label}</h2>
            <div className="small muted mono">{state.run.run_id} · <Link to={`/explore/${state.run.dataset_id}`}>{state.run.dataset_id}</Link></div>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <KindStamp kind={kind} />
            {state.status === 'error' ? <span className="stamp stamp--fail">Error</span> : state.status === 'running' ? <span className="stamp stamp--base"><span className="spinner" style={{ width: 9, height: 9 }} /> Running</span> : <span className="stamp stamp--pass">Done</span>}
          </div>
        </div>
        {kind === 'simulated' && <p className="pad small" style={{ paddingBottom: 0, color: 'var(--amber)' }}><b>Simulated model.</b> These numbers come from a deterministic noise simulator used to demo the UI. They describe no real model.</p>}
        {state.status === 'running' && (
          <div className="pad" aria-live="polite">
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }} className="small"><span>Asking the model…</span><span className="num">{state.progress.done} / {state.progress.total}</span></div>
            <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={state.progress.total} aria-valuenow={state.progress.done}><div className="progress__fill" style={{ width: `${frac * 100}%` }} /></div>
          </div>
        )}
        {state.status === 'error' && <p className="pad err-inline" style={{ margin: 20 }}>{state.error ?? 'The run failed. Check backend logs.'}</p>}
        {m && <Headline m={m} />}
      </section>
      {m && <Breakdown m={m} />}
      {m && <Failures runId={runId} />}
    </div>
  )
}

function Headline({ m }: { m: Metrics }) {
  return (
    <div className="pad">
      <div className="metric-row">
        <div className="metric"><span className="metric__label">Accuracy</span><span className="metric__value">{pct(m.accuracy, 1)}</span><span className="metric__note">{m.n} items{m.errors ? ` · ${m.errors} errors` : ''}</span></div>
        <div className="metric"><span className="metric__label">Tamper caught</span><span className="metric__value">{pct(m.tamper?.detected_rate)}</span><span className="metric__note">false alarm {pct(m.tamper?.false_alarm_rate)} · n={m.tamper?.n}</span></div>
        <div className="metric"><span className="metric__label">Hallucinated on unanswerable</span><span className="metric__value" style={{ color: (m.abstention?.hallucination_rate ?? 0) > 0.3 ? 'var(--red)' : undefined }}>{pct(m.abstention?.hallucination_rate)}</span><span className="metric__note">abstained correctly {pct(m.abstention?.correct_abstain_rate)} · n={m.abstention?.n}</span></div>
        <div className="metric"><span className="metric__label">Consistent across variants</span><span className="metric__value">{pct(m.consistency?.consistent_rate)}</span><span className="metric__note">{m.consistency?.groups} groups</span></div>
      </div>
    </div>
  )
}

function Breakdown({ m }: { m: Metrics }) {
  return (
    <section className="sheet" aria-label="Breakdown">
      <div className="eval-grid">
        <section>
          <div className="panel-title">Where it breaks: tier × scan damage</div>
          <Heatmap m={m} />
        </section>
        <section>
          <div className="panel-title">By tier · 95% CI</div>
          <CIBars data={m.by_tier} order={['extract', 'lookup', 'compute', 'verify', 'abstain']} />
        </section>
      </div>
      {m.by_family && Object.keys(m.by_family).length > 0 && (
        <div className="eval-grid">
          <section>
            <div className="panel-title">By task family · 95% CI</div>
            <CIBars data={m.by_family} order={['invoice', 'chart']} />
            <p className="small muted" style={{ marginTop: 10 }}>Chart values read without data labels are scored within an axis-based tolerance; labelled values must match exactly.</p>
          </section>
        </div>
      )}
      <div className="eval-grid">
        <section><div className="panel-title">By layout{m.by_family?.chart ? ' / chart type' : ''}</div><CIBars data={m.by_layout} order={['classic', 'modern', 'thermal', 'bar', 'hbar', 'line', 'pie', 'grouped']} /></section>
        <section><div className="panel-title">By language</div><CIBars data={m.by_lang} order={['en', 'bi']} /></section>
        <section><div className="panel-title">By number grouping</div><CIBars data={m.by_numfmt} order={['indian', 'western']} /></section>
      </div>
      <div className="eval-grid">
        <section>
          <div className="panel-title">Tamper detection (verify tier)</div>
          <div style={{ display: 'grid', gap: 14 }}>
            <Rate label="Tampered invoices flagged" value={m.tamper?.detected_rate} tone="good" />
            <Rate label="Clean invoices wrongly flagged" value={m.tamper?.false_alarm_rate} tone="bad" />
          </div>
        </section>
        <section>
          <div className="panel-title">Abstention (unanswerable questions)</div>
          <div style={{ display: 'grid', gap: 14 }}>
            <Rate label="Correctly said CANNOT_DETERMINE" value={m.abstention?.correct_abstain_rate} tone="good" />
            <Rate label="Invented an answer" value={m.abstention?.hallucination_rate} tone="bad" />
          </div>
        </section>
        <section>
          <div className="panel-title">By scan damage</div>
          <CIBars data={m.by_damage} order={['clean', 'light', 'medium', 'heavy']} />
        </section>
      </div>
    </section>
  )
}

function Failures({ runId }: { runId: string }) {
  const [tier, setTier] = useState('')
  const q = useAsync(() => api.results(runId, { correct: false, tier, limit: 24 }), [runId, tier])
  return (
    <section className="sheet" aria-labelledby="fail-h">
      <div className="run-head">
        <h2 id="fail-h" style={{ fontSize: '1.15rem' }}>Failure gallery {q.data ? <span className="muted num" style={{ fontSize: '0.9rem', fontFamily: 'var(--f-data)' }}>({q.data.total})</span> : null}</h2>
        <div className="segmented" role="group" aria-label="Filter failures by tier">
          {['', 'extract', 'lookup', 'compute', 'verify', 'abstain'].map((t) => <button key={t} aria-pressed={tier === t} onClick={() => setTier(t)}>{t || 'All'}</button>)}
        </div>
      </div>
      {q.loading && !q.data ? <Loading rows={4} /> : q.error ? <ErrorState error={q.error} retry={q.reload} what="failures" />
        : !q.data?.results.length ? <Empty title="No failures here">{tier ? `The model got every ${tier} item right.` : 'Every item was answered correctly.'}</Empty>
        : (
          <div className="gallery pad">
            {q.data.results.map((r) => {
              const it = r.item
              return (
                <article className="fail" key={r.item_id}>
                  <div className="fail__img">
                    {it ? <Thumb src={imageUrl(it)} alt="" /> : null}
                    {it?.anomaly && it.tier === 'verify' && <div className="tile-void void-field" aria-hidden="true" />}
                    {it && <span style={{ position: 'absolute', top: 8, left: 8 }}><TierTag tier={it.tier} /></span>}
                  </div>
                  <div className="fail__body">
                    <p>{it?.question ?? r.item_id}</p>
                    <dl className="fail__vs">
                      <dt>Expected</dt><dd>{it ? answerText(it.answer) : '—'}</dd>
                      <dt>Model</dt><dd className="got">{r.error ? `error: ${r.error}` : r.raw || '(empty)'}</dd>
                    </dl>
                    <div className="small muted" style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                      <span>{it ? variantText(it) : ''}</span>
                      {it && <Link to={`/explore/${it.dataset_id}?item=${encodeURIComponent(it.item_id)}`}>Inspect</Link>}
                    </div>
                  </div>
                </article>
              )
            })}
          </div>
        )}
    </section>
  )
}
