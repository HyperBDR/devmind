// Canonicalize mathematically integral quantities without rounding fractions.
export function isPositiveIntegerQuantity(value: string | number): boolean {
  const text = String(value)
  return /^\d+(?:\.0+)?$/.test(text) && /[1-9]/.test(text)
}

export function quantityInputText(value: string | number): string {
  const text = String(value)
  return isPositiveIntegerQuantity(text)
    ? text.replace(/^0+(?=\d)/, '').replace(/\.0+$/, '')
    : text
}
