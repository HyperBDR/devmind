import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'

const source = readFileSync(
  new URL('../src/modules/quotation/components/QuotationList.vue', import.meta.url),
  'utf8',
)

test('quotation filters render as a compact toolbar with a date-range group', () => {
  assert.match(source, /const hasActiveFilters = computed/)
  assert.match(source, /:aria-label="t\('quotation\.pages\.list\.filterAriaLabel'\)"/)
  assert.match(source, /data-filter-toolbar/)
  assert.match(source, /data-filter-date-range/)
  assert.match(source, /initialCreatedFrom/)
  assert.match(source, /initialCreatedTo/)
  assert.match(source, /ref\(props\.initialCreatedFrom \|\| ''\)/)
  assert.match(source, /ref\(props\.initialCreatedTo \|\| ''\)/)
  assert.match(source, /props\.initialCreatedFrom/)
  assert.match(source, /props\.initialCreatedTo/)
  assert.match(source, /suppressFilterWatch = true/)
  assert.match(source, /hasActiveFilters\s*\?/)
  assert.doesNotMatch(source, /grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-12/)
  assert.match(source, /selectedSalesperson/)
  assert.doesNotMatch(source, /selectedStatus/)
  assert.match(source, /salespersonFilterOptions/)
  assert.match(source, /salespersonLabel/)
  assert.doesNotMatch(source, /matchesSalesperson/)
  assert.doesNotMatch(source, /overflow-hidden rounded-lg bg-white shadow-xs ring-1 ring-dm-border-light sm:grid-cols-2/)
  assert.match(source, /grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2/)
  assert.match(source, /xl:grid-cols-\[minmax\(0,1\.2fr\)_repeat\(4,minmax\(0,\.65fr\)\)_minmax\(0,1\.3fr\)\]/)
  assert.doesNotMatch(source, /2xl:grid-cols-/)
  assert.doesNotMatch(source, /data-feishu-sync-button/)
  assert.doesNotMatch(source, /syncFeishuArchiveFolder/)
  assert.doesNotMatch(source, /getFeishuSyncJob/)
  assert.doesNotMatch(source, /syncingFeishu/)
  assert.doesNotMatch(source, /uploadAccessRequired/)
})

test('quotation list supports currency filtering and visible column selection', () => {
  assert.match(source, /selectedCurrency/)
  assert.match(source, /currencyFilterOptions/)
  assert.match(source, /data-currency-filter/)
  assert.match(source, /data-column-picker/)
  assert.match(source, /Visible columns|visibleColumns/)
  assert.match(source, /tableCurrency/)
  assert.match(source, /tableUsesHorizontalScroll/)
  assert.match(source, /tableUsesHorizontalScroll \? 'overflow-x-auto' : 'overflow-hidden'/)
  assert.match(source, /tableColumnWidth\(column\.key\)/)
  assert.match(source, /border-t border-slate-100 pt-2/)
})
