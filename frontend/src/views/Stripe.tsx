import { useState } from 'react'
import { api } from '../api'
import { ErrorState, Loading, Stamp } from '../components'
import { Link, errMsg, useAsync } from '../lib'
import type { Manifest } from '../types'

export default function StripeView() {
  const status = useAsync(() => api.stripeStatus(), [])
  const [seed, setSeed] = useState(7)
  const [n, setN] = useState(6)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [made, setMade] = useState<Manifest | null>(null)
  const s = status.data

  const build = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setErr(null); setMade(null)
    try { setMade((await api.stripeDataset({ seed, n_invoices: n })).manifest) } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Stripe as an independent witness</h1>
          <p>
            Our own renderer and calculator could share a blind spot. So the same invoices are also issued through Stripe in test mode: Stripe computes the tax and totals with its own engine
            and renders its own PDF. If Stripe's numbers disagree with ours, the item is rejected (gate <code>stripe_agree</code>).
          </p>
        </div>
      </div>

      <div className="stripe-steps" style={{ marginBottom: 32 }}>
        <div><b>1 · Issue</b><p>Customer with an <code>in_gst</code> tax ID, invoice items in paise, CGST/SGST or IGST as Stripe TaxRates.</p></div>
        <div><b>2 · Finalise, never send</b><p>Invoices are finalised in test mode only, tagged <code>invoicelens=1</code>. No one is billed.</p></div>
        <div><b>3 · Cross-check</b><p>Stripe's subtotal, tax and total must equal our calculator's, to the paisa.</p></div>
        <div><b>4 · Rasterise</b><p>Page 1 of Stripe's PDF becomes the image; its text layer confirms every answer string is printed.</p></div>
      </div>

      <div className="grid-2">
        <section className="sheet" aria-labelledby="st-h">
          <div className="run-head"><h2 id="st-h" style={{ fontSize: '1.15rem' }}>Connection</h2><button className="btn btn--ghost btn--sm" onClick={status.reload}>Recheck</button></div>
          {status.loading ? <Loading rows={2} /> : status.error ? <ErrorState error={status.error} retry={status.reload} what="Stripe status" /> : s && (
            <dl className="kv pad">
              <dt>API key</dt><dd><Stamp ok={s.configured} yes="Configured" no="Not configured" /></dd>
              <dt>Mode</dt><dd>{s.test_mode ? <span className="stamp stamp--pass">Test mode</span> : <span className="stamp stamp--off">Unknown</span>}</dd>
              <dt>Safety</dt><dd style={{ fontFamily: 'var(--f-ui)' }}>Only keys starting <code>sk_test_</code> or <code>rk_test_</code> are accepted. Live keys are refused.</dd>
            </dl>
          )}
          {s && !s.configured && <p className="pad small muted" style={{ paddingTop: 0 }}>Set <code>STRIPE_SECRET_KEY=sk_test_…</code> in the backend environment and restart it.</p>}
        </section>

        <form className="sheet form" onSubmit={build} aria-labelledby="sb-h">
          <h2 id="sb-h" style={{ fontSize: '1.15rem' }}>Build a Stripe-rendered dataset</h2>
          <div className="form-row">
            <div className="field"><label htmlFor="st-seed">Seed</label><input id="st-seed" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></div>
            <div className="field"><label htmlFor="st-n">Invoices</label><input id="st-n" type="number" min={1} max={20} value={n} onChange={(e) => setN(Math.max(1, Math.min(20, Number(e.target.value))))} /><span className="hint">Each makes several Stripe API calls</span></div>
          </div>
          <button className="btn" type="submit" disabled={busy || !s?.configured}>{busy ? <><span className="spinner" /> Issuing invoices on Stripe…</> : 'Build with Stripe'}</button>
          {!s?.configured && !status.loading && <span className="hint">Requires a configured test-mode key.</span>}
          {err && <div className="err-inline" role="alert">{err}</div>}
          {made && (
            <div className="det" style={{ margin: '0 -24px -24px', borderTop: '1px solid var(--rule)' }} role="status">
              <Stamp ok yes="Built" /><span><b className="mono">{made.dataset_id}</b>: {made.n_items} items, {made.n_rejected} rejected.</span>
              <Link to={`/explore/${made.dataset_id}?layout=stripe`}>Explore</Link>
              <Link to={`/evaluate?dataset=${made.dataset_id}`}>Evaluate</Link>
            </div>
          )}
        </form>
      </div>
    </>
  )
}
