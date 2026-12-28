type ColumnScope = 'quote' | 'invoice'

const STORAGE_PREFIX = 'quote-desk.visible-columns.v1'

function storageKey(scope: ColumnScope): string {
  if (scope === 'quote') return 'quote-desk.visible-columns.v2.quote'
  return `${STORAGE_PREFIX}.${scope}`
}

export function loadVisibleColumns<T extends string>(
  scope: ColumnScope,
  availableColumns: readonly T[],
  defaultColumns: readonly T[],
): T[] {
  if (typeof window === 'undefined') return [...defaultColumns]
  try {
    const current = window.localStorage.getItem(storageKey(scope))
    const legacy = scope === 'quote' && current === null
    const raw = legacy
      ? window.localStorage.getItem(`${STORAGE_PREFIX}.quote`)
      : current
    const value = JSON.parse(raw || 'null')
    if (!Array.isArray(value)) return [...defaultColumns]
    if (legacy && value.includes('quoteNo')) value.push('approval')
    const available = new Set<string>(availableColumns)
    const columns = Array.from(
      new Set(value.filter((key): key is T => available.has(key))),
    )
    return columns.length || value.length === 0
      ? columns
      : [...defaultColumns]
  } catch {
    return [...defaultColumns]
  }
}

export function saveVisibleColumns(
  scope: ColumnScope,
  columns: readonly string[],
): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(storageKey(scope), JSON.stringify(columns))
}
