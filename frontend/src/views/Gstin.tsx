import { useEffect, useRef, useState } from 'react'
import { api, isOffline } from '../api'
import { Empty, ErrorState, Guilloche, Loading, Stamp } from '../components'
import { Link, errMsg, setQuery, useAsync, useLocation } from '../lib'
import type { GstinResult } from '../types'

const clean = (s: string) => s.toUpperCase().replace(/\s+/g, '')

export default function Gstin() {
  const { query } = useLocation()
  const initial = query.get('gstin') ?? ''
  const [value, setValue] = useState(clean(initial))
  const [res, setRes] = useState<GstinResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const examples = useAsync(() => api.gstinExamples(), [])
  const last = useRef<string | null>(null)

  const check = async (g: string) => {
    const v = clean(g)
    if (!v) return
    last.current = v
    setValue(v); setBusy(true); setErr(null)
    try { setRes(await api.gstinCheck(v)); setQuery({ gstin: v }) } catch (e) { setErr(e); setRes(null) } finally { setBusy(false) }
  }
  // Deep link (explorer, batch table): /gstin?gstin=27AAPFU0939F1ZV checks straight away.
  useEffect(() => { if (initial && clean(initial) !== last.current) check(initial) /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [initial])

  const n = value.length
  return (
    <>
      <div className="page-head">
        <div>
          <h1>GSTIN check</h1>
          <p>Decode a GSTIN and verify its structure and mod-36 check digit. This proves a number is well formed; it does not prove anyone is registered under it.</p>
        </div>
      </div>

      <div className="gstin-grid">
        <div style={{ display: 'grid', gap: 24 }}>
          <form className="sheet form" onSubmit={(e) => { e.preventDefault(); check(value) }} aria-labelledby="g-h">
            <h2 id="g-h" style={{ fontSize: '1.15rem' }}>Check one GSTIN</h2>
            <div className="field">
              <label htmlFor="gstin">GSTIN</label>
              <input id="gstin" type="text" className="gstin-input" value={value} maxLength={20} autoComplete="off" spellCheck={false} autoCapitalize="characters"
                placeholder="27AAPFU0939F1ZV" aria-describedby="gstin-count" onChange={(e) => setValue(clean(e.target.value))} />
              <div className="gstin-count" id="gstin-count" aria-live="polite">
                <span>State · PAN · entity no. · Z · check digit</span>
                <span className={n > 15 ? 'over' : ''}><b>{n}</b> / 15</span>
              </div>
            </div>
            <button className="btn" type="submit" disabled={busy || !value}>{busy ? <><span className="spinner" /> Checking…</> : 'Check'}</button>
            <div className="field">
              <span className="label">Examples</span>
              {examples.loading ? <Loading rows={1} /> : examples.error ? <span className="hint">{isOffline(examples.error) ? 'Examples unavailable: backend unreachable.' : 'Examples unavailable.'}</span>
                : !examples.data?.length ? <span className="hint">No examples returned.</span>
                : (
                  <div className="ex-chips">
                    {examples.data.slice(0, 8).map((x) => (
                      <button type="button" key={x.gstin} className={`ex-chip ${x.valid === true ? 'ex-chip--ok' : x.valid === false ? 'ex-chip--bad' : ''}`}
                        title={x.reason ?? (x.valid === undefined ? '' : x.valid ? 'Valid sample' : 'Invalid sample')} onClick={() => check(x.gstin)}>
                        <i aria-hidden="true" />{x.gstin}<span className="sr-only">{x.valid === undefined ? '' : x.valid ? ' (valid sample)' : ' (invalid sample)'}{x.reason ? `: ${x.reason}` : ''}</span>
                      </button>
                    ))}
                  </div>
                )}
              <span className="hint">Samples are generated, not real taxpayers. Green dot: valid sample, red: deliberately broken.</span>
            </div>
          </form>

          <section className="sheet" aria-labelledby="tie-h">
            <div className="tie">
              <Guilloche size={44} stroke="var(--guilloche)" loops={3} strokeWidth={0.9} />
              <div style={{ display: 'grid', gap: 6 }}>
                <h2 id="tie-h" style={{ fontSize: '1rem' }}>Same checksum, used as a tamper test</h2>
                <p className="small" style={{ color: 'var(--ink-2)' }}>
                  The factory plants invoices whose seller GSTIN fails this exact mod-36 check, then asks vision models
                  “Is the seller GSTIN checksum valid?”. The <code>gstin</code> gate re-verifies every planted number with this logic.
                </p>
                <Link to="/evaluate" className="small">See which models caught invalid GSTINs</Link>
              </div>
            </div>
          </section>
        </div>

        <section className="sheet" aria-labelledby="r-h" aria-live="polite">
          <h2 id="r-h" className="sr-only">Result</h2>
          {busy && !res ? <Loading rows={6} />
            : err ? <ErrorState error={err} retry={() => check(value)} what="the check" />
            : res ? <Result r={res} />
            : <Empty title="Nothing checked yet"><p className="muted small">Type a GSTIN or pick an example.</p></Empty>}
        </section>
      </div>

      <Batch />
    </>
  )
}

const SEGMENTS: { cls: string; from: number; to: number; label: string }[] = [
  { cls: 'state', from: 0, to: 2, label: 'State' },
  { cls: 'pan', from: 2, to: 12, label: 'PAN' },
  { cls: 'reg', from: 12, to: 13, label: 'No.' },
  { cls: 'z', from: 13, to: 14, label: 'Z' },
  { cls: 'chk', from: 14, to: 15, label: '✓' },
]

function Result({ r }: { r: GstinResult }) {
  const g = r.normalized || r.input || ''
  const exp = r.checksum?.expected, act = r.checksum?.actual ?? (g.length === 15 ? g[14] : null)
  const chkOk = exp && act ? exp === act : null
  const checks = r.checks ?? []
  const failed = checks.filter((c) => !c.passed)
  return (
    <>
      <div className={`verdict ${r.valid ? '' : 'verdict--bad void-field'}`}>
        <span className="verdict__g">{g || '(empty)'}</span>
        <Stamp ok={r.valid} yes="✓ Format + checksum valid" no={failed.length ? `✗ ${failed.length} check${failed.length > 1 ? 's' : ''} failed` : '✗ Invalid'} />
      </div>

      <div className="pad" style={{ display: 'grid', gap: 24 }}>
        <div>
          <div className="panel-title">Anatomy</div>
          <div className="anatomy" role="img" aria-label={`Characters of ${g}. Check digit ${act ?? 'missing'}${exp ? `, expected ${exp}` : ''}.`}>
            {Array.from({ length: 15 }, (_, i) => {
              const seg = SEGMENTS.find((s) => i >= s.from && i < s.to)!
              const ch = g[i]
              const cls = seg.cls === 'chk' ? (chkOk === false ? 'chkbad' : chkOk ? 'chk' : 'z') : seg.cls
              return <span key={i} className={`anatomy__c anatomy__c--${cls} ${ch ? '' : 'anatomy__c--empty'}`}>{ch ?? '·'}</span>
            })}
            {SEGMENTS.map((s) => <span key={s.cls} className="anatomy__lab" style={{ gridColumn: `${s.from + 1} / ${s.to + 1}` }}>{s.label}</span>)}
          </div>
          {g.length > 15 && <p className="small" style={{ color: 'var(--red)', marginTop: 6 }}>{g.length - 15} extra character{g.length - 15 > 1 ? 's' : ''} beyond position 15 not shown.</p>}
        </div>

        <div className="gstin-cols">
          <div>
            <div className="panel-title">Checks</div>
            <ul className="chk-list">
              {checks.map((c) => (
                <li key={c.id} className={c.passed ? '' : 'is-fail'}>
                  <Stamp ok={c.passed} yes="Pass" no="Fail" />
                  <b>{c.label}</b>
                  {c.detail && <p>{c.detail}</p>}
                </li>
              ))}
              {!checks.length && <li><span /><p>The backend returned no individual checks.</p></li>}
            </ul>
          </div>
          <div style={{ display: 'grid', gap: 24, alignContent: 'start' }}>
            <div>
              <div className="panel-title">Decoded</div>
              <dl className="kv">
                <dt>State / UT</dt><dd>{r.state ? `${r.state.code}${r.state.name ? ` · ${r.state.name}` : ' · unknown code'}` : '—'}</dd>
                <dt>PAN</dt><dd>{r.pan ?? '—'}</dd>
                <dt>Holder type</dt><dd>{r.entity_type ? `${r.entity_type.code}${r.entity_type.label ? ` · ${r.entity_type.label}` : ' · unknown'}` : '—'}</dd>
                <dt>Registration no.</dt><dd>{r.registration_number ?? '—'}{r.registration_number ? <span className="muted"> (registration {r.registration_number} under this PAN in the state)</span> : null}</dd>
                <dt>Check digit</dt>
                <dd>
                  expected <b>{exp ?? '—'}</b> · actual <b style={{ color: chkOk === false ? 'var(--red)' : chkOk ? 'var(--green)' : undefined }}>{act ?? '—'}</b>
                  {chkOk === false && <span style={{ color: 'var(--red)' }}> · mismatch</span>}
                </dd>
              </dl>
            </div>
            <Existence r={r} />
          </div>
        </div>
      </div>
    </>
  )
}

const EXIST: Record<string, { tone: '' | 'ok' | 'bad' | 'warn'; title: string; stamp: string }> = {
  not_checked: { tone: '', title: 'Registry not checked', stamp: 'Not checked' },
  active: { tone: 'ok', title: 'Active in the GST registry', stamp: 'Active' },
  cancelled: { tone: 'bad', title: 'Registration cancelled', stamp: 'Cancelled' },
  suspended: { tone: 'bad', title: 'Registration suspended', stamp: 'Suspended' },
  not_found: { tone: 'bad', title: 'Not found in the registry', stamp: 'Not found' },
  error: { tone: 'warn', title: 'Registry lookup failed', stamp: 'Lookup error' },
}

function Existence({ r }: { r: GstinResult }) {
  const status = r.existence?.status ?? 'not_checked'
  const e = EXIST[status] ?? { tone: 'warn' as const, title: `Registry status: ${status}`, stamp: status }
  const stampCls = e.tone === 'ok' ? 'stamp--pass' : e.tone === 'bad' ? 'stamp--fail' : e.tone === 'warn' ? 'stamp--warn' : 'stamp--off'
  return (
    <div className={`exist ${e.tone ? `exist--${e.tone}` : ''}`}>
      <div className="panel-title" style={{ marginBottom: 0 }}>Existence</div>
      <div className="exist__head"><span className={`stamp ${stampCls}`}>{e.stamp}</span><b>{e.title}</b></div>
      {status === 'not_checked' ? (
        <>
          <p className="small">
            Only the format and the check digit were verified.{' '}
            {r.valid ? <>A valid checksum means the number is well formed, <b>not</b> that it is registered, active, or belongs to the business printing it.</>
              : <>Registry status is unknown; a malformed number cannot belong to any registered taxpayer anyway.</>}
          </p>
          <p className="small muted">
            A registry lookup needs a configured GST verification API (a GSP), set on the backend with <code>GSTIN_VERIFY_URL</code> and <code>GSTIN_VERIFY_KEY</code>.
            The official portal requires a captcha, so it is never scraped or automated.
          </p>
        </>
      ) : (
        <p className="small">{r.existence?.provider ? <>Source: <b>{r.existence.provider}</b>. </> : null}{status === 'error' ? 'The lookup could not be completed, so existence is unknown.' : ''}</p>
      )}
      {r.existence?.detail && status !== 'not_checked' && <p className="small muted">{r.existence.detail}</p>}
    </div>
  )
}

function Batch() {
  const [text, setText] = useState('')
  const [rows, setRows] = useState<GstinResult[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const list = text.toUpperCase().split(/[\s,;]+/).filter(Boolean)
  const examples = useAsync(() => api.gstinExamples().catch(() => []), [])

  const run = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try { setRows(await api.gstinBatch(list.slice(0, 200))) } catch (e) { setErr(isOffline(e) ? 'Backend unreachable.' : errMsg(e)); setRows(null) } finally { setBusy(false) }
  }
  const nValid = rows?.filter((r) => r.valid).length ?? 0

  return (
    <section className="sheet section" aria-labelledby="b-h">
      <div className="run-head">
        <h2 id="b-h" style={{ fontSize: '1.15rem' }}>Batch</h2>
        {rows && <span className="small"><b className="num">{nValid}</b> valid · <b className="num" style={{ color: rows.length - nValid ? 'var(--red)' : undefined }}>{rows.length - nValid}</b> invalid of {rows.length}</span>}
      </div>
      <form className="form" onSubmit={run}>
        <div className="field">
          <label htmlFor="batch">GSTINs, one per line (or comma separated), up to 200</label>
          <textarea id="batch" className="batch" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} placeholder={'27AAPFU0939F1ZV\n29AAGCK7781L1ZQ'} />
          <span className={`hint ${list.length > 200 ? 'err-inline' : ''}`}>{list.length} entered{list.length > 200 ? ': only the first 200 will be checked' : ''}</span>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn" type="submit" disabled={busy || !list.length}>{busy ? <><span className="spinner" /> Checking…</> : `Check ${Math.min(200, list.length) || ''}`.trim()}</button>
          {!!examples.data?.length && <button type="button" className="btn btn--ghost" onClick={() => setText(examples.data!.map((x) => x.gstin).join('\n'))}>Load examples</button>}
          {text && <button type="button" className="btn btn--ghost" onClick={() => { setText(''); setRows(null) }}>Clear</button>}
        </div>
        {err && <div className="err-inline" role="alert">{err}</div>}
      </form>
      {rows && (
        <div className="table-wrap rule-top">
          <table className="ledger">
            <thead><tr><th>GSTIN</th><th>Format + checksum</th><th>State</th><th>Holder type</th><th>First failed check</th><th>Registry</th></tr></thead>
            <tbody>
              {rows.map((r, i) => {
                const first = r.checks?.find((c) => !c.passed)
                const g = r.normalized || r.input
                return (
                  <tr key={`${g}-${i}`}>
                    <td className="mono"><Link to={`/gstin?gstin=${encodeURIComponent(g)}`} onClick={() => window.scrollTo({ top: 0 })}>{g || '(empty)'}</Link></td>
                    <td><Stamp ok={r.valid} yes="Valid" no="Invalid" /></td>
                    <td className="small">{r.state?.name ?? r.state?.code ?? '—'}</td>
                    <td className="small">{r.entity_type?.label ?? r.entity_type?.code ?? '—'}</td>
                    <td className="small">{first ? <><b style={{ color: 'var(--red)', fontWeight: 500 }}>{first.label}</b>{first.detail ? <span className="muted"> · {first.detail}</span> : null}</> : <span className="muted">none</span>}</td>
                    <td className="small muted">{(r.existence?.status ?? 'not_checked').replace(/_/g, ' ')}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
