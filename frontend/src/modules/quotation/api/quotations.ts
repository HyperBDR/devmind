import type {
  ArchiveRemoteStatus,
  Quotation,
  QuotationArchive,
  QuotationLineItem,
  QuoteVersion,
} from '../types';
import type { DescriptionPricePreference, LineItemDescriptionHistory } from '../utils/descriptionCatalog';
import { formatSalespersonName, type SalespersonOption } from '../utils/salespersonName';
import { apiRequest } from './client';
import type { QuotationExportStatus } from './exports';

interface ApiQuotationArchive {
  job_id: string;
  version_no: number;
  status: QuotationExportStatus;
  document_id?: string | null;
  remote_status?: ArchiveRemoteStatus | null;
  error_code?: string | null;
  error_message?: string | null;
}

export interface QuotationArchiveCheck {
  job_id: string | null;
  version_no: number;
  remote_status: ArchiveRemoteStatus | null;
}

function mapArchive(
  archive: ApiQuotationArchive | null | undefined,
  versionNo?: number,
): QuotationArchive | undefined {
  if (!archive || archive.version_no !== versionNo) return undefined;
  return {
    jobId: archive.job_id,
    versionNo: archive.version_no,
    status: archive.status,
    documentId: archive.document_id,
    remoteStatus: archive.remote_status,
    errorCode: archive.error_code,
    errorMessage: archive.error_message,
  };
}

interface ApiQuotationItem {
  id?: string;
  line_no: number;
  type: string;
  item_id?: string | null;
  currency?: string | null;
  name?: string | null;
  description?: string | null;
  qty: number | string;
  list_price: number | string;
  discount_percent: number | string;
  net_unit_price: number | string;
  extended_price: number | string;
}

interface ApiQuotationVersion {
  approval_status?: string;
  id: string;
  version_no: number;
  status: string;
  notes: string;
  operator_email?: string | null;
  created_at: string;
  currency?: string | null;
  grand_total?: number | string | null;
  snapshot?: Record<string, unknown> | null;
  feishu_archive?: ApiQuotationArchive | null;
  feishu_pdf_document_id?: string | null;
}

interface ApiQuotation {
  approval_status?: string;
  id: string;
  quote_no: string | null;
  display_quote_no?: string;
  draft_quote_no?: string | null;
  numbering_mode?: 'auto' | 'custom';
  source_quote_no?: string;
  status: string;
  version_current: number;
  source_type: 'manual' | 'document_import';
  source_document_type?: 'excel' | 'pdf' | null;
  product_line: string;
  product_line_name?: string;
  project_name: string;
  currency: string;
  payment_term_option: string;
  payment_terms: string;
  quote_date: string;
  expire_date: string;
  tax_label: string;
  tax_calculation_mode?: 'add' | 'subtract';
  input_decimals?: Record<string, string>;
  vat_rate: number | string;
  hide_zero_vat_subtotal?: boolean;
  vat_amount: number | string;
  deduction_amount: number | string;
  software_subtotal: number | string;
  others_subtotal: number | string;
  subtotal_before_vat: number | string;
  grand_total: number | string;
  custom_total_label?: string | null;
  custom_total_amount?: number | string | null;
  custom_total_currency?: string | null;
  remarks_disclaimer?: string | null;
  issuer_company_name: string;
  issuer_contact_name: string;
  issuer_contact_email: string;
  issuer_contact_title: string;
  issuer_signature?: string | null;
  client_company: string;
  contact_person: string;
  email: string;
  billing_company: string;
  billing_contact: string;
  billing_email: string;
  created_by_email?: string | null;
  feishu_file_token?: string | null;
  feishu_url?: string | null;
  feishu_path?: string | null;
  feishu_uploaded_at?: string | null;
  feishu_document_id?: string | null;
  feishu_excel_file_token?: string | null;
  feishu_excel_url?: string | null;
  feishu_excel_document_id?: string | null;
  feishu_excel_path?: string | null;
  feishu_excel_uploaded_at?: string | null;
  feishu_pdf_file_token?: string | null;
  feishu_pdf_url?: string | null;
  feishu_pdf_document_id?: string | null;
  feishu_pdf_path?: string | null;
  feishu_pdf_uploaded_at?: string | null;
  feishu_archive?: ApiQuotationArchive | null;
  created_at: string;
  updated_at: string;
  items: ApiQuotationItem[];
  versions?: ApiQuotationVersion[];
  preview_pdf_id?: string | null;
}

interface ApiQuotationListItem {
  approval_note?: string | null;
  can_submit?: boolean;
  approval_step?: string;
  can_withdraw?: boolean;
  approval_status?: string;
  id: string;
  quote_no: string | null;
  display_quote_no: string;
  draft_quote_no?: string | null;
  numbering_mode?: 'auto' | 'custom';
  project_name: string;
  client_company: string;
  contact_person: string;
  quote_date?: string | null;
  issuer_contact_name: string;
  created_at: string;
  currency: string;
  grand_total: number | string;
  status: string;
  version_current?: number;
  source_type: 'manual' | 'document_import';
  source_document_type?: 'excel' | 'pdf' | null;
  source_document?: {
    id: string;
    doc_type: 'excel' | 'pdf';
    file_name: string;
    version_no: number;
  } | null;
  available_versions?: Array<{
    version_no: number;
    status: string;
    created_at: string;
  }>;
  product_line: string;
  product_line_name?: string;
  item_count: number;
  latest_excel_document_id?: string | null;
  latest_pdf_document_id?: string | null;
  feishu_archive?: ApiQuotationArchive | null;
}

interface ApiQuotationFormContextItem {
  id: string;
  quote_no: string | null;
  display_quote_no: string;
  draft_quote_no?: string | null;
  numbering_mode?: 'auto' | 'custom';
  project_name: string;
  client_company: string;
  contact_person: string;
  email: string;
  product_line: string;
  product_line_name?: string;
  billing_company: string;
  billing_contact: string;
  billing_email: string;
  currency: string;
  tax_label: string;
  issuer_contact_name: string;
  issuer_contact_email: string;
  created_by_email?: string | null;
  created_at: string;
}

interface ApiLineItemDescriptionHistory {
  type: 'Software' | 'Other';
  description: string;
  list_price: number | string;
  entered_price?: string;
  currency: Quotation['currency'];
}

export interface QuotationFormContextResult {
  quotations: Quotation[];
  lineItemHistory: LineItemDescriptionHistory[];
  quoteNumbers: string[];
}

export interface QuotationListParams {
  page?: number;
  pageSize?: 10 | 20 | 50;
  search?: string;
  status?: Quotation['status'];
  productLine?: string;
  sourceType?: 'manual' | 'document_import';
  currency?: string;
  salesperson?: string;
  createdFrom?: string;
  createdTo?: string;
}

export interface QuotationListResult {
  items: Quotation[];
  productLines: string[];
  currencies: string[];
  salespeople: SalespersonOption[];
  total: number;
  page: number;
  pageSize: 10 | 20 | 50;
  totalPages: number;
}

function toNumber(value: unknown): number {
  return Number(value || 0);
}

const STATUS_TO_API: Record<Quotation['status'], string> = {
  Draft: 'draft',
  Generated: 'generated',
  Uploaded: 'uploaded',
  Sent: 'sent',
  Accepted: 'accepted',
  Rejected: 'rejected',
  Expired: 'expired',
  Cancelled: 'cancelled',
};

const API_TO_STATUS: Record<string, Quotation['status']> = {
  draft: 'Draft',
  generated: 'Generated',
  uploaded: 'Uploaded',
  sent: 'Sent',
  accepted: 'Accepted',
  rejected: 'Rejected',
  expired: 'Expired',
  cancelled: 'Cancelled',
};

function mapStatus(status: string): Quotation['status'] {
  return API_TO_STATUS[status.toLowerCase()] || 'Draft';
}

function mapStatusToApi(status: Quotation['status']): string {
  return STATUS_TO_API[status] || 'draft';
}

function formatVersionTime(value?: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  const hh = String(date.getHours()).padStart(2, '0');
  const mm = String(date.getMinutes()).padStart(2, '0');
  const ss = String(date.getSeconds()).padStart(2, '0');
  return `${y}-${m}-${d} ${hh}:${mm}:${ss}`;
}

function mapApiItem(item: ApiQuotationItem | Record<string, unknown>): QuotationLineItem {
  const row = item as Record<string, unknown>;
  const typeValue = String(row.type || 'Software');
  return {
    id: String(row.id || row.line_no || ''),
    type: (typeValue as QuotationLineItem['type']) || 'Software',
    itemId: String(row.item_id || row.itemId || ''),
    name: String(row.name || ''),
    description: String(row.description || ''),
    currency: ['CNY', 'USD', 'EUR', 'MYR', 'HKD'].includes(
      String(row.currency || '').toUpperCase(),
    )
      ? String(row.currency).toUpperCase() as QuotationLineItem['currency']
      : undefined,
    inputDecimals: row.input_decimals as QuotationLineItem['inputDecimals'],
    priceCandidateKey: String(row.price_candidate_key || ''),
    listPrice: toNumber(row.list_price ?? row.listPrice),
    discountPercent: toNumber(row.discount_percent ?? row.discountPercent),
    qty: toNumber(row.qty),
    netUnitPrice: toNumber(row.net_unit_price ?? row.netUnitPrice),
    extendedPrice: toNumber(row.extended_price ?? row.extendedPrice),
  };
}

function snapText(
  snap: Record<string, unknown>,
  snake: string,
  camel: string,
): string {
  const value = snap[snake] ?? snap[camel];
  if (value == null) return '';
  return String(value);
}

function snapNumber(
  snap: Record<string, unknown>,
  snake: string,
  camel: string,
): number {
  return toNumber(snap[snake] ?? snap[camel]);
}

function totalsFromItems(
  items: QuotationLineItem[],
  vatRate: number,
  deductionAmount = 0,
): Pick<
  QuoteVersion,
  | 'softwareSubtotal'
  | 'othersSubtotal'
  | 'subtotalBeforeVat'
  | 'vatAmount'
  | 'deductionAmount'
  | 'grandTotal'
> {
  const softwareSubtotal = items
    .filter((item) => item.type === 'Software')
    .reduce((sum, item) => sum + item.extendedPrice, 0);
  const othersSubtotal = items
    .filter((item) => item.type !== 'Software')
    .reduce((sum, item) => sum + item.extendedPrice, 0);
  const subtotalBeforeVat = softwareSubtotal + othersSubtotal;
  const vatAmount = (subtotalBeforeVat * vatRate) / 100;
  return {
    softwareSubtotal,
    othersSubtotal,
    subtotalBeforeVat,
    vatAmount,
    deductionAmount,
    grandTotal: subtotalBeforeVat + vatAmount - deductionAmount,
  };
}

function mapApiVersion(version: ApiQuotationVersion): QuoteVersion {
  const snap = (version.snapshot || {}) as Record<string, unknown>;
  const rawItems = snap.items;
  const snapshotCurrency =
    snapText(snap, 'currency', 'currency') || version.currency || ''
  const items = Array.isArray(rawItems)
    ? rawItems.map((item) => {
      const mapped = mapApiItem(item as ApiQuotationItem)
      return {
      ...mapped,
      currency: mapped.currency
        || (['CNY', 'USD', 'EUR', 'MYR', 'HKD'].includes(
          snapshotCurrency.toUpperCase(),
        )
          ? snapshotCurrency.toUpperCase() as QuotationLineItem['currency']
          : 'USD'),
      }
    })
    : [];
  const vatRate = snapNumber(snap, 'vat_rate', 'vatRate');
  const deductionAmount = snapNumber(
    snap,
    'deduction_amount',
    'deductionAmount',
  );
  const storedTotals = {
    softwareSubtotal: snapNumber(snap, 'software_subtotal', 'softwareSubtotal'),
    othersSubtotal: snapNumber(snap, 'others_subtotal', 'othersSubtotal'),
    subtotalBeforeVat: snapNumber(
      snap,
      'subtotal_before_vat',
      'subtotalBeforeVat',
    ),
    vatAmount: snapNumber(snap, 'vat_amount', 'vatAmount'),
    deductionAmount,
    grandTotal:
      snapNumber(snap, 'grand_total', 'grandTotal')
      || Number(version.grand_total || 0),
  };
  const derivedTotals = totalsFromItems(items, vatRate, deductionAmount);
  const useDerived =
    items.length > 0 &&
    storedTotals.grandTotal === 0 &&
    derivedTotals.grandTotal > 0;
  const totals = useDerived ? derivedTotals : storedTotals;

  return {
    id: version.id,
    quoteNo: snapText(snap, 'quote_no', 'quoteNo'),
    versionNo: `V${version.version_no}`,
    versionNumber: version.version_no,
    feishuArchive: mapArchive(version.feishu_archive, version.version_no),
    feishuPdfDocumentId: version.feishu_pdf_document_id || undefined,
    updateTime: formatVersionTime(version.created_at),
    operator: version.operator_email || '',
    approvalStatus: version.approval_status,
    status: mapStatus(
      String(version.status || snap.status || 'draft'),
    ),
    notes: version.notes || '',
    inputDecimals: snap.input_decimals as Quotation['inputDecimals'],
    items,
    projectName: snapText(snap, 'project_name', 'projectName'),
    clientCompany: snapText(snap, 'client_company', 'clientCompany'),
    contactPerson: snapText(snap, 'contact_person', 'contactPerson'),
    email: snapText(snap, 'email', 'email'),
    productLine: snapText(snap, 'product_line', 'productLine'),
    productLineName: snapText(
      snap,
      'product_line_name',
      'productLineName',
    ),
    billingCompany: snapText(snap, 'billing_company', 'billingCompany'),
    billingContact: snapText(snap, 'billing_contact', 'billingContact'),
    billingEmail: snapText(snap, 'billing_email', 'billingEmail'),
    region: '',
    industry: '',
    salesperson: snapText(snap, 'issuer_contact_name', 'issuerContactName'),
    createdByEmail:
      snapText(snap, 'created_by_email', 'createdByEmail') || undefined,
    currency:
      (snapText(snap, 'currency', 'currency') as Quotation['currency']) ||
      version.currency ||
      'USD',
    paymentTermOption: snapText(
      snap,
      'payment_term_option',
      'paymentTermOption',
    ) as Quotation['paymentTermOption'],
    paymentTerms: snapText(snap, 'payment_terms', 'paymentTerms'),
    quoteDate: snapText(snap, 'quote_date', 'quoteDate') || undefined,
    expireDate: snapText(snap, 'expire_date', 'expireDate') || undefined,
    remarksDisclaimer: snapText(
      snap,
      'remarks_disclaimer',
      'remarksDisclaimer',
    ),
    issuerCompanyName: snapText(
      snap,
      'issuer_company_name',
      'issuerCompanyName',
    ),
    issuerContactName: snapText(
      snap,
      'issuer_contact_name',
      'issuerContactName',
    ),
    issuerContactEmail: snapText(
      snap,
      'issuer_contact_email',
      'issuerContactEmail',
    ),
    issuerContactTitle: snapText(
      snap,
      'issuer_contact_title',
      'issuerContactTitle',
    ),
    issuerSignature: snapText(snap, 'issuer_signature', 'issuerSignature'),
    taxLabel: snapText(snap, 'tax_label', 'taxLabel'),
    vatRate,
    hideZeroVatSubtotal: snap.hide_zero_vat_subtotal === true,
    ...totals,
    snapshotLoaded: Boolean(version.snapshot),
  };
}

export function mapApiQuotation(api: ApiQuotation): Quotation {
  return {
    id: api.id,
    quoteNo:
      api.display_quote_no
      || api.source_quote_no
      || api.quote_no
      || api.draft_quote_no
      || '',
    quoteNoMode: api.numbering_mode,
    sourceType: api.source_type || 'manual',
    sourceDocumentType: api.source_document_type || undefined,
    versionCurrent: api.version_current || 0,
    projectName: api.project_name,
    clientCompany: api.client_company,
    contactPerson: api.contact_person,
    email: api.email,
    productLine: api.product_line,
    productLineName: api.product_line_name,
    billingCompany: api.billing_company,
    billingContact: api.billing_contact,
    billingEmail: api.billing_email,
    region: '',
    industry: '',
    salesperson: formatSalespersonName(api.issuer_contact_name),
    createdByEmail: api.created_by_email || undefined,
    currency: (api.currency as Quotation['currency']) || 'USD',
    paymentTermOption: api.payment_term_option as Quotation['paymentTermOption'],
    paymentTerms: api.payment_terms,
    quoteDate: api.quote_date,
    expireDate: api.expire_date,
    remarksDisclaimer: api.remarks_disclaimer ?? '',
    issuerCompanyName: api.issuer_company_name,
    issuerContactName: api.issuer_contact_name,
    issuerContactEmail: api.issuer_contact_email,
    issuerContactTitle: api.issuer_contact_title,
    issuerSignature: api.issuer_signature ?? '',
    status: mapStatus(api.status),
    approvalStatus: api.approval_status,
    items: (api.items || []).map((item) => {
      const mapped = mapApiItem(item)
      return {
      ...mapped,
      currency: mapped.currency
        || (['CNY', 'USD', 'EUR', 'MYR', 'HKD'].includes(
          String(api.currency || '').toUpperCase(),
        )
          ? String(api.currency).toUpperCase() as QuotationLineItem['currency']
          : 'USD'),
      }
    }),
    softwareSubtotal: toNumber(api.software_subtotal),
    othersSubtotal: toNumber(api.others_subtotal),
    subtotalBeforeVat: toNumber(api.subtotal_before_vat),
    taxLabel: api.tax_label,
    taxCalculationMode: api.tax_calculation_mode || 'add',
    inputDecimals: api.input_decimals,
    vatRate: toNumber(api.vat_rate),
    hideZeroVatSubtotal: api.hide_zero_vat_subtotal === true,
    vatAmount: toNumber(api.vat_amount),
    deductionAmount: toNumber(api.deduction_amount),
    grandTotal: toNumber(api.grand_total),
    customTotalLabel: api.custom_total_label || '',
    customTotalAmount: toNumber(api.custom_total_amount),
    customTotalCurrency: api.custom_total_currency || 'USD',
    createdAt: api.created_at,
    updatedAt: api.updated_at,
    feishuFileToken: api.feishu_file_token || undefined,
    feishuUrl: api.feishu_url || undefined,
    feishuPath: api.feishu_path || undefined,
    feishuUploadedAt: api.feishu_uploaded_at || undefined,
    feishuDocumentId: api.feishu_document_id || undefined,
    feishuExcelFileToken: api.feishu_excel_file_token || undefined,
    feishuExcelUrl: api.feishu_excel_url || undefined,
    feishuExcelDocumentId: api.feishu_excel_document_id || undefined,
    feishuExcelPath: api.feishu_excel_path || undefined,
    feishuExcelUploadedAt: api.feishu_excel_uploaded_at || undefined,
    feishuPdfFileToken: api.feishu_pdf_file_token || undefined,
    feishuPdfUrl: api.feishu_pdf_url || undefined,
    feishuPdfDocumentId: api.feishu_pdf_document_id || undefined,
    feishuPdfPath: api.feishu_pdf_path || undefined,
    feishuPdfUploadedAt: api.feishu_pdf_uploaded_at || undefined,
    feishuArchive: mapArchive(api.feishu_archive, api.version_current),
    previewPdfId: api.preview_pdf_id || undefined,
    versions: (api.versions || []).map(mapApiVersion),
  };
}

function mapApiQuotationListItem(api: ApiQuotationListItem): Quotation {
  return {
    id: api.id,
    quoteNo: api.display_quote_no || api.quote_no || api.draft_quote_no || '',
    quoteNoMode: api.numbering_mode,
    sourceType: api.source_type || 'manual',
    versionCurrent: api.version_current,
    sourceDocumentType: api.source_document_type || undefined,
    sourceDocument: api.source_document
      ? {
          id: api.source_document.id,
          docType: api.source_document.doc_type,
          fileName: api.source_document.file_name,
          versionNo: api.source_document.version_no,
        }
      : undefined,
    availableVersions: (api.available_versions || []).map((version) => ({
      versionNo: version.version_no,
      status: version.status,
      createdAt: version.created_at,
    })),
    projectName: api.project_name,
    clientCompany: api.client_company,
    contactPerson: api.contact_person,
    email: '',
    productLine: api.product_line,
    productLineName: api.product_line_name,
    region: '',
    industry: '',
    salesperson: formatSalespersonName(api.issuer_contact_name),
    currency: (api.currency as Quotation['currency']) || 'USD',
    paymentTerms: '',
    status: mapStatus(api.status),
    approvalStep: api.approval_step,
    approvalNote: api.approval_note,
    canSubmit: api.can_submit,
    canWithdraw: api.can_withdraw,
    approvalStatus: api.approval_status,
    items: [],
    itemCount: Number(api.item_count || 0),
    softwareSubtotal: 0,
    othersSubtotal: 0,
    subtotalBeforeVat: 0,
    vatRate: 0,
    vatAmount: 0,
    deductionAmount: 0,
    grandTotal: toNumber(api.grand_total),
    quoteDate: api.quote_date || undefined,
    createdAt: api.created_at,
    feishuExcelDocumentId:
      api.latest_excel_document_id || undefined,
    feishuPdfDocumentId: api.latest_pdf_document_id || undefined,
    feishuArchive: mapArchive(api.feishu_archive, api.version_current),
  };
}

function mapApiQuotationFormContextItem(
  api: ApiQuotationFormContextItem,
): Quotation {
  return {
    id: api.id,
    quoteNo: api.display_quote_no || api.quote_no || api.draft_quote_no || '',
    quoteNoMode: api.numbering_mode,
    projectName: api.project_name,
    clientCompany: api.client_company,
    contactPerson: api.contact_person,
    email: api.email,
    productLine: api.product_line,
    productLineName: api.product_line_name,
    billingCompany: api.billing_company,
    billingContact: api.billing_contact,
    billingEmail: api.billing_email,
    region: '',
    industry: '',
    salesperson: formatSalespersonName(api.issuer_contact_name),
    issuerContactEmail: api.issuer_contact_email,
    createdByEmail: api.created_by_email || undefined,
    sourceType: 'manual',
    currency: (api.currency as Quotation['currency']) || 'USD',
    paymentTerms: '',
    taxLabel: api.tax_label,
    status: 'Draft',
    items: [],
    softwareSubtotal: 0,
    othersSubtotal: 0,
    subtotalBeforeVat: 0,
    vatRate: 0,
    vatAmount: 0,
    deductionAmount: 0,
    grandTotal: 0,
    createdAt: api.created_at,
  };
}

export function mapQuotationToCreatePayload(quote: Quotation) {
  return {
    quote_no:
      quote.status === 'Draft' ? undefined : quote.quoteNo || undefined,
    draft_quote_no:
      quote.status === 'Draft' ? quote.quoteNo || '' : undefined,
    numbering_mode: quote.quoteNoMode || 'auto',
    product_line: quote.productLine || 'BDR',
    product_line_name: quote.productLineName || '',
    project_name: quote.projectName,
    currency: quote.currency,
    payment_term_option: quote.paymentTermOption || 'CIA',
    payment_terms: quote.paymentTerms,
    quote_date: quote.quoteDate,
    expire_date: quote.expireDate,
    tax_label: quote.taxLabel || 'VAT',
    tax_calculation_mode: quote.taxCalculationMode || 'add',
    vat_rate: quote.inputDecimals?.vat_rate || (quote.vatRate ?? 0),
    deduction_amount: quote.inputDecimals?.deduction_amount || (quote.deductionAmount ?? 0),
    custom_total_label: quote.customTotalLabel || '',
    custom_total_amount: quote.inputDecimals?.custom_total_amount || (quote.customTotalAmount ?? 0),
    custom_total_currency: quote.customTotalCurrency || 'USD',
    remarks_disclaimer: quote.remarksDisclaimer || '',
    issuer_company_name: quote.issuerCompanyName || 'OnePro Cloud Limited',
    issuer_contact_name: quote.issuerContactName || quote.salesperson,
    issuer_contact_email: quote.issuerContactEmail || '',
    issuer_contact_title: quote.issuerContactTitle || '',
    issuer_signature: quote.issuerSignature || '',
    client_company: quote.clientCompany,
    contact_person: quote.contactPerson,
    email: quote.email,
    billing_company: quote.billingCompany || quote.clientCompany,
    billing_contact: quote.billingContact || quote.contactPerson,
    billing_email: quote.billingEmail || quote.email,
    created_by_email: quote.createdByEmail,
    status: mapStatusToApi(quote.status),
    items: quote.items.map((item, index) => ({
      line_no: index + 1,
      type: item.type,
      item_id: item.itemId || null,
      currency: item.currency || quote.currency || 'USD',
      name: item.name || null,
      description: item.description || null,
      qty: item.inputDecimals?.qty ?? item.qty,
      list_price: item.inputDecimals?.list_price ?? item.listPrice,
      ...(item.priceCandidateKey ? { price_candidate_key: item.priceCandidateKey } : {}),
      ...(item.rememberListPrice ? { remember_list_price: true } : {}),
      discount_percent: item.inputDecimals?.discount_percent || item.discountPercent,
      net_unit_price: item.netUnitPrice,
      extended_price: item.extendedPrice,
    })),
  };
}

export async function listQuotations(
  params: QuotationListParams = {},
): Promise<QuotationListResult> {
  const query = new URLSearchParams();
  query.set('page', String(params.page || 1));
  query.set('page_size', String(params.pageSize || 10));
  if (params.search?.trim()) query.set('search', params.search.trim());
  if (params.status) query.set('status', mapStatusToApi(params.status));
  if (params.productLine) {
    query.set('product_line_name', params.productLine);
  }
  if (params.sourceType) query.set('source_type', params.sourceType);
  if (params.currency) query.set('currency', params.currency);
  if (params.salesperson) query.set('salesperson', params.salesperson);
  if (params.createdFrom) query.set('created_from', params.createdFrom);
  if (params.createdTo) query.set('created_to', params.createdTo);
  const data = await apiRequest<{
    items: ApiQuotationListItem[];
    total: number;
    page: number;
    page_size: 10 | 20 | 50;
    total_pages: number;
    facets?: {
      product_lines?: string[];
      currencies?: string[];
      salespeople?: string[];
      salesperson_options?: SalespersonOption[];
    };
  }>(`/quotations?${query.toString()}`);
  return {
    items: data.items.map(mapApiQuotationListItem),
    productLines: data.facets?.product_lines || [],
    currencies: data.facets?.currencies || [],
    salespeople: data.facets?.salesperson_options ??
      (data.facets?.salespeople || []).map((value) => ({ value, label: value })),
    total: data.total,
    page: data.page,
    pageSize: data.page_size,
    totalPages: data.total_pages,
  };
}

export async function getQuotation(
  quoteId: string,
  previewPdf = false,
): Promise<Quotation> {
  const suffix = previewPdf ? '?preview=pdf' : '';
  const data = await apiRequest<ApiQuotation>(
    `/quotations/${quoteId}${suffix}`,
    previewPdf ? { cache: 'no-store' } : {},
  );
  return mapApiQuotation(data);
}

export async function getQuotationVersion(
  quoteId: string,
  versionId: string,
): Promise<QuoteVersion> {
  const data = await apiRequest<ApiQuotationVersion>(
    `/quotations/${quoteId}/versions/${versionId}`,
  )
  return mapApiVersion(data)
}

export async function copyQuotation(quoteId: string): Promise<Quotation> {
  const copied = await apiRequest<ApiQuotation>(
    `/quotations/${quoteId}/copy`,
    { method: 'POST' },
  );
  return mapApiQuotation(copied);
}

export function getDescriptionPrices(): Promise<DescriptionPricePreference[]> {
  return apiRequest('/quotations/description-prices')
}

export interface HiddenQuoteDescription {
  category: 'Software' | 'Others'
  description: string
}

export function getHiddenQuoteDescriptions(): Promise<HiddenQuoteDescription[]> {
  return apiRequest('/quotations/hidden-descriptions')
}

export function hideQuoteDescription(preference: HiddenQuoteDescription): Promise<void> {
  return apiRequest('/quotations/hidden-descriptions', {
    method: 'POST',
    body: JSON.stringify(preference),
  })
}

export async function getQuotationFormContext(
  page = 1,
  pageSize = 20,
): Promise<QuotationFormContextResult & { hasMore: boolean; page: number }> {
  const data = await apiRequest<{
    items: ApiQuotationFormContextItem[];
    line_item_history: ApiLineItemDescriptionHistory[];
    quote_numbers: string[];
    page: number;
    has_more: boolean;
  }>(`/quotations/form-context?page=${page}&page_size=${pageSize}`);
  return {
    quotations: data.items.map(mapApiQuotationFormContextItem),
    lineItemHistory: (data.line_item_history || []).map((item) => ({
      type: item.type,
      description: item.description,
      listPrice: toNumber(item.list_price),
      listPriceRaw: item.entered_price ?? String(item.list_price),
      currency: item.currency,
    })),
    quoteNumbers: data.quote_numbers || [],
    hasMore: data.has_more,
    page: data.page,
  };
}

export async function createQuotation(
  quote: Quotation,
  copyFromId?: string,
  willGenerate = false,
): Promise<Quotation> {
  const created = await apiRequest<ApiQuotation>('/quotations', {
    method: 'POST',
    body: JSON.stringify({
      ...mapQuotationToCreatePayload(quote),
      ...(copyFromId ? { copy_from_id: copyFromId } : {}),
      ...(willGenerate ? { will_generate: true, defer_approval: true } : {}),
    }),
  });
  return mapApiQuotation(created);
}

export async function updateQuotation(
  quote: Quotation,
  options?: { notes?: string; deferApproval?: boolean },
): Promise<Quotation> {
  const payload = {
    ...mapQuotationToCreatePayload(quote),
    ...(options?.notes ? { notes: options.notes } : {}),
    ...(options?.deferApproval ? { defer_approval: true } : {}),
  };
  const updated = await apiRequest<ApiQuotation>(`/quotations/${quote.id}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
  return mapApiQuotation(updated);
}

export async function generateQuotation(
  quoteId: string,
  options?: {
    quoteNoMode?: 'auto' | 'custom'
    draftQuoteNo?: string
  },
): Promise<Quotation> {
  const generated = await apiRequest<ApiQuotation>(`/quotations/${quoteId}/generate`, {
    method: 'POST',
    body: JSON.stringify({
      notes: 'Generated quotation',
      defer_approval: true,
      numbering_mode: options?.quoteNoMode,
      draft_quote_no: options?.draftQuoteNo,
    }),
  });
  return mapApiQuotation(generated);
}

export function checkQuotationArchive(
  quoteId: string, signal?: AbortSignal, versionNo?: number,
) {
  const version = versionNo === undefined ? '' : `?version=${versionNo}`
  return apiRequest<QuotationArchiveCheck>(
    `/quotations/${encodeURIComponent(quoteId)}/feishu-archive${version}`,
    { method: 'POST', signal },
  )
}

export function getQuotationDeleteImpact(quoteId: string) {
  return apiRequest<{ deletes_feishu_files: boolean }>(
    `/quotations/${encodeURIComponent(quoteId)}/feishu-archive`,
  )
}

export async function deleteQuotation(quoteId: string, deletesFeishuFiles?: boolean): Promise<void> {
  const query = deletesFeishuFiles === undefined
    ? ''
    : `?deletes_feishu_files=${deletesFeishuFiles}`
  await apiRequest<void>(`/quotations/${encodeURIComponent(quoteId)}${query}`, {
    method: 'DELETE',
  });
}

export { mapStatusToApi };
