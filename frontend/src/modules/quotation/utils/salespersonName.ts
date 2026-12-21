const ENGLISH_NAME = /^[A-Za-z][A-Za-z.'’\s-]*$/
const CONTACT_LIMIT = 120

export type SalespersonOption = {
  value: string
  label: string
}

export function formatSalespersonName(value?: string | null): string {
  const name = value?.trim() || ''
  if (!ENGLISH_NAME.test(name)) return name
  return name.replace(/\./g, ' ').trim().replace(/\s+/g, ' ')
    .replace(/[A-Za-z]+/g, (word) => word[0].toUpperCase() + word.slice(1).toLowerCase())
}

export function quotationSaverName(value?: string | null): string {
  return [...formatSalespersonName(value)].slice(0, CONTACT_LIMIT).join('')
}

export function salespersonOptionsForSelection(
  options: SalespersonOption[],
  selected: string,
  savedFilterLabel: string,
): SalespersonOption[] {
  if (!selected || selected === 'ALL' || options.some(({ value }) => value === selected)) {
    return options
  }
  const label = /^(account|legacy):/.test(selected)
    ? savedFilterLabel
    : formatSalespersonName(selected)
  return [{ value: selected, label }, ...options]
}
