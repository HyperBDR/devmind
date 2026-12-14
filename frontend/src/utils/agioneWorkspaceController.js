const VIEWS = new Set(['focus', 'aggregate', 'portrait'])
const ACTIVE_FINANCE = new Set(['queued', 'running', 'retrying'])
const FINANCE_POLL_MS = 5000
const FINANCE_TIMEOUT_MS = 20 * 60 * 1000
const empty = () => ({
  view: 'focus',
  connectionId: '',
  dataVersion: '',
  isLive: false,
  requestId: '',
  progressive: false,
  authorizationScope: '',
  snapshotScope: '',
  provenance: null,
  window: null,
  cachedWindow: null,
  overview: null,
  customerIds: [],
  filters: { modelIds: [], statuses: [], failureTypes: [] },
  loading: false,
  refreshing: false,
  stale: false,
  error: '',
  analysis: null,
  trend: null,
  customers: null,
  profile: null,
  selectedCustomerId: '',
  memberOptions: [],
  customerOptions: [],
  directory: null, directoryLoading: false, directoryError: '',
  modelOptions: [],
  finance: null,
  dashboard: null,
  capabilities: {},
  coverage: null,
  forceSelected: false,
  drawer: null,
  drawerLoading: false,
  drawerError: '',
  evidence: null,
  groupBy: 'customerTenantId',
  secondary: '',
  metric: 'requestCount',
  userId: '',
  analysisPage: 1,
  customerPage: 1,
  search: '',
  signal: ''
})
const unwrap = (response) => response?.data?.data
const denied = (error) => [401, 403, 404].includes(error?.response?.status) ||
  error?.response?.data?.data?.errorCode === 'SNAPSHOT_EPOCH_CHANGED'
const failure = (error) => {
  const payload = error?.response?.data?.data
  const code = payload?.errorCode ||
    (error?.response?.status === 409 &&
      payload?.detail === 'SNAPSHOT_DIRECTORY_CHANGED' ? payload.detail : '')
  const messages = {
    WINDOW_NOT_CACHED: '所选日期未采集，不会自动补采。',
    DEMO_WINDOW_OUTSIDE_SNAPSHOT: '所选日期超出已缓存范围。',
    DATA_VERSION_EXPIRED: '指定快照已不可用，请显式刷新连接。',
    DEMO_SOURCE_CHANGED: '原 Demo 来源身份已变化，需要重新核验。',
    SOURCE_TIMEOUT: '上游读取超时，请稍后重试。',
    SOURCE_UNREACHABLE: '暂时无法连接上游，请稍后重试。',
    QUERY_IN_PROGRESS: '查询繁忙，请稍后重试。'
  }
  if (typeof code === 'string' && /^[A-Z_0-9]{1,100}$/.test(code))
    return `${messages[code] || '当前页面读取失败，请重试。'} (${code})`
  return error?.message === '快照版本发生变化，请刷新后重试'
    ? error.message
    : '当前接口读取失败，请检查连接配置和读取权限。'
}

export function viewFromHash(hash = '') {
  const view = hash.replace(/^#/, '')
  return VIEWS.has(view) ? view : 'focus'
}

const sameWindow = (left, right) => left === right || (
  !!left && !!right &&
  Date.parse(left.start) === Date.parse(right.start) &&
  Date.parse(left.endExclusive) === Date.parse(right.endExclusive) &&
  left.timezone === right.timezone
)

function mergeComparison(dashboard, data) {
  const comparison = data.comparison
  if (comparison.state !== 'READY') return { ...dashboard, comparison }
  const customers = (dashboard.customers || []).map((row) => {
    const prior = data.customers?.[row.customerTenantId]
    if (!prior) return row
    const count = prior.summary.requestCount
    const current = row.summary.requestCount
    const inactivity = row.inactivity?.state === 'READY'
      ? { ...row.inactivity, limitedSample: current + count < 3 }
      : prior.inactivity || row.inactivity
    return {
      ...row, inactivity, previous: prior.summary,
      comparisonState: count ? 'READY' : 'NO_BASELINE',
      comparisonReason: count ? null : '此客户前期无调用记录，无法计算变化比例',
      changePercent: count ? 100 * (current - count) / count : null
    }
  })
  const byId = new Map(customers.map(row => [row.customerTenantId, row]))
  const lookup = row => byId.get(row.customerTenantId) || row
  const lists = Object.fromEntries(
    ['blocked', 'worklist', 'affectedCustomers'].filter(
      name => Array.isArray(dashboard[name])
    ).map(name => [name, dashboard[name].map(lookup)])
  )
  return {
    ...dashboard, ...lists, comparison, customers,
    lead: dashboard.lead && lookup(dashboard.lead),
    inactivityState: customers.every(row => row.inactivity?.state === 'READY')
      ? 'READY' : 'PARTIAL'
  }
}

export async function requestPreviousComparison(workspace, controller) {
  const before = workspace.snapshot()
  const selection = controller.snapshot()
  const context = JSON.stringify([
    before.view, before.connectionId, before.filters, before.customerIds,
    selection.startDate, selection.endDate
  ])
  const unchanged = () => {
    const view = workspace.snapshot()
    const current = controller.snapshot()
    return sameWindow(view.window, before.window) && JSON.stringify([
      view.view, view.connectionId, view.filters, view.customerIds,
      current.startDate, current.endDate
    ]) === context
  }
  if (before.view !== 'focus' || !before.window || selection.syncing) return
  await controller.refresh()
  if (!unchanged() || controller.snapshot().error ||
      controller.snapshot().syncing) return
  if (controller.snapshot().windowMissing) return 'current_required'
  if (workspace.snapshot().progressive) await workspace.waitForComparison()
  else await workspace.reload()
  const after = workspace.snapshot()
  if (!unchanged() || after.error || controller.snapshot().syncing) return
  if (after.coverage?.partial) return 'current_required'
  if (after.dashboard?.comparison?.state !== 'READY')
    await controller.syncPrevious(after.window)
}

export function createAgioneWorkspaceController(api, onChange = () => {}) {
  let state = empty(),
    session = '',
    epoch = 0,
    request = 0,
    detail = 0,
    directoryRevision = 0,
    disposed = false
  const pageCache = new Map()
  const profileCache = new Map()
  const optionsCache = new Map()
  const inFlight = new Map()
  let authEpoch = 0
  let activeLoad = null
  let financeTimer = null
  let financeAbort = null
  let financeRevision = 0
  let comparisonLoad = null
  let financeVisible = true
  let attachedFrame = null
  let deniedFrame = null
  const canonical = (value) => JSON.stringify(value, (_, item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item
    return Object.fromEntries(Object.entries(item).sort(([a], [b]) =>
      a.localeCompare(b)))
  })
  const cancelled = (error) => error?.name === 'AbortError' ||
    error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED'
  const domain = () => canonical([session, authEpoch, state.connectionId])
  function cancelFinancePoll() {
    clearTimeout(financeTimer)
    financeTimer = null
    financeAbort?.abort()
    financeAbort = null
  }
  function clearWork(keepPages = false) {
    cancelFinancePoll()
    financeRevision++
    comparisonLoad = null
    if (!keepPages) pageCache.clear()
    profileCache.clear()
    optionsCache.clear()
    activeLoad = null
    for (const entry of inFlight.values()) entry.controller?.abort()
    inFlight.clear()
  }
  const pageFields = [
    'analysis', 'trend', 'customers', 'profile', 'dashboard', 'overview',
      'finance', 'capabilities', 'coverage', 'selectedCustomerId', 'snapshotScope'
  ]
  function pageKey() {
    const payload = state.view === 'aggregate'
      ? [state.groupBy, state.secondary, state.metric, state.userId,
        state.analysisPage]
      : state.view === 'portrait'
        ? [state.customerPage, state.search, state.signal,
          state.forceSelected ? state.selectedCustomerId : ''] : {}
    return canonical([domain(), state.dataVersion, state.requestId,
      state.isLive, state.window, state.customerIds, state.filters, state.view,
      payload])
  }
  function profileKey(customerId) {
    return canonical([
      domain(), state.connectionId, state.dataVersion, state.requestId,
      state.isLive, state.window, state.customerIds, state.filters,
      customerId
    ])
  }
  function rememberProfile(key, value) {
    profileCache.delete(key)
    profileCache.set(key, value)
    while (profileCache.size > 48)
      profileCache.delete(profileCache.keys().next().value)
  }
  function remember(key, generation, seq) {
    if (!valid(generation, seq)) return
    const page = Object.fromEntries(pageFields.map((key) => [key, state[key]]))
    pageCache.delete(key)
    pageCache.set(key, page)
    while (pageCache.size > 24) pageCache.delete(pageCache.keys().next().value)
  }
  const dashboardTrend = (data = {}) => ({
    summary: data.summary || {},
    globalSummary: data.globalSummary || data.summary || {},
    series: data.trend || [],
    previousSeries: data.previousTrend || null,
    comparisonReason: data.comparison?.reason || '前期尚未读取',
    comparisonBasis: data.comparison?.basis || 'CURRENT_WINDOW'
  })
  const publish = (patch) => {
    state = { ...state, ...patch, contextKey: `${epoch}:${request}` }
    if (!disposed) onChange(state)
  }
  const valid = (generation, seq) =>
    !disposed && !!session && epoch === generation && request === seq
  const body = (operation, payload = {}, extra = {}) => ({
    operation,
    ...(!state.isLive ? { dataVersion: state.dataVersion } : {}),
    ...(state.window ? { window: state.window } : {}),
    ...(state.customerIds.length ? { customerIds: state.customerIds } : {}),
    filters: state.filters,
    payload,
    ...extra
  })
  function call(operation, payload = {}, extra = {}) {
    const live = state.isLive
    const version = state.dataVersion
    const connectionId = state.connectionId
    const authorizationDomain = domain()
    const generation = epoch
    const query = operation === 'finance'
      ? { operation, ...(!live ? { dataVersion: version } : {}),
          ...(state.window ? { window: state.window } : {}), payload }
      : body(operation, payload, extra)
    const key = canonical([authorizationDomain, generation, state.view,
      state.requestId, live, query, operation === 'finance' ? financeRevision : 0])
    if (inFlight.has(key)) {
      const pending = inFlight.get(key)
      pending.seq = request
      return pending.promise
    }
    const controller = typeof AbortController === 'function'
      ? new AbortController() : null
    const entry = { controller, promise: null, seq: request }
    entry.promise = (async () => {
      try {
        const response = unwrap(await (live ? api.liveQuery : api.snapshotQuery)(
          connectionId, query, controller ? { signal: controller.signal } : {}
        ))
        if (!response || response.operation !== operation)
          throw new Error('接口响应不符合当前操作')
        if (live) {
          if (response.provenance?.mode !== 'live' ||
              response.capabilities?.directUpstream !== true)
            throw new Error('原生直连接口返回了非实时数据')
        } else if (response.dataVersion !== version) {
          throw new Error('快照版本发生变化，请刷新后重试')
        }
        return response
      } catch (error) {
        if (!cancelled(error) && authorizationDomain === domain() && !disposed)
          authorizationFailure(error)
        throw error
      } finally {
        if (inFlight.get(key) === entry) inFlight.delete(key)
      }
    })()
    inFlight.set(key, entry)
    while (inFlight.size > 48) {
      const oldest = inFlight.keys().next().value
      inFlight.get(oldest).controller?.abort()
      inFlight.delete(oldest)
    }
    return entry.promise
  }
  function authorizationFailure(error) {
    if (denied(error)) {
      deniedFrame = attachedFrame
      epoch++
      request++
      detail++
      clearWork()
      directoryRevision++
      publish({ ...empty(), view: state.view,
        connectionId: state.connectionId,
        error: '权限已变化，旧数据已清空，请重新读取连接。'
      })
      return true
    }
    return false
  }
  function reset(key = '') {
    clearWork()
    attachedFrame = null
    deniedFrame = null
    authEpoch++
    epoch++
    request++
    detail++
    session = key
    state = empty()
    if (!disposed) onChange(state)
  }
  function attach(frame, connectionId, selectedWindow = null) {
    if (frame && frame === deniedFrame) return
    const live = frame?.isLive === true && frame?.provenance?.mode === 'live'
    const frameKey = live ? frame.requestId : frame?.dataVersion
    const response = live ? frame?.liveResponse : frame?.snapshotResponse || frame?.liveResponse
    const authority = frame?.authorizationScope || response?.authorizationScope || ''
    const progressive = !live && response?.operation === 'dashboard_core'
    const sameAuthority = state.connectionId === connectionId &&
      state.authorizationScope === authority
    if (!frameKey || !connectionId) {
      if (state.connectionId) {
        clearWork()
        attachedFrame = null
        authEpoch++
        epoch++
        request++
        detail++
        publish({ ...empty(), view: state.view })
      }
      return
    }
    if (
      sameAuthority &&
      (live ? state.requestId === frameKey : state.dataVersion === frameKey)
    ) {
      if (selectedWindow && frame.window &&
          Date.parse(selectedWindow.start) >= Date.parse(frame.window.start) &&
          Date.parse(selectedWindow.endExclusive) <= Date.parse(frame.window.endExclusive) &&
          !sameWindow(selectedWindow, state.window)) {
        publish({ cachedWindow: frame.window })
        return setWindow(selectedWindow)
      }
      if (frame === attachedFrame) return
    }
    attachedFrame = frame
    const view = state.view
    const selectedFits = !live && selectedWindow && frame.window &&
      Date.parse(selectedWindow.start) >= Date.parse(frame.window.start) &&
      Date.parse(selectedWindow.endExclusive) <= Date.parse(frame.window.endExclusive)
    const effectiveWindow = selectedFits ? selectedWindow : frame.window
    const nativeSnapshot = frame.provenance?.kind === 'native_snapshot'
    const retain = sameAuthority && !live &&
      (!nativeSnapshot || sameWindow(state.window, effectiveWindow)) &&
      (view === 'focus' ? state.dashboard :
        view === 'aggregate' ? state.analysis : state.customers)
    const nativeScope = state.connectionId === connectionId && nativeSnapshot
      ? { customerIds: state.customerIds, filters: state.filters } : {}
    const retained = retain
      ? Object.fromEntries(pageFields.map((key) => [key, state[key]])) : {}
    clearWork(sameAuthority && !live)
    if (!sameAuthority) authEpoch++
    epoch++
    request++
    detail++
    publish({
      ...empty(),
      ...retained,
      ...nativeScope,
      stale: !!retain,
      loading: !retain,
      view,
      connectionId,
      dataVersion: live ? '' : frame.dataVersion,
      isLive: live,
      progressive,
      authorizationScope: authority,
      snapshotScope: '',
      requestId: live ? frameKey : '',
      provenance: frame.provenance || null,
      window: effectiveWindow,
      cachedWindow: live ? null : frame.window
    })
    const snapshotResponse = !live &&
      Date.parse(effectiveWindow?.start) === Date.parse(frame.window?.start) &&
      Date.parse(effectiveWindow?.endExclusive) === Date.parse(frame.window?.endExclusive) &&
      response?.dataVersion === frame.dataVersion &&
      response.capabilities?.directUpstream !== true &&
      response.provenance?.mode !== 'live' &&
      (response.provenance?.mode === 'snapshot' ||
        ['demo_snapshot', 'native_snapshot'].includes(
          response.provenance?.kind))
    if (
      (live || snapshotResponse) &&
      view === 'focus' &&
      !state.customerIds.length &&
      !Object.values(state.filters).some(values => values.length) &&
      ['dashboard', 'dashboard_core'].includes(response?.operation) &&
      response?.data
    ) {
      applyDashboard(response, epoch, request, pageKey())
      return
    }
    return load()
  }
  function load() {
    if (!session || !state.connectionId ||
        (!state.isLive && !state.dataVersion) || disposed) return
    const key = pageKey()
    if (activeLoad?.key === key && activeLoad.generation === epoch &&
        activeLoad.seq === request) return activeLoad.promise
    cancelFinancePoll()
    const generation = epoch
    const seq = ++request
    const cached = pageCache.get(key)
    if (cached) {
      pageCache.delete(key)
      pageCache.set(key, cached)
    }
    const retain = !cached && (state.view === 'focus' ? state.dashboard :
      state.view === 'aggregate' ? state.analysis : state.customers)
    publish({
      ...(retain ? {} : {
        analysis: null, trend: null, customers: null, profile: null,
        dashboard: null, overview: null, finance: null,
        capabilities: {}, coverage: null
      }),
      memberOptions: [], customerOptions: [], modelOptions: [],
      ...cached, loading: !cached && !retain,
      refreshing: !!cached || !!retain, stale: !!retain, error: '',
      drawerLoading: false, drawerError: '',
      directory: null, directoryLoading: false, directoryError: ''
    })
    const entry = { key, generation, seq, promise: null }
    activeLoad = entry
    entry.promise = readPage(generation, seq, key).finally(() => {
      if (activeLoad === entry) activeLoad = null
    })
    if (valid(generation, seq)) {
      for (const [key, pending] of inFlight) {
        if (pending.seq === seq) continue
        pending.controller?.abort()
        inFlight.delete(key)
      }
    }
    return entry.promise
  }
  async function readPage(generation, seq, key) {
    try {
      if (state.view === 'aggregate') {
        const payload = {
          groupBy: [state.groupBy, state.secondary].filter(Boolean),
          metrics: [...new Set([state.metric, 'requestCount', 'successRate',
            'inputTokens', 'outputTokens'])],
          userIds: state.userId ? [state.userId] : [],
          page: state.analysisPage, pageSize: 20
        }
        const [analysis, trend] = await Promise.all([
          call('analysis', payload),
          call('trend', { granularity: 'day', userIds: payload.userIds })
        ])
        if (!valid(generation, seq)) return
        publish({ analysis: analysis.data, trend: trend.data,
          capabilities: analysis.capabilities || {},
          coverage: analysis.coverage || null,
          loading: false, refreshing: false, stale: false })
        remember(key, generation, seq)
        void options('userId')
      } else if (state.view === 'portrait') {
        const customers = await call('customers', {
          search: state.search,
          ...(state.signal ? { signal: state.signal } : {}),
          page: state.customerPage, pageSize: 25
        })
        if (!valid(generation, seq)) return
        const items = customers.data?.items || []
        const id = state.forceSelected || items.some((row) =>
          row.customerTenantId === state.selectedCustomerId)
          ? state.selectedCustomerId : items[0]?.customerTenantId || ''
        publish({ customers: customers.data, selectedCustomerId: id,
          capabilities: customers.capabilities || {},
          loading: false, refreshing: false, stale: false })
        if (id) await selectCustomer(id)
        remember(key, generation, seq)
        void loadFinance(generation, seq, key)
      } else {
        const dashboard = await call(state.progressive ? 'dashboard_core' : 'dashboard')
        if (!valid(generation, seq)) return
        applyDashboard(dashboard, generation, seq, key)
      }
    } catch (error) {
      if (valid(generation, seq)) {
        if (cancelled(error)) {
          publish({ loading: false, refreshing: false, stale: false })
          return
        }
        publish({ loading: false, refreshing: false, error: failure(error) })
      }
    }
  }

  function applyDashboard(result, generation, seq, key) {
    const changedAuthority = state.progressive &&
      result.authorizationScope !== state.authorizationScope
    if (changedAuthority) {
      clearWork()
      authEpoch++
      key = pageKey()
    }
    const coverage = attachedFrame?.fallbackReason &&
      sameWindow(attachedFrame.window, state.window)
      ? { ...result.coverage, ...attachedFrame.coverage }
      : result.coverage
    publish({
      dashboard: result.data, trend: dashboardTrend(result.data),
      overview: result.overview || null, capabilities: result.capabilities || {},
      coverage: coverage || null, finance: result.data.finance || null,
      snapshotScope: result.snapshotScope || '',
      authorizationScope: result.authorizationScope || '',
      loading: false, refreshing: false, stale: false,
      ...(changedAuthority ? { profile: null, drawer: null, evidence: null } : {})
    })
    remember(key, generation, seq)
    if (state.progressive && result.data.comparison?.state === 'PENDING') {
      const entry = { promise: null }
      comparisonLoad = entry
      entry.promise = loadComparison(generation, seq, key).finally(() => {
        if (comparisonLoad === entry) comparisonLoad = null
      })
    }
    if (!Object.prototype.hasOwnProperty.call(result.data, 'finance'))
      void loadFinance(generation, seq, key)
    else scheduleFinance(result.data.finance, generation, seq, key)
  }

  function matchesDashboard(result) {
    if (!state.progressive) return true
    if (result.authorizationScope !== state.authorizationScope) {
      authorizationFailure({ response: { status: 403 } })
      return false
    }
    return sameWindow(result.window, state.window) &&
      (state.view !== 'focus' || result.snapshotScope === state.snapshotScope)
  }

  async function loadComparison(generation, seq, key) {
    try {
      const result = await call('dashboard_comparison')
      if (!valid(generation, seq)) return
      if (!matchesDashboard(result)) throw new Error('Comparison scope changed')
      const dashboard = mergeComparison(state.dashboard, result.data)
      publish({ dashboard, trend: dashboardTrend(dashboard) })
      remember(key, generation, seq)
    } catch (error) {
      if (valid(generation, seq) && !cancelled(error)) {
        const comparison = { state: 'UNAVAILABLE', reason: failure(error) }
        const dashboard = { ...state.dashboard, comparison }
        publish({ dashboard, trend: dashboardTrend(dashboard) })
      }
    }
  }

  function publishFinance(finance) {
    const revoked = state.progressive && state.finance?.refreshScope && (
      finance?.refreshState === 'not_collected' ||
      (finance?.refreshScope && finance.refreshScope !== state.finance.refreshScope)
    )
    let profile = state.profile
    if (revoked) {
      detail++
      pageCache.clear()
      profileCache.clear()
      const value = profile?.value
      if (value) profile = { ...profile, value: {
        ...value, finance: { available: false, reason: 'NATIVE_FINANCE_NOT_COLLECTED' }
      } }
    }
    publish({ finance, ...(state.dashboard ? {
      dashboard: { ...state.dashboard, finance }
    } : {}), ...(revoked ? { profile } : {}) })
  }

  async function loadFinance(generation, seq, key = pageKey(), deadline) {
    if (!financeVisible) return
    const revision = financeRevision
    try {
      const result = await call('finance')
      if (valid(generation, seq) && revision === financeRevision) {
        if (!matchesDashboard(result)) return
        const previous = state.finance
        const finance = result.data
        const active = ['stale', 'queued', 'running', 'retrying'].includes(
          finance?.refreshState
        )
        const changed = !active && (finance?.refreshState !== previous?.refreshState ||
          finance?.refreshUpdatedAt !== previous?.refreshUpdatedAt ||
          finance?.available !== previous?.available)
        const refreshProfile = changed && state.view === 'portrait' &&
          state.selectedCustomerId
        if (changed) {
          profileCache.clear()
          pageCache.clear()
        }
        const profile = refreshProfile && state.profile?.value
          ? { ...state.profile, value: { ...state.profile.value,
              finance: { available: false, reason: finance?.reason } } }
          : state.profile
        if (refreshProfile && profile !== state.profile) publish({ profile })
        publishFinance(finance)
        remember(key, generation, seq)
        if (refreshProfile) void selectCustomer(refreshProfile)
        scheduleFinance(finance, generation, seq, key, deadline)
      }
    } catch (error) {
      if (valid(generation, seq) && revision === financeRevision && !cancelled(error)) {
        publishFinance({ ...state.finance, refreshState: 'failed',
          refreshError: 'FINANCE_REFRESH_FAILED', reason: failure(error) })
        remember(key, generation, seq)
      }
    }
  }
  async function refreshFinance() {
    if (ACTIVE_FINANCE.has(state.finance?.refreshState)) return
    const generation = epoch, seq = request
    cancelFinancePoll()
    const revision = ++financeRevision
    publish({ financeRefreshError: '' })
    publishFinance({ ...state.finance, refreshState: 'queued', refreshError: null })
    try {
      await api.refreshFinance(state.connectionId)
      if (valid(generation, seq) && revision === financeRevision)
        await pollFinance(generation, seq, pageKey(), Date.now() + FINANCE_TIMEOUT_MS)
    } catch (error) {
      if (valid(generation, seq) && revision === financeRevision &&
          !authorizationFailure(error)) {
        publish({ financeRefreshError: failure(error) })
        publishFinance({ ...state.finance, refreshState: 'failed',
          refreshError: 'FINANCE_REFRESH_FAILED' })
      }
    }
  }

  async function pollFinance(generation, seq, key, deadline) {
    if (!financeVisible || !valid(generation, seq) || state.view === 'aggregate') return
    if (Date.now() >= deadline) {
      publishFinance({ ...state.finance, refreshState: 'failed',
        refreshError: 'FINANCE_REFRESH_TIMEOUT' })
      remember(key, generation, seq)
      return
    }
    if (!state.progressive || !api.financeStatus)
      return loadFinance(generation, seq, key, deadline)
    financeAbort = new AbortController()
    const abort = financeAbort
    try {
      const status = unwrap(await api.financeStatus(state.connectionId, { signal: abort.signal }))
      if (!valid(generation, seq) || abort.signal.aborted) return
      const sameScope = !!status.refreshScope &&
        state.finance?.refreshScope === status.refreshScope
      const finance = {
        ...(sameScope ? state.finance : { available: false }),
        ...status
      }
      const becameReady = status.refreshState === 'ready' &&
        state.finance?.refreshState !== 'ready'
      const terminalChange = !!status.refreshUpdatedAt &&
        ['ready', 'failed', 'partial'].includes(status.refreshState) &&
        (status.refreshState !== state.finance?.refreshState ||
         status.refreshUpdatedAt !== state.finance?.refreshUpdatedAt)
      if (becameReady || terminalChange) {
        if (!sameScope) publishFinance({ available: false, refreshState: 'running' })
        await loadFinance(generation, seq, key, deadline)
        return
      }
      publishFinance(finance)
      remember(key, generation, seq)
      scheduleFinance(finance, generation, seq, key, deadline)
    } catch (error) {
      if (valid(generation, seq) && !abort.signal.aborted &&
          !authorizationFailure(error)) {
        publishFinance({ ...state.finance, refreshState: 'failed',
          refreshError: 'FINANCE_REFRESH_FAILED' })
      }
    } finally {
      if (financeAbort === abort) financeAbort = null
    }
  }

  function scheduleFinance(finance, generation, seq, key,
    deadline = Date.now() + FINANCE_TIMEOUT_MS) {
    cancelFinancePoll()
    if (!financeVisible || !valid(generation, seq) || state.view === 'aggregate' ||
        !ACTIVE_FINANCE.has(finance?.refreshState)) return
    financeTimer = setTimeout(() => {
      financeTimer = null
      void pollFinance(generation, seq, key, deadline)
    }, Math.min(FINANCE_POLL_MS, Math.max(0, deadline - Date.now())))
    financeTimer?.unref?.()
  }
  function setView(view) {
    if (!VIEWS.has(view)) return
    if (view === state.view) return load()
    request++
    detail++
    publish({
      view,
      drawer: null,
      evidence: null,
      error: '',
      profile: null,
      analysis: null,
      customers: null
    })
    return load()
  }
  function configure(patch) {
    request++
    detail++
    publish({
      ...patch,
      analysisPage: patch.analysisPage || 1,
      drawer: null,
      evidence: null
    })
    return load()
  }
  async function options(dimension) {
    if (!state.connectionId || (!state.isLive && !state.dataVersion)) return
    const cacheKey = canonical([
      domain(), state.dataVersion, state.requestId, state.isLive, dimension
    ])
    const cached = optionsCache.get(cacheKey)
    if (cached) {
      publish({ [cached.key]: cached.rows })
      return cached.rows
    }
    const generation = epoch,
      seq = request
    try {
      const rows = []
      for (let page = 1; page <= 10; page++) {
        const response = await call('schema', {
          optionDimension: dimension,
          page,
          pageSize: 200
        })
        if (!valid(generation, seq)) return
        const options = response.data?.options || response.data || {}
        const items = options.items || []
        rows.push(...items)
        if (
          items.length < 200 ||
          (typeof options.total === 'number' && rows.length >= options.total) ||
          options.total === null
        )
          break
        if (page === 10) throw new Error('候选分页超过保护上限')
      }
      const key =
        dimension === 'customerTenantId'
          ? 'customerOptions'
          : dimension === 'modelId'
            ? 'modelOptions'
            : 'memberOptions'
      optionsCache.set(cacheKey, { key, rows })
      publish({ [key]: rows })
      return rows
    } catch (error) {
      if (valid(generation, seq) && !cancelled(error)) {
        publish({
          memberOptions: dimension === 'userId' ? [] : state.memberOptions
        })
      }
    }
  }
  function setFilters(customerIds, filters) {
    request++
    detail++
    publish({
      customerIds,
      filters,
      analysisPage: 1,
      customerPage: 1,
      drawer: null,
      evidence: null,
      selectedCustomerId: '',
      forceSelected: false
    })
    return load()
  }
  function setWindow(window) {
    if (
      !window ||
      !Number.isFinite(Date.parse(window.start)) ||
      !Number.isFinite(Date.parse(window.endExclusive)) ||
      Date.parse(window.endExclusive) <= Date.parse(window.start)
    )
      throw new Error('日期范围无效')
    if (
      state.cachedWindow &&
      (Date.parse(window.start) < Date.parse(state.cachedWindow.start) ||
        Date.parse(window.endExclusive) >
          Date.parse(state.cachedWindow.endExclusive))
    )
      throw new Error('所选日期超出已缓存范围，不会触发补采')
    request++
    detail++
    const changedNativeWindow = state.provenance?.kind === 'native_snapshot' &&
      !sameWindow(state.window, window)
    const resetPage = empty()
    const clearedPage = changedNativeWindow
      ? Object.fromEntries(pageFields.map(key => [key, resetPage[key]])) : {}
    publish({
      ...clearedPage,
      ...(changedNativeWindow ? { loading: true, stale: false } : {}),
      snapshotScope: '',
      window,
      analysisPage: 1,
      customerPage: 1,
      drawer: null,
      evidence: null
    })
    return load()
  }
  async function queryDirectory({ search = '', signal = '', page = 1 } = {}) {
    const generation = epoch
    const seq = ++directoryRevision
    const viewGeneration = request
    const current = () => valid(generation, viewGeneration) &&
      seq === directoryRevision
    publish({ directoryLoading: true, directoryError: '' })
    try {
      const response = await call('customers', {
        search, ...(signal ? { signal } : {}), page, pageSize: 25
      }, { customerIds: undefined })
      if (current())
        publish({ directory: response.data, directoryLoading: false })
    } catch (error) {
      if (current()) publish({
        directory: cancelled(error) ? state.directory : null,
        directoryLoading: false,
        directoryError: cancelled(error) ? '' : failure(error)
      })
    }
  }
  async function selectCustomer(id) {
    if (
      !(state.customers?.items || []).some(
        (row) => row.customerTenantId === id
      ) &&
      !(state.forceSelected && state.selectedCustomerId === id)
    )
      return
    const generation = epoch,
      seq = ++detail,
      version = request,
      key = profileKey(id),
      cached = profileCache.get(key)
    if (cached) profileCache.delete(key), profileCache.set(key, cached)
    publish({ selectedCustomerId: id,
      profile: cached || (state.selectedCustomerId === id ? state.profile : null),
      error: '' })
    try {
      const result = await call('profile', { customerId: id })
      if (
        disposed ||
        generation !== epoch ||
        seq !== detail ||
        version !== request
      )
        return
      publish({ profile: result.data })
      rememberProfile(key, result.data)
      remember(pageKey(), generation, version)
    } catch (error) {
      if (
        generation === epoch &&
        seq === detail &&
        version === request &&
        !cancelled(error)
      )
        publish({ profile: null, error: failure(error) })
    }
  }
  async function openRequests(groupKey = {}, page = 1, customerId = null, captured = null) {
    const previous=state.drawer
    const groupMeta=captured || (previous && previous.customerId===customerId && JSON.stringify(previous.groupKey)===JSON.stringify(groupKey) ? previous.groupMeta : null)
    const generation = epoch,
      seq = ++detail,
      version = request
    publish({
      drawer: { groupKey, page, customerId, groupMeta, items: [], total: 0 },
      evidence: null,
      drawerLoading: true,
      drawerError: ''
    })
    try {
      const response = await call(
        'requests',
        {
          groupKey,
          userIds: state.userId ? [state.userId] : [],
          page,
          pageSize: 20
        },
        customerId ? { customerIds: [customerId] } : {}
      )
      if (
        disposed ||
        generation !== epoch ||
        seq !== detail ||
        version !== request
      )
        return
      publish({
        drawer: { ...response.data, groupKey, customerId, page, groupMeta },
        drawerLoading: false
      })
    } catch (error) {
      if (
        generation === epoch &&
        seq === detail &&
        version === request
      )
        publish({ drawerLoading: false,
          drawerError: cancelled(error) ? '' : failure(error) })
    }
  }
  function openGroupDrawer(row, customerId=null, origin=null) {
    if(origin && (origin.connectionId!==state.connectionId || origin.dataVersion!==state.dataVersion || origin.contextKey!==state.contextKey))return
    const canonical=key=>{if(!key || Array.isArray(key))return null;const entries=Object.entries(key);if(!entries.length || entries.length>2 || entries.some(([name,value])=>!['date','customerTenantId','modelId','userId','status','failureType'].includes(name)||typeof value!=='string'))return null;return JSON.stringify(entries.sort(([a],[b])=>a.localeCompare(b)))}
    const key=canonical(row?.groupKey)
    if(!key)return
    const rows=state.view==='aggregate'?(state.analysis?.rows||[]):(state.profile?.members||[])
    const trusted=rows.find(item=>canonical(item.groupKey)===key)
    if(!trusted)return
    return openRequests({...trusted.groupKey},1,customerId,{label:trusted.label || Object.values(trusted.groupKey).join(' / '),summary:{...trusted.metrics}})
  }
  async function openEvidence(evidenceId) {
    if (!evidenceId) return
    const generation = epoch,
      seq = ++detail,
      version = request
    publish({ drawerLoading: true, drawerError: '', evidence: null })
    try {
      const response = await call('evidence', {
        evidenceId: String(evidenceId)
      })
      if (
        generation === epoch &&
        seq === detail &&
        version === request &&
        !disposed
      )
        publish({ evidence: response.data, drawerLoading: false })
    } catch (error) {
      if (
        generation === epoch &&
        seq === detail &&
        version === request
      )
        publish({ drawerLoading: false,
          drawerError: cancelled(error) ? '' : failure(error) })
    }
  }
  async function exportAnalysis() {
    const generation = epoch, seq = request
    const payload = {
      groupBy: [state.groupBy, state.secondary].filter(Boolean),
      metrics: [...new Set([state.metric, 'requestCount', 'successRate',
        'inputTokens', 'outputTokens'])],
      userIds: state.userId ? [state.userId] : [],
      page: 1, pageSize: 200
    }
    const rows = []
    let total
    do {
      const response = await call('analysis', { ...payload })
      if (!valid(generation, seq)) throw new Error('筛选条件已变化，请重新导出')
      const data = response.data
      if (!Array.isArray(data?.rows) || !Number.isInteger(data.total) ||
          data.rows.length !== Math.min(payload.pageSize, data.total - rows.length))
        throw new Error('导出数据不完整，请重试')
      total = data.total
      rows.push(...data.rows)
      payload.page++
    } while (rows.length < total)
    if (rows.length !== total) throw new Error('导出数据不完整，请重试')
    return rows
  }
  function openCustomer(id) {
    request++
    detail++
    publish({
      view: 'portrait',
      selectedCustomerId: id,
      forceSelected: true,
      search: '',
      signal: '',
      customerPage: 1,
      drawer: null
    })
    return load()
  }
  function closeDrawer() {
    detail++
    publish({
      drawer: null,
      evidence: null,
      drawerLoading: false,
      drawerError: ''
    })
  }
  function invalidate() {
    clearWork()
    const view = state.view
    epoch++
    request++
    detail++
    state = { ...empty(), view }
    if (!disposed) onChange(state)
  }
  function dispose() {
    reset()
    disposed = true
  }
  return {
    snapshot: () => state,
    reset,
    attach,
    load,
    waitForComparison: () => comparisonLoad?.promise,
    setFinanceVisible: visible => {
      financeVisible = visible
      if (!visible) cancelFinancePoll()
      else scheduleFinance(state.finance, epoch, request, pageKey())
    },
    reload: () => { clearWork(true); request++; return load() },
    classificationChanged: () => {
      clearWork(); request++; detail++
      publish({ customerIds: [], selectedCustomerId: '', forceSelected: false,
        profile: null, drawer: null, evidence: null, finance: null,
        dashboard: null, analysis: null, customers: null, trend: null,
        snapshotScope: '', refreshing: true, stale: false })
      return load()
    },
    setView,
    configure,
    options,
    setFilters,
    setWindow,
    selectCustomer,
    refreshFinance,
    queryDirectory,
    openRequests,
    openGroupDrawer,
    openEvidence,
    openCustomer,
    exportAnalysis,
    closeDrawer,
    invalidate,
    dispose
  }
}
