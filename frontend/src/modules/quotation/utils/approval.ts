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
