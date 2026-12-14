export function formatEnteredDecimal(value: string, grouped = true): string {
  if (!grouped) return value
  const [whole, fraction] = value.split('.')
  const digits = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return fraction === undefined ? digits : `${digits}.${fraction}`
}

export function validEnteredDecimal(value: string | number): boolean {
  const raw = String(value).trim()
  return raw === '' || /^(?:\d+(?:\.\d{0,4})?|\.\d{1,4})$/.test(raw)
}
