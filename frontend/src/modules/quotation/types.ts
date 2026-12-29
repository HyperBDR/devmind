/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */

export type ItemType = 'Software' | 'Service' | 'Other';
export type LineItemCurrency = 'CNY' | 'USD' | 'EUR' | 'MYR' | 'HKD';

export type QuoteStatus = 'Draft' | 'Generated' | 'Uploaded' | 'Sent' | 'Accepted' | 'Rejected' | 'Expired' | 'Cancelled';
export type QuoteProductLine = string;
export type PaymentTermOption = 'CIA' | 'NET 30' | 'NET 45' | 'NET 60' | 'Mixed' | 'Others';
export type TaxCalculationMode = 'add' | 'subtract';

export interface ProductLineOption {
  value: QuoteProductLine;
  label: string;
}

export interface QuotationLineItem {
  id: string;
  type: ItemType;
  itemId: string; // Legacy catalog reference. New quotes use manual line entry.
  name: string;
  description?: string;
  currency?: LineItemCurrency;
  inputDecimals?: Record<string, string>;
  priceCandidateKey?: string;
  priceMemoryBaseline?: string;
  rememberListPrice?: boolean;
  listPrice: number;
  discountPercent: number; // 0 - 100
  qty: number;
  netUnitPrice: number; // listPrice * (1 - discountPercent / 100)
  extendedPrice: number; // netUnitPrice * qty
}

export interface QuoteVersion {
  approvalStatus?: string;
  quoteNo?: string;
  id: string;
  versionNo: string;
  versionNumber?: number;
  feishuPdfDocumentId?: string;
  updateTime: string;
  operator: string;
  status: QuoteStatus;
  grandTotal: number;
  notes: string;
  items: QuotationLineItem[];
  projectName: string;
  clientCompany: string;
  contactPerson: string;
  email: string;
  productLine?: QuoteProductLine;
  productLineName?: string;
  billingCompany?: string;
  billingContact?: string;
  billingEmail?: string;
  region: string;
  industry: string;
  salesperson: string;
  createdByEmail?: string;
  currency: string;
  paymentTermOption?: PaymentTermOption;
  paymentTerms: string;
  quoteDate?: string;
  expireDate?: string;
  remarksDisclaimer?: string;
  issuerCompanyName?: string;
  issuerContactName?: string;
  issuerContactEmail?: string;
  issuerContactTitle?: string;
  issuerSignature?: string;
  softwareSubtotal: number;
  othersSubtotal: number;
  subtotalBeforeVat: number;
  taxLabel?: string;
  taxCalculationMode?: TaxCalculationMode;
  inputDecimals?: Record<string, string>;
  vatRate: number;
  hideZeroVatSubtotal?: boolean;
  vatAmount: number;
  deductionAmount: number;
  customTotalLabel?: string;
  customTotalAmount?: number;
  customTotalCurrency?: string;
  excelGeneratedAt?: string;
  excelFileName?: string;
  snapshotLoaded?: boolean;
  feishuArchive?: QuotationArchive;
}

export interface Quotation {
  approvalStep?: string;
  approvalNote?: string | null;
  canSubmit?: boolean;
  canWithdraw?: boolean;
  approvalStatus?: string;
  id: string;
  quoteNo: string;
  quoteNoMode?: 'auto' | 'custom';
  sourceType?: 'manual' | 'document_import';
  sourceDocumentType?: 'excel' | 'pdf';
  sourceDocument?: {
    id: string;
    docType: 'excel' | 'pdf';
    fileName: string;
    versionNo: number;
  };
  availableVersions?: Array<{
    versionNo: number;
    status: string;
    createdAt: string;
  }>;
  versionCurrent?: number;
  previewPdfId?: string;
  projectName: string;
  clientCompany: string;
  contactPerson: string;
  email: string;
  productLine?: QuoteProductLine;
  productLineName?: string;
  billingCompany?: string;
  billingContact?: string;
  billingEmail?: string;
  region: string;
  industry: string;
  salesperson: string;
  createdByEmail?: string;
  currency: string;
  paymentTermOption?: PaymentTermOption;
  paymentTerms: string;
  quoteDate?: string;
  expireDate?: string;
  remarksDisclaimer?: string;
  issuerCompanyName?: string;
  issuerContactName?: string;
  issuerContactEmail?: string;
  issuerContactTitle?: string;
  issuerSignature?: string;
  status: QuoteStatus;
  items: QuotationLineItem[];
  itemCount?: number;
  softwareSubtotal: number;
  othersSubtotal: number;
  subtotalBeforeVat: number;
  taxLabel?: string;
  taxCalculationMode?: TaxCalculationMode;
  inputDecimals?: Record<string, string>;
  vatRate: number;
  hideZeroVatSubtotal?: boolean;
  vatAmount: number;
  deductionAmount: number;
  grandTotal: number;
  customTotalLabel?: string;
  customTotalAmount?: number;
  customTotalCurrency?: string;
  createdAt: string;
  updatedAt?: string;

  // Excel generation metadata
  excelGeneratedAt?: string;
  excelFileName?: string;

  // Feishu simulation data
  feishuFileToken?: string;
  feishuUrl?: string;
  feishuPath?: string;
  feishuUploadedAt?: string;
  feishuDocumentId?: string;
  feishuExcelFileToken?: string;
  feishuExcelUrl?: string;
  feishuExcelDocumentId?: string;
  feishuExcelPath?: string;
  feishuExcelUploadedAt?: string;
  feishuPdfFileToken?: string;
  feishuPdfUrl?: string;
  feishuPdfDocumentId?: string;
  feishuPdfPath?: string;
  feishuPdfUploadedAt?: string;
  feishuArchive?: QuotationArchive;

  // Version history
  versions?: QuoteVersion[];
}

export type ArchiveRemoteStatus = "present" | "missing" | "unknown";

export interface QuotationArchive {
  jobId: string;
  versionNo: number;
  status: import('./api/exports').QuotationExportStatus;
  documentId?: string | null;
  remoteStatus?: ArchiveRemoteStatus | null;
  errorCode?: string | null;
  errorMessage?: string | null;
}

export interface Product {
  id: string;
  name: string;
  code: string;
  listPrice: number;
  currency?: Quotation['currency'];
  category: string;
  description: string;
  prices?: Partial<Record<LineItemCurrency, number>>;
  pricingNote?: string;
  sourceSheet?: string;
  sourceRow?: number;
}

export interface Service {
  id: string;
  name: string;
  code: string;
  listPrice: number;
  currency?: Quotation['currency'];
  unit: string; // e.g., 人天, 项, 月
  description: string;
  prices?: Partial<Record<LineItemCurrency, number>>;
  quantityRange?: string;
  quantityMin?: number;
  quantityMax?: number;
  pricingNote?: string;
  sourceSheet?: string;
  sourceRow?: number;
}

export interface DiscountOption {
  id: string;
  name: string;
  percent: number; // 0 - 100
  condition?: string;
  threshold?: number;
  sourceSheet?: string;
  sourceRow?: number;
}
