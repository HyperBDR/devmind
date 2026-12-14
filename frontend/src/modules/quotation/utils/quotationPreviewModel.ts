import type { Quotation, QuotationLineItem } from '../types';
import { resolveTaxLabel } from './taxLabels';

export const DEFAULT_ISSUER_COMPANY_NAME = 'OnePro Cloud Limited';

export const DEFAULT_REMARKS_DISCLAIMER = `This quotation is based on the information currently provided and collected during the pre-sales stage. Any changes to scope, environment, requirements, or deployment complexity may result in adjustments to pricing and delivery timelines.

The Professional Services scope covers OnePro product-level installation, configuration, and deployment activities only. The customer is responsible for ensuring the target environment is fully prepared prior to implementation, including but not limited to network connectivity, firewall and security policy configuration, required bandwidth, system accessibility, permissions, credentials, and environment readiness.

Any work outside the defined product deployment scope, including infrastructure rectification, network troubleshooting, third-party integration, OS/application-level remediation, or environment preparation, is not included unless otherwise stated.

Please note that the quoted price does not include any cloud resource consumption costs. All prices quoted are exclusive of VAT and any applicable taxes.`;

export interface PreviewUser {
  name: string;
  title: string;
  email: string;
  role?: string;
}

export interface PreviewLineItem extends QuotationLineItem {
  lineNo: number;
}

export interface QuotationPreviewModel {
  quoteNo: string;
  issuerCompanyName: string;
  quoteDate: string;
  validTill: string;
  customerCompany: string;
  contactPerson: string;
  email: string;
  billingCompany: string;
  billingContact: string;
  billingEmail: string;
  projectName: string;
  paymentTerms: string;
  currency: Quotation['currency'];
  currencySymbol: string;
  softwareItems: PreviewLineItem[];
  othersItems: PreviewLineItem[];
  softwareRows: PreviewLineItem[];
  othersRows: PreviewLineItem[];
  showDiscount: boolean;
  showSoftwareDiscount: boolean;
  showOthersDiscount: boolean;
  softwareSubtotal: number;
  othersSubtotal: number;
  subtotalBeforeVat: number;
  taxLabel: string;
  taxCalculationMode: 'add' | 'subtract';
  inputDecimals?: Record<string, string>;
  vatRate: number;
  hideZeroVatSubtotal: boolean;
  vatAmount: number;
  deductionAmount: number;
  grandTotal: number;
  customTotalLabel: string;
  customTotalAmount: number;
  customTotalCurrency: string;
  remarksDisclaimer: string;
  issuerSignature: string;
  signer: PreviewUser;
}

interface BuildOptions {
  currentUser?: PreviewUser;
  today?: Date;
}

const DAY_MS = 24 * 60 * 60 * 1000;

function formatDate(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function normalizeQuoteCurrency(currency: string): string {
  const code = String(currency || '').trim().toUpperCase();
  if (code === 'RMB' || code === '¥' || code === '￥') return 'CNY';
  if (code === 'EURO' || code === 'EUROS' || code === '€') return 'EUR';
  if (code === '£') return 'GBP';
  if (code === 'RM') return 'MYR';
  if (code === 'HK$') return 'HKD';
  return code;
}

export function getCurrencyShortLabel(
  currency: Quotation['currency'] | string
): string {
  const code = normalizeQuoteCurrency(currency);
  if (code === 'MYR') return 'RM';
  return code;
}

export function getCurrencySymbol(
  currency: Quotation['currency'] | string
): string {
  const code = normalizeQuoteCurrency(currency);
  if (code === 'USD') return '$';
  if (code === 'CNY') return '¥';
  if (code === 'EUR') return '€';
  if (code === 'GBP') return '£';
  if (code === 'HKD') return 'HK$';
  if (code === 'MYR') return 'RM';
  return code ? `${code} ` : '';
}

function withLineNumbers(items: QuotationLineItem[]): PreviewLineItem[] {
  return items.map((item, index) => ({
    ...item,
    lineNo: index + 1,
  }));
}

function blankLine(lineNo: number, type: QuotationLineItem['type']): PreviewLineItem {
  return {
    id: `blank-${type}-${lineNo}`,
    type,
    itemId: '',
    name: '',
    description: '',
    listPrice: 0,
    discountPercent: 0,
    qty: 0,
    netUnitPrice: 0,
    extendedPrice: 0,
    lineNo,
  };
}

function fitTemplateRows(items: PreviewLineItem[], count: number, type: QuotationLineItem['type']): PreviewLineItem[] {
  return Array.from(
    { length: Math.max(count, items.length) },
    (_, index) => items[index] || blankLine(index + 1, type),
  );
}

export function resolveIssuerSigner(
  quote: Quotation,
  currentUser?: PreviewUser,
): PreviewUser {
  const isImportedQuotation = quote.sourceType === 'document_import';
  const fallbackUser = isImportedQuotation ? undefined : currentUser;
  const fallbackSalesperson = isImportedQuotation ? '' : quote.salesperson?.trim();
  const fallbackName = isImportedQuotation
    ? ''
    : fallbackUser?.name || fallbackSalesperson || 'Alice Chen';
  const fallbackTitle = isImportedQuotation
    ? ''
    : fallbackUser?.title || 'Sales Manager';
  const fallbackEmail = isImportedQuotation
    ? ''
    : fallbackUser?.email || 'sales@oneprocloud.com';
  return {
    name: quote.issuerContactName?.trim() || fallbackName,
    title: quote.issuerContactTitle?.trim() || fallbackTitle,
    email: quote.issuerContactEmail?.trim() || fallbackEmail,
    role: currentUser?.role,
  };
}

export function buildQuotationPreviewModel(quote: Quotation, options: BuildOptions = {}): QuotationPreviewModel {
  const today = options.today || new Date();
  const quoteDate = quote.quoteDate || formatDate(today);
  const validTill = quote.expireDate || formatDate(new Date(today.getTime() + 30 * DAY_MS));
  const signer = resolveIssuerSigner(quote, options.currentUser);

  const softwareItems = withLineNumbers(
    quote.items.filter(item => item.type === 'Software'),
  );
  const othersItems = withLineNumbers(
    quote.items.filter(item => item.type !== 'Software'),
  );
  const showDiscountForItems = (items: QuotationLineItem[]) => {
    const completedItems = items.filter(
      item => item.name || item.description || Number(item.listPrice) > 0,
    );
    return (
      completedItems.length === 0 ||
      completedItems.some(item => Number(item.discountPercent) > 0)
    );
  };
  const showSoftwareDiscount = showDiscountForItems(softwareItems);
  const showOthersDiscount = showDiscountForItems(othersItems);

  return {
    quoteNo: quote.quoteNo,
    issuerCompanyName: quote.issuerCompanyName ?? DEFAULT_ISSUER_COMPANY_NAME,
    quoteDate,
    validTill,
    customerCompany: quote.clientCompany,
    contactPerson: quote.contactPerson,
    email: quote.email,
    billingCompany: quote.billingCompany || quote.clientCompany,
    billingContact: quote.billingContact || quote.contactPerson,
    billingEmail: quote.billingEmail || quote.email,
    projectName: quote.projectName,
    paymentTerms: quote.paymentTerms,
    currency: quote.currency,
    currencySymbol: getCurrencySymbol(quote.currency),
    softwareItems,
    othersItems,
    softwareRows: fitTemplateRows(softwareItems, 1, 'Software'),
    othersRows: fitTemplateRows(othersItems, 1, 'Other'),
    showDiscount: showSoftwareDiscount || showOthersDiscount,
    showSoftwareDiscount,
    showOthersDiscount,
    softwareSubtotal: quote.softwareSubtotal,
    othersSubtotal: quote.othersSubtotal,
    subtotalBeforeVat:
      quote.subtotalBeforeVat ?? quote.softwareSubtotal + quote.othersSubtotal,
    taxLabel: resolveTaxLabel(quote.taxLabel),
    taxCalculationMode: quote.taxCalculationMode || 'add',
    inputDecimals: quote.inputDecimals,
    vatRate: quote.vatRate ?? 0,
    hideZeroVatSubtotal: quote.hideZeroVatSubtotal === true,
    vatAmount: quote.vatAmount ?? 0,
    deductionAmount: quote.deductionAmount ?? 0,
    grandTotal: quote.grandTotal,
    customTotalLabel: quote.customTotalLabel || '',
    customTotalAmount: quote.customTotalAmount || 0,
    customTotalCurrency: quote.customTotalCurrency || 'USD',
    remarksDisclaimer: quote.remarksDisclaimer ?? '',
    issuerSignature: quote.issuerSignature ?? '',
    signer,
  };
}
