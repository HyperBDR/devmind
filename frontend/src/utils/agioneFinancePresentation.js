export function finiteFinance(value) {
  if (value == null || !['number', 'string'].includes(typeof value) || String(value).trim() === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

export function financeReason(reason) {
  const messages = {
    not_collected: '此范围没有可用的已缓存财务，不触发补采。',
    finance_scope_unverified: '财务客户归属尚未确认，已隔离，不能计入汇总。',
    operator_grant_required: '需要同平台 Operator 连接的显式查看授权，当前不展示财务。',
    customer_finance_not_available: '该客户暂无可用财务数据，可能未在 Operator 授权目录中，或上游未返回。',
    finance_partial: '本次未采集到该客户的财务数据。',
    customer_finance_not_projected: '客户财务明细尚未投影；经营看板的已授权汇总仍可查看。',
    detail_not_projected: '客户财务明细尚未投影；不表示看板汇总未采集。'
  }
  const key = typeof reason === 'string' ? reason.toLowerCase() : ''
  return messages[key] || '没有可用的已授权客户财务缓存；不代表经营汇总未采集，不触发采集。'
}

const stages = {
  authentication: ['身份认证', 'Authentication'],
  identity: ['校验账号身份', 'Account verification'],
  finance_directory: ['财务授权目录', 'Authorized finance directory'],
  finance_balance: ['批量余额快照', 'Batch balance snapshot'],
  finance_accounts: ['客户账户', 'Customer accounts'],
  finance_current: ['本月财务概览', 'Current-month finance overview'],
  finance_previous: ['上月财务概览', 'Previous-month finance overview'],
  finance_recharge: ['充值记录', 'Recharge records'],
  finance: ['财务接口', 'Finance endpoint']
}

export function financeDiagnosticLabel(diagnostic, locale, detailed = false) {
  if (!diagnostic) return ''
  const en = locale?.startsWith('en')
  const parts = [stages[diagnostic.stage]?.[en ? 1 : 0]]
  const { httpStatus, succeededCustomers, failedCustomers, skippedCustomers,
    elapsedMs, traceId } = diagnostic
  if (Number.isInteger(httpStatus) && httpStatus >= 100 && httpStatus <= 599)
    parts.push(`HTTP ${httpStatus}`)
  if (detailed && Number.isInteger(succeededCustomers)) {
    parts.push(en
      ? `${succeededCustomers} read, ${failedCustomers} failed, ${skippedCustomers} skipped`
      : `成功 ${succeededCustomers} · 失败 ${failedCustomers} · 跳过 ${skippedCustomers}`)
  }
  if (detailed && Number.isInteger(elapsedMs)) parts.push(`${elapsedMs} ms`)
  if (detailed && traceId) parts.push(`${en ? 'Trace' : '追踪 ID'} ${traceId}`)
  return parts.filter(Boolean).join(' · ')
}
