export function calculateInvoiceTotals(
  items: { quantity: number | string; unitPrice: number | string }[], taxRate: number | string,
) {
  const scaled = (value: number | string) => {
    const match = /^(\d*)(?:\.(\d{0,4}))?$/.exec(String(value))
    if (match && (match[1] || match[2])) {
      return BigInt((match[1] || '0') + (match[2] || '').padEnd(4, '0'))
    }
    return Number.isFinite(Number(value)) ? BigInt(Math.round(Number(value) * 10000)) : 0n
  }
  const rate = scaled(taxRate)
  let subtotal = 0n
  let tax = 0n
  for (const item of items) {
    const net = (scaled(item.quantity) * scaled(item.unitPrice) + 500000n) / 1000000n
    subtotal += net
    tax += (net * rate + 500000n) / 1000000n
  }
  return {
    subtotal: Number(subtotal) / 100,
    tax: Number(tax) / 100,
    total: Number(subtotal + tax) / 100,
  }
}
