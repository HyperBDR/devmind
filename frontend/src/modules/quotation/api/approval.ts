import { ApiError, apiRequest } from './client'

export interface ApprovalIssue {
  code: string
  field?: string
  business?: string
  path?: string
  provider_code?: number
  issues?: ApprovalIssue[]
}

export interface QuoteApprovalDetail {
  status?: string
  version: number
  round: number
  submitter: string
  approval_note?: string
  can_submit?: boolean
  submitted_at: string | null
  finished_at: string | null
  authorization: {
    reasons: string[]
    authorization: {
      plans: Array<{
        name: string
        limits: Record<string, string>
        discount: string | null
      }>
    }
  }
  issue?: ApprovalIssue
  progress: {
    synced_at?: string
    tasks?: ApprovalTask[]
    comments?: Array<{ text: string; created_at: string }>
  }
  instance_url?: string
  can_withdraw: boolean
  can_refresh: boolean
  can_retry: boolean
}

interface ApprovalTask {
  approver_name?: string
  is_submitter?: boolean
  comment?: string
  node_name?: string
  node_id?: string
  status: string
  start_time?: string
  end_time?: string
}

export interface ApprovalControl {
  path: string
  parent: string
  depth: number
  id: string
  name: string
  type: string
  custom: string
  required: boolean
  constraints?: { option?: Array<{ value: string; text: string }> }
}

export interface ApprovalFieldMatch {
  path: string
  business_key: string | null
  source: string
  choices: string[]
  suggestions: string[]
  changed: boolean
}

interface ApprovalScope {
  connection_id: string
  tenant_key: string
  approval_code: string
}

export interface PreviewControl {
  id: string
  type: string
  currency?: string
  value: string | number | PreviewControl[][] | {
    start: string
    end: string
    interval: number
    timezoneOffset: number
  }
  open_ids?: string[]
}

export interface ApprovalSettings {
  inspection_only: boolean
  enabled: boolean
  revision: number
  last_sync_at: string | null
  sync_issues: ApprovalIssue[]
  active:
    | (ApprovalScope & { name: string; version: number; fingerprint: string })
    | null
  draft_binding: ApprovalScope | null
  connections?: Array<{
    id: string
    display_name: string
    external_tenant_id: string
  }>
  scope?: ApprovalScope
  fingerprint?: string
  definition?: { name: string; fields: ApprovalControl[] }
  mapping?: ApprovalFieldMatch[]
  registry?: Array<{ key: string; zh: string; en: string; kind: string }>
  issues?: ApprovalIssue[]
  changes?: Array<{ kind: string; before?: string; after?: string }>
  preview?: PreviewControl[]
  subscribed?: boolean
}

export function approvalError(error: unknown): ApprovalIssue {
  const data =
    error instanceof ApiError
      ? (error.data as {
          issue?: ApprovalIssue
          code?: string
          issues?: ApprovalIssue[]
        })
      : undefined
  return (
    data?.issue ||
    (data?.issues && { code: 'mapping_incomplete', issues: data.issues }) || {
      code: data?.code || 'request_failed'
    }
  )
}

export function getApprovalSettings() {
  return apiRequest<ApprovalSettings>('/feishu/approval/settings')
}

export function changeApprovalSettings(body: Record<string, unknown>) {
  return apiRequest<ApprovalSettings>('/feishu/approval/settings', {
    method: 'POST',
    body: JSON.stringify(body)
  })
}

export function getQuoteApproval(id: string) {
  return apiRequest<QuoteApprovalDetail>(
    `/quotations/${encodeURIComponent(id)}/approval`
  )
}

export function actOnQuoteApproval(
  id: string,
  revision: number,
  action: string,
  approvalNote?: string,
  submitterUserId?: string
) {
  return apiRequest<QuoteApprovalDetail>(
    `/quotations/${encodeURIComponent(id)}/approval`,
    {
      method: 'POST',
      body: JSON.stringify({ revision, action, ...(approvalNote !== undefined ? { approval_note: approvalNote } : {}), ...(submitterUserId ? { submitter_user_id: submitterUserId } : {}) })
    }
  )
}
