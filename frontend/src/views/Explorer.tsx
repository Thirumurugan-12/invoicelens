import { useEffect, useRef } from 'react'
import { api, imageUrl } from '../api'
import { Empty, ErrorState, Loading, Stamp, Thumb, TierTag, ZoomImage } from '../components'
import { Link, answerText, navigate, setQuery, useAsync, useLocation } from '../lib'
import type { Item, ItemDetail } from '../types'

const PAGE = 48
const FILTERS: { key: string; label: string; options: string[] }[] = [
  { key: 'tier', label: 'Tier', options: ['extract', 'lookup', 'compute', 'verify', 'abstain'] },
  { key: 'layout', label: 'Layout', options: ['classic', 'modern', 'thermal', 'stripe'] },
  { key: 'damage', label: 'Damage', options: ['clean', 'light', 'medium', 'heavy'] },
  { key: 'lang', label: 'Language', options: ['en', 'bi'] },
  { key: 'anomaly', label: 'Tamper', options: ['total_mismatch', 'invalid_gstin', 'wrong_tax_split'] },
]

export default function Explorer() {
  const { path, query } = useLocation()
  const dsId = decodeURIComponent(path.split('/')[2] ?? '')
  const datasets = useAsync(() => api.datasets(), [])

  useEffect(() => {
    if (!dsId && datasets.data?.length) {
      const latest = [...datasets.data].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0]
      navigate(`/explore/${latest.dataset_id}${location.search}`, true)
    }
  }, [dsId, datasets.data])

  const f = Object.fromEntries(FILTERS.map((x) => [x.key, query.get(x.key) ?? '']))
  const offset = Number(query.get('offset') ?? 0)
  const itemId = query.get('item')
  const filterKey = JSON.stringify(f)
  const items = useAsync(() => (dsId ? api.items(dsId, { ...f, offset, limit: PAGE }) : Promise.resolve({ total: 0, items: [] })), [dsId, filterKey, offset])
  const meta = useAsync(() => (dsId ? api.dataset(dsId) : Promise.resolve(null)), [dsId])

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Dataset explorer</h1>
          <p>Every item carries its invoice image, the question, the answer computed from source data, and the gate results that let it in.</p>
        </div>
        <div className="field" style={{ minWidth: 260 }}>
          <label htmlFor="ds">Dataset</label>
          <select id="ds" value={dsId} onChange={(e) => navigate(`/explore/${e.target.value}`)} disabled={!datasets.data?.length}>
            {!dsId && <option value="">Select a dataset</option>}
            {datasets.data?.map((d) => <option key={d.dataset_id} value={d.dataset_id}>{d.dataset_id} · {d.n_items} items</option>)}
          </select>
        </div>
      </div>

      {datasets.error ? <div className="sheet"><ErrorState error={datasets.error} retry={datasets.reload} what="datasets" /></div>
        : datasets.data && !datasets.data.length ? <div className="sheet"><Empty title="No datasets yet"><Link to="/factory">Build one in the Factory</Link></Empty></div>
        : (
          <>
            {itemId && dsId && <ItemPanel dsId={dsId} itemId={itemId} />}
            <div className="sheet" style={{ marginTop: itemId ? 24 : 0 }}>
              <div className="filters" role="group" aria-label="Filter items">
                {FILTERS.map((x) => (
                  <div className="field" key={x.key}>
                    <label htmlFor={`f-${x.key}`}>{x.label}</label>
                    <select id={`f-${x.key}`} value={f[x.key]} onChange={(e) => setQuery({ [x.key]: e.target.value, offset: null })}>
                      <option value="">All</option>
                      {x.options.map((o) => <option key={o} value={o}>{o.replace(/_/g, ' ')}</option>)}
                    </select>
                  </div>
                ))}
                <div style={{ marginLeft: 'auto', alignSelf: 'center' }} className="small muted" aria-live="polite">
                  {items.data ? <><b className="num" style={{ color: 'var(--ink)' }}>{items.data.total.toLocaleString('en-IN')}</b> items{meta.data?.manifest ? <> of {meta.data.manifest.n_items.toLocaleString('en-IN')}</> : null}</> : ' '}
                </div>
              </div>
              {items.loading && !items.data ? <Loading rows={6} /> : items.error ? <ErrorState error={items.error} retry={items.reload} what="items" />
                : !items.data?.items.length ? <Empty title="No items match these filters"><button className="btn btn--ghost btn--sm" onClick={() => setQuery(Object.fromEntries(FILTERS.map((x) => [x.key, null])))}>Clear filters</button></Empty>
                : (
                  <>
                    <div className="items-grid" style={{ opacity: items.loading ? 0.6 : 1 }}>
                      {items.data.items.map((it) => <Tile key={it.item_id} it={it} current={it.item_id === itemId} />)}
                    </div>
                    <Pager total={items.data.total} offset={offset} />
                  </>
                )}
            </div>
          </>
        )}
    </>
  )
}

function Tile({ it, current }: { it: Item; current: boolean }) {
  return (
    <button className="item-tile" aria-current={current} onClick={() => setQuery({ item: it.item_id }, true)}>
      <div className="item-tile__img">
        <Thumb src={imageUrl(it)} alt="" />
        {it.anomaly && it.tier === 'verify' && <div className="tile-void void-field" aria-hidden="true" />}
        {it.anomaly && it.tier === 'verify' && <span className="stamp stamp--void tile-stamp">Tampered</span>}
      </div>
      <div className="item-tile__body">
        <div className="item-tile__meta"><TierTag tier={it.tier} /><span className="tag">{it.variant.layout}</span><span className="tag">{it.variant.damage}</span>{it.variant.lang === 'bi' && <span className="tag">हिन्दी</span>}{it.anomaly && it.tier !== 'verify' && <span className="tag" style={{ color: 'var(--red)' }} title={`Source invoice is tampered (${it.anomaly}); this question is unaffected`}>tampered src</span>}</div>
        <div className="item-tile__q">{it.question}</div>
        <div className="small"><span className="muted">Answer </span><b className="mono">{answerText(it.answer)}</b></div>
      </div>
    </button>
  )
}

function Pager({ total, offset }: { total: number; offset: number }) {
  if (total <= PAGE) return null
  const page = Math.floor(offset / PAGE) + 1, pages = Math.ceil(total / PAGE)
  return (
    <nav className="run-head" style={{ borderTop: '1px solid var(--rule)', borderBottom: 0, justifyContent: 'center' }} aria-label="Pagination">
      <button className="btn btn--ghost btn--sm" disabled={offset === 0} onClick={() => setQuery({ offset: String(Math.max(0, offset - PAGE)) })}>Previous</button>
      <span className="small num">Page {page} of {pages}</span>
      <button className="btn btn--ghost btn--sm" disabled={offset + PAGE >= total} onClick={() => setQuery({ offset: String(offset + PAGE) })}>Next</button>
    </nav>
  )
}

async function loadItem(dsId: string, itemId: string): Promise<ItemDetail> {
  const it = await api.item(dsId, itemId)
  if (!it.group) {
    // Backend may not include siblings: pull same-tier items and keep this group's variants.
    const page = await api.items(dsId, { tier: it.tier, limit: 500 }).catch(() => null)
    it.group = page?.items.filter((x) => x.group_id === it.group_id) ?? [it]
  }
  return it
}

function ItemPanel({ dsId, itemId }: { dsId: string; itemId: string }) {
  const q = useAsync(() => loadItem(dsId, itemId), [dsId, itemId])
  const ref = useRef<HTMLElement>(null)
  useEffect(() => { ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }, [itemId])
  const it = q.data
  return (
    <section ref={ref} className="sheet" aria-label="Item detail" style={{ scrollMarginTop: 80 }}>
      <div className="run-head">
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          {it && <TierTag tier={it.tier} />}<span className="mono small">{itemId}</span>
        </div>
        <button className="btn btn--ghost btn--sm" onClick={() => setQuery({ item: null })}>Close</button>
      </div>
      {q.loading ? <Loading rows={5} /> : q.error ? <ErrorState error={q.error} retry={q.reload} what="this item" /> : it && (
        <>
          <div className="detail">
            <div className="detail__doc" style={{ position: 'relative' }}>
              <ZoomImage src={imageUrl(it)} alt={`Invoice ${it.invoice_id}, ${it.variant.layout} layout, ${it.variant.damage} damage`} />
            </div>
            <div className="detail__info">
              <div className="qa">
                <p className="qa__q">{it.question}</p>
                <div className={`answer-box ${it.answer.type === 'unanswerable' ? 'answer-box--abstain' : ''}`}>
                  <span className="answer-box__v">{answerText(it.answer)}</span>
                  <span className="small muted">verified · {it.answer.type}</span>
                </div>
              </div>
              <div>
                <div className="panel-title">Validation gates</div>
                <div className="checks">
                  {Object.entries(it.validation?.checks ?? {}).map(([k, v]) => <span key={k} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}><Stamp ok={v} yes={`✓ ${k}`} no={`✗ ${k}`} /></span>)}
                </div>
              </div>
              {it.anomaly && (
                <div className="void-field" style={{ border: '1.5px solid var(--red)', borderRadius: 3, padding: '12px 14px', backgroundColor: 'var(--red-bg)' }}>
                  <b style={{ color: 'var(--red)' }}>Tampered invoice: {it.anomaly.replace(/_/g, ' ')}</b>
                  <p className="small" style={{ marginTop: 4 }}>{ANOMALY_TEXT[it.anomaly]}</p>
                  {it.invoice?.printed_totals && it.invoice.true_totals && it.anomaly === 'total_mismatch' && (
                    <p className="small mono" style={{ marginTop: 6 }}>printed ₹{(it.invoice.printed_totals.grand_total / 100).toFixed(2)} vs true ₹{(it.invoice.true_totals.grand_total / 100).toFixed(2)}</p>
                  )}
                </div>
              )}
              <dl className="kv">
                <dt>Variant</dt><dd>{it.variant.layout} · {it.variant.lang} · {it.variant.numfmt} · {it.variant.damage} · {it.variant.regime}</dd>
                <dt>Template</dt><dd>{it.template_id}</dd>
                <dt>Group</dt><dd>{it.group_id}</dd>
                <dt>Needs fields</dt><dd>{it.required_fields?.length ? it.required_fields.join(', ') : 'none (unanswerable)'}</dd>
                {it.invoice && <><dt>Seller</dt><dd>{it.invoice.seller.name} · {it.invoice.seller.gstin}</dd><dt>Buyer</dt><dd>{it.invoice.buyer.name} · {it.invoice.buyer.gstin}</dd></>}
                {it.difficulty?.n_items !== undefined && <><dt>Line items</dt><dd>{it.difficulty.n_items}</dd></>}
              </dl>
            </div>
          </div>
          {it.group && it.group.length > 1 && (
            <div className="pad rule-top">
              <div className="panel-title">Metamorphic group · same invoice, same question, {it.group.length} renderings</div>
              <p className="small muted" style={{ marginBottom: 12 }}>The correct answer is fixed across the group (display format follows the number grouping). A model that answers differently here is reacting to styling, not content.</p>
              <div className="variants">
                {it.group.map((g) => (
                  <button key={g.item_id} className="variant" aria-current={g.item_id === it.item_id} onClick={() => setQuery({ item: g.item_id }, true)}>
                    <Thumb src={imageUrl(g)} alt="" />
                    <div className="variant__meta">{g.variant.layout} · {g.variant.lang} · {g.variant.numfmt} · {g.variant.damage}<span className="variant__ans">{answerText(g.answer)}</span></div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  )
}

const ANOMALY_TEXT: Record<string, string> = {
  total_mismatch: 'The printed grand total does not equal the sum of the line items plus tax. A classic inflated-invoice pattern.',
  invalid_gstin: 'The seller GSTIN fails its checksum: no registered taxpayer could hold it, so input-tax credit claimed against it is invalid.',
  wrong_tax_split: 'CGST+SGST is charged where IGST applies (or the reverse) for this place of supply.',
}
