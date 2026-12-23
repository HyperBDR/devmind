import { appendCustomerToDownloadName } from '../utils/quotationFileName'

import {
  ApiError,
  apiRequest,
  getAccessToken,
  getApiBaseUrl,
} from './client'

export type QuotationExportFormat = 'xlsx' | 'pdf' | 'merged_pdf'

export type QuotationExportStatus =
  | 'queued'
  | 'rendering_excel'
  | 'converting_pdf'
  | 'rendered'
  | 'upload_queued'
  | 'uploading'
  | 'completed'
  | 'render_failed'
  | 'upload_failed'

export interface QuotationExportAsset {
  id: string
  format: QuotationExportFormat
  file_name: string
  mime_type: string
  size_bytes: number
  content_hash: string
  download_url: string
}

export interface QuotationExportJob {
  job_id: string
  status: QuotationExportStatus
  quotation_id: string
  quotation_version: number
  client_company?: string
  template_id: string
  template_version: number
  renderer_version: string
  formats: QuotationExportFormat[]
  archive_to_feishu: boolean
  archive_folder_token?: string | null
  error_code?: string | null
  error_message?: string | null
  assets: QuotationExportAsset[]
  created_at: string
  updated_at: string
  finished_at?: string | null
}

interface CreateQuotationExportResponse {
  job_id: string
  status: QuotationExportStatus
}

interface QuotationExportProgressOptions {
  onProgress?: (job: QuotationExportJob) => void
  quotationVersion?: number
  attachmentSelection?: string[]
}

const TERMINAL_STATUSES = new Set<QuotationExportStatus>([
  'completed',
  'render_failed',
  'upload_failed',
])

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds))
}

export function createQuotationExport(
  quotationId: string,
  formats: QuotationExportFormat[],
  options: {
    quotationVersion?: number
    templateId?: string
    archiveToFeishu?: boolean
    archiveFolderToken?: string
    attachmentSelection?: string[]
    preview?: boolean
    signal?: AbortSignal
  } = {},
): Promise<CreateQuotationExportResponse> {
  return apiRequest<CreateQuotationExportResponse>(
    `/quotations/${encodeURIComponent(quotationId)}/exports`,
    {
      method: 'POST',
      signal: options.signal,
      body: JSON.stringify({
        formats,
        quotation_version: options.quotationVersion,
        template_id: options.templateId,
        archive_to_feishu: options.archiveToFeishu ?? false,
        archive_folder_token: options.archiveFolderToken || undefined,
        attachment_selection: options.attachmentSelection || [],
        preview: options.preview || undefined,
      }),
    },
  )
}

export function getQuotationExport(
  jobId: string,
  signal?: AbortSignal,
): Promise<QuotationExportJob> {
  return apiRequest<QuotationExportJob>(
    `/exports/${encodeURIComponent(jobId)}`,
    { signal },
  )
}

export function archiveQuotationVersion(
  quoteId: string,
  versionNo: number,
  signal?: AbortSignal,
): Promise<CreateQuotationExportResponse> {
  const quote = encodeURIComponent(quoteId)
  return apiRequest<CreateQuotationExportResponse>(
    `/quotations/${quote}/versions/${versionNo}/feishu-archive`,
    { method: 'POST', signal },
  )
}

export function retryQuotationUpload(
  jobId: string,
  signal?: AbortSignal,
): Promise<CreateQuotationExportResponse> {
  return apiRequest<CreateQuotationExportResponse>(
    `/exports/${encodeURIComponent(jobId)}/retry-upload`,
    { method: 'POST', signal },
  )
}

export async function waitForQuotationExport(
  jobId: string,
  options: {
    timeoutMs?: number
    pollMs?: number
    onProgress?: (job: QuotationExportJob) => void
    signal?: AbortSignal
    readyFormat?: QuotationExportFormat
    retryTransient?: boolean
  } = {},
): Promise<QuotationExportJob> {
  const deadline = Date.now() + (options.timeoutMs ?? 600_000)
  const pollMs = options.pollMs ?? 250
  while (Date.now() < deadline) {
    const signal = options.signal ?? (options.timeoutMs === undefined
      ? undefined
      : AbortSignal.timeout(Math.max(1, deadline - Date.now()))
    )
    signal?.throwIfAborted()
    let job: QuotationExportJob
    try {
      job = await getQuotationExport(jobId, signal)
    } catch (error) {
      const transient = error instanceof ApiError
        ? error.status === 429 || error.status >= 500 : error instanceof TypeError
      if (!options.retryTransient || signal?.aborted || !transient) throw error
      await delay(pollMs)
      continue
    }
    options.onProgress?.(job)
    if (TERMINAL_STATUSES.has(job.status) || (
      options.readyFormat && job.assets.some((asset) => asset.format === options.readyFormat)
    )) return job
    await delay(pollMs)
  }
  throw new ApiError('Quotation export is still processing', 408)
}

async function fetchQuotationExportAsset(
  asset: Pick<QuotationExportAsset, 'id'>,
  signal?: AbortSignal,
): Promise<Blob> {
  const token = getAccessToken()
  const response = await fetch(
    `${getApiBaseUrl()}/documents/${encodeURIComponent(asset.id)}/download`,
    {
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      signal,
    },
  )
  if (!response.ok) {
    throw new ApiError(`Download failed (${response.status})`, response.status)
  }
  return response.blob()
}

export async function downloadQuotationExportAsset(
  asset: QuotationExportAsset,
  customerName?: string,
): Promise<void> {
  const blob = await fetchQuotationExportAsset(asset)
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = appendCustomerToDownloadName(asset.file_name, customerName)
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

// Only reuse bytes after a fresh detail response authorizes this exact PDF.
let lastPreview: { key: string; pdf: Blob; timer: number } | undefined

export async function fetchSavedPreview(
  quoteId: string,
  version: number,
  documentId: string,
  signal: AbortSignal,
): Promise<Blob> {
  const key = JSON.stringify([getAccessToken(), quoteId, version, documentId])
  signal.throwIfAborted()
  if (lastPreview?.key === key) return lastPreview.pdf
  try {
    const pdf = await fetchQuotationExportAsset({ id: documentId }, signal)
    signal.throwIfAborted()
    if (pdf.size <= 8 * 1024 * 1024) {
      window.clearTimeout(lastPreview?.timer)
      const timer = window.setTimeout(() => {
        lastPreview = undefined
      }, 60_000)
      lastPreview = { key, pdf, timer }
    }
    return pdf
  } catch (error) {
    signal.throwIfAborted()
    if (error instanceof ApiError && [401, 403].includes(error.status)) {
      throw error
    }
    return fetchQuotationPdfPreview(quoteId, version, signal)
  }
}

export async function fetchQuotationPdfPreview(
  quotationId: string,
  quotationVersion: number,
  signal: AbortSignal,
): Promise<Blob> {
  const created = await createQuotationExport(quotationId, ['pdf'], {
    quotationVersion,
    preview: true,
    signal,
  })
  const job = await waitForQuotationExport(created.job_id, {
    signal,
    timeoutMs: 60_000,
    readyFormat: "pdf",
    pollMs: 750,
  })
  const asset = job.assets.find((candidate) => candidate.format === 'pdf')
  if (!asset) {
    throw new ApiError('Rendered quotation file is unavailable', 502)
  }
  return fetchQuotationExportAsset(asset, signal)
}

export async function exportQuotationFile(
  quotationId: string,
  format: QuotationExportFormat,
  options: QuotationExportProgressOptions = {},
): Promise<QuotationExportJob> {
  const created = await createQuotationExport(quotationId, [format], {
    quotationVersion: options.quotationVersion,
    attachmentSelection: options.attachmentSelection,
  })
  const job = await waitForQuotationExport(created.job_id, {
    ...options,
    readyFormat: options.attachmentSelection?.length ? undefined : format,
    timeoutMs: options.attachmentSelection?.length ? 180_000 : undefined,
  })
  if (job.status === 'render_failed') {
    throw new ApiError(
      job.error_message || 'Quotation rendering failed',
      422,
      job.error_code,
    )
  }
  const targetFormat =
    format === 'pdf' && options.attachmentSelection?.length
      ? 'merged_pdf'
      : format
  const asset = job.assets.find((candidate) => candidate.format === targetFormat)
  if (!asset) {
    throw new ApiError('Rendered quotation file is unavailable', 502)
  }
  await downloadQuotationExportAsset(asset, job.client_company)
  return job
}

export function quotationPdfExportError(
  error: unknown,
  t: (key: string) => string,
): string {
  if (error instanceof ApiError) {
    if (
      error.data === 'public_attachment_unavailable' ||
      (error.status === 400 &&
        error.message === 'one or more selected attachments are unavailable')
    ) {
      return t('quotation.publicAttachmentPicker.selectionUnavailable')
    }
    if (error.data === 'invalid_public_attachment') {
      return t('quotation.publicAttachmentPicker.invalidAttachment')
    }
    if (error.status === 408 || error.data === 'public_attachments_timeout'
      || error.data === 'libreoffice_timeout') {
      return t('quotation.common.pdfExportTimeout')
    }
    if ([502, 503, 504].includes(error.status)
      || error.data === 'libreoffice_unavailable'
      || error.data === 'export_worker_failed'
      || error.data === 'export_enqueue_failed'
      || error.data === 'libreoffice_busy') {
      return t('quotation.common.pdfExportUnavailable')
    }
  }
  if (error instanceof TypeError || (error instanceof Error && error.name === 'TimeoutError')) {
    return t('quotation.common.pdfExportUnavailable')
  }
  return t('quotation.common.exportStatuses.render_failed')
}
