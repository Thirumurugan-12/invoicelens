// Mock GSTIN checker (ADDENDUM B). Real mod-36 checksum, so mock results are honest; existence is never checked.
import type { GstinCheck, GstinExample, GstinResult } from '../types'

const CS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
const STATES: Record<string, string> = {
  '01': 'Jammu and Kashmir', '02': 'Himachal Pradesh', '03': 'Punjab', '04': 'Chandigarh', '05': 'Uttarakhand', '06': 'Haryana',
  '07': 'Delhi', '08': 'Rajasthan', '09': 'Uttar Pradesh', '10': 'Bihar', '11': 'Sikkim', '12': 'Arunachal Pradesh', '13': 'Nagaland',
  '14': 'Manipur', '15': 'Mizoram', '16': 'Tripura', '17': 'Meghalaya', '18': 'Assam', '19': 'West Bengal', '20': 'Jharkhand',
  '21': 'Odisha', '22': 'Chhattisgarh', '23': 'Madhya Pradesh', '24': 'Gujarat', '25': 'Daman and Diu', '26': 'Dadra and Nagar Haveli and Daman and Diu',
  '27': 'Maharashtra', '28': 'Andhra Pradesh (old)', '29': 'Karnataka', '30': 'Goa', '31': 'Lakshadweep', '32': 'Kerala', '33': 'Tamil Nadu',
  '34': 'Puducherry', '35': 'Andaman and Nicobar Islands', '36': 'Telangana', '37': 'Andhra Pradesh', '38': 'Ladakh', '97': 'Other Territory', '99': 'Centre Jurisdiction',
}
const ENTITY: Record<string, string> = {
  P: 'Individual', C: 'Company', H: 'Hindu Undivided Family', F: 'Firm / LLP', A: 'Association of Persons', T: 'Trust',
  B: 'Body of Individuals', L: 'Local Authority', J: 'Artificial Juridical Person', G: 'Government', K: 'Krish (AOP)',
}

export function checkDigit(first14: string): string | null {
  let total = 0
  for (let i = 0; i < 14; i++) {
    const v = CS.indexOf(first14[i])
    if (v < 0) return null
    const p = v * (i % 2 === 0 ? 1 : 2)
    total += Math.floor(p / 36) + (p % 36)
  }
  return CS[(36 - (total % 36)) % 36]
}

export function checkGstin(input: string): GstinResult {
  const g = input.trim().toUpperCase().replace(/\s+/g, '')
  const checks: GstinCheck[] = []
  const add = (id: string, label: string, passed: boolean, detail: string) => checks.push({ id, label, passed, detail })
  add('length', '15 characters', g.length === 15, `${g.length} character${g.length === 1 ? '' : 's'}`)
  const bad = [...g].filter((c) => !CS.includes(c))
  add('charset', 'A-Z, 0-9 only', bad.length === 0, bad.length ? `Invalid: ${[...new Set(bad)].join(' ')}` : 'All characters allowed')
  const sc = g.slice(0, 2)
  add('state_code', 'Valid state/UT code', sc in STATES, sc in STATES ? `${sc} = ${STATES[sc]}` : `"${sc}" is not a state/UT code`)
  const pan = g.slice(2, 12)
  const panOk = /^[A-Z]{5}[0-9]{4}[A-Z]$/.test(pan)
  add('pan', 'PAN structure (AAAAA9999A)', panOk, panOk ? pan : `"${pan}" does not match 5 letters, 4 digits, 1 letter`)
  const et = pan[3] ?? ''
  add('entity_type', 'PAN holder type', et in ENTITY, et in ENTITY ? `${et} = ${ENTITY[et]}` : `"${et}" is not a known holder type`)
  const rn = g[12] ?? ''
  add('entity_number', 'Registration number 1-9/A-Z', /^[1-9A-Z]$/.test(rn), rn ? `Registration ${rn}` : 'Missing')
  add('z', '14th char is Z', g[13] === 'Z', g[13] ? `Found "${g[13]}"` : 'Missing')
  const expected = g.length >= 14 ? checkDigit(g.slice(0, 14)) : null
  const actual = g[14] ?? null
  add('checksum', 'Check digit (mod-36)', !!expected && expected === actual, expected ? `Expected ${expected}, found ${actual ?? 'nothing'}` : 'Cannot compute: first 14 characters invalid')
  return {
    input, normalized: g, valid: checks.every((c) => c.passed), checks,
    state: sc.length === 2 ? { code: sc, name: STATES[sc] ?? null } : null,
    pan: pan.length === 10 ? pan : null,
    entity_type: et ? { code: et, label: ENTITY[et] ?? null } : null,
    registration_number: rn || null,
    checksum: { expected, actual },
    existence: { status: 'not_checked', provider: null, detail: 'Format and checksum only. Registry lookup needs a GSP / GST verification API (set GSTIN_VERIFY_URL and GSTIN_VERIFY_KEY). The public portal services.gst.gov.in requires a captcha and is not automated.' },
  }
}

const valid = (body: string) => body + checkDigit(body)
export function examples(): GstinExample[] {
  const v1 = valid('27AAPFU0939F1Z'), v2 = valid('29AAGCK7781L1Z'), v3 = valid('09AAFFA2290M1Z')
  const wrongChk = v2.slice(0, 14) + (v2[14] === 'A' ? 'B' : 'A')
  return [
    { gstin: v1, valid: true, reason: 'Firm in Maharashtra' },
    { gstin: v2, valid: true, reason: 'Company in Karnataka' },
    { gstin: v3, valid: true, reason: 'Firm in Uttar Pradesh' },
    { gstin: wrongChk, valid: false, reason: 'Check digit altered (the factory tamper)' },
    { gstin: '41' + v1.slice(2, 14) + checkDigit('41' + v1.slice(2, 14)), valid: false, reason: 'State code 41 does not exist' },
    { gstin: v1.slice(0, 13) + 'Y' + v1[14], valid: false, reason: '14th character is not Z' },
  ]
}
