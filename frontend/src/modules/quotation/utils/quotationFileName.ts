import type { Quotation } from '../types'

/**
 * Sanitize a string for use as a download / Feishu file name.
 */
export function sanitizeExportFileName(name: string): string {
  const cleaned = String(name || '')
    .replace(/[\\/:*?"<>|]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/g, '')
  return cleaned.slice(0, 120) || 'quotation'
}

/**
 * Prefer project name; fall back to quote number.
 */
export function buildQuotationExportBaseName(
  quote: Pick<Quotation, 'projectName' | 'quoteNo'>,
): string {
  const project = (quote.projectName || '').trim()
  const quoteNo = (quote.quoteNo || '').trim()
  return sanitizeExportFileName(project || quoteNo || 'quotation')
}

export function buildQuotationExportFileName(
  quote: Pick<Quotation, 'projectName' | 'quoteNo'>,
  extension: 'pdf' | 'xlsx',
): string {
  const ext = extension.startsWith('.') ? extension.slice(1) : extension
  return `${buildQuotationExportBaseName(quote)}.${ext}`
}

export function appendCustomerToDownloadName(
  fileName: string,
  customerName?: string
): string {
  const customer = (customerName ?? '')
    .trim()
    .replace(/[\\/:*?"<>|\p{Cc}]+/gu, '_')
  const encoder = new TextEncoder()
  // Reserve the separator without truncating the existing filename.
  let bytesLeft = 255 - encoder.encode(fileName).length - 1
  let suffix = ''
  for (const character of customer) {
    bytesLeft -= encoder.encode(character).length
    if (bytesLeft < 0) break
    suffix += character
  }
  suffix = suffix.replace(/[.\s]+$/u, '')
  if (!/[^_.\s]/u.test(suffix)) return fileName

  const dot = fileName.lastIndexOf('.')
  const end = dot > 0 ? dot : fileName.length
  return `${fileName.slice(0, end)}_${suffix}${fileName.slice(end)}`
}
