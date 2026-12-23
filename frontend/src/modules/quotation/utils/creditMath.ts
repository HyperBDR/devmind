/** Exact decimal arithmetic for credit-note amount and tax previews. */
export function scaled(value: string, decimals: number): bigint | null {
  const m = value.trim().match(/^(\d+)(?:\.(\d+))?$/)
  if (!m || (m[2]?.length ?? 0) > decimals) return null
  return (
    BigInt(m[1]) * BigInt(10 ** decimals) +
    BigInt((m[2] || '').padEnd(decimals, '0') || '0')
  )
}

export function cents(value: string): bigint {
  if (value.startsWith('-')) return -(scaled(value.slice(1), 2) ?? 0n)
  return scaled(value, 2) ?? 0n
}

export function decimal(value: bigint): string {
  const negative = value < 0n
  const digits = (negative ? -value : value).toString().padStart(3, '0')
  return (negative ? '-' : '') + digits.slice(0, -2) + '.' + digits.slice(-2)
}

function roundPositive(a: bigint, b: bigint): bigint {
  return (a * 2n + b) / (b * 2n)
}

export function creditAmounts(
  base: string,
  rate: string,
  remaining: string,
  full: boolean
) {
  const numerator = scaled(rate, 4) ?? 0n
  const denominator = 1000000n
  const left = cents(remaining)
  const input = full
    ? roundPositive(left * denominator, denominator + numerator)
    : scaled(base, 2)
  if (input === null || input <= 0n) return null
  const tax = full
    ? left - input
    : roundPositive(input * numerator, denominator)
  const total = input + tax
  return {
    base: decimal(input),
    tax: decimal(tax),
    total: decimal(total),
    net: decimal(left - total),
    valid: total > 0n && total <= left
  }
}

export function money(value: string, currency: string): string {
  const prefixes: Record<string, string> = {
    USD: 'US$',
    MYR: 'RM',
    CNY: '¥',
    HKD: 'HK$',
    EUR: '€',
    SGD: 'S$',
    GBP: '£'
  }
  const [whole, fraction = '00'] = decimal(cents(value)).split('.')
  return `${prefixes[currency] || currency} ${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${fraction}`
}

export const creditReasons = [
  ['Price adjustment', '价格调整'],
  ['Billing error', '开票错误'],
  ['Discount adjustment', '折扣调整'],
  ['Service cancellation', '服务取消'],
  ['Product return', '产品退回'],
  ['Other', '其他']
] as const

export function creditReasonLabel(reason: string, chinese: boolean): string {
  return chinese
    ? creditReasons.find(([en]) => en === reason)?.[1] || reason
    : reason
}

/** UUID v4 also works on non-HTTPS deployments where randomUUID is absent. */
export function creditRequestKey(): string {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20)
  ].join('-')
}
