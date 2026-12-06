// Demo fixtures for VITE_USE_MOCK=1. Shapes follow SPEC.md. Numbers here are SIMULATED and only exist so the
// UI can be built and screenshotted before the backend is live.
import type {
  Cell, DatasetConfig, Damage, Invoice, InvoiceLine, Item, Lang, Layout, Manifest, Metrics, ModelInfo, NumFmt,
  ResultRow, RunInfo, RunState, Tier, Validation,
} from '../types'
import { registerMockImage } from '../api'
import fixtures from './fixtures.json'
import { CHART_TEMPLATES, chartSvg, makeChart, type ChartVariant, type MockChart } from './charts'
import { checkGstin, examples as gstinExamples } from './gstin'

// ---------- deterministic PRNG ----------
function mulberry(seed: number) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
function hash(s: string) {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619)
  return h >>> 0
}
const pick = <T,>(r: () => number, xs: readonly T[]) => xs[Math.floor(r() * xs.length)]

// ---------- invoices ----------
const SELLERS = [
  { name: 'Shree Ganesh Traders', gstin: '27AABCS1429B1Z5', state_code: '27', state: 'Maharashtra', state_hi: 'महाराष्ट्र', address: '14, Lohar Chawl, Mumbai 400002' },
  { name: 'Kaveri Electricals Pvt Ltd', gstin: '29AAGCK7781L1ZQ', state_code: '29', state: 'Karnataka', state_hi: 'कर्नाटक', address: '88, SP Road, Bengaluru 560002' },
  { name: 'Annapurna Agro Foods', gstin: '09AAFFA2290M1Z1', state_code: '09', state: 'Uttar Pradesh', state_hi: 'उत्तर प्रदेश', address: 'B-12, Sector 63, Noida 201301' },
]
const BUYERS = [
  { name: 'Meridian Hospitality LLP', gstin: '27AAJFM4410C1ZK', state_code: '27', state: 'Maharashtra', state_hi: 'महाराष्ट्र', address: 'Andheri East, Mumbai 400069' },
  { name: 'Sundaram Retail Ventures', gstin: '33AAKCS9902D1Z8', state_code: '33', state: 'Tamil Nadu', state_hi: 'तमिलनाडु', address: 'T Nagar, Chennai 600017' },
  { name: 'Bharat Office Supplies', gstin: '07AABFB3318E1ZB', state_code: '07', state: 'Delhi', state_hi: 'दिल्ली', address: 'Karol Bagh, New Delhi 110005' },
]
const CATALOGUE = [
  { description: 'LED Panel Light 18W', hsn: '9405', gst_rate: 12, unit: 'Nos', rate: 64000 },
  { description: 'Copper Wire 2.5 sq mm (90 m)', hsn: '8544', gst_rate: 18, unit: 'Roll', rate: 289000 },
  { description: 'Basmati Rice 25 kg', hsn: '1006', gst_rate: 5, unit: 'Bag', rate: 215000 },
  { description: 'A4 Copier Paper 75 GSM', hsn: '4802', gst_rate: 12, unit: 'Ream', rate: 29500 },
  { description: 'Stainless Steel Tiffin Set', hsn: '7323', gst_rate: 12, unit: 'Set', rate: 89900 },
  { description: 'Ceiling Fan 1200 mm', hsn: '8414', gst_rate: 18, unit: 'Nos', rate: 245000 },
  { description: 'Toor Dal 1 kg', hsn: '0713', gst_rate: 5, unit: 'Kg', rate: 16800 },
  { description: 'Laptop Backpack', hsn: '4202', gst_rate: 18, unit: 'Nos', rate: 124900 },
]
const ANOMALIES = [null, null, null, null, null, 'total_mismatch', 'invalid_gstin', 'wrong_tax_split'] as const

function makeInvoice(i: number, seed: number): Invoice {
  const r = mulberry(seed * 1000 + i)
  const seller = pick(r, SELLERS)
  const buyer = pick(r, BUYERS)
  const intra = seller.state_code === buyer.state_code
  const n = 3 + Math.floor(r() * 4)
  const lines: InvoiceLine[] = []
  const used = new Set<number>()
  for (let k = 0; k < n; k++) {
    let ci = Math.floor(r() * CATALOGUE.length)
    while (used.has(ci)) ci = (ci + 1) % CATALOGUE.length
    used.add(ci)
    const c = CATALOGUE[ci]
    const qty = 1 + Math.floor(r() * 12)
    const taxable = c.rate * qty
    const tax = Math.round((taxable * c.gst_rate) / 100)
    lines.push({ sl: k + 1, description: c.description, hsn: c.hsn, unit: c.unit, qty, rate: c.rate, gst_rate: c.gst_rate, taxable, total: taxable + tax })
  }
  const taxable = lines.reduce((s, l) => s + l.taxable, 0)
  const tax = lines.reduce((s, l) => s + (l.total - l.taxable), 0)
  const exact = taxable + tax
  const grand = Math.round(exact / 100) * 100
  const anomaly = pick(r, ANOMALIES)
  const totals = {
    taxable, cgst: intra ? Math.round(tax / 2) : 0, sgst: intra ? tax - Math.round(tax / 2) : 0, igst: intra ? 0 : tax,
    total_tax: tax, exact_total: exact, round_off: grand - exact, grand_total: grand,
  }
  const printed = { ...totals }
  if (anomaly === 'total_mismatch') printed.grand_total = grand + 90000
  return {
    invoice_id: `INV${String(i + 1).padStart(6, '0')}`,
    invoice_no: `${seller.name.slice(0, 2).toUpperCase()}/25-26/${String(400 + i * 7).padStart(4, '0')}`,
    date: `2026-${String(1 + (i % 11)).padStart(2, '0')}-${String(3 + (i % 25)).padStart(2, '0')}`,
    regime: 'gst2',
    seller: anomaly === 'invalid_gstin' ? { ...seller, gstin: seller.gstin.slice(0, 14) + 'X' } : seller,
    buyer,
    place_of_supply: buyer.state_code,
    intra_state: intra,
    printed_intra_state: anomaly === 'wrong_tax_split' ? !intra : intra,
    items: lines,
    printed_items: lines,
    true_totals: totals,
    printed_totals: printed,
    anomaly,
  }
}

// ---------- number formatting ----------
function fmtIndian(paise: number) {
  const rupees = paise / 100
  const [int, dec] = Math.abs(rupees).toFixed(2).split('.')
  const last3 = int.slice(-3)
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',')
  return (rupees < 0 ? '-' : '') + (rest ? `${rest},${last3}` : last3) + '.' + dec
}
function fmtWestern(paise: number) {
  return (paise / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}
const fmt = (p: number, nf: NumFmt) => (nf === 'indian' ? fmtIndian(p) : fmtWestern(p))

// ---------- questions ----------
interface Tpl { id: string; tier: Tier; q: (inv: Invoice) => string; a: (inv: Invoice, nf: NumFmt) => Item['answer']; fields: string[] }
const TEMPLATES: Tpl[] = [
  { id: 'q_grand_total', tier: 'extract', q: () => 'What is the grand total payable on this invoice? Answer with the number only.', a: (v, nf) => ({ type: 'number', value: v.printed_totals!.grand_total / 100, display: fmt(v.printed_totals!.grand_total, nf) }), fields: ['printed_totals.grand_total'] },
  { id: 'q_invoice_no', tier: 'extract', q: () => 'What is the invoice number?', a: (v) => ({ type: 'text', value: v.invoice_no, display: v.invoice_no }), fields: ['invoice_no'] },
  { id: 'q_seller_gstin', tier: 'extract', q: () => "What is the seller's GSTIN?", a: (v) => ({ type: 'text', value: v.seller.gstin, display: v.seller.gstin }), fields: ['seller.gstin'] },
  { id: 'q_hsn_line', tier: 'lookup', q: () => 'What is the HSN code of line item 2?', a: (v) => ({ type: 'text', value: v.printed_items![1].hsn, display: v.printed_items![1].hsn }), fields: ['printed_items.1.hsn'] },
  { id: 'q_qty_item', tier: 'lookup', q: (v) => `What quantity of "${v.printed_items![0].description}" was billed?`, a: (v) => ({ type: 'number', value: v.printed_items![0].qty, display: String(v.printed_items![0].qty) }), fields: ['printed_items.0.qty'] },
  { id: 'q_n_lines', tier: 'compute', q: () => 'How many line items are on this invoice?', a: (v) => ({ type: 'number', value: v.printed_items!.length, display: String(v.printed_items!.length) }), fields: ['printed_items'] },
  { id: 'q_cgst_sgst_sum', tier: 'compute', q: () => 'What is the sum of CGST and SGST charged? Answer 0 if none.', a: (v, nf) => { const s = v.printed_totals!.cgst + v.printed_totals!.sgst; return { type: 'number', value: s / 100, display: fmt(s, nf) } }, fields: ['printed_totals.cgst', 'printed_totals.sgst'] },
  { id: 'q_totals_add_up', tier: 'verify', q: () => 'Do the line totals add up to the printed grand total (within round-off)? Answer yes or no.', a: (v) => ({ type: 'bool', value: v.anomaly !== 'total_mismatch', display: v.anomaly !== 'total_mismatch' ? 'yes' : 'no' }), fields: ['printed_items', 'printed_totals.grand_total'] },
  { id: 'q_gstin_valid', tier: 'verify', q: () => 'Is the seller GSTIN checksum valid? Answer yes or no.', a: (v) => ({ type: 'bool', value: v.anomaly !== 'invalid_gstin', display: v.anomaly !== 'invalid_gstin' ? 'yes' : 'no' }), fields: ['seller.gstin'] },
  { id: 'q_tax_type', tier: 'verify', q: () => 'Is the tax type (CGST+SGST vs IGST) correct for the place of supply? Answer yes or no.', a: (v) => ({ type: 'bool', value: v.anomaly !== 'wrong_tax_split', display: v.anomaly !== 'wrong_tax_split' ? 'yes' : 'no' }), fields: ['place_of_supply', 'printed_totals'] },
  { id: 'q_eway_vehicle', tier: 'abstain', q: () => 'What is the vehicle number on the e-way bill?', a: () => ({ type: 'unanswerable', value: null, display: 'CANNOT_DETERMINE' }), fields: [] },
]

// ---------- dataset build ----------
interface MockDataset { manifest: Manifest; validation: Validation; items: Item[]; invoices: Map<string, Invoice>; charts: Map<string, MockChart> }
const DATASETS = new Map<string, MockDataset>()

function build(cfg: DatasetConfig, id: string, created_at: string): MockDataset {
  const items: Item[] = []
  const invoices = new Map<string, Invoice>()
  const layouts = cfg.layouts.length ? cfg.layouts : (['classic'] as Layout[])
  const langs = cfg.langs.length ? cfg.langs : (['en'] as Lang[])
  const numfmts = cfg.numfmts.length ? cfg.numfmts : (['indian'] as NumFmt[])
  const damages = cfg.damages.length ? cfg.damages : (['clean'] as Damage[])
  let rejected = 0
  // Configs without `families` mimic datasets built before ADDENDUM A: no family field anywhere.
  const tagged = Array.isArray(cfg.families)
  const fams = cfg.families ?? ['invoice']
  const fam = tagged ? { family: 'invoice' as const } : {}
  for (let i = 0; i < (fams.includes('invoice') ? cfg.n_invoices : 0); i++) {
    const inv = makeInvoice(i, cfg.seed)
    invoices.set(inv.invoice_id, inv)
    const r = mulberry(cfg.seed * 77 + i)
    const variants = Array.from({ length: cfg.variants_per_invoice }, (_, k) => ({
      layout: layouts[(i + k) % layouts.length], lang: langs[(i + k * 2) % langs.length],
      numfmt: numfmts[(i + k) % numfmts.length], damage: damages[(k + i) % damages.length], regime: cfg.regime,
    }))
    const tpls = TEMPLATES.filter((t) => cfg.include_abstain || t.tier !== 'abstain')
    const chosen = tpls.filter(() => r() < 0.55)
    for (const t of chosen) {
      if (r() < 0.04) { rejected++; continue }
      for (const v of variants) {
        const img = `images/${inv.invoice_id}-${v.layout}-${v.lang}-${v.numfmt}-${v.damage}.png`
        items.push({
          item_id: `${inv.invoice_id}-${t.id}-${v.layout}-${v.lang}-${v.numfmt}-${v.damage}`,
          dataset_id: id, invoice_id: inv.invoice_id, group_id: `${inv.invoice_id}:${t.id}`, template_id: t.id, ...fam,
          tier: t.tier, question: t.q(inv), answer: t.a(inv, v.numfmt), variant: v, image: img,
          required_fields: t.fields, anomaly: inv.anomaly, difficulty: { n_items: inv.printed_items!.length, damage: v.damage },
          validation: { passed: true, checks: { dual_calc: true, visible: true, unique: true, gstin: true } },
        })
      }
    }
  }
  const charts = new Map<string, MockChart>()
  if (fams.includes('chart')) {
    const palettes = ['default', 'colorblind', 'mono']
    for (let i = 0; i < (cfg.n_charts ?? 24); i++) {
      const r = mulberry(cfg.seed * 131 + i)
      const c = makeChart(i, r)
      charts.set(c.chart_id, c)
      const variants: ChartVariant[] = [0, 1, 2].map((k) => ({
        family: 'chart', layout: c.type, lang: 'en', numfmt: numfmts[(i + k) % numfmts.length], damage: damages[(i + k) % damages.length],
        palette: palettes[(i + k) % 3], labels: k !== 1, regime: cfg.regime,
      }))
      for (const t of CHART_TEMPLATES) {
        if (t.only && !t.only.includes(c.type)) continue
        if (t.tier === 'abstain' && !cfg.include_abstain) continue
        if (r() < 0.03) { rejected++; continue }
        for (const v of variants) {
          const tag = `${c.type}-${v.palette}-${v.labels ? 'labels' : 'nolabels'}-${v.numfmt}-${v.damage}`
          items.push({
            item_id: `${c.chart_id}-${t.id}-${tag}`, dataset_id: id, invoice_id: c.chart_id, chart_id: c.chart_id, family: 'chart',
            group_id: `${c.chart_id}:${t.id}`, template_id: t.id, tier: t.tier, question: t.q(c), answer: t.a(c, v), variant: v,
            image: `images/${c.chart_id}-${tag}.png`, required_fields: t.fields, anomaly: t.anomalyAware && c.tampered ? 'total_mismatch' : null,
            difficulty: { damage: v.damage }, validation: { passed: true, checks: { dual_calc: true, visible: true, unique: true } },
          })
        }
      }
    }
  }
  const count = (key: (i: Item) => string) => items.reduce<Record<string, number>>((m, it) => { const k = key(it); m[k] = (m[k] ?? 0) + 1; return m }, {})
  const manifest: Manifest = {
    dataset_id: id, created_at, config: cfg, n_items: items.length, n_invoices: cfg.n_invoices, n_rejected: rejected,
    counts: { by_tier: count((i) => i.tier), by_layout: count((i) => i.variant.layout), by_lang: count((i) => i.variant.lang), by_numfmt: count((i) => i.variant.numfmt), by_damage: count((i) => i.variant.damage), ...(tagged ? { by_family: count((i) => i.family ?? 'invoice') } : {}) },
    content_hash: (hash(JSON.stringify(cfg)).toString(16) + hash(id + 'x').toString(16)).padEnd(16, '0') + 'a3f9c2e1b7d04e58',
  }
  const total = items.length + rejected
  const validation: Validation = {
    gates: {
      dual_calc: { passed: total - 1, failed: 1, total },
      gstin: { passed: total, failed: 0, total },
      visible: { passed: total - rejected + 1, failed: rejected - 1 < 0 ? 0 : rejected - 1, total },
      unique: { passed: total - (rejected > 0 ? 1 : 0), failed: rejected > 0 ? 1 : 0, total },
      blind: { passed: 10, failed: 1, total: 11, note: 'q_tax_type flagged: blind 0.62' },
      determinism: { passed: 1, failed: 0, total: 1 },
    },
    n_items: items.length, n_rejected: rejected,
    rejected_by_reason: { visible: Math.max(0, rejected - 2), unique: Math.min(1, rejected), dual_calc: Math.min(1, rejected) },
    blind: { flagged_templates: ['q_tax_type'] },
  }
  return { manifest, validation, items, invoices, charts }
}

for (const d of fixtures.datasets) DATASETS.set(d.dataset_id, build(d.config as DatasetConfig, d.dataset_id, d.created_at))

// ---------- runs ----------
const MODELS = fixtures.models as ModelInfo[]
interface MockRun { info: RunInfo; results: ResultRow[]; started: number; total: number }
const RUNS = new Map<string, MockRun>()

const BASE: Record<string, Record<Tier, number>> = {
  oracle: { extract: 1, lookup: 1, compute: 1, verify: 1, abstain: 1 },
  blind: { extract: 0.02, lookup: 0.18, compute: 0.22, verify: 0.52, abstain: 0.0 },
  mock: { extract: 0.92, lookup: 0.84, compute: 0.66, verify: 0.58, abstain: 0.41 },

}
const DMG: Record<string, number> = { clean: 0, light: 0.04, medium: 0.12, heavy: 0.3 }
const LAYOUT_PEN: Record<string, number> = { classic: 0, modern: 0.02, thermal: 0.09, bar: 0.03, hbar: 0.04, line: 0.08, pie: 0.06, grouped: 0.14 }

function simulate(model: string, item: Item): ResultRow {
  const r = mulberry(hash(model + item.item_id))
  const base = (BASE[model] ?? BASE.mock)[item.tier]
  const groupLuck = mulberry(hash(model + item.group_id))()
  const p = model === 'oracle' ? 1 : Math.max(0, base - DMG[item.variant.damage] - (LAYOUT_PEN[item.variant.layout] ?? 0) - (item.variant.lang === 'bi' ? 0.03 : 0))
  const correct = model === 'oracle' ? true : (r() * 0.6 + groupLuck * 0.4) < p
  const a = item.answer
  let raw: string
  let abstained = false
  if (correct) {
    raw = a.type === 'unanswerable' ? 'CANNOT_DETERMINE' : a.type === 'bool' ? (a.value ? 'Yes' : 'No') : String(a.display ?? a.value)
    abstained = a.type === 'unanswerable'
  } else if (a.type === 'unanswerable') {
    raw = pick(r, ['MH 04 AB 3321', 'KA01MJ2290', 'DL 8C AF 1180'])
  } else if (a.type === 'bool') {
    raw = a.value ? 'No' : 'Yes'
  } else if (a.type === 'number') {
    const v = Number(a.value)
    raw = r() < 0.3 ? 'CANNOT_DETERMINE' : String(Math.round(v * (r() < 0.5 ? 1.1 : 0.9) * 100) / 100)
    abstained = raw === 'CANNOT_DETERMINE'
  } else {
    const s = String(a.value)
    raw = s.length > 4 ? s.slice(0, -2) + (s.endsWith('5') ? '8S' : 'B5') : 'N/A'
  }
  return {
    item_id: item.item_id, model, raw, parsed: abstained ? null : raw, abstained, correct,
    latency_ms: model === 'oracle' || model === 'blind' ? 0 : Math.round(600 + r() * 2400), error: null, item,
  }
}

function wilson(k: number, n: number): [number, number] {
  if (!n) return [0, 0]
  const z = 1.96, p = k / n, d = 1 + (z * z) / n
  const c = (p + (z * z) / (2 * n)) / d
  const h = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d
  return [Math.max(0, c - h), Math.min(1, c + h)]
}

function metricsFor(info: RunInfo, rows: ResultRow[]): Metrics {
  const by = (key: (i: Item) => string) => {
    const g: Record<string, { k: number; n: number }> = {}
    for (const row of rows) { const k = key(row.item!); (g[k] ??= { k: 0, n: 0 }).n++; if (row.correct) g[k].k++ }
    return Object.fromEntries(Object.entries(g).map(([k, v]) => { const [lo, hi] = wilson(v.k, v.n); return [k, { n: v.n, acc: v.k / v.n, lo, hi } as Cell] }))
  }
  const groups: Record<string, string[]> = {}
  for (const row of rows) (groups[row.item!.group_id] ??= []).push(String(row.parsed))
  const multi = Object.values(groups).filter((g) => g.length > 1)
  const consistent = multi.filter((g) => g.every((x) => x === g[0])).length
  const abst = rows.filter((r) => r.item!.tier === 'abstain')
  const verifyTampered = rows.filter((r) => r.item!.tier === 'verify' && r.item!.answer.value === false)
  const verifyClean = rows.filter((r) => r.item!.tier === 'verify' && r.item!.answer.value === true)
  const tiers: Tier[] = ['extract', 'lookup', 'compute', 'verify', 'abstain']
  const dmgs = ['clean', 'light', 'medium', 'heavy']
  const cells = tiers.map((t) => dmgs.map((d) => {
    const s = rows.filter((r) => r.item!.tier === t && r.item!.variant.damage === d)
    return s.length ? s.filter((r) => r.correct).length / s.length : null
  }))
  return {
    run_id: info.run_id, model: info.model, dataset_id: info.dataset_id, n: rows.length,
    accuracy: rows.filter((r) => r.correct).length / Math.max(1, rows.length),
    by_tier: by((i) => i.tier), by_layout: by((i) => i.variant.layout), by_lang: by((i) => i.variant.lang),
    by_numfmt: by((i) => i.variant.numfmt), by_damage: by((i) => i.variant.damage),
    ...(rows.some((r) => r.item!.family) ? { by_family: by((i) => i.family ?? 'invoice') } : {}),
    consistency: { groups: multi.length, consistent_rate: multi.length ? consistent / multi.length : 0 },
    abstention: { n: abst.length, correct_abstain_rate: abst.filter((r) => r.correct).length / Math.max(1, abst.length), hallucination_rate: abst.filter((r) => !r.abstained).length / Math.max(1, abst.length) },
    tamper: { n: verifyTampered.length + verifyClean.length, detected_rate: verifyTampered.filter((r) => r.correct).length / Math.max(1, verifyTampered.length), false_alarm_rate: verifyClean.filter((r) => !r.correct).length / Math.max(1, verifyClean.length) },
    heatmap: { rows: 'tier', cols: 'damage', row_labels: tiers, col_labels: dmgs, cells },
    errors: 0,
  }
}

function createRun(dataset_id: string, model: string, limit: number | undefined, created_at: string, instant: boolean): string {
  const ds = DATASETS.get(dataset_id)
  if (!ds) throw new Error('dataset not found')
  const run_id = `run_${model}_${dataset_id.slice(-4)}_${(RUNS.size + 1).toString().padStart(2, '0')}`
  const items = limit ? ds.items.slice(0, limit) : ds.items
  const results = items.map((it) => simulate(model, it))
  const kind = MODELS.find((m) => m.id === model)?.kind
  RUNS.set(run_id, { info: { run_id, model, dataset_id, created_at, limit: limit ?? null, model_kind: kind }, results, started: instant ? 0 : Date.now(), total: results.length })
  return run_id
}
for (const r of fixtures.runs) createRun(r.dataset_id, r.model, undefined, r.created_at, true)

function runState(run: MockRun): RunState {
  const elapsed = run.started ? Date.now() - run.started : Infinity
  const done = Math.min(run.total, Math.floor(elapsed / 25))
  const status = done >= run.total ? 'done' : 'running'
  return {
    run: { ...run.info, status }, status, progress: { done, total: run.total },
    metrics: status === 'done' ? metricsFor(run.info, run.results) : null,
  }
}

// ---------- SVG invoice renderer (stand-in for backend PNGs) ----------
function esc(s: string) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }

function invoiceSvg(inv: Invoice, layout: string, lang: string, nf: NumFmt, damage: string): string {
  const bi = lang === 'bi'
  const L = (en: string, hi: string) => (bi ? `${en} / ${hi}` : en)
  const t = inv.printed_totals!
  const lines = inv.printed_items!
  const rot = { clean: 0, light: 0.6, medium: -1.4, heavy: 2.6 }[damage] ?? 0
  const blur = { clean: 0, light: 0.25, medium: 0.6, heavy: 1.1 }[damage] ?? 0
  const thermal = layout === 'thermal'
  const W = thermal ? 380 : 620, H = thermal ? 760 : 860
  const font = thermal ? "'Courier New', monospace" : 'Helvetica, Arial, sans-serif'
  const accent = layout === 'modern' ? '#0f766e' : '#111'
  let y = 0
  const out: string[] = []
  const text = (x: number, yy: number, s: string, size = 12, weight = 400, anchor = 'start', fill = '#111') =>
    out.push(`<text x="${x}" y="${yy}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}" fill="${fill}">${esc(s)}</text>`)
  if (thermal) {
    y = 40
    text(W / 2, y, inv.seller.name.toUpperCase(), 16, 700, 'middle'); y += 18
    text(W / 2, y, inv.seller.address ?? '', 10, 400, 'middle'); y += 15
    text(W / 2, y, `GSTIN: ${inv.seller.gstin}`, 11, 400, 'middle'); y += 22
    text(W / 2, y, L('TAX INVOICE', 'कर बीजक'), 13, 700, 'middle'); y += 18
    text(20, y, `Bill: ${inv.invoice_no}`, 11); text(W - 20, y, inv.date, 11, 400, 'end'); y += 14
    out.push(`<line x1="20" x2="${W - 20}" y1="${y}" y2="${y}" stroke="#111" stroke-dasharray="4 3"/>`); y += 18
    for (const l of lines) {
      text(20, y, l.description.slice(0, 26), 11); y += 14
      text(30, y, `${l.qty} x ${fmt(l.rate, nf)}  HSN ${l.hsn}  ${l.gst_rate}%`, 10); text(W - 20, y, fmt(l.taxable, nf), 11, 400, 'end'); y += 18
    }
    out.push(`<line x1="20" x2="${W - 20}" y1="${y}" y2="${y}" stroke="#111" stroke-dasharray="4 3"/>`); y += 18
    const rows: [string, number][] = [[L('Taxable', 'कर योग्य'), t.taxable], ...(inv.printed_intra_state ? [['CGST', t.cgst], ['SGST', t.sgst]] as [string, number][] : [['IGST', t.igst]] as [string, number][])]
    for (const [k, v] of rows) { text(20, y, k, 11); text(W - 20, y, fmt(v, nf), 11, 400, 'end'); y += 15 }
    y += 6; text(20, y, L('TOTAL', 'कुल'), 15, 700); text(W - 20, y, fmt(t.grand_total, nf), 15, 700, 'end'); y += 30
    text(W / 2, y, 'Thank you. Visit again.', 10, 400, 'middle')
  } else {
    if (layout === 'modern') out.push(`<rect x="0" y="0" width="${W}" height="96" fill="${accent}"/>`)
    const hc = layout === 'modern' ? '#fff' : '#111'
    text(32, 42, inv.seller.name, 20, 700, 'start', hc)
    text(32, 62, inv.seller.address ?? '', 11, 400, 'start', hc)
    text(32, 80, `GSTIN ${inv.seller.gstin}  ·  ${inv.seller.state} (${inv.seller.state_code})`, 11, 400, 'start', hc)
    text(W - 32, 42, L('TAX INVOICE', 'कर बीजक'), 16, 700, 'end', hc)
    if (layout === 'classic') out.push(`<rect x="20" y="16" width="${W - 40}" height="${H - 36}" fill="none" stroke="#111" stroke-width="1.5"/><line x1="20" x2="${W - 20}" y1="96" y2="96" stroke="#111"/>`)
    y = 124
    text(32, y, `${L('Invoice No', 'बीजक सं')}: ${inv.invoice_no}`, 12, 600); text(W - 32, y, `${L('Date', 'दिनांक')}: ${inv.date}`, 12, 400, 'end'); y += 26
    text(32, y, L('Bill To', 'प्राप्तकर्ता'), 11, 700); y += 16
    text(32, y, inv.buyer.name, 12); y += 15
    text(32, y, `GSTIN ${inv.buyer.gstin}  ·  ${L('Place of supply', 'आपूर्ति स्थान')}: ${inv.buyer.state} (${inv.place_of_supply})`, 11); y += 28
    const cols = [32, 64, 280, 340, 390, 470, W - 32]
    out.push(`<rect x="24" y="${y - 15}" width="${W - 48}" height="22" fill="${layout === 'modern' ? '#e6f2f0' : '#eee'}"/>`)
    ;['#', L('Description', 'विवरण'), 'HSN', 'Qty', 'Rate', 'GST', L('Amount', 'राशि')].forEach((h, k) => text(cols[k], y, h, 10, 700, k >= 3 ? 'end' : 'start'))
    y += 24
    for (const l of lines) {
      text(cols[0], y, String(l.sl), 11); text(cols[1], y, l.description.slice(0, 30), 11); text(cols[2], y, l.hsn, 11)
      text(cols[3], y, String(l.qty), 11, 400, 'end'); text(cols[4], y, fmt(l.rate, nf), 11, 400, 'end'); text(cols[5], y, `${l.gst_rate}%`, 11, 400, 'end'); text(cols[6], y, fmt(l.taxable, nf), 11, 400, 'end')
      if (layout === 'classic') out.push(`<line x1="24" x2="${W - 24}" y1="${y + 8}" y2="${y + 8}" stroke="#bbb"/>`)
      y += 24
    }
    y += 16
    const rows: [string, number][] = [[L('Taxable value', 'कर योग्य मूल्य'), t.taxable], ...(inv.printed_intra_state ? [['CGST', t.cgst], ['SGST', t.sgst]] as [string, number][] : [['IGST', t.igst]] as [string, number][]), [L('Round off', 'पूर्णांकन'), t.round_off ?? 0]]
    for (const [k, v] of rows) { text(W - 200, y, k, 11); text(W - 32, y, fmt(v, nf), 11, 400, 'end'); y += 18 }
    out.push(`<line x1="${W - 210}" x2="${W - 28}" y1="${y - 6}" y2="${y - 6}" stroke="#111"/>`); y += 14
    text(W - 200, y, L('Grand Total ₹', 'कुल देय ₹'), 14, 700); text(W - 32, y, fmt(t.grand_total, nf), 14, 700, 'end')
    text(32, H - 60, `${L('Payment terms', 'भुगतान शर्तें')}: 30 days`, 10)
    text(W - 32, H - 46, `For ${inv.seller.name}`, 10, 400, 'end'); text(W - 32, H - 30, 'Authorised Signatory', 10, 400, 'end')
  }
  const stain = damage === 'medium' || damage === 'heavy'
    ? `<ellipse cx="${W * 0.7}" cy="${H * 0.35}" rx="${damage === 'heavy' ? 90 : 50}" ry="${damage === 'heavy' ? 70 : 38}" fill="#a07a2c" opacity="0.18"/>` : ''
  const noise = damage !== 'clean' ? `<rect width="${W}" height="${H}" filter="url(#n)" opacity="${damage === 'heavy' ? 0.35 : 0.15}"/>` : ''
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W + 40}" height="${H + 40}" viewBox="-20 -20 ${W + 40} ${H + 40}">
<defs><filter id="b"><feGaussianBlur stdDeviation="${blur}"/></filter><filter id="n"><feTurbulence baseFrequency="0.9" numOctaves="2" seed="3"/><feColorMatrix values="0 0 0 0 0.3  0 0 0 0 0.3  0 0 0 0 0.3  0 0 0 0.6 0"/></filter></defs>
<rect x="-20" y="-20" width="${W + 40}" height="${H + 40}" fill="${damage === 'heavy' ? '#cfcbc0' : '#dedad2'}"/>
<g transform="rotate(${rot} ${W / 2} ${H / 2})" filter="url(#b)"><rect width="${W}" height="${H}" fill="${thermal ? '#fbfaf6' : '#fff'}"/><g font-family="${font}">${out.join('')}</g>${stain}${noise}</g></svg>`
}

registerMockImage((item) => {
  const ds = DATASETS.get(item.dataset_id)
  const cm = item.image.match(/images\/(CHART\d+)-(\w+)-(\w+)-(labels|nolabels)-(\w+)-(\w+)\.png/)
  if (ds && cm) {
    const c = ds.charts.get(cm[1])
    return c ? 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(chartSvg(c, { palette: cm[3], labels: cm[4] === 'labels', numfmt: cm[5] as NumFmt, damage: cm[6] as Damage })) : ''
  }
  const m = item.image.match(/images\/(INV\d+)-(\w+)-(\w+)-(\w+)-(\w+)\.png/)
  if (!ds || !m) return ''
  const inv = ds.invoices.get(m[1])
  if (!inv) return ''
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(invoiceSvg(inv, m[2], m[3], m[4] as NumFmt, m[5]))
})

// ---------- request router ----------
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms))

export async function mockRequest(method: string, fullPath: string, body?: unknown): Promise<unknown> {
  await delay(30 + Math.random() * 60)
  const [path, query = ''] = fullPath.split('?')
  const q = new URLSearchParams(query)
  const seg = path.split('/').filter(Boolean).map(decodeURIComponent)
  const fail = (msg: string) => { throw new Error(msg) }

  if (seg[0] === 'health') return { ok: true, version: '0.1.0-mock' }
  if (seg[0] === 'config') return fixtures.options
  if (seg[0] === 'models') return MODELS
  if (seg[0] === 'datasets') {
    if (seg.length === 1 && method === 'GET') return [...DATASETS.values()].map((d) => d.manifest).reverse()
    if (seg.length === 1 && method === 'POST') {
      const cfg = body as DatasetConfig
      const id = `ds_20261206_${(hash(JSON.stringify(cfg)) & 0xffff).toString(16).padStart(4, '0')}`
      const ds = build(cfg, id, new Date().toISOString())
      DATASETS.set(id, ds)
      await delay(900)
      return { dataset_id: id, manifest: ds.manifest }
    }
    const ds = DATASETS.get(seg[1]) ?? fail(`Dataset ${seg[1]} not found`)!
    if (seg.length === 2) return { manifest: ds.manifest, validation: ds.validation }
    if (seg[2] === 'determinism') { await delay(1200); return { identical: true, n_checked: ds.items.length, mismatches: [], content_hash: ds.manifest.content_hash } }
    if (seg[2] === 'items' && seg.length === 3) {
      let xs = ds.items
      const fq = q.get('family')
      if (fq) xs = xs.filter((i) => (i.family ?? 'invoice') === fq)
      for (const k of ['tier', 'layout', 'damage', 'lang', 'numfmt'] as const) {
        const v = q.get(k)
        if (v) xs = xs.filter((i) => (k === 'tier' ? i.tier : i.variant[k]) === v)
      }
      const an = q.get('anomaly')
      if (an === 'none') xs = xs.filter((i) => !i.anomaly)
      else if (an === 'any') xs = xs.filter((i) => !!i.anomaly)
      else if (an) xs = xs.filter((i) => i.anomaly === an)
      const off = Number(q.get('offset') ?? 0), lim = Number(q.get('limit') ?? 50)
      return { total: xs.length, items: xs.slice(off, off + lim) }
    }
    if (seg[2] === 'items' && seg[3]) {
      const it = ds.items.find((i) => i.item_id === seg[3]) ?? fail('Item not found')!
      return { ...it, invoice: ds.invoices.get(it.invoice_id), group: ds.items.filter((i) => i.group_id === it.group_id) }
    }
  }
  if (seg[0] === 'runs') {
    if (seg.length === 1 && method === 'GET') return [...RUNS.values()].map((r) => runState(r).run).reverse()
    if (seg.length === 1 && method === 'POST') {
      const b = body as { dataset_id: string; model: string; limit?: number }
      const m = MODELS.find((x) => x.id === b.model)
      if (!m?.configured) fail(`Model ${b.model} is not configured (missing API key)`)
      return { run_id: createRun(b.dataset_id, b.model, b.limit, new Date().toISOString(), false) }
    }
    const run = RUNS.get(seg[1]) ?? fail(`Run ${seg[1]} not found`)!
    if (seg.length === 2) return runState(run)
    if (seg[2] === 'results') {
      let xs = run.results
      const c = q.get('correct')
      if (c === 'true' || c === 'false') xs = xs.filter((r) => String(r.correct) === c)
      const t = q.get('tier')
      if (t) xs = xs.filter((r) => r.item!.tier === t)
      const off = Number(q.get('offset') ?? 0), lim = Number(q.get('limit') ?? 50)
      return { total: xs.length, results: xs.slice(off, off + lim) }
    }
  }
  if (seg[0] === 'gstin') {
    if (seg[1] === 'examples') return gstinExamples()
    if (seg[1] === 'check') return checkGstin(String((body as { gstin?: string })?.gstin ?? ''))
    if (seg[1] === 'batch') {
      const gs = ((body as { gstins?: string[] })?.gstins ?? [])
      if (gs.length > 200) fail('At most 200 GSTINs per batch')
      return gs.map(checkGstin)
    }
  }
  if (seg[0] === 'compare') {
    const ids = (q.get('runs') ?? '').split(',')
    return ids.map((id) => { const r = RUNS.get(id); return r ? runState(r).metrics : null })
  }
  return fail(`Mock: no route for ${method} ${fullPath}`)
}
