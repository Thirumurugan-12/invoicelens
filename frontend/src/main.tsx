import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import App from './App'
import { USE_MOCK } from './api'

async function boot() {
  if (USE_MOCK) await import('./mock') // registers the mock image renderer before first paint
  createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
}
boot()
