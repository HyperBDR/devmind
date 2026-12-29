import type { ApprovalSettings, QuoteApprovalDetail } from '../api/approval'
import type { Quotation, QuoteVersion } from '../types'

type QuoteRelease = Pick<Quotation | QuoteVersion, 'status' | 'approvalStatus'>

export function canUseFormalQuote(quote: QuoteRelease) {
  return (
    quote.status !== 'Draft' &&
    quote.status !== 'Cancelled' &&
    (!quote.approvalStatus ||
      ['legacy', 'exempt', 'approved'].includes(quote.approvalStatus))
  )
}

export function isApprovalInFlight(status?: string) {
  return ['queued', 'sending', 'pending', 'review'].includes(status || '')
}

export function configuredBinding(settings: ApprovalSettings) {
  const { active, draft_binding, inspection_only } = settings
  return inspection_only ? active ?? draft_binding : draft_binding ?? active
}

export function approvalTimelineTasks(
  detail: Pick<QuoteApprovalDetail, 'status' | 'progress' | 'finished_at'>
) {
  const tasks = detail.progress?.tasks ?? []
  if (detail.status !== 'canceled') return tasks

  // Feishu may close an undecided task as DONE when withdrawn.
  const rows = tasks.map(task =>
    ['DONE', 'PENDING'].includes(task.status)
      ? { ...task, status: 'CANCELED', end_time: task.end_time || detail.finished_at || '' }
      : task
  )
  if (!rows.some(task => task.status === 'CANCELED')) {
    rows.push({ status: 'CANCELED', end_time: detail.finished_at || '' })
  }
  return rows
}

export function withdrawalFeedback(status?: string) {
  if (status === 'canceled') return { key: 'withdrawn', type: 'success' } as const
  if (status === 'approved' || status === 'rejected' || status === 'deleted') {
    return { key: status, type: 'info' } as const
  }
  return { key: 'unconfirmed', type: 'info' } as const
}
