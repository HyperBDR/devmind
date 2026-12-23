import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'

const dashboardSource = readFileSync(
  new URL('../src/modules/quotation/components/Dashboard.vue', import.meta.url),
  'utf8'
)
const quotationAppSource = readFileSync(
  new URL('../src/modules/quotation/App.vue', import.meta.url),
  'utf8'
)
const enLocale = readFileSync(
  new URL('../src/modules/quotation/locales/en.json', import.meta.url),
  'utf8'
)

test('dashboard pie chart shows quote-level breakdown with native English copy', () => {
  assert.match(dashboardSource, /quoteBreakdownData/)
  assert.match(dashboardSource, /quoteBreakdownChartRows/)
  assert.match(dashboardSource, /quoteNo/)
  assert.match(
    dashboardSource,
    /label: `\$\{quote\.quoteNo\} · \$\{amountLabel\}`/
  )
  assert.match(
    dashboardSource,
    /labels: quoteBreakdownChartRows\.value\.map\(\(row\) => row\.label\)/
  )
  assert.match(dashboardSource, /<Pie/)
  assert.doesNotMatch(dashboardSource, /cutout:/)
  assert.match(dashboardSource, /quotePieLeaderLabelPlugin/)
  assert.doesNotMatch(dashboardSource, /setChartMode/)
  assert.doesNotMatch(dashboardSource, /chartAmountToggleProductLine/)
  assert.doesNotMatch(dashboardSource, /chartAmountToggleStatus/)

  assert.match(enLocale, /"chartAmountTitle": "Quote Breakdown"/)
  assert.match(
    enLocale,
    /"chartAmountSubtitle": "Slices reflect each quote amount; small-value quotes are hidden\."/
  )
  assert.doesNotMatch(enLocale, /chartAmountMixedCurrency/)
  assert.doesNotMatch(enLocale, /chartAmountTotalLabel/)
  assert.doesNotMatch(enLocale, /ranked list shows value and share/)
  assert.doesNotMatch(enLocale, /Leader lines show quote no\. and total/)
})

test('dashboard hides year-over-year change when either period has no value', () => {
  assert.match(
    dashboardSource,
    /if \(!current \|\| !previous\) return null/,
  )
})

test('dashboard mirrors the invoice two-column desktop layout', () => {
  assert.match(
    dashboardSource,
    /id="dashboard-quotation-overview"[^>]*md:grid-cols-2 xl:grid-cols-4/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-charts"[\s\S]*class="grid min-w-0 max-w-full grid-cols-1 items-stretch gap-6 xl:grid-cols-2"/
  )
  assert.match(dashboardSource, /dashboard-charts[\s\S]{0,180}xl:grid-cols-2/)
  assert.match(
    dashboardSource,
    /id="chart-quote-amount"[\s\S]{0,120}class="dm-card flex h-full min-w-0 max-w-full flex-col p-5"/
  )
  assert.doesNotMatch(dashboardSource, /chartAmountSummaryLabel/)
  assert.doesNotMatch(dashboardSource, /quoteBreakdownSummaryRows/)
  assert.match(
    dashboardSource,
    /class="relative flex min-h-\[16rem\] min-w-0 max-w-full flex-1 items-center justify-center/
  )
  assert.doesNotMatch(dashboardSource, /id="dashboard-recent-grid"/)
  assert.match(
    dashboardSource,
    /class="dm-card flex h-full min-w-0 max-w-full flex-col justify-between p-5"/
  )
  assert.match(dashboardSource, /<Line/)
  assert.match(dashboardSource, /:data="trendLineData"/)
  assert.doesNotMatch(dashboardSource, /<VueChart/)
  assert.doesNotMatch(enLocale, /chartAmountSummaryLabel/)
  assert.doesNotMatch(enLocale, /chartAmountQuoteCount/)
})

test('dashboard width chain shrinks after moving between displays', () => {
  assert.match(
    quotationAppSource,
    /id="main-content-pane"[\s\S]{0,100}class="flex min-w-0 w-0 flex-1 flex-col overflow-hidden"/
  )
  assert.match(
    quotationAppSource,
    /id="app-scroll-stage"[\s\S]{0,120}class="min-w-0 w-full flex-1 overflow-x-hidden overflow-y-auto/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-root"[\s\S]{0,100}class="mx-auto w-full min-w-0 space-y-4 overflow-x-hidden"/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-quotation-overview"[\s\S]{0,100}class="grid min-w-0/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-month-summary"[\s\S]{0,100}min-w-0/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-recent-overview"[\s\S]{0,100}min-w-0/
  )
})

test('dashboard quote breakdown uses one centered server-filtered pie', () => {
  assert.match(
    dashboardSource,
    /const quoteBreakdownData = computed\(\(\) =>\s*\(analytics\.value\?\.amountBreakdown/
  )
  assert.match(
    dashboardSource,
    /getDashboardAnalytics\(currency, dateFrom, dateTo\)/
  )
  assert.match(dashboardSource, /@click="loadDashboardAnalytics"/)
  assert.doesNotMatch(dashboardSource, /loadCurrencyDashboard/)
  assert.match(dashboardSource, /getDashboardSummary\(/)
  assert.match(dashboardSource, /getDashboardOverview\(/)
  assert.doesNotMatch(
    dashboardSource,
    /getDashboardSummary\(currency/
  )
  assert.match(dashboardSource, /selectedDashboardCurrency/)
  assert.match(dashboardSource, /quote\.currency/)
  assert.match(dashboardSource, /v-if="analyticsLoading"/)
  assert.match(dashboardSource, /:key=/)
  assert.match(
    dashboardSource,
    /analytics\?\.currency \|\| dashboardCurrency/
  )
  assert.doesNotMatch(
    dashboardSource,
    /getDashboardAnalytics\(currency, period\)/
  )
  assert.match(
    dashboardSource,
    /watch\(dashboardCurrency, \(\) => \{\s*void loadDashboardOverview\(\)/
  )
  assert.match(
    dashboardSource,
    /id="dashboard-overview-header"[\s\S]*test-id="dashboard-currency"[\s\S]*id="chart-quote-amount"/
  )
  assert.doesNotMatch(
    dashboardSource,
    /id="chart-quote-amount"[\s\S]*test-id="dashboard-currency"/
  )
  assert.doesNotMatch(dashboardSource, /const chartQuotes/)
  assert.doesNotMatch(dashboardSource, /selectedBreakdownCurrency/)
  assert.doesNotMatch(dashboardSource, /quoteBreakdownCurrencies/)
  assert.doesNotMatch(
    dashboardSource,
    /v-for="currency in quoteBreakdownCurrencies"/
  )
  assert.doesNotMatch(dashboardSource, /chartAmountCurrencyToggleAria/)
  assert.match(dashboardSource, /id="quote-breakdown-layout"/)
  assert.match(
    dashboardSource,
    /class="flex w-full min-w-0 items-center justify-center"/
  )
  assert.match(dashboardSource, /min-h-\[16rem\]/)
  assert.match(dashboardSource, /min-h-\[320px\] w-full min-w-0 max-w-full/)
  assert.match(dashboardSource, /relative h-80/)
  assert.match(dashboardSource, /w-\[min\(100%,700px\)\]/)
  assert.match(dashboardSource, /radius: '92%'/)
  assert.doesNotMatch(dashboardSource, /quote-breakdown-scroll/)
  assert.doesNotMatch(dashboardSource, /v-for="row in quoteBreakdownRows"/)
  assert.doesNotMatch(dashboardSource, /quoteBreakdownSingleCurrency/)
  assert.doesNotMatch(dashboardSource, /hasMixedQuoteBreakdownCurrencies/)
  assert.doesNotMatch(dashboardSource, /chartAmountMixedCurrencyLabel/)
  assert.doesNotMatch(dashboardSource, /chartAmountMixedCurrencyValue/)
  assert.doesNotMatch(dashboardSource, /formatCompactChartAmount/)
  assert.doesNotMatch(
    dashboardSource,
    /absolute inset-0 flex flex-col items-center justify-center text-center/
  )
  assert.doesNotMatch(dashboardSource, /chartAmountRankingTitle/)
  assert.doesNotMatch(dashboardSource, /chartAmountTotalLabel/)
  assert.doesNotMatch(dashboardSource, /quoteBreakdownRemainingCount/)
  assert.doesNotMatch(dashboardSource, /chartAmountMoreQuotes/)
  assert.doesNotMatch(
    dashboardSource,
    /\.slice\(0, QUOTE_BREAKDOWN_RANK_LIMIT\)/
  )
})

test('dashboard pie labels use balanced reference-style leader lines', () => {
  assert.match(dashboardSource, /arrangePieLineLabels/)
  assert.match(
    dashboardSource,
    /entries\.filter\(\(entry\) => entry\.side === -1\)/
  )
  assert.match(
    dashboardSource,
    /entries\.filter\(\(entry\) => entry\.side === 1\)/
  )
  assert.match(dashboardSource, /quoteBreakdownRotation/)
  assert.match(dashboardSource, /rotation: quoteBreakdownRotation\.value/)
  assert.doesNotMatch(dashboardSource, /ctx\.lineTo\(bendX, entry\.anchorY\)/)
  assert.match(dashboardSource, /ctx\.lineTo\(bendX, entry\.labelY\)/)
  assert.match(dashboardSource, /lineEndX = bendX \+ entry\.side \* 44/)
  assert.match(dashboardSource, /ctx\.lineTo\(lineEndX, entry\.labelY\)/)
  assert.match(dashboardSource, /ctx\.strokeStyle = row\.color/)
  assert.match(dashboardSource, /600 12px ui-monospace/)
  assert.match(dashboardSource, /11px ui-sans-serif/)
  assert.doesNotMatch(dashboardSource, /ctx\.arc\(entry\.anchorX/)
  assert.match(dashboardSource, /ctx\.fillText\(\s*row\.amountLabel,/)
  assert.doesNotMatch(dashboardSource, /formatShare/)
  assert.doesNotMatch(dashboardSource, /chartAmountPieTooltip/)
  assert.match(dashboardSource, /:plugins="\[quotePieLeaderLabelPlugin\]"/)
})

test('dashboard reveals the full quote after clicking a pie slice', () => {
  assert.match(dashboardSource, /selectedQuoteBreakdownIndex/)
  assert.match(
    dashboardSource,
    /onClick:\s*\(_event, elements, chart\) =>/
  )
  assert.match(
    dashboardSource,
    /selectedQuoteBreakdownIndex\.value = elements\[0\]\?\.index \?\? null/
  )
  assert.match(dashboardSource, /selectedQuoteBreakdownRow/)
  assert.match(dashboardSource, /quote-breakdown-selected-card/)
  assert.match(
    dashboardSource,
    /v-if="selectedQuoteBreakdownRow"[\s\S]*selectedQuoteBreakdownRow\.quoteNo/
  )
  assert.match(dashboardSource, /@click="selectedQuoteBreakdownIndex = null"/)
})

test('dashboard month card shows count delta against previous month', () => {
  assert.match(dashboardSource, /monthQuoteDeltaLabel/)
  assert.match(dashboardSource, /monthQuoteDeltaClass/)
  assert.match(dashboardSource, /previousMonthQuoteCount/)
  assert.match(dashboardSource, /monthQuoteDelta/)
  assert.match(dashboardSource, /previousPeriodCount/)
  assert.match(dashboardSource, /min-h-4 text-xs text-dm-text-tertiary/)
  assert.match(dashboardSource, /<span v-if="summaryLoading">—<\/span>/)
  assert.match(
    dashboardSource,
    /const monthQuoteCount = summary\.value\.monthQuoteCount \|\| 0\s*\n\s*if \(monthQuoteCount === 0\) return null/
  )
  assert.doesNotMatch(dashboardSource, /monthQuoteAmountLabel/)
  assert.doesNotMatch(
    dashboardSource,
    /quotation\.pages\.dashboard\.monthQuoteAmount/
  )
  assert.match(enLocale, /"rangeQuoteDelta": "vs previous period"/)
  assert.match(
    enLocale,
    /"previousPeriodCount": "Previous period: \{count\} quotes"/
  )
})

test('dashboard recent overview uses stable update metadata without status', () => {
  assert.match(dashboardSource, /id="dashboard-recent-overview"/)
  assert.match(
    dashboardSource,
    /grid-cols-\[7\.5rem_minmax\(0,1fr\)_6\.5rem_6\.5rem_1rem\]/
  )
  assert.match(dashboardSource, /formatRecentQuoteTime/)
  assert.match(dashboardSource, /formatRecentQuoteTime\(quote\.updatedAt\)/)
  assert.match(dashboardSource, /overviewRecentQuotes/)
  assert.doesNotMatch(
    dashboardSource,
    /dashboard-recent-overview[\s\S]{0,3000}StatusBadge/
  )
})
