// Mock chart family (ADDENDUM A). SIMULATED stand-in for the backend's matplotlib PNGs, drawn as SVG.
import type { Answer, ChartType, Damage, NumFmt, Tier } from '../types'

export interface MockChart {
  chart_id: string
  type: ChartType
  title: string
  unit: string
  categories: string[]
  series: { name: string; values: number[] }[]
  stated_total: number
  tampered: boolean
}

export interface ChartVariant { family: 'chart'; layout: ChartType; lang: 'en'; numfmt: NumFmt; damage: Damage; palette: string; labels: boolean; regime: 'gst2' | 'legacy' }

const MONTHS = ['Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep']
const STATES = ['Maharashtra', 'Karnataka', 'Tamil Nadu', 'Delhi', 'Gujarat']
const SLABS = ['5%', '18%', '40%']
const HSNS = ['8471', '8517', '8415', '9403', '6109', '3004']

export const PALETTES: Record<string, string[]> = {
  default: ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b'],
  colorblind: ['#0072b2', '#e69f00', '#009e73', '#d55e00', '#cc79a7', '#56b4e9'],
  mono: ['#222222', '#555555', '#888888', '#aaaaaa', '#cccccc', '#666666'],
}

export function makeChart(i: number, r: () => number): MockChart {
  const type = (['bar', 'hbar', 'line', 'pie', 'grouped'] as ChartType[])[i % 5]
  const id = `CHART${String(i + 1).padStart(6, '0')}`
  const val = (lo: number, hi: number) => Math.round((lo + r() * (hi - lo)) / 500) * 500
  let c: Omit<MockChart, 'stated_total' | 'tampered'>
  if (type === 'bar' || type === 'line') {
    // Spread values so argmax has a clear (>5%) margin.
    const vs = MONTHS.map(() => val(60000, 240000))
    const top = vs.indexOf(Math.max(...vs)); vs[top] = Math.round(vs[top] * 1.15 / 500) * 500
    c = { chart_id: id, type, title: 'GST collected by month, FY 2026-27', unit: '₹', categories: MONTHS, series: [{ name: 'GST', values: vs }] }
  } else if (type === 'hbar') {
    const vs = HSNS.map(() => val(80000, 600000)).sort((a, b) => b - a)
    vs[0] = Math.round(vs[0] * 1.2 / 500) * 500
    c = { chart_id: id, type, title: 'Top HSN codes by taxable value', unit: '₹', categories: HSNS.map((h) => `HSN ${h}`), series: [{ name: 'Taxable value', values: vs }] }
  } else if (type === 'pie') {
    const a = 20 + Math.floor(r() * 15), b = 45 + Math.floor(r() * 15)
    c = { chart_id: id, type, title: 'Tax share by GST slab', unit: '%', categories: SLABS, series: [{ name: 'Share', values: [a, b, 100 - a - b] }] }
  } else {
    const cats = STATES.slice(0, 4)
    c = { chart_id: id, type, title: 'CGST, SGST and IGST by state', unit: '₹', categories: cats, series: ['CGST', 'SGST', 'IGST'].map((name) => ({ name, values: cats.map(() => val(20000, 160000)) })) }
  }
  const sum = c.series.reduce((s, x) => s + x.values.reduce((a, b) => a + b, 0), 0)
  const tampered = type !== 'pie' && r() < 0.5
  return { ...c, stated_total: tampered ? Math.round(sum * (r() < 0.5 ? 1.12 : 0.88) / 500) * 500 : sum, tampered }
}

export function fmtInt(n: number, nf: NumFmt) {
  return nf === 'indian' ? n.toLocaleString('en-IN', { maximumFractionDigits: 0 }) : n.toLocaleString('en-US', { maximumFractionDigits: 0 })
}

function axisMax(c: MockChart) {
  const m = Math.max(...c.series.flatMap((s) => s.values))
  const step = niceStep(m / 5)
  return { max: Math.ceil(m / step) * step, step }
}
function niceStep(x: number) {
  const p = Math.pow(10, Math.floor(Math.log10(x)))
  const f = x / p
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p
}

export interface ChartTpl { id: string; tier: Tier; q: (c: MockChart) => string; a: (c: MockChart, v: ChartVariant) => Answer; fields: string[]; only?: ChartType[]; anomalyAware?: boolean }

const num = (value: number, nf: NumFmt, unit: string, tolerance?: number): Answer =>
  ({ type: 'number', value, display: unit === '%' ? `${value}%` : fmtInt(value, nf), ...(tolerance ? { tolerance } : {}) })

export const CHART_TEMPLATES: ChartTpl[] = [
  { id: 'c_title', tier: 'extract', q: () => 'What is the title of this chart?', a: (c) => ({ type: 'text', value: c.title, display: c.title }), fields: ['title'] },
  {
    id: 'c_value', tier: 'lookup',
    q: (c) => c.type === 'grouped' ? `What is the IGST value for ${c.categories[1]}?` : c.type === 'pie' ? `What share of tax came from the ${c.categories[1]} slab? Answer as a percentage.` : `What is the value for ${c.categories[1]}?`,
    a: (c, v) => {
      const s = c.type === 'grouped' ? c.series[2] : c.series[0]
      // Without data labels the value is read off the axis: tolerance = 5% of the axis range (pie: 3 points).
      const tol = v.labels ? undefined : c.type === 'pie' ? 3 : Math.round(axisMax(c).max * 0.05)
      return num(s.values[1], v.numfmt, c.unit, tol)
    },
    fields: ['series'],
  },
  {
    id: 'c_argmax', tier: 'compute', only: ['bar', 'hbar', 'line', 'pie'],
    q: (c) => c.type === 'pie' ? 'Which GST slab has the largest share of tax?' : c.type === 'hbar' ? 'Which HSN code has the highest taxable value?' : 'In which month was the most GST collected?',
    a: (c) => { const vs = c.series[0].values; const k = c.categories[vs.indexOf(Math.max(...vs))]; return { type: 'text', value: k, display: k } },
    fields: ['series'],
  },
  { id: 'c_trend', tier: 'compute', only: ['line'], q: () => 'From the first month to the last, is the trend up, down or flat?', a: (c) => { const vs = c.series[0].values; const d = (vs[vs.length - 1] - vs[0]) / vs[0]; const t = Math.abs(d) < 0.05 ? 'flat' : d > 0 ? 'up' : 'down'; return { type: 'text', value: t, display: t } }, fields: ['series'] },
  { id: 'c_count', tier: 'compute', only: ['grouped', 'hbar'], q: (c) => c.type === 'grouped' ? 'How many states are shown?' : 'How many HSN codes are shown?', a: (c) => ({ type: 'number', value: c.categories.length, display: String(c.categories.length) }), fields: ['categories'] },
  {
    id: 'c_stated_total', tier: 'verify', only: ['bar', 'hbar', 'line', 'grouped'], anomalyAware: true,
    q: () => 'The subtitle states a total. Does it match the sum of the plotted values? Answer yes or no.',
    a: (c) => ({ type: 'bool', value: !c.tampered, display: c.tampered ? 'no' : 'yes' }), fields: ['subtitle', 'series'],
  },
  {
    id: 'c_absent', tier: 'abstain',
    q: (c) => c.type === 'pie' ? 'What share of tax came from the 28% slab?' : c.type === 'hbar' ? 'What is the taxable value for HSN 2202?' : c.type === 'grouped' ? 'What is the IGST value for Kerala?' : 'What GST was collected in December?',
    a: () => ({ type: 'unanswerable', value: null, display: 'CANNOT_DETERMINE' }), fields: [],
  },
]

function esc(s: string) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }

export function chartSvg(c: MockChart, v: Pick<ChartVariant, 'palette' | 'labels' | 'numfmt' | 'damage'>): string {
  const W = 640, H = 420
  const pal = PALETTES[v.palette] ?? PALETTES.default
  const out: string[] = []
  const t = (x: number, y: number, s: string, size = 12, anchor = 'start', weight = 400, fill = '#222') =>
    out.push(`<text x="${x}" y="${y}" font-size="${size}" text-anchor="${anchor}" font-weight="${weight}" fill="${fill}">${esc(s)}</text>`)
  const f = (n: number) => (c.unit === '%' ? `${n}%` : fmtInt(n, v.numfmt))
  t(W / 2, 30, c.title, 17, 'middle', 700)
  if (c.type !== 'pie') t(W / 2, 50, `Total: ₹ ${fmtInt(c.stated_total, v.numfmt)}`, 12, 'middle', 400, '#555')
  const L = c.type === 'hbar' ? 110 : 84, R = W - 30, T = 70, B = H - 60
  if (c.type === 'pie') {
    const cx = 250, cy = 230, rad = 140
    let a0 = -Math.PI / 2
    c.series[0].values.forEach((val, k) => {
      const a1 = a0 + (val / 100) * Math.PI * 2
      const large = a1 - a0 > Math.PI ? 1 : 0
      out.push(`<path d="M${cx} ${cy} L${cx + rad * Math.cos(a0)} ${cy + rad * Math.sin(a0)} A${rad} ${rad} 0 ${large} 1 ${cx + rad * Math.cos(a1)} ${cy + rad * Math.sin(a1)} Z" fill="${pal[k]}" stroke="#fff" stroke-width="2"/>`)
      const am = (a0 + a1) / 2
      if (v.labels) t(cx + rad * 0.62 * Math.cos(am), cy + rad * 0.62 * Math.sin(am) + 5, `${val}%`, 14, 'middle', 700, v.palette === 'mono' && k < 2 ? '#fff' : '#111')
      a0 = a1
    })
    c.categories.forEach((cat, k) => { out.push(`<rect x="440" y="${170 + k * 28}" width="16" height="16" fill="${pal[k]}"/>`); t(464, 183 + k * 28, `${cat} slab`, 13) })
  } else {
    const { max, step } = axisMax(c)
    const horiz = c.type === 'hbar'
    for (let g = 0; g <= max; g += step) {
      if (horiz) { const x = L + (g / max) * (R - L); out.push(`<line x1="${x}" x2="${x}" y1="${T}" y2="${B}" stroke="#e3e3e3"/>`); t(x, B + 18, fmtInt(g, v.numfmt), 10, 'middle', 400, '#555') }
      else { const y = B - (g / max) * (B - T); out.push(`<line x1="${L}" x2="${R}" y1="${y}" y2="${y}" stroke="#e3e3e3"/>`); t(L - 8, y + 4, fmtInt(g, v.numfmt), 10, 'end', 400, '#555') }
    }
    out.push(`<line x1="${L}" x2="${horiz ? L : R}" y1="${B}" y2="${horiz ? T : B}" stroke="#333"/><line x1="${L}" x2="${horiz ? R : L}" y1="${B}" y2="${horiz ? B : T}" stroke="#333"/>`)
    const n = c.categories.length, ns = c.series.length
    if (horiz) {
      const bh = (B - T) / n
      c.series[0].values.forEach((val, k) => {
        const y = T + k * bh + bh * 0.15, w = (val / max) * (R - L)
        out.push(`<rect x="${L}" y="${y}" width="${w}" height="${bh * 0.7}" fill="${pal[0]}"/>`)
        t(L - 8, y + bh * 0.35 + 4, c.categories[k], 11, 'end')
        if (v.labels) t(L + w + 6, y + bh * 0.35 + 4, f(val), 10)
      })
    } else if (c.type === 'line') {
      const xs = c.categories.map((_, k) => L + ((k + 0.5) / n) * (R - L))
      const ys = c.series[0].values.map((val) => B - (val / max) * (B - T))
      out.push(`<polyline points="${xs.map((x, k) => `${x},${ys[k]}`).join(' ')}" fill="none" stroke="${pal[0]}" stroke-width="2.5"/>`)
      xs.forEach((x, k) => { out.push(`<circle cx="${x}" cy="${ys[k]}" r="4" fill="${pal[0]}"/>`); t(x, B + 18, c.categories[k], 11, 'middle'); if (v.labels) t(x, ys[k] - 10, f(c.series[0].values[k]), 10, 'middle') })
    } else {
      const gw = (R - L) / n, bw = (gw * 0.7) / ns
      c.categories.forEach((cat, k) => {
        c.series.forEach((s, j) => {
          const x = L + k * gw + gw * 0.15 + j * bw, h = (s.values[k] / max) * (B - T)
          out.push(`<rect x="${x}" y="${B - h}" width="${bw - 1}" height="${h}" fill="${pal[j]}"/>`)
          if (v.labels) t(x + bw / 2, B - h - 5, f(s.values[k]), ns > 1 ? 8 : 10, 'middle')
        })
        t(L + k * gw + gw / 2, B + 18, cat, 11, 'middle')
      })
      if (ns > 1) c.series.forEach((s, j) => { out.push(`<rect x="${R - 210 + j * 70}" y="${T - 8}" width="12" height="12" fill="${pal[j]}"/>`); t(R - 194 + j * 70, T + 2, s.name, 11) })
    }
    t(horiz ? (L + R) / 2 : 18, horiz ? H - 18 : (T + B) / 2, c.type === 'hbar' ? 'Taxable value (₹)' : 'Amount (₹)', 11, 'middle', 400, '#444')
  }
  const rot = { clean: 0, light: 0.5, medium: -1.2, heavy: 2.2 }[v.damage] ?? 0
  const blur = { clean: 0, light: 0.25, medium: 0.6, heavy: 1.0 }[v.damage] ?? 0
  const noise = v.damage !== 'clean' ? `<rect width="${W}" height="${H}" filter="url(#n)" opacity="${v.damage === 'heavy' ? 0.35 : 0.15}"/>` : ''
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W + 30}" height="${H + 30}" viewBox="-15 -15 ${W + 30} ${H + 30}">
<defs><filter id="b"><feGaussianBlur stdDeviation="${blur}"/></filter><filter id="n"><feTurbulence baseFrequency="0.9" numOctaves="2" seed="5"/><feColorMatrix values="0 0 0 0 0.3  0 0 0 0 0.3  0 0 0 0 0.3  0 0 0 0.6 0"/></filter></defs>
<rect x="-15" y="-15" width="${W + 30}" height="${H + 30}" fill="#dedad2"/>
<g transform="rotate(${rot} ${W / 2} ${H / 2})" filter="url(#b)"><rect width="${W}" height="${H}" fill="#fff"/><g font-family="DejaVu Sans, Helvetica, Arial, sans-serif">${out.join('')}</g>${noise}</g></svg>`
}
