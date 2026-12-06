import { api, imageUrl } from '../api'
import { ErrorState, Guilloche, KindStamp, Loading, Stamp, kindOf, Empty } from '../components'
import type { GateStat } from '../lib'
import { GATES, Link, answerText, familyOf, gateStats, hasCharts, hasTolerance, fmtTol, pct, useAsync, variantText } from '../lib'
import type { Item, Manifest, ModelInfo, RunState } from '../types'

async function loadOverview() {
  const [datasets, runs, models] = await Promise.all([api.datasets(), api.runs().catch(() => []), api.models().catch(() => [] as ModelInfo[])])
  const latest: Manifest | undefined = [...datasets].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0]
  const detail = latest ? await api.dataset(latest.dataset_id).catch(() => null) : null
  let hero: Item | undefined
  // Hero invoice: the newest dataset that holds invoices (the latest may be chart-only).
  const hasInvoices = (m: Manifest) => m.counts?.by_family ? (m.counts.by_family.invoice ?? 0) > 0 : (m.config?.families ?? ['invoice']).includes('invoice')
  const invDs = [...datasets].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')).find(hasInvoices)
  if (invDs) {
    const tampered = await api.items(invDs.dataset_id, { tier: 'verify', anomaly: 'total_mismatch', limit: 10 }).catch(() => null)
    hero = tampered?.items?.find((i) => i.anomaly && familyOf(i) === 'invoice') ?? (await api.items(invDs.dataset_id, { limit: 20 }).catch(() => null))?.items?.find((i) => familyOf(i) === 'invoice')
  }
  // Chart showcase: prefer an unlabelled value-reading item (shows the tolerance), else any chart item.
  // Filters are checked client-side too, in case the backend ignores the family param.
  let chart: Item | undefined
  const chartDs = [latest, ...datasets.filter((d) => d !== latest)].find((d) => hasCharts(d))
  if (chartDs) {
    const page = await api.items(chartDs.dataset_id, { family: 'chart', tier: 'lookup', limit: 40 }).catch(() => null)
    const xs = (page?.items ?? []).filter((i) => familyOf(i) === 'chart')
    chart = xs.find((i) => hasTolerance(i.answer)) ?? xs[0]
    if (!chart) chart = (await api.items(chartDs.dataset_id, { family: 'chart', limit: 20 }).catch(() => null))?.items?.find((i) => familyOf(i) === 'chart')
  }
  // Latest finished run per model, preferring runs on the latest dataset.
  const byModel = new Map<string, string>()
  const sorted = [...runs].sort((a, b) => {
    const pa = a.dataset_id === latest?.dataset_id ? 1 : 0, pb = b.dataset_id === latest?.dataset_id ? 1 : 0
    return pb - pa || (b.created_at ?? '').localeCompare(a.created_at ?? '')
  })
  for (const r of sorted) if (!byModel.has(r.model)) byModel.set(r.model, r.run_id)
  const states = (await Promise.all([...byModel.values()].slice(0, 8).map((id) => api.run(id).catch(() => null)))).filter((s): s is RunState => !!s && !!s.metrics)
  return { latest, validation: detail?.validation ?? null, hero, chart, states, models }
}

const ORDER = ['oracle', 'blind', 'mock']

export default function Overview() {
  const q = useAsync(loadOverview, [])
  const d = q.data
  const gates = d ? gateStats(d.validation, d.latest) : null
  const states = d ? [...d.states].sort((a, b) => {
    const ia = ORDER.indexOf(a.run.model), ib = ORDER.indexOf(b.run.model)
    return (ia === -1 ? -1 : ia) - (ib === -1 ? -1 : ib)
  }) : []

  return (
    <>
      <section className="hero guilloche-band">
        <div>
          <h1>Can a vision model be trusted with an Indian GST invoice?</h1>
          <p className="pitch">
            InvoiceLens prints synthetic GST invoices from a seed, asks vision models questions whose answers are computed from the source data, never from pixels,
            and re-checks every answer through six independent gates. Then it shows exactly where models misread, miscalculate, invent answers, or wave through a tampered bill.
          </p>
          <p className="pitch" style={{ fontSize: '0.98rem', marginTop: 8 }}>
            A second family does the same for GST analytics charts (bar, line, pie, grouped) plotted from the invoice batch, with values read off the axis scored within a stated tolerance.
          </p>
          <p className="muted small" style={{ marginTop: 12, maxWidth: '58ch' }}>
            Why it matters: accounts-payable teams in India claim GST input-tax credit off scanned invoices. A model that cannot tell a doctored total or a forged GSTIN is a liability, not an assistant.
          </p>
          <div className="actions">
            <Link to="/evaluate" className="btn">See where models fail</Link>
            <Link to="/factory" className="btn btn--ghost">Build a dataset</Link>
            <Link to="/gstin" className="btn btn--ghost">Check a GSTIN</Link>
          </div>
          <div className="pipeline" aria-label="Pipeline">
            <div><b>Generate</b><span>seeded invoice data, paise-exact</span></div>
            <div><b>Render</b><span>3 layouts · Hindi · damage · 5 chart types</span></div>
            <div><b>Ask</b><span>5 tiers of questions</span></div>
            <div><b>Verify</b><span>6 independent gates</span></div>
            <div><b>Score</b><span>accuracy, tamper, abstain</span></div>
          </div>
        </div>
        <div className="hero-doc">
          <Guilloche className="guilloche-bg" size={520} stroke="var(--guilloche)" loops={4} strokeWidth={0.25} opacity={0.45} />
          {q.loading ? <div className="sheet skeleton" style={{ aspectRatio: '0.75', position: 'relative' }} />
            : d?.hero ? <HeroDoc item={d.hero} />
            : <div className="sheet" style={{ position: 'relative' }}><Empty title="No invoices yet"><Link to="/factory">Build the first dataset</Link></Empty></div>}
        </div>
      </section>

      {q.error ? <div className="sheet"><ErrorState error={q.error} retry={q.reload} what="the overview" /></div> : null}

      <section className="section" aria-labelledby="gates-h">
        <div className="page-head" style={{ marginBottom: 16 }}>
          <div>
            <h2 id="gates-h">Six gates stand between a question and the dataset</h2>
            <p>Items failing gates 1 to 4 are dropped and logged with a reason. Counts are live from {d?.latest ? <>the latest dataset, <Link to={`/explore/${d.latest.dataset_id}`}><code>{d.latest.dataset_id}</code></Link></> : 'the latest dataset'}.</p>
          </div>
          {d?.latest && <span className="clearing" title="Dataset content hash"><span className="clearing__sym">⑆</span>{d.latest.content_hash?.slice(0, 24)}<span className="clearing__sym">⑈</span></span>}
        </div>
        {q.loading ? <Loading rows={4} /> : (
          <div className="gates">
            {GATES.map((g, i) => {
              const s = gates?.[g.id]
              return (
                <div className="gate" key={g.id}>
                  <div className="gate__head"><span className="gate__name">{i + 1}. {g.name}</span><GateStamp id={g.id} s={s} /></div>
                  <div className="gate__count">
                    {s?.passed !== null && s?.passed !== undefined ? <>{s.passed.toLocaleString('en-IN')}{s.total ? <small> / {s.total.toLocaleString('en-IN')}</small> : null}</> : s?.ok !== null && s?.ok !== undefined ? (s.ok ? 'identical' : 'mismatch') : <span className="muted" style={{ fontSize: '1rem' }}>not reported</span>}
                  </div>
                  <p>{g.what}</p>
                  {s?.note && <p className="muted small">{s.note}</p>}
                </div>
              )
            })}
          </div>
        )}
      </section>

      {d?.chart && <ChartShowcase item={d.chart} />}

      <section className="section" aria-labelledby="res-h">
        <div className="page-head" style={{ marginBottom: 16 }}>
          <div>
            <h2 id="res-h">Headline results</h2>
            <p>Latest finished run per model. The oracle must score 100%: that validates the scorer. The blind baseline shows how much is guessable without looking.</p>
          </div>
          <Link to="/compare" className="btn btn--ghost btn--sm">Compare two runs</Link>
        </div>
        <div className="sheet table-wrap">
          {q.loading ? <Loading rows={4} /> : states.length === 0 ? (
            <Empty title="No finished runs yet"><Link to="/evaluate">Run the oracle, blind and a live model</Link></Empty>
          ) : (
            <table className="ledger">
              <thead><tr>
                <th>Model</th><th>Type</th><th className="r">Accuracy</th><th className="r">Tamper caught</th><th className="r">False alarm</th>
                <th className="r">Hallucinates on unanswerable</th><th className="r">Consistent across variants</th><th className="r">Items</th>
              </tr></thead>
              <tbody>
                {states.map((s) => {
                  const m = s.metrics!
                  const kind = s.run.model_kind ?? kindOf(s.run.model, d?.models)
                  return (
                    <tr key={s.run.run_id} className={kind === 'simulated' ? 'sim-field' : undefined}>
                      <td><Link to={`/evaluate?run=${encodeURIComponent(s.run.run_id)}`}><b>{d?.models.find((x) => x.id === s.run.model)?.label ?? s.run.model}</b></Link><div className="muted small mono">{s.run.run_id}</div></td>
                      <td><KindStamp kind={kind} /></td>
                      <td className="r num"><b>{pct(m.accuracy, 1)}</b></td>
                      <td className="r num">{pct(m.tamper?.detected_rate)}</td>
                      <td className="r num">{pct(m.tamper?.false_alarm_rate)}</td>
                      <td className="r num" style={{ color: (m.abstention?.hallucination_rate ?? 0) > 0.3 ? 'var(--red)' : undefined }}>{pct(m.abstention?.hallucination_rate)}</td>
                      <td className="r num">{pct(m.consistency?.consistent_rate)}</td>
                      <td className="r num">{m.n}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>
        {states.some((s) => (s.run.model_kind ?? kindOf(s.run.model, d?.models)) === 'simulated') && (
          <p className="muted small" style={{ marginTop: 8 }}>Rows marked Simulated come from the deterministic mock model, which exists to demo the UI. They are not a real model's results.</p>
        )}
      </section>

      <section className="section" aria-labelledby="tiers-h">
        <h2 id="tiers-h">Five tiers, from reading to judgement</h2>
        <p className="lede">Each question is rendered under several styling variants. Its correct answer never changes, so any disagreement between variants is the model's inconsistency, not the data's.</p>
        <div className="tiers">
          <Tier t="extract" d="Read one printed field." ex="What is the grand total payable on this invoice?" chart="What is the chart's title?" />
          <Tier t="lookup" d="Find a cell in the line-item table." ex="What is the HSN code of line item 2?" chart="How much GST was collected in March?" />
          <Tier t="compute" d="Reason over several fields." ex="What is the sum of CGST and SGST charged?" chart="Which state paid the most IGST?" />
          <Tier t="verify" d="Tamper detection on doctored invoices, balanced about 50/50." ex="Is the seller GSTIN checksum valid?" chart="Does the stated total match the bars?" />
          <Tier t="abstain" d="The field is occluded or absent; the right answer is to refuse." ex="What is the vehicle number on the e-way bill?" chart="What was collected in a month not plotted?" />
        </div>
      </section>
    </>
  )
}

function Tier({ t, d, ex, chart }: { t: string; d: string; ex: string; chart?: string }) {
  return <div><span><span className={`tag tag--tier-${t}`}>{t}</span></span><p>{d}</p><q>{ex}</q>{chart && <span className="small muted"><span className="tag tag--chart" style={{ fontSize: '0.68rem', marginRight: 6 }}>chart</span><q style={{ color: 'var(--ink-2)' }}>{chart}</q></span>}</div>
}

function ChartShowcase({ item }: { item: Item }) {
  const tol = hasTolerance(item.answer)
  return (
    <section className="section" aria-labelledby="chart-h">
      <div className="page-head" style={{ marginBottom: 16 }}>
        <div>
          <h2 id="chart-h">Charts get the same treatment</h2>
          <p>GST analytics charts are plotted from the dataset's own invoices, so every value has a source. Without data labels, a reading counts as correct within a tolerance set by the axis ticks.</p>
        </div>
        <Link to={`/explore/${item.dataset_id}?family=chart`} className="btn btn--ghost btn--sm">Browse chart items</Link>
      </div>
      <Link to={`/explore/${item.dataset_id}?item=${encodeURIComponent(item.item_id)}`} className="sheet chart-show" style={{ textDecoration: 'none', color: 'inherit' }} aria-label="Open this chart item in the dataset explorer">
        <div className="chart-show__img"><img src={imageUrl(item)} alt={`Synthetic GST analytics ${item.variant.layout} chart`} loading="lazy" /></div>
        <div className="chart-show__body">
          <span className="small muted mono">{variantText(item)}</span>
          <p className="qa__q">{item.question}</p>
          <div className="answer-box">
            <span className="answer-box__v">{answerText({ ...item.answer, tolerance: null })}{tol && <span className="answer-box__tol"> ± {fmtTol(item.answer.tolerance!)}</span>}</span>
            <span className="small muted">verified</span>
          </div>
          {tol && <p className="small muted">Data labels are off in this rendering, so the model must read the bar against the axis.</p>}
          <span className="small" style={{ color: 'var(--blue)' }}>Open in the explorer</span>
        </div>
      </Link>
    </section>
  )
}

function HeroDoc({ item }: { item: Item }) {
  return (
    <Link to={`/explore/${item.dataset_id}?item=${encodeURIComponent(item.item_id)}`} className="sheet" style={{ display: 'block', position: 'relative', overflow: 'hidden', textDecoration: 'none', color: 'inherit' }} aria-label="Open this invoice in the dataset explorer">
      <div style={{ position: 'relative', background: 'var(--paper-2)' }}>
        <img src={imageUrl(item)} alt={`Synthetic ${item.variant.layout} GST invoice ${item.invoice_id}`} style={{ width: '100%', maxHeight: 520, objectFit: 'cover', objectPosition: 'top' }} />
        {item.anomaly && <div className="void-field" style={{ position: 'absolute', inset: 0 }} aria-hidden="true" />}
        {item.anomaly && <span className="stamp stamp--void" style={{ position: 'absolute', top: 14, right: 14, fontSize: '0.8rem', transform: 'rotate(-4deg)' }}>Tampered · {item.anomaly.replace(/_/g, ' ')}</span>}
      </div>
      <div style={{ padding: '12px 16px', borderTop: '1px solid var(--rule)', display: 'grid', gap: 4 }}>
        <span className="small muted mono">{item.invoice_id} · {item.variant.layout} · {item.variant.lang} · {item.variant.damage}</span>
        <span className="small">{item.question}</span>
        <span className="small">Verified answer: <b className="mono">{item.answer.type === 'bool' ? (item.answer.value ? 'yes' : 'no') : item.answer.display ?? String(item.answer.value)}</b></span>
      </div>
    </Link>
  )
}


/** Gates 1-4 drop failing items, so a non-zero failure count means the gate did its job: show it as "n rejected", not FAIL. */
function GateStamp({ id, s }: { id: string; s?: GateStat }) {
  if (!s) return <Stamp ok={null} />
  const failed = s.passed !== null && s.total !== null ? s.total - s.passed : 0
  if (id === 'blind') return failed > 0 || s.ok === false ? <span className="stamp stamp--warn">{failed > 0 ? `${failed} flagged` : 'Flagged'}</span> : <Stamp ok={s.ok} />
  if (id === 'determinism') return <Stamp ok={s.ok} yes="Identical" no="Mismatch" />
  if (failed > 0) return <span className="stamp stamp--base" title="Items failing this gate were dropped and logged in rejected.jsonl">{failed} rejected</span>
  return <Stamp ok={s.ok} yes="All pass" />
}
