// Types mirror SPEC.md. Fields the backend may omit are optional so the UI degrades instead of crashing.

export type Tier = 'extract' | 'lookup' | 'compute' | 'verify' | 'abstain'
export type Layout = 'classic' | 'modern' | 'thermal' | 'stripe'
export type Lang = 'en' | 'bi'
export type NumFmt = 'indian' | 'western'
export type Damage = 'clean' | 'light' | 'medium' | 'heavy'
export type Regime = 'gst2' | 'legacy'
export type Anomaly = null | 'total_mismatch' | 'invalid_gstin' | 'wrong_tax_split'

export const TIERS: Tier[] = ['extract', 'lookup', 'compute', 'verify', 'abstain']
export const DAMAGES: Damage[] = ['clean', 'light', 'medium', 'heavy']

export interface DatasetConfig {
  seed: number
  n_invoices: number
  layouts: Layout[]
  langs: Lang[]
  numfmts: NumFmt[]
  damages: Damage[]
  regime: Regime
  anomaly_rate: number
  variants_per_invoice: number
  include_abstain: boolean
  sweep?: { axis: 'damage' | 'n_items'; values: (string | number)[] } | null
}

export type CountMap = Record<string, number>

export interface Manifest {
  dataset_id: string
  created_at: string
  config: DatasetConfig
  n_items: number
  n_invoices: number
  n_rejected: number
  counts: {
    by_tier?: CountMap
    by_layout?: CountMap
    by_lang?: CountMap
    by_numfmt?: CountMap
    by_damage?: CountMap
  }
  content_hash: string
}

/** validation.json — shape is loosely specified in SPEC, so keep it permissive. */
export interface Validation {
  gates?: Record<string, { passed?: number; failed?: number; total?: number; note?: string } | boolean | number>
  n_items?: number
  n_rejected?: number
  rejected_by_reason?: CountMap
  blind?: { flagged_templates?: string[]; by_template?: Record<string, number> }
  determinism?: { identical?: boolean; n_checked?: number; hash?: string } | null
  [k: string]: unknown
}

export interface Answer {
  type: 'number' | 'text' | 'bool' | 'unanswerable'
  value: number | string | boolean | null
  display?: string
}

export interface Variant {
  layout: Layout
  lang: Lang
  numfmt: NumFmt
  damage: Damage
  regime: Regime
}

export interface Item {
  item_id: string
  dataset_id: string
  invoice_id: string
  group_id: string
  template_id: string
  tier: Tier
  question: string
  answer: Answer
  variant: Variant
  image: string
  required_fields: string[]
  anomaly: Anomaly
  difficulty?: { n_items?: number; damage?: string }
  validation: { passed: boolean; checks: Record<string, boolean> }
}

export interface Party {
  name: string
  gstin: string
  state_code?: string
  state?: string
  state_hi?: string
  address?: string
}

export interface Totals {
  taxable: number
  cgst: number
  sgst: number
  igst: number
  total_tax: number
  exact_total?: number
  round_off?: number
  grand_total: number
}

export interface InvoiceLine {
  sl: number
  description: string
  hsn: string
  unit?: string
  qty: number
  rate: number
  discount_pct?: number
  gst_rate: number
  taxable: number
  total: number
  [k: string]: unknown
}

export interface Invoice {
  invoice_id: string
  invoice_no: string
  date: string
  regime?: Regime
  seller: Party
  buyer: Party
  place_of_supply?: string
  intra_state?: boolean
  printed_intra_state?: boolean
  items?: InvoiceLine[]
  printed_items?: InvoiceLine[]
  true_totals?: Totals
  printed_totals?: Totals
  anomaly: Anomaly
  [k: string]: unknown
}

export interface ItemDetail extends Item {
  invoice?: Invoice
  /** Optional: backend may include sibling variants of the same group. */
  group?: Item[]
}

export interface ItemsPage {
  total: number
  items: Item[]
}

export interface ModelInfo {
  id: string
  label: string
  kind: 'baseline' | 'simulated' | 'live'
  configured: boolean
}

export interface Cell {
  n: number
  acc: number | null
  lo?: number
  hi?: number
}

export interface Metrics {
  run_id: string
  model: string
  dataset_id: string
  n: number
  accuracy: number
  by_tier: Record<string, Cell>
  by_layout: Record<string, Cell>
  by_lang: Record<string, Cell>
  by_numfmt: Record<string, Cell>
  by_damage: Record<string, Cell>
  consistency: { groups: number; consistent_rate: number }
  abstention: { n: number; correct_abstain_rate: number; hallucination_rate: number }
  tamper: { n: number; detected_rate: number; false_alarm_rate: number }
  heatmap: { rows: string; cols: string; row_labels?: string[]; col_labels?: string[]; cells: (number | null | Cell)[][] }
  errors: number
}

export interface RunInfo {
  run_id: string
  model: string
  dataset_id: string
  created_at?: string
  limit?: number | null
  status?: RunStatus
  model_kind?: ModelInfo['kind']
  [k: string]: unknown
}

export type RunStatus = 'running' | 'done' | 'error'

export interface RunState {
  run: RunInfo
  metrics: Metrics | null
  progress: { done: number; total: number }
  status: RunStatus
  error?: string
}

export interface ResultRow {
  item_id: string
  model: string
  raw: string
  parsed: unknown
  abstained: boolean
  correct: boolean
  latency_ms: number
  error: string | null
  item?: Item
}

export interface ResultsPage {
  total: number
  results: ResultRow[]
}

export interface ConfigOptions {
  layouts?: string[]
  langs?: string[]
  numfmts?: string[]
  damages?: string[]
  regimes?: string[]
  defaults?: Partial<DatasetConfig>
  [k: string]: unknown
}

export interface DeterminismResult {
  identical: boolean
  n_checked: number
  mismatches: unknown[]
  content_hash?: string
}

export interface StripeStatus {
  configured: boolean
  test_mode: boolean
  [k: string]: unknown
}
