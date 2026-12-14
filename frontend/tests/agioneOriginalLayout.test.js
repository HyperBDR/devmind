import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { renderOriginalWorkspace, renderOriginalScopeDialog } from '../src/components/agione-demo/original-workspace-renderers.mjs'
import { originalWorkspaceState, originalFinanceDTO, readonlyWorkspaceMarkup } from '../src/utils/agioneOriginalWorkspace.js'
import { dashboardFinance } from '../src/components/agione-demo/dashboard-finance.mjs'
import { tokenAxis, trendPlot } from '../src/components/agione-demo/core.mjs'
import { profileTrendView } from '../src/components/agione-demo/profile-charts.mjs'

test('finance distinguishes a pending retry from a final timeout', () => {
  const base = { available: true, balances: [{ unit: 'Credit', value: '1' }],
    balanceDistributions: [], periodSummaries: [], trend: [],
    refreshError: 'SOURCE_TIMEOUT' }
  assert.match(dashboardFinance({ ...base, refreshState: 'retrying' }),
    /正在等待重试/)
  assert.match(dashboardFinance({ ...base, refreshState: 'failed' }),
    /财务接口超时 · 保留上次数据/)
})

test('finance failure does not show the latest attempt as data freshness', () => {
  const html = dashboardFinance({
    available: true, refreshState: 'failed', dataStale: true,
    refreshError: 'SOURCE_HTTP_5XX',
    refreshDiagnostic: { stage: 'finance_current', httpStatus: 500 },
    latestReadAt: '2026-12-14T01:05:00Z',
    lastSuccessAt: '2026-12-14T01:05:00Z',
    refreshUpdatedAt: '2026-12-14T03:29:42Z',
    periodSummaries: [{ period: '2026-12', consumed: '20' }],
  })
  assert.match(html, /本月财务概览 · HTTP 500/)
  assert.match(html, /未更新/)
  assert.match(html, /上次完整采集：12\/14 09:05/)
  assert.doesNotMatch(html, /11:29/)
})

test('partial finance shows coverage but never labels a subtotal as total', () => {
  const data = {
    available: true, refreshState: 'partial', partial: true,
    processedCustomers: 9, coveredCustomers: 9, totalCustomers: 10,
    periodSummaries: [{ period: '2026-12', consumed: '12345' }],
    refreshDiagnostic: { stage: 'finance_current', httpStatus: 500 },
  }
  const zh = dashboardFinance(data)
  assert.match(zh, /覆盖 9 \/ 10/)
  assert.match(zh, /全量合计不展示/)
  assert.doesNotMatch(zh, /12,345|全量采集完成/)
  const english = dashboardFinance(data, { locale: 'en-US' })
  assert.match(english, /Current-month finance overview · HTTP 500/)
  assert.match(english, /Full totals are unavailable/)
})

test('balance-only refresh shows the source time and pending details', () => {
  const html = dashboardFinance({
    available: true, partial: true, balanceSnapshotOnly: true,
    refreshState: 'running',
    scopeLabel: '余额为上游快照，账期明细仍在采集',
    oldestReadAt: '2026-11-01T08:00:00Z',
    latestReadAt: '2026-11-01T08:00:00Z',
    totalCustomers: 1, balanceCustomers: 1,
    balances: [{ unit: 'Credit', value: '12' }],
    balanceDistributions: [{ unit: 'Credit', threshold: '40',
      healthyCustomers: 0, normalCustomers: 0, lowCustomers: 1,
      zeroCustomers: 0, negativeCustomers: 0, belowThresholdCustomers: 1,
      negativeTotal: '0' }],
    periodSummaries: [], trend: [],
  })
  assert.match(html, /余额快照 · 账期更新中/)
  assert.match(html, /11\/01 16:00/)
  assert.match(html, /账期摘要待采集/)
})

test('profile trend uses readable ticks and retains every day and exact values', () => {
  const plot = trendPlot([{ value: 83281000 }, { value: 10 }, { value: null }], [], 'value', true)
  assert.deepEqual(plot.ticks, [0, 25000000, 50000000, 75000000, 100000000])
  assert.equal(plot.current[0][0].value, 83281000)
  assert.equal(plot.current[0][1].value, 10)
  assert.deepEqual(tokenAxis(plot.max), { unit: 1000000, label: 'Token (M)' })
  assert.deepEqual(tokenAxis(2000), { unit: 1000, label: 'Token (K)' })
  assert.deepEqual(tokenAxis(2000000000), { unit: 1000000000, label: 'Token (B)' })
  const points = Array.from({ length: 7 }, (_, i) => ({
    bucketStart: `2026-10-${String(21 + i).padStart(2, '0')}T00:00:00+08:00`,
    bucketEndExclusive: `2026-10-${String(22 + i).padStart(2, '0')}T00:00:00+08:00`,
    requestCount: 1, totalTokensSampleCount: 1, totalTokens: i ? 10 : 83281000,
  }))
  const html = profileTrendView({ rhythm: { trend: [{ points }] } }, {
    start: points[0].bucketStart, endExclusive: points.at(-1).bucketEndExclusive,
  }, { grain: 'day' })
  for (let i = 21; i <= 27; i++) assert(html.includes(`10/${i}`))
  assert(html.includes('83,281,000 Token'))
  assert(html.includes('Token (M)'))
})

test('finance shows actual coverage without hiding gaps or missing deposits', () => {
  const html = dashboardFinance({
    available: true, totalCustomers: 1, requestedMonth: '2026-08',
    periodSummaries: [{ period: '2026-08', consumed: null, topUp: null }],
    trend: [
      { date: '2026-09-01', value: '1', topUp: '2' },
      { date: '2026-09-02', value: '0', topUp: null },
      { date: '2026-09-04', value: '3', topUp: '4' },
    ],
  })
  assert.match(html, /入账覆盖：2026-09-01、2026-09-04/)
  assert.match(html, /消耗覆盖：2026-09-01 — 2026-09-02、2026-09-04/)
  assert.match(html, /df-head-main[\s\S]*财务与额度[\s\S]*df-head-period[\s\S]*入账覆盖：[\s\S]*消耗覆盖：[\s\S]*账期覆盖[\s\S]*df-actions/)
  assert.doesNotMatch(html, /df-summary-note/)
  assert.match(html, /消耗数据未完整采集/)
})
import { finiteFinance } from '../src/utils/agioneFinancePresentation.js'
const summary={requestCount:0,successCount:0,failureCount:0,unknownCount:0,distinctCustomers:0,totalTokens:null}
const state={window:{start:'2026-10-18T00:00:00+08:00',endExclusive:'2026-10-25T00:00:00+08:00'},analysis:{rows:[],topRows:[],globalSummary:summary,summary,total:0,page:1,pageSize:20,reconciliation:{groupedRequestCount:0}},groupBy:'customerTenantId',secondary:'',metric:'requestCount',userId:'',memberOptions:[],customerOptions:[],modelOptions:[],customers:{items:[],total:0,page:1,pageSize:25},customerIds:[],filters:{modelIds:[],statuses:[],failureTypes:[]},profile:null}
test('analysis preserves original baseline details, metric p slots, table and footer',()=>{const html=renderOriginalWorkspace(originalWorkspaceState(state),'aggregate');assert.match(html,/workspace-baseline-details/);assert.match(html,/<small>请求量<\/small><strong>0<\/strong><p>/);assert.match(html,/workspace-trend-scroll/);assert.match(html,/workspace-table-footer/);assert.match(html,/data-export-analysis/)})
test('portrait uses 8011 account layout, recharge, charts, composition and member identities without a customer chooser',()=>{const p={customerTenantId:'123',name:'Organization',summary,identity:{organizationName:'Organization'},signals:{signals:[]},rhythm:{trend:[]},members:[],models:[],value:{},participation:{}};const html=renderOriginalWorkspace(originalWorkspaceState({...state,profile:p}),'portrait');for(const marker of ['profile-account-layout','profile-recharge-card','profile-financial-overview','profile-call-overview','profile-token-chart','profile-composition-card','profile-members-compact'])assert(html.includes(marker),marker);assert(!html.includes('profile-customer-toolbar'));assert(!html.includes('customerSearch'))})
test('scope preserves original checkbox columns, radios, drafts and modal footer',()=>{const html=renderOriginalScopeDialog({catalog:{customers:[],models:[]},customerIds:[],modelIds:[],result:'ALL'});for(const marker of ['scope-modal-content','scope-choice-panel','scope-option-list','scope-result-options','scope-modal-footer','scopeDraftSummary'])assert(html.includes(marker),marker);assert(!html.includes('multiple'))})
test('finance uses latest distribution and period summary DOM with readonly navigation',()=>{assert.equal(finiteFinance('12.34'),12.34);assert.equal(finiteFinance(null),null);assert.equal(finiteFinance(''),null);const value={available:true,coverageBasis:'pinned_confirmed_finance',latestObservations:false,totalCustomers:108,balanceCustomers:2,periodSummaries:[{period:'2026-10',unit:'Credit',topUp:'12.34',consumed:'1.50',consumingCustomers:1,coveredCustomers:2,topUpCustomers:1}],balanceDistributions:[{unit:'Credit',threshold:'100',healthyCustomers:1,lowCustomers:0,zeroCustomers:0,negativeCustomers:1,belowThresholdCustomers:1,negativeTotal:'3.50'}],balances:[{value:'12.34',unit:'Credit'}],cycles:[],trend:[]};const html=readonlyWorkspaceMarkup(dashboardFinance(originalFinanceDTO(value)),{finance:value});for(const marker of ['df-balance-section','df-period-section','df-balance-bar','df-summary-grid','查看客户账户','分析客户消耗'])assert(html.includes(marker),marker);assert(html.includes('12.34'));assert(html.includes('不代表最新独立账本全量'));assert.doesNotMatch(html,/更新全部财务/);assert.match(html,/data-view="portrait"/);assert.match(html,/data-view="aggregate"/)})
test('render adapter imports no application bootstrap and contains no collection or transport code',()=>{const code=readFileSync(new URL('../src/components/agione-demo/original-workspace-renderers.mjs',import.meta.url),'utf8');assert(!/import[^\n]+['"]\.\/app\.mjs/.test(code));assert(!/\bfetch\(|localStorage|setInterval\(|async function/.test(code))})

test('caller drawer separates caller and tenant IDs and keeps missing names explicit', () => {
  const input = originalWorkspaceState(state)
  input.catalog.customers = [{ id: '123456789012345678', label: '示例客户' }]
  const options = { drawer: true, body: { window: state.window, groupKey: { userId: '123456789012345678:987654321098765432' } }, groupLabel: '123456789012345678:987654321098765432' }
  const html = renderOriginalWorkspace(input, 'groupHeader', options)
  assert(!html.includes('<h3>123456789012345678:987654321098765432</h3>'))
  assert.match(html, /调用用户 ID/)
  assert.match(html, /所属客户/)
  assert.match(html, /示例客户/)
  assert.match(html, /data-copy-id="987654321098765432"/)
  assert.match(html, /data-copy-id="123456789012345678"/)
  const english = renderOriginalWorkspace(input, 'groupHeader', { ...options, locale: 'en' })
  assert.match(english, /API user ID/)
  assert.match(english, /示例客户/)
  assert.match(english, />Copy<\/button>/)
  input.catalog.customers = []
  assert.match(renderOriginalWorkspace(input, 'groupHeader', options), /所属客户<\/span><strong>123456789012345678<\/strong>/)
  assert.match(renderOriginalWorkspace(input, 'groupHeader', { ...options, groupLabel: '张三' }), /<h3>张三<\/h3>/)
  const project = { ...options, body: { ...options.body, groupKey: { userId: '123456789012345678:PROJECT:project-1' } } }
  assert.match(renderOriginalWorkspace(input, 'groupHeader', project), /项目 ID/)
})

test('profile callers show a useful name or caller type instead of a composite identifier', () => {
  const caller = '123456789012345678:987654321098765432'
  const profile = { customerTenantId: '123456789012345678', name: '客户', summary, identity: {}, signals: { signals: [] }, rhythm: { trend: [] }, models: [], value: {}, participation: {}, members: [{ label: caller, groupKey: { userId: caller }, metrics: { requestCount: 2 } }, { label: 'Alice', groupKey: { userId: '123456789012345678:alice' }, metrics: { requestCount: 1 } }] }
  for (const locale of ['zh-CN', 'en']) {
    const html = renderOriginalWorkspace(originalWorkspaceState({ ...state, profile }), 'portrait', { locale })
    assert(!html.includes(`<b>${caller}</b>`))
    assert.match(html, /987654321098765432/)
    assert.match(html, /Alice/)
  }
})

test('saved filters use the shared accessible listbox styling', () => {
  const page = readFileSync(new URL('../src/pages/AgioneOps.vue', import.meta.url), 'utf8')
  assert.match(page, /<Listbox\b/)
  assert.match(page, /<ListboxButton[^>]*ui-select-trigger/)
  assert.match(page, /<ListboxOptions[^>]*ui-select-menu/)
  assert.match(page, /<ListboxOption[\s\S]*savedFilters/)
  assert.match(page, /@update:model-value="selectSavedFilter"/)
  assert.doesNotMatch(page, /<select v-model="selectedSavedFilter"/)
})


test('finance combines matching coverage dates', () => {
  const html = dashboardFinance({available:true, totalCustomers:1, requestedMonth:'2026-10', periodSummaries:[{period:'2026-10', topUp:'1', consumed:'2', coveredCustomers:1}], trend:[{date:'2026-10-01', value:'2', topUp:'1'}]})
  assert.match(html, /入账 \/ 消耗覆盖：2026-10-01/)
  assert.doesNotMatch(html, /有入账记录 — 位客户/)
})


test('drawer uses verified caller and customer names for multidimensional groups', () => {
  const input = originalWorkspaceState(state)
  const html = renderOriginalWorkspace(input, 'groupHeader', { drawer:true, body:{window:state.window,groupKey:{userId:'123:456',modelId:'789'}}, groupLabel:'客户 / Onepro', callerName:'provider_onepro', customerName:'客户名称' })
  assert.match(html, /<h3>provider_onepro<\/h3>/)
  assert.match(html, /所属客户<\/span><strong>客户名称<\/strong>/)
  assert.match(html, /调用用户 ID<\/span><strong>456<\/strong>/)
  assert.match(html, /租户 ID<\/span><strong>123<\/strong>/)
  const english = renderOriginalWorkspace(input, 'groupHeader', {locale:'en', drawer:true, body:{window:state.window,groupKey:{userId:'123:456'}}, callerName:'客户', customerName:'模型'})
  assert.match(english, /<h3>客户<\/h3>/)
  assert.match(english, /<strong>模型<\/strong>/)
})


test('focus defaults to hourly distribution and preserves trend switching', () => {
  const hourlyDistribution = { dayCount: 2, points: Array.from({ length: 24 }, (_, hour) => ({ hour, requestCount: hour === 10 ? 4 : 0, activeCustomers: hour === 10 ? 2 : 0 })) }
  const dashboard = { summary, customers: [], comparison: { state: 'UNAVAILABLE' }, models: [], hourlyDistribution }
  const base = originalWorkspaceState({ ...state, dashboard })
  const hourly = renderOriginalWorkspace(base, 'focus', { locale: 'en' })
  assert.match(hourly, /Usage analysis/)
  assert.match(hourly, /Requests by hour, Shanghai time/)
  assert.match(hourly, /Requests: 4/)
  assert.match(hourly, /10:00—11:00: 4 requests/)
  const html = renderOriginalWorkspace(base, 'focus')
  assert.match(html, /data-chart-view="hourly" aria-pressed="true"/)
  assert.match(html, /10:00—11:00：4 次调用/)
  assert.match(html, /已采集数据 · 非实时/)
  const avg = renderOriginalWorkspace({ ...base, hourMode: 'average' }, 'focus')
  assert.match(avg, /10:00—11:00：2 次调用/)
  const customers = renderOriginalWorkspace({ ...base, hourMetric: 'customers' }, 'focus')
  assert.match(customers, /10:00—11:00：2 位客户/)
  const trend = renderOriginalWorkspace({ ...base, chartView: 'trend' }, 'focus')
  assert.match(trend, /data-chart-view="trend" aria-pressed="true"/)
  assert.doesNotMatch(trend, /class="hour-plot"/)
  assert.match(html, /class="hour-yaxis"/)
  assert.doesNotMatch(trend, /末尾24小时|data-trend-grain/)
})

test('English usage charts translate every control and accessible label', () => {
  const points = Array.from({ length: 24 }, (_, hour) => ({
    hour, requestCount: hour === 10 || hour === 11 ? 4 : 0,
    activeCustomers: hour === 10 ? 2 : 0
  }))
  const trend = [{ seriesKey: 'ALL', label: '全部', points: [{ bucketStart: '2026-10-20T00:00:00+08:00', bucketEndExclusive: '2026-10-21T00:00:00+08:00', requestCount: 4 }] }]
  const dashboard = { summary, customers: [], comparison: { state: 'UNAVAILABLE' }, models: [], trend, hourlyDistribution: { dayCount: 2, points } }
  const base = originalWorkspaceState({ ...state, dashboard })
  for (const options of [{}, { hourMode: 'average' }, { hourMetric: 'customers' }, { chartView: 'trend' }, { dashboard: { ...dashboard, hourlyDistribution: null } }, { dashboard: { ...dashboard, hourlyDistribution: { dayCount: 2, points: points.map(p => ({ ...p, requestCount: 0 })) } } }]) {
    const html = renderOriginalWorkspace({ ...base, ...options }, 'focus', { locale: 'en' })
    const panel = html.match(/<section class="panel dashboard-trend"[\s\S]*?<\/section>/)?.[0]
    assert.ok(panel)
    assert.doesNotMatch(panel, /[\u3400-\u9fff]/, JSON.stringify(options))
  }
})
