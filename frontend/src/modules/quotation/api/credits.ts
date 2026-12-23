import api from '@/api'

export interface CreditLine {
  product_name: string
  description: string
  quantity: string
  unit_price: string
  extended?: string
}

export interface CreditSource {
  lines?: CreditLine[]
  id: string
  invoice_no: string
  revision_no: number
  seller_name: string
  seller_address: string
  seller_tax_id: string
  customer_name: string
  customer_address: string
  customer_tax_id: string
  invoice_date: string
  currency: string
  tax_label: string
  tax_rate: string
  total: string
  seller_website?: string
  seller_email?: string
  customer_contact_person?: string
  customer_contact_email?: string
  customer_contact_phone?: string
  contact_person?: string
  contact_email?: string
  contract_number?: string
  purchase_order_no?: string
  remarks?: string
  bank_account_name?: string
  bank_name?: string
  bank_address?: string
  bank_account_number?: string
  bank_code?: string
  bank_branch_code?: string
  bank_swift_code?: string
  remittance_instruction?: string
  signatory_name?: string
  signatory_title?: string
}

export interface CreditNote {
  has_signature?: boolean
  issuer_signature?: string
  signatory_name?: string
  signatory_title?: string
  id: string
  number: string
  date: string
  invoice: CreditSource
  currency: string
  amount: string
  base: string
  tax: string
  reason: string
  description: string
  terms: string
  full: boolean
  language: 'en' | 'zh-CN'
  state: 'draft' | 'issued' | 'void'
  voided: string | null
  void_reason: string
  pdf_available: boolean
}

export interface CreditSummary {
  items?: CreditLine[]
  invoice: CreditSource
  total: string
  credited: string
  remaining: string
  currency: string
  notes: CreditNote[]
}

export interface CreditInput {
  lines?: CreditLine[]
  fields_override?: Record<string,string>
  issuer_signature?: string
  signatory_name?: string
  signatory_title?: string
  action: 'draft' | 'issue' | 'delete'
  request_key?: string
  draft_id?: string
  expected_total?: string
  amount?: string
  reason?: string
  issue_date?: string
  description?: string
  terms?: string
  full?: boolean
  language?: 'en' | 'zh-CN'
}

function data<T>(response: { data: T | { data: T } }): T {
  const body = response.data
  return (
    body && typeof body === 'object' && 'data' in body ? body.data : body
  ) as T
}

const root = '/v1/invoice'
const invoicePath = (id: string) => `${root}/invoices/${id}/credits`

export async function listCredits(params: Record<string, string | number>) {
  return data<{
    items: CreditNote[]
    page: number
    pages: number
    count: number
  }>(await api.get(root + '/credits', { params }))
}

export async function getCreditSources() {
  return data<CreditSource[]>(
    await api.get(root + '/credits', {
      params: { sources: '1' }
    })
  )
}

export async function getCredit(id: string) {
  return data<CreditNote>(await api.get(root + '/credits/' + id))
}

export async function getCreditSummary(invoiceId: string) {
  return data<CreditSummary>(await api.get(invoicePath(invoiceId)))
}

export async function saveCredit(invoiceId: string, payload: CreditInput) {
  return data<CreditSummary & { note: CreditNote | null }>(
    await api.post(invoicePath(invoiceId), payload)
  )
}

export async function voidCredit(note: CreditNote, reason: string) {
  return data<CreditSummary>(
    await api.post(invoicePath(note.invoice.id) + '/' + note.id + '/void', {
      reason
    })
  )
}

export async function getCreditPdf(noteId: string): Promise<Blob> {
  const response = await api.get(root + '/credits/' + noteId + '/pdf', {
    responseType: 'blob'
  })
  return response.data
}

export async function downloadCredit(note: CreditNote) {
  const url = URL.createObjectURL(await getCreditPdf(note.id))
  const link = document.createElement('a')
  link.href = url
  link.download = note.number + '.pdf'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
