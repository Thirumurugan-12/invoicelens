import { useEffect, useState } from 'react'
import { api, USE_MOCK } from './api'
import { Link, useInterval, useLocation } from './lib'
import { Guilloche } from './components'
import Overview from './views/Overview'
import Factory from './views/Factory'
import Explorer from './views/Explorer'
import Evaluate from './views/Evaluate'
import Compare from './views/Compare'
import StripeView from './views/Stripe'

const NAV = [
  { to: '/', label: 'Overview' },
  { to: '/factory', label: 'Factory' },
  { to: '/explore', label: 'Dataset explorer' },
  { to: '/evaluate', label: 'Evaluate' },
  { to: '/compare', label: 'Compare' },
  { to: '/stripe', label: 'Stripe' },
]

type Health = 'wait' | 'ok' | 'down'

export default function App() {
  const { path } = useLocation()
  const [health, setHealth] = useState<Health>('wait')
  const [version, setVersion] = useState<string>()
  const check = () => api.health().then((h) => { setHealth(h?.ok === false ? 'down' : 'ok'); setVersion(h?.version) }, () => setHealth('down'))
  useEffect(() => { check() }, [])
  useInterval(check, health === 'down' ? 5000 : 30000)

  const section = '/' + (path.split('/')[1] ?? '')
  const view = section === '/factory' ? <Factory />
    : section === '/explore' ? <Explorer />
    : section === '/evaluate' ? <Evaluate />
    : section === '/compare' ? <Compare />
    : section === '/stripe' ? <StripeView />
    : section === '/' ? <Overview />
    : <div className="state"><h3>Page not found</h3><Link to="/">Back to the overview</Link></div>

  useEffect(() => {
    const label = NAV.find((n) => n.to === section)?.label
    document.title = `${label && label !== 'Overview' ? label + ' · ' : ''}InvoiceLens`
  }, [section])

  return (
    <>
      <a href="#main" className="skip">Skip to content</a>
      <header className="masthead">
        <div className="masthead__inner">
          <Link to="/" className="brand" aria-label="InvoiceLens home">
            <Guilloche size={34} stroke="#cfe0d6" loops={3} strokeWidth={0.9} />
            <span><span className="brand__name">InvoiceLens</span><span className="brand__sub">Visual Task Factory · GST invoices</span></span>
          </Link>
          <nav className="nav" aria-label="Primary">
            {NAV.map((n) => <Link key={n.to} to={n.to} aria-current={section === n.to ? 'page' : undefined}>{n.label}</Link>)}
          </nav>
          <div className="health" aria-live="polite">
            <span className={`dot dot--${health}`} />
            {health === 'ok' ? <span>API {USE_MOCK ? 'mock' : 'online'}{version ? ` · v${version}` : ''}</span> : health === 'down' ? <span>API offline</span> : <span>Checking API</span>}
          </div>
        </div>
      </header>
      {USE_MOCK && (
        <div className="banner banner--mock" role="note">
          <div className="banner__inner"><strong>Demo fixtures.</strong><span>VITE_USE_MOCK is on: every dataset, image and score on screen is simulated in the browser. Unset it to use the real API.</span></div>
        </div>
      )}
      {!USE_MOCK && health === 'down' && (
        <div className="banner banner--down" role="alert">
          <div className="banner__inner"><strong>Backend unreachable.</strong><span>The API at /api is not responding. Start it with <code>uvicorn invoicelens.api:app --port 8000</code> or <code>docker compose up</code>. Retrying every 5 s.</span></div>
        </div>
      )}
      <main id="main" tabIndex={-1}>{view}</main>
      <footer className="footer">
        <span>InvoiceLens · Innodata AI Hackathon 2026 · Challenge 02, Visual Task Factory</span>
        <span>All invoices are synthetic. GSTINs are generated, not real taxpayers.</span>
      </footer>
    </>
  )
}
