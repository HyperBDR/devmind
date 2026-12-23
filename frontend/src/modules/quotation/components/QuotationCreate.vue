<script setup lang="ts">
import { validEnteredDecimal } from "../utils/enteredDecimals"
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getHiddenQuoteDescriptions, getDescriptionPrices, hideQuoteDescription } from '../api/quotations'
import {
  Briefcase,
  DollarSign,
  FileSpreadsheet,
  FileText,
  Hash,
  Layers,
  PenLine,
  Plus,
  Save,
  Trash2,
  User,
  X,
} from 'lucide-vue-next'
import type {
  ItemType,
  LineItemCurrency,
  PaymentTermOption,
  Product,
  ProductLineOption,
  Quotation,
  QuotationLineItem,
  QuoteProductLine,
  Service,
  DiscountOption,
} from '../types'
import { MOCK_SALESPERSONS } from '../data'
import QuotationPreview from './QuotationPreview.vue'
import QuotationNotesPopover from './QuotationNotesPopover.vue'
import SignaturePicker from './SignaturePicker.vue'
import BaseDatePicker from '@/components/ui/BaseDatePicker.vue'
import { isPositiveIntegerQuantity, quantityInputText } from '../utils/quotationQuantities'
import HistoryTextInput, { type NormalizedHistoryOption } from './HistoryTextInput.vue'
import FormSelect from './FormSelect.vue'
import {
  buildDescriptionHistoryOptions,
  catalogPriceForCurrency,
  descriptionHistoryKey,
  descriptionPriceKey,
  personalDescriptionPrice,
  type DescriptionPricePreference,
  stripDescriptionVmSuffix,
  type LineItemDescriptionHistory,
} from '../utils/descriptionCatalog'
import {
  DEFAULT_ISSUER_COMPANY_NAME,
  DEFAULT_REMARKS_DISCLAIMER,
  getCurrencySymbol,
} from '../utils/quotationPreviewModel'
import {
  DEFAULT_TAX_LABEL,
  getMergedTaxLabelHistory,
  normalizeTaxLabel,
  rememberTaxLabel,
  resolveTaxLabel,
} from '../utils/taxLabels'
import { DEFAULT_PREVIEW_WIDTH_PERCENT, getPreviewWidthPercentFromPointer } from '../utils/resizablePreview'
import {
  dateFromInput,
  getNextAutoQuoteNumber,
  getProductLineDeletionState,
  inferProductLineFromQuoteNumber,
  isProductLinePrefixUnique,
  isProductLinePrefixValid,
  isQuotationNumberUnique,
} from '../utils/quotationNumbering'
import {
  DEFAULT_PAYMENT_TERM_OPTION,
  PAYMENT_TERM_OPTIONS,
  getPaymentTermsValue,
  inferPaymentTermOption,
  isPaymentTermValid,
} from '../utils/paymentTerms'
import {
  calculateLineItemPrices,
  calculateQuotationTotals,
  formatVatRateForInput,
  parseVatRateInput,
} from '../utils/quotationTotals'
import {
  buildCustomerHistory,
  buildBillingHistory,
  type BillingHistoryRecord,
  type CustomerHistoryRecord,
  getCompanyOptions,
  getCompanyOptionContactCount,
  getContactOptions,
  getEmailOptions,
  getBillingCompanyOptions,
  getBillingCompanyOptionContactCount,
  getBillingContactOptions,
  getBillingEmailOptions,
} from '../utils/customerHistory'
import { rememberUserSignature } from '../utils/signatureStorage'
import { quotationSaverName } from '../utils/salespersonName'
import { getSavedContactTitle } from '../utils/contactTitleStorage'
import {
  loadCreateQuoteDraft,
  saveCreateQuoteDraft,
  type CreateQuoteDraft,
} from '../utils/createDraftStorage'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import {
  checkSpelling,
  replaceSpellIssue,
  type SpellIssue,
} from '../utils/spellCheck'

const ADD_PRODUCT_LINE_OPTION = '__add_product_line__'

const props = withDefaults(
  defineProps<{
    products: Product[]
    services: Service[]
    discounts: DiscountOption[]
    quotations: Quotation[]
    existingQuoteNumbers?: string[]
    historyQuotations?: Quotation[]
    lineItemHistory?: LineItemDescriptionHistory[]
    historyHasMore?: boolean
    historyLoading?: boolean
    editingQuote?: Quotation | null
    copyQuote?: Quotation | null
    saving?: boolean
    customerPrefill?: {
      company: string
      contact: string
      email: string
    } | null
    currentUser?: {
      name: string
      title: string
      email: string
      role: string
    }
    productLineOptions: ProductLineOption[]
  }>(),
  {
    historyQuotations: undefined,
    existingQuoteNumbers: () => [],
    lineItemHistory: () => [],
    historyHasMore: false,
    historyLoading: false,
    editingQuote: null,
    copyQuote: null,
    saving: false,
    customerPrefill: null,
  },
)

const emit = defineEmits<{
  saveQuote: [newQuote: Quotation]
  navigateToTab: [tab: string]
  addProductLine: [option: ProductLineOption]
  deleteProductLine: [productLine: QuoteProductLine]
  loadHistoryMore: []
}>()

const { t } = useQuotationI18n()

function formatDateInput(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function getDefaultExpireDate(date = new Date()) {
  return formatDateInput(new Date(date.getTime() + 30 * 24 * 60 * 60 * 1000))
}

function getDefaultIssuerContactTitle() {
  return getSavedContactTitle(props.currentUser?.email) || props.currentUser?.title || ''
}

const quoteNo = ref('')
const quoteNoMode = ref<'auto' | 'custom'>('auto')
const productLine = ref<QuoteProductLine>('BDR')
const projectName = ref('')
const clientCompany = ref('')
const contactPerson = ref('')
const email = ref('')
const billingCompany = ref('')
const billingContact = ref('')
const billingEmail = ref('')
const region = ref('')
const industry = ref('')
const salesperson = ref(MOCK_SALESPERSONS[0])
const currency = ref<string>('USD')
const paymentTermOption = ref<PaymentTermOption>(DEFAULT_PAYMENT_TERM_OPTION)
const paymentTermsCustom = ref('')
const vatRateInput = ref('')
const taxLabel = ref(DEFAULT_TAX_LABEL)
const taxCalculationMode = ref<'add' | 'subtract'>('add')
const deductionAmountInput = ref('')
const customTotalLabel = ref('')
const customTotalAmountInput = ref('')
const customTotalCurrency = ref<string>('USD')
const historySourceQuotations = computed(() => props.historyQuotations ?? props.quotations)
const taxLabelHistory = ref<string[]>(
  getMergedTaxLabelHistory(props.currentUser?.email, historySourceQuotations.value),
)
const quoteDate = ref(formatDateInput(new Date()))
const expireDate = ref(getDefaultExpireDate())
const remarksDisclaimer = ref('')
const issuerCompanyName = ref(DEFAULT_ISSUER_COMPANY_NAME)
const issuerContactName = computed(() => quotationSaverName(props.currentUser?.name))
const issuerContactEmail = computed(() => props.currentUser?.email ?? '')
const issuerContactTitle = ref(getDefaultIssuerContactTitle())
const issuerSignature = ref('')

function restoreIssuerDetails(source: {
  issuerContactEmail?: string
  issuerContactTitle?: string
  issuerSignature?: string
}) {
  const sameAccount = Boolean(issuerContactEmail.value) &&
    issuerContactEmail.value.toLowerCase() ===
      source.issuerContactEmail?.trim().toLowerCase()
  issuerContactTitle.value = sameAccount
    ? source.issuerContactTitle ?? getDefaultIssuerContactTitle()
    : getDefaultIssuerContactTitle()
  issuerSignature.value = (sameAccount ? source.issuerSignature : '') || ''
}
const previewWidthPercent = ref(DEFAULT_PREVIEW_WIDTH_PERCENT)
const isAddingProductLine = ref(false)
const newProductLineLabel = ref('')
const newProductLinePrefix = ref('')
const productLineError = ref('')
const resizeContainerRef = ref<HTMLElement | null>(null)
const errors = ref<Record<string, string>>({})
const dismissedSpellIssues = ref<Set<string>>(new Set())
const applyingCreateDraft = ref(false)
const preferDraftQuoteNo = ref(false)
let createDraftSaveTimer: number | undefined

function sanitizeVatRateInput(value: string): string {
  const numeric = value.replace(/[^\d.]/g, '')
  const [integer = '', ...decimalParts] = numeric.split('.')
  const decimal = decimalParts.join('')
  const hasDecimalPoint = numeric.includes('.')
  const normalizedInteger = integer || (hasDecimalPoint ? '0' : '')
  const normalized = hasDecimalPoint
    ? `${normalizedInteger}.${decimal}`
    : normalizedInteger

  if (normalized && Number(normalized) > 100) return String(Math.min(100, Number(normalized)))
  return normalized
}

function handleVatRateInput(event: Event) {
  const input = event.target as HTMLInputElement
  const sanitized = sanitizeVatRateInput(input.value)
  input.value = sanitized
  vatRateInput.value = sanitized
}

const items = ref<QuotationLineItem[]>([
  {
    id: 'init-item-1',
    type: 'Software',
    itemId: '',
    name: '',
    description: '',
    currency: 'USD',
    listPrice: 0,
    discountPercent: 0,
    qty: 1,
    netUnitPrice: 0,
    extendedPrice: 0,
  },
])

function spellIssueKey(field: string, issue: SpellIssue): string {
  return `${field}:${issue.start}:${issue.word}`
}

function visibleSpellIssues(field: string, text: string): SpellIssue[] {
  return checkSpelling(text).filter(
    (issue) => !dismissedSpellIssues.value.has(spellIssueKey(field, issue)),
  )
}

function dismissSpellIssue(field: string, issue: SpellIssue): void {
  dismissedSpellIssues.value = new Set([
    ...dismissedSpellIssues.value,
    spellIssueKey(field, issue),
  ])
}

function replaceItemSpellIssue(item: QuotationLineItem, issue: SpellIssue): void {
  item.description = replaceSpellIssue(item.description || '', issue)
  dismissedSpellIssues.value = new Set(
    [...dismissedSpellIssues.value].filter(
      (key) => !key.startsWith(`item-${item.id}:`),
    ),
  )
}

function replaceRemarksSpellIssue(issue: SpellIssue): void {
  remarksDisclaimer.value = replaceSpellIssue(remarksDisclaimer.value, issue)
  dismissedSpellIssues.value = new Set(
    [...dismissedSpellIssues.value].filter(
      (key) => !key.startsWith('remarks:'),
    ),
  )
}

const spellIssueCount = computed(() => {
  const itemIssues = items.value.reduce(
    (total, item) => total + visibleSpellIssues(`item-${item.id}`, item.description || '').length,
    0,
  )
  return itemIssues + visibleSpellIssues('remarks', remarksDisclaimer.value).length
})

const paymentTerms = computed(() =>
  getPaymentTermsValue(paymentTermOption.value, paymentTermsCustom.value),
)

const currencyOptions = computed(() => [
  { value: 'CNY', label: 'CNY' },
  { value: 'USD', label: 'USD' },
  { value: 'EUR', label: 'EUR' },
  { value: 'MYR', label: 'MYR' },
  { value: 'HKD', label: 'HKD' },
])

const paymentTermSelectOptions = PAYMENT_TERM_OPTIONS.map((option) => ({
  value: option.value,
  label: option.label,
}))

const existingQuoteNumbers = computed(() =>
  props.existingQuoteNumbers.length > 0
    ? props.existingQuoteNumbers
    : props.quotations
        .map((quote) => quote.quoteNo),
)
const draftLifecycleForm = computed(
  () => !props.editingQuote || props.editingQuote.status === 'Draft',
)
const quoteNoIsUnique = computed(() =>
  draftLifecycleForm.value
    || quoteNoMode.value === 'auto'
    || isQuotationNumberUnique(
      quoteNo.value,
      props.quotations.filter((quote) => quote.status !== 'Draft'),
      props.editingQuote?.id,
    ),
)
const draftSubmittedQuoteNo = computed(() =>
  props.editingQuote && quoteNoMode.value !== 'custom'
    ? props.editingQuote.quoteNo
    : quoteNo.value,
)

const editingQuoteIsFormal = computed(() =>
  Boolean(
    props.editingQuote &&
      props.editingQuote.status !== 'Draft',
  ),
)

const customerHistory = computed(() => buildCustomerHistory(historySourceQuotations.value))
const customerCompanyOptions = computed(() => getCompanyOptions(customerHistory.value))
const customerContactOptions = computed(() =>
  getContactOptions(customerHistory.value, clientCompany.value),
)
const customerEmailOptions = computed(() => getEmailOptions(customerHistory.value, clientCompany.value))
const billingHistory = computed(() => buildBillingHistory(historySourceQuotations.value))
const billingCompanyOptions = computed(() => getBillingCompanyOptions(billingHistory.value))
const billingContactOptions = computed(() =>
  getBillingContactOptions(billingHistory.value, billingCompany.value),
)
const billingEmailOptions = computed(() =>
  getBillingEmailOptions(billingHistory.value, billingCompany.value),
)

const availableProductLineOptions = computed(() => {
  if (props.productLineOptions.some((option) => option.value === productLine.value)) {
    return props.productLineOptions
  }
  return [...props.productLineOptions, { value: productLine.value, label: productLine.value }]
})

const selectedProductLineOption = computed(() =>
  availableProductLineOptions.value.find((option) => option.value === productLine.value),
)

const productLineDeletionState = computed(() =>
  getProductLineDeletionState(productLine.value, availableProductLineOptions.value, props.quotations),
)

const productLineDeleteDisabled = computed(() => !productLineDeletionState.value.canDelete)
const productLineDeleteHint = computed(() => {
  const { reason, usageCount } = productLineDeletionState.value
  if (reason === 'missing') return t('quotation.pages.create.productLineMissing')
  if (reason === 'protected') return t('quotation.pages.create.productLineProtected')
  if (reason === 'used') {
    return t('quotation.pages.create.confirmDeleteProductLineUsage', { count: usageCount })
  }
  return t('quotation.pages.create.deleteProductLine')
})

function historyContactLabel(count: number | undefined) {
  if (count !== undefined) {
    return t('quotation.customerCenter.historyContactCount', { count })
  }
}

const productLineSelectOptions = computed(() => [
  ...availableProductLineOptions.value.map((option) => ({
    value: option.value,
    label: `${option.label} (${option.value})`,
  })),
  { value: ADD_PRODUCT_LINE_OPTION, label: `+ ${t('quotation.pages.create.addProductLine')}` },
])

function regenerateQuoteNo(line = productLine.value, date = quoteDate.value) {
  if (props.editingQuote && editingQuoteIsFormal.value) {
    quoteNo.value = props.editingQuote.quoteNo
    return
  }
  if (props.editingQuote && !draftLifecycleForm.value) {
    quoteNo.value = props.editingQuote.quoteNo
    return
  }
  quoteNo.value = getNextAutoQuoteNumber(line, dateFromInput(date), existingQuoteNumbers.value)
}

function handleAddProductLine() {
  const label = newProductLineLabel.value.trim()
  const prefix = newProductLinePrefix.value.trim()
  if (!label) {
    productLineError.value = t('quotation.pages.create.errors.productLineNameRequired')
    return
  }
  if (!isProductLinePrefixValid(prefix)) {
    productLineError.value = t('quotation.pages.create.errors.productLinePrefixInvalid')
    return
  }
  if (!isProductLinePrefixUnique(prefix, props.productLineOptions)) {
    productLineError.value = t('quotation.pages.create.errors.productLinePrefixDuplicate')
    return
  }
  const option = { value: prefix, label }
  emit('addProductLine', option)
  productLine.value = prefix
  if (!props.editingQuote && quoteNoMode.value === 'auto') {
    quoteNo.value = getNextAutoQuoteNumber(prefix, dateFromInput(quoteDate.value), existingQuoteNumbers.value)
  }
  newProductLineLabel.value = ''
  newProductLinePrefix.value = ''
  productLineError.value = ''
  isAddingProductLine.value = false
}

function handleDeleteProductLine() {
  if (!productLineDeletionState.value.canDelete) return
  const label = selectedProductLineOption.value?.label || productLine.value
  const usageNote =
    productLineDeletionState.value.usageCount > 0
      ? `\n\n${t('quotation.pages.create.confirmDeleteProductLineUsage', {
          count: productLineDeletionState.value.usageCount,
        })}`
      : ''
  const confirmed = window.confirm(
    `${t('quotation.pages.create.confirmDeleteProductLine', {
      label,
      prefix: productLine.value,
    })}${usageNote}`,
  )
  if (!confirmed) return
  const remainingOptions = props.productLineOptions.filter((option) => option.value !== productLine.value)
  const nextProductLine = remainingOptions[0]?.value || 'BDR'
  emit('deleteProductLine', productLine.value)
  productLine.value = nextProductLine
  if (!props.editingQuote && quoteNoMode.value === 'auto') {
    quoteNo.value = getNextAutoQuoteNumber(
      nextProductLine,
      dateFromInput(quoteDate.value),
      existingQuoteNumbers.value,
    )
  }
  productLineError.value = ''
}

function applyCustomerRecord(record: CustomerHistoryRecord) {
  clientCompany.value = record.clientCompany
  contactPerson.value = record.contactPerson
  email.value = record.email
}

function applyCustomerPrefill(prefill: NonNullable<typeof props.customerPrefill>) {
  if (props.editingQuote) return
  clientCompany.value = prefill.company
  contactPerson.value = prefill.contact
  email.value = prefill.email
  billingCompany.value = prefill.company
  billingContact.value = prefill.contact
  billingEmail.value = prefill.email
}

function applyBillingRecord(record: BillingHistoryRecord) {
  billingCompany.value = record.billingCompany
  billingContact.value = record.billingContact
  billingEmail.value = record.billingEmail
}

function handleClientCompanyInput(value: string) {
  clientCompany.value = value
}

function handleClientCompanySelect(option: NormalizedHistoryOption) {
  clientCompany.value = option.value
  const contacts = getContactOptions(customerHistory.value, option.value)
  if (contacts.length === 1) {
    contactPerson.value = contacts[0].contactPerson
    email.value = contacts[0].email
    return
  }
  const stillValid = contacts.some(
    (record) => record.contactPerson === contactPerson.value && record.email === email.value,
  )
  if (!stillValid) {
    contactPerson.value = ''
    email.value = ''
  }
}

function handleContactPersonInput(value: string) {
  contactPerson.value = value
}

function handleContactPersonSelect(option: NormalizedHistoryOption) {
  const record = option.meta as CustomerHistoryRecord | undefined
  if (record) {
    if (!clientCompany.value.trim()) clientCompany.value = record.clientCompany
    contactPerson.value = record.contactPerson
    email.value = record.email
    return
  }
  contactPerson.value = option.value
}

function handleEmailInput(value: string) {
  email.value = value
}

function handleEmailSelect(option: NormalizedHistoryOption) {
  const record = option.meta as CustomerHistoryRecord | undefined
  if (record) applyCustomerRecord(record)
  else email.value = option.value
}

function handleBillingCompanyInput(value: string) {
  billingCompany.value = value
}

function handleBillingCompanySelect(option: NormalizedHistoryOption) {
  billingCompany.value = option.value
  const contacts = getBillingContactOptions(billingHistory.value, option.value)
  if (contacts.length === 1) {
    billingContact.value = contacts[0].billingContact
    billingEmail.value = contacts[0].billingEmail
    return
  }
  const stillValid = contacts.some(
    (record) =>
      record.billingContact === billingContact.value && record.billingEmail === billingEmail.value,
  )
  if (!stillValid) {
    billingContact.value = ''
    billingEmail.value = ''
  }
}

function handleBillingContactInput(value: string) {
  billingContact.value = value
}

function handleBillingContactSelect(option: NormalizedHistoryOption) {
  const record = option.meta as BillingHistoryRecord | undefined
  if (record) {
    if (!billingCompany.value.trim()) billingCompany.value = record.billingCompany
    billingContact.value = record.billingContact
    billingEmail.value = record.billingEmail
    return
  }
  billingContact.value = option.value
}

function handleBillingEmailInput(value: string) {
  billingEmail.value = value
}

function handleBillingEmailSelect(option: NormalizedHistoryOption) {
  const record = option.meta as BillingHistoryRecord | undefined
  if (record) applyBillingRecord(record)
  else billingEmail.value = option.value
}

watch(
  [() => props.currentUser?.email, historySourceQuotations],
  () => {
    taxLabelHistory.value = getMergedTaxLabelHistory(
      props.currentUser?.email,
      historySourceQuotations.value,
    )
  },
  { immediate: true },
)

watch(
  () => props.customerPrefill,
  (prefill) => {
    if (prefill) applyCustomerPrefill(prefill)
  },
  { immediate: true },
)

function loadEditingQuoteIntoForm(editingQuote: Quotation) {
  preferDraftQuoteNo.value = false
  quoteNoMode.value = editingQuote.quoteNoMode || 'auto'
  productLine.value =
    editingQuote.productLine ||
    inferProductLineFromQuoteNumber(editingQuote.quoteNo, props.productLineOptions)
  projectName.value = editingQuote.projectName
  clientCompany.value = editingQuote.clientCompany
  contactPerson.value = editingQuote.contactPerson
  email.value = editingQuote.email
  billingCompany.value = editingQuote.billingCompany || editingQuote.clientCompany
  billingContact.value = editingQuote.billingContact || editingQuote.contactPerson
  billingEmail.value = editingQuote.billingEmail || editingQuote.email
  region.value = editingQuote.region || ''
  industry.value = editingQuote.industry || ''
  salesperson.value = editingQuote.salesperson
  currency.value = ['CNY', 'USD', 'EUR', 'MYR', 'HKD'].includes(editingQuote.currency)
    ? editingQuote.currency as LineItemCurrency
    : 'USD'
  const loadedPaymentTermOption =
    editingQuote.paymentTermOption || inferPaymentTermOption(editingQuote.paymentTerms || '')
  paymentTermOption.value = loadedPaymentTermOption
  paymentTermsCustom.value =
    loadedPaymentTermOption === 'Others' ? editingQuote.paymentTerms || '' : ''
  vatRateInput.value = editingQuote.inputDecimals?.vat_rate ?? formatVatRateForInput(editingQuote.vatRate)
  taxLabel.value = resolveTaxLabel(editingQuote.taxLabel)
  taxCalculationMode.value = editingQuote.taxCalculationMode || 'add'
  deductionAmountInput.value = editingQuote.inputDecimals?.deduction_amount ?? (editingQuote.deductionAmount
    ? String(editingQuote.deductionAmount)
    : '')
  customTotalLabel.value = editingQuote.customTotalLabel || ''
  customTotalAmountInput.value = editingQuote.inputDecimals?.custom_total_amount ?? (editingQuote.customTotalAmount
    ? String(editingQuote.customTotalAmount)
    : '')
  customTotalCurrency.value = editingQuote.customTotalCurrency || 'USD'
  const todayInput = formatDateInput(new Date())
  quoteDate.value = draftLifecycleForm.value
    ? editingQuote.quoteDate || todayInput
    : todayInput
  expireDate.value = draftLifecycleForm.value
    ? editingQuote.expireDate
      || getDefaultExpireDate(dateFromInput(quoteDate.value))
    : getDefaultExpireDate(dateFromInput(todayInput))
  if (draftLifecycleForm.value && quoteNoMode.value === 'auto') {
    preferDraftQuoteNo.value = true
    quoteNo.value = editingQuote.quoteNo
  } else {
    quoteNo.value = editingQuote.quoteNo
  }
  remarksDisclaimer.value = editingQuote.remarksDisclaimer ?? ''
  issuerCompanyName.value = editingQuote.issuerCompanyName ?? DEFAULT_ISSUER_COMPANY_NAME
  restoreIssuerDetails(editingQuote)
  items.value = JSON.parse(JSON.stringify(editingQuote.items)).map((item: QuotationLineItem) => ({
    ...item,
    type: item.type === 'Software' ? 'Software' : 'Other',
    name: '',
    description: item.description || item.name || '',
    currency: currency.value as LineItemCurrency,
  }))
}

function loadCopiedQuoteIntoForm(sourceQuote: Quotation) {
  applyingCreateDraft.value = true
  preferDraftQuoteNo.value = false
  quoteNoMode.value = 'auto'
  productLine.value =
    sourceQuote.productLine ||
    inferProductLineFromQuoteNumber(sourceQuote.quoteNo, props.productLineOptions)
  projectName.value = sourceQuote.projectName
  clientCompany.value = sourceQuote.clientCompany
  contactPerson.value = sourceQuote.contactPerson
  email.value = sourceQuote.email
  billingCompany.value = sourceQuote.billingCompany || sourceQuote.clientCompany
  billingContact.value = sourceQuote.billingContact || sourceQuote.contactPerson
  billingEmail.value = sourceQuote.billingEmail || sourceQuote.email
  region.value = sourceQuote.region || ''
  industry.value = sourceQuote.industry || ''
  salesperson.value = sourceQuote.salesperson
  currency.value = ['CNY', 'USD', 'EUR', 'MYR', 'HKD'].includes(sourceQuote.currency)
    ? sourceQuote.currency as LineItemCurrency
    : 'USD'
  const loadedPaymentTermOption =
    sourceQuote.paymentTermOption || inferPaymentTermOption(sourceQuote.paymentTerms || '')
  paymentTermOption.value = loadedPaymentTermOption
  paymentTermsCustom.value =
    loadedPaymentTermOption === 'Others' ? sourceQuote.paymentTerms || '' : ''
  vatRateInput.value = sourceQuote.inputDecimals?.vat_rate ?? formatVatRateForInput(sourceQuote.vatRate)
  taxLabel.value = resolveTaxLabel(sourceQuote.taxLabel)
  taxCalculationMode.value = sourceQuote.taxCalculationMode || 'add'
  deductionAmountInput.value = sourceQuote.inputDecimals?.deduction_amount ?? (sourceQuote.deductionAmount
    ? String(sourceQuote.deductionAmount)
    : '')
  customTotalLabel.value = sourceQuote.customTotalLabel || ''
  customTotalAmountInput.value = sourceQuote.inputDecimals?.custom_total_amount ?? (sourceQuote.customTotalAmount
    ? String(sourceQuote.customTotalAmount)
    : '')
  customTotalCurrency.value = sourceQuote.customTotalCurrency || 'USD'
  const todayInput = formatDateInput(new Date())
  quoteDate.value = todayInput
  expireDate.value = getDefaultExpireDate(dateFromInput(todayInput))
  quoteNo.value = getNextAutoQuoteNumber(
    productLine.value,
    dateFromInput(todayInput),
    existingQuoteNumbers.value,
  )
  remarksDisclaimer.value = sourceQuote.remarksDisclaimer ?? ''
  issuerCompanyName.value =
    sourceQuote.issuerCompanyName ?? DEFAULT_ISSUER_COMPANY_NAME
  restoreIssuerDetails(sourceQuote)
  items.value = JSON.parse(JSON.stringify(sourceQuote.items)).map(
    (item: QuotationLineItem) => ({
      ...item,
      type: item.type === 'Software' ? 'Software' : 'Other',
      name: '',
      description: item.description || item.name || '',
    }),
  )
  window.setTimeout(() => {
    applyingCreateDraft.value = false
    if (quoteNoMode.value === 'auto') regenerateQuoteNo()
  }, 0)
}

function resetCreateForm() {
  preferDraftQuoteNo.value = false
  quoteNoMode.value = 'auto'
  productLine.value = 'BDR'
  const todayInput = formatDateInput(new Date())
  quoteNo.value = getNextAutoQuoteNumber('BDR', dateFromInput(todayInput), existingQuoteNumbers.value)
  projectName.value = ''
  clientCompany.value = ''
  contactPerson.value = ''
  email.value = ''
  billingCompany.value = ''
  billingContact.value = ''
  billingEmail.value = ''
  region.value = ''
  industry.value = ''
  salesperson.value = props.currentUser ? props.currentUser.name : MOCK_SALESPERSONS[0]
  currency.value = 'USD'
  paymentTermOption.value = DEFAULT_PAYMENT_TERM_OPTION
  paymentTermsCustom.value = ''
  vatRateInput.value = ''
  taxLabel.value = DEFAULT_TAX_LABEL
  taxCalculationMode.value = 'add'
  deductionAmountInput.value = ''
  customTotalLabel.value = ''
  customTotalAmountInput.value = ''
  customTotalCurrency.value = 'USD'
  quoteDate.value = todayInput
  expireDate.value = getDefaultExpireDate(dateFromInput(todayInput))
  remarksDisclaimer.value = ''
  issuerCompanyName.value = DEFAULT_ISSUER_COMPANY_NAME
  issuerContactTitle.value = getDefaultIssuerContactTitle()
  issuerSignature.value = ''
  items.value = [
    {
      id: 'init-item-1',
      type: 'Software',
      itemId: '',
      name: '',
      description: '',
      currency: 'USD',
      listPrice: 0,
      discountPercent: 0,
      qty: 1,
      netUnitPrice: 0,
      extendedPrice: 0,
    },
  ]
}

function buildCreateDraftPayload(): Omit<CreateQuoteDraft, 'version' | 'savedAt'> {
  return {
    quoteNo: quoteNo.value,
    quoteNoMode: quoteNoMode.value,
    productLine: productLine.value,
    projectName: projectName.value,
    clientCompany: clientCompany.value,
    contactPerson: contactPerson.value,
    email: email.value,
    billingCompany: billingCompany.value,
    billingContact: billingContact.value,
    billingEmail: billingEmail.value,
    region: region.value,
    industry: industry.value,
    salesperson: salesperson.value,
    currency: currency.value,
    paymentTermOption: paymentTermOption.value,
    paymentTermsCustom: paymentTermsCustom.value,
    vatRateInput: vatRateInput.value,
    taxLabel: taxLabel.value,
    taxCalculationMode: taxCalculationMode.value,
    deductionAmountInput: deductionAmountInput.value,
    customTotalLabel: customTotalLabel.value,
    customTotalAmountInput: customTotalAmountInput.value,
    customTotalCurrency: customTotalCurrency.value,
    quoteDate: quoteDate.value,
    expireDate: expireDate.value,
    remarksDisclaimer: remarksDisclaimer.value,
    issuerCompanyName: issuerCompanyName.value,
    issuerContactName: issuerContactName.value,
    issuerContactEmail: issuerContactEmail.value,
    issuerContactTitle: issuerContactTitle.value,
    issuerSignature: issuerSignature.value,
    items: JSON.parse(JSON.stringify(items.value)) as QuotationLineItem[],
  }
}

function applyCreateDraft(draft: CreateQuoteDraft) {
  applyingCreateDraft.value = true
  preferDraftQuoteNo.value = true
  quoteNoMode.value = draft.quoteNoMode || 'auto'
  productLine.value = draft.productLine || 'BDR'
  quoteNo.value = draft.quoteNo || ''
  projectName.value = draft.projectName || ''
  clientCompany.value = draft.clientCompany || ''
  contactPerson.value = draft.contactPerson || ''
  email.value = draft.email || ''
  billingCompany.value = draft.billingCompany || ''
  billingContact.value = draft.billingContact || ''
  billingEmail.value = draft.billingEmail || ''
  region.value = draft.region || ''
  industry.value = draft.industry || ''
  salesperson.value = draft.salesperson || salesperson.value
  currency.value = draft.currency || 'USD'
  paymentTermOption.value =
    draft.paymentTermOption || DEFAULT_PAYMENT_TERM_OPTION
  paymentTermsCustom.value = draft.paymentTermsCustom || ''
  vatRateInput.value = draft.vatRateInput || ''
  taxLabel.value = draft.taxLabel || DEFAULT_TAX_LABEL
  taxCalculationMode.value = draft.taxCalculationMode || 'add'
  deductionAmountInput.value = draft.deductionAmountInput || ''
  customTotalLabel.value = draft.customTotalLabel || ''
  customTotalAmountInput.value = draft.customTotalAmountInput || ''
  customTotalCurrency.value = draft.customTotalCurrency || 'USD'
  quoteDate.value = draft.quoteDate || formatDateInput(new Date())
  expireDate.value = draft.expireDate || getDefaultExpireDate()
  remarksDisclaimer.value = draft.remarksDisclaimer || ''
  issuerCompanyName.value =
    draft.issuerCompanyName || DEFAULT_ISSUER_COMPANY_NAME
  restoreIssuerDetails(draft)
  items.value =
    Array.isArray(draft.items) && draft.items.length > 0
      ? JSON.parse(JSON.stringify(draft.items))
          .map((item: QuotationLineItem) => ({
            ...item,
            currency: currency.value as LineItemCurrency,
          }))
      : items.value
  if (quoteNoMode.value === 'auto') {
    quoteNo.value = getNextAutoQuoteNumber(
      productLine.value,
      dateFromInput(quoteDate.value),
      existingQuoteNumbers.value,
    )
    preferDraftQuoteNo.value = false
  }
  window.setTimeout(() => {
    applyingCreateDraft.value = false
  }, 0)
}

function persistCreateDraftSoon() {
  if (props.editingQuote || props.copyQuote || applyingCreateDraft.value) return
  const emailKey = props.currentUser?.email
  if (!emailKey) return
  window.clearTimeout(createDraftSaveTimer)
  createDraftSaveTimer = window.setTimeout(() => {
    if (props.editingQuote || props.copyQuote || applyingCreateDraft.value) return
    saveCreateQuoteDraft(emailKey, buildCreateDraftPayload())
  }, 300)
}

function initCreateForm() {
  const draft = loadCreateQuoteDraft(props.currentUser?.email)
  if (draft) {
    applyCreateDraft(draft)
    if (props.customerPrefill) {
      window.setTimeout(() => {
        applyCustomerPrefill(props.customerPrefill as NonNullable<typeof props.customerPrefill>)
      }, 0)
    }
    return
  }
  resetCreateForm()
  if (props.customerPrefill) {
    applyCustomerPrefill(props.customerPrefill)
  }
}

onBeforeUnmount(() => {
  window.clearTimeout(createDraftSaveTimer)
})

watch(
  () => [
    props.editingQuote?.id ?? null,
    props.copyQuote?.id ?? null,
    props.currentUser?.email ?? null,
  ] as const,
  ([editingQuoteId, copyQuoteId]) => {
    if (editingQuoteId && props.editingQuote) {
      loadEditingQuoteIntoForm(props.editingQuote)
      return
    }
    if (copyQuoteId && props.copyQuote) {
      loadCopiedQuoteIntoForm(props.copyQuote)
      return
    }
    if (!editingQuoteId && !copyQuoteId) {
      initCreateForm()
    }
  },
  { immediate: true },
)

watch(
  [() => props.editingQuote, existingQuoteNumbers, productLine, quoteDate, quoteNoMode],
  (next, prev) => {
    if (
      applyingCreateDraft.value
      || (props.editingQuote && !draftLifecycleForm.value)
    ) return
    if (quoteNoMode.value !== 'auto') return
    if (preferDraftQuoteNo.value) {
      if (!prev) return
      const prevLine = prev[2]
      const prevDate = prev[3]
      const prevMode = prev[4]
      const nextLine = next[2]
      const nextDate = next[3]
      const nextMode = next[4]
      if (
        prevLine === nextLine &&
        prevDate === nextDate &&
        prevMode === nextMode
      ) {
        return
      }
      preferDraftQuoteNo.value = false
    }
    quoteNo.value = getNextAutoQuoteNumber(
      productLine.value,
      dateFromInput(quoteDate.value),
      existingQuoteNumbers.value,
    )
  },
)

watch(quoteDate, (nextDate, previousDate) => {
  if (!previousDate || nextDate === previousDate) return
  if (expireDate.value !== getDefaultExpireDate(dateFromInput(previousDate))) {
    return
  }
  expireDate.value = getDefaultExpireDate(dateFromInput(nextDate))
})

watch(
  [
    quoteNo,
    quoteNoMode,
    productLine,
    projectName,
    clientCompany,
    contactPerson,
    email,
    billingCompany,
    billingContact,
    billingEmail,
    region,
    industry,
    salesperson,
    currency,
    paymentTermOption,
    paymentTermsCustom,
    vatRateInput,
    taxLabel,
    taxCalculationMode,
    deductionAmountInput,
    customTotalLabel,
    customTotalAmountInput,
    customTotalCurrency,
    quoteDate,
    expireDate,
    remarksDisclaimer,
    issuerCompanyName,
    issuerContactName,
    issuerContactEmail,
    issuerContactTitle,
    issuerSignature,
    items,
  ],
  () => {
    persistCreateDraftSoon()
  },
  { deep: true },
)

function handleAddLineItem() {
  items.value = [
    ...items.value,
    {
      id: `custom-item-${Date.now()}-${Math.random()}`,
      type: 'Software',
      itemId: '',
      name: '',
      description: '',
      currency: currency.value as LineItemCurrency,
      listPrice: 0,
      discountPercent: 0,
      qty: 1,
      netUnitPrice: 0,
      extendedPrice: 0,
    },
  ]
}

function catalogItemForLine(item: QuotationLineItem): Product | Service | undefined {
  if (!item.itemId) return undefined
  return item.type === 'Software'
    ? props.products.find((product) => product.id === item.itemId)
    : props.services.find((service) => service.id === item.itemId)
}

function priceKeyForLine(item: QuotationLineItem) {
  return item.priceCandidateKey || descriptionPriceKey(item.description || item.name, item.itemId)
}

function listPriceForCurrency(item: QuotationLineItem, nextCurrency: LineItemCurrency) {
  if (item.itemId) {
    const catalogItem = catalogItemForLine(item)
    return catalogItem ? catalogPriceForCurrency(catalogItem, nextCurrency) : undefined
  }
  const personal = personalDescriptionPrice(descriptionPrices.value, item.type, nextCurrency, priceKeyForLine(item))
  return personal !== undefined ? Number(personal) : undefined
}

function hasMissingCatalogPrice(item: QuotationLineItem): boolean {
  if (!item.itemId || item.listPrice > 0) return false
  return listPriceForCurrency(
    item,
    (item.currency || currency.value) as LineItemCurrency,
  ) === undefined
}

function syncQuoteCurrency(nextCurrency: LineItemCurrency) {
  if (currency.value === nextCurrency) return
  currency.value = nextCurrency
  items.value = items.value.map((item) => {
    const personal = item.itemId ? undefined : personalDescriptionPrice(descriptionPrices.value, item.type, nextCurrency, priceKeyForLine(item))
    const catalogPrice = listPriceForCurrency(item, nextCurrency)
    const nextItem: QuotationLineItem = {
      ...item,
      currency: nextCurrency,
      rememberListPrice: false,
    }
    const raw = personal ?? (catalogPrice === undefined ? '' : String(catalogPrice))
    nextItem.listPrice = Number(raw) || 0
    nextItem.inputDecimals = { ...item.inputDecimals, list_price: raw }
    nextItem.priceMemoryBaseline = raw
    const prices = calculateLineItemPrices(nextItem)
    return {
      ...nextItem,
      netUnitPrice: prices.netUnitPrice,
      extendedPrice: prices.extendedPrice,
    }
  })
}

function updateEnteredItem(
  item: QuotationLineItem,
  key: 'qty' | 'list_price' | 'discount_percent',
  event: Event,
) {
  const raw = (event.target as HTMLInputElement).value
  const field = { qty: 'qty', list_price: 'listPrice', discount_percent: 'discountPercent' } as const
  const base = item.priceMemoryBaseline ?? item.inputDecimals?.list_price ?? String(item.listPrice)
  handleRowChange(item.id, {
    [field[key]]: Number(raw) || 0,
    inputDecimals: { ...item.inputDecimals, [key]: raw },
    ...(key === 'list_price' ? {
      priceMemoryBaseline: base,
      rememberListPrice: !item.itemId && raw !== base,
    } : {}),
  })
}

function quoteInputDecimals() {
  return {
    vat_rate: vatRateInput.value,
    deduction_amount: deductionAmountInput.value,
    custom_total_amount: customTotalAmountInput.value,
  }
}

function handleLineCurrencyChange(nextCurrency: LineItemCurrency) {
  syncQuoteCurrency(nextCurrency)
}

function handleRemoveLineItem(id: string) {
  if (items.value.length === 1) {
    alert(t('quotation.pages.create.alertMinLineItems'))
    return
  }
  items.value = items.value.filter((item) => item.id !== id)
}

function handleRowChange(id: string, updatedFields: Partial<QuotationLineItem>) {
  items.value = items.value.map((item) => {
    if (item.id !== id) return item
    let tempItem = { ...item, ...updatedFields }
    if (updatedFields.type && updatedFields.type !== item.type) {
      tempItem = {
        ...tempItem,
        itemId: '',
        name: '',
        description: '',
        priceCandidateKey: '',
        priceMemoryBaseline: '0',
        rememberListPrice: false,
        listPrice: 0,
        discountPercent: 0,
        inputDecimals: undefined,
        qty: 1,
        netUnitPrice: 0,
        extendedPrice: 0,
      }
    }
    const prices = calculateLineItemPrices({
      listPrice: tempItem.listPrice,
      discountPercent: tempItem.discountPercent,
      qty: tempItem.qty,
    })
    tempItem.netUnitPrice = prices.netUnitPrice
    tempItem.extendedPrice = prices.extendedPrice
    return tempItem
  })
}

const descriptionPrices = ref<DescriptionPricePreference[]>([])
let descriptionPriceRequest = 0

async function loadDescriptionPrices() {
  const request = ++descriptionPriceRequest
  try {
    const result = await getDescriptionPrices()
    if (request === descriptionPriceRequest) {
      descriptionPrices.value = Array.isArray(result) ? result : []
    }
  } catch {
    // Existing catalog and history prices remain usable on a failed read.
  }
}

watch(() => props.currentUser?.email, () => {
  descriptionPrices.value = []
  void loadDescriptionPrices()
})
watch(() => props.saving, (saving, previous) => {
  if (!saving && previous) void loadDescriptionPrices()
})
onMounted(loadDescriptionPrices)

const hiddenDescriptions = ref({
  Software: new Set<string>(),
  Others: new Set<string>(),
})
const removingDescription = ref(false)

function descriptionCategory(itemType: ItemType) {
  return itemType === 'Software' ? 'Software' : 'Others'
}

onMounted(async () => {
  try {
    for (const entry of await getHiddenQuoteDescriptions()) {
      hiddenDescriptions.value[entry.category].add(entry.description)
    }
  } catch {
    // Existing form actions still work when preferences cannot be loaded.
  }
})

async function removeDescriptionOption(itemType: ItemType, option: NormalizedHistoryOption) {
  if (removingDescription.value) return
  const confirmed = window.confirm(
    t('quotation.descriptionRemoval.confirm', { description: option.value }),
  )
  if (!confirmed) return

  const category = descriptionCategory(itemType)
  const description = descriptionHistoryKey(option.value)
  removingDescription.value = true
  try {
    await hideQuoteDescription({ category, description })
    hiddenDescriptions.value[category].add(description)
  } catch {
    window.alert(t('quotation.descriptionRemoval.failed'))
  } finally {
    removingDescription.value = false
  }
}

function descriptionOptionsFor(itemType: QuotationLineItem['type']) {
  return buildDescriptionHistoryOptions(
    itemType,
    props.products,
    props.services,
    historySourceQuotations.value,
    currency.value,
    props.lineItemHistory,
    hiddenDescriptions.value[descriptionCategory(itemType)],
    descriptionPrices.value,
  ).map(option => option.meta?.source === 'catalog'
    ? { ...option, label: [option.meta.itemName, option.label || t('quotation.pages.create.catalogPriceMissing')].filter(Boolean).join(' · ') }
    : option)
}

function handleDescriptionTyping(item: QuotationLineItem, value: string) {
  if (value === item.description) return
  handleRowChange(item.id, {
    description: value,
    itemId: '',
    priceCandidateKey: '',
  })
}

function handleDescriptionSelect(
  item: QuotationLineItem,
  option: NormalizedHistoryOption,
) {
  const meta = option.meta as {
    listPrice?: number
    listPriceRaw?: string
    priceKey?: string
    personalPrice?: boolean
    itemId?: string
    source?: string
    currency?: LineItemCurrency
  } | undefined
  const itemId = meta?.itemId || ''
  const key = meta?.priceKey || descriptionPriceKey(option.value, itemId)
  const patch: Partial<QuotationLineItem> = {
    description: stripDescriptionVmSuffix(option.value),
    itemId,
    priceCandidateKey: key,
    rememberListPrice: false,
  }
  const price = meta?.listPriceRaw ?? (
    meta?.listPrice !== undefined ? String(meta.listPrice) : undefined
  )
  const optionCurrency = meta?.currency
  const matchingCurrency = !optionCurrency || optionCurrency === currency.value
  let raw = item.inputDecimals?.list_price ?? String(item.listPrice)
  if (matchingCurrency && price !== undefined && Number(price) > 0
      && (meta?.personalPrice || meta?.source === 'catalog' || !item.listPrice)) {
    raw = price
  } else if (meta?.source === 'catalog') {
    raw = ''
  }
  patch.listPrice = Number(raw) || 0
  patch.inputDecimals = { ...item.inputDecimals, list_price: raw }
  patch.priceMemoryBaseline = raw
  handleRowChange(item.id, patch)
}

const parsedVatRate = computed(() => parseVatRateInput(vatRateInput.value))
const quotationTotals = computed(() => calculateQuotationTotals(
  items.value,
  parsedVatRate.value,
  taxCalculationMode.value,
  Number(deductionAmountInput.value) || 0,
))
const softwareSubtotal = computed(() => quotationTotals.value.softwareSubtotal)
const othersSubtotal = computed(() => quotationTotals.value.othersSubtotal)
const subtotalBeforeVat = computed(() => quotationTotals.value.subtotalBeforeVat)
const vatAmount = computed(() => quotationTotals.value.vatAmount)
const maxDeductionAmount = computed(() => Math.max(
  0,
  subtotalBeforeVat.value + (
    taxCalculationMode.value === 'subtract'
      ? -vatAmount.value
      : vatAmount.value
  ),
))
const grandTotal = computed(() => quotationTotals.value.grandTotal)
function isUnpricedItem(item: QuotationLineItem) {
  return Boolean(item.itemId || item.description || item.name) && item.listPrice <= 0
}
const hasUnpricedItems = computed(() => items.value.some(isUnpricedItem))
const hasUnpricedSoftware = computed(() => items.value.some(item =>
  item.type === 'Software' && isUnpricedItem(item),
))
const hasUnpricedOthers = computed(() => items.value.some(item =>
  item.type !== 'Software' && isUnpricedItem(item),
))
const currencySymbol = computed(() => getCurrencySymbol(currency.value))

function handleDeductionAmountInput(event: Event) {
  const input = event.target as HTMLInputElement
  if (!input.value) return
  const amount = Number(input.value)
  if (!Number.isFinite(amount)) return
  const clamped = Math.min(Math.max(0, amount), maxDeductionAmount.value)
  if (clamped === amount) return
  input.value = String(clamped)
  deductionAmountInput.value = input.value
}

function handleResizeStart(event: PointerEvent) {
  event.preventDefault()
  const container = resizeContainerRef.value
  if (!container) return

  const updatePreviewWidth = (pointerEvent: PointerEvent) => {
    const rect = container.getBoundingClientRect()
    previewWidthPercent.value = getPreviewWidthPercentFromPointer({
      containerLeft: rect.left,
      containerWidth: rect.width,
      pointerClientX: pointerEvent.clientX,
    })
  }

  const stopResize = () => {
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
    window.removeEventListener('pointermove', updatePreviewWidth)
    window.removeEventListener('pointerup', stopResize)
  }

  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  updatePreviewWidth(event)
  window.addEventListener('pointermove', updatePreviewWidth)
  window.addEventListener('pointerup', stopResize)
}

const previewQuote = computed<Quotation>(() => ({
  id: props.editingQuote ? props.editingQuote.id : 'live-preview',
  quoteNo: quoteNo.value,
  productLine: productLine.value,
  productLineName: selectedProductLineOption.value?.label || '',
  projectName: projectName.value,
  clientCompany: clientCompany.value,
  contactPerson: contactPerson.value,
  email: email.value,
  billingCompany: billingCompany.value || clientCompany.value,
  billingContact: billingContact.value || contactPerson.value,
  billingEmail: billingEmail.value || email.value,
  region: region.value,
  industry: industry.value,
  salesperson: issuerContactName.value.trim() || salesperson.value,
  currency: currency.value,
  paymentTermOption: paymentTermOption.value,
  paymentTerms: paymentTerms.value,
  quoteDate: quoteDate.value,
  expireDate: expireDate.value,
  remarksDisclaimer: remarksDisclaimer.value,
  issuerCompanyName: issuerCompanyName.value,
  issuerContactName: issuerContactName.value,
  issuerContactEmail: issuerContactEmail.value,
  issuerContactTitle: issuerContactTitle.value,
  issuerSignature: issuerSignature.value,
  status: props.editingQuote ? props.editingQuote.status : 'Draft',
  items: items.value,
  softwareSubtotal: softwareSubtotal.value,
  othersSubtotal: othersSubtotal.value,
  subtotalBeforeVat: subtotalBeforeVat.value,
  taxLabel: resolveTaxLabel(taxLabel.value),
  taxCalculationMode: taxCalculationMode.value,
  inputDecimals: quoteInputDecimals(),
  vatRate: quotationTotals.value.vatRate,
  hideZeroVatSubtotal: props.editingQuote?.hideZeroVatSubtotal ?? true,
  vatAmount: vatAmount.value,
  deductionAmount: quotationTotals.value.deductionAmount,
  grandTotal: grandTotal.value,
  customTotalLabel: customTotalLabel.value.trim(),
  customTotalAmount: Number(customTotalAmountInput.value) || 0,
  customTotalCurrency: customTotalCurrency.value,
  createdAt: props.editingQuote ? props.editingQuote.createdAt : `${quoteDate.value} 00:00:00`,
}))

const savedPreview = ref('')
const previewContent = computed(() => JSON.stringify(previewQuote.value))
watch(
  () => [props.editingQuote?.id, props.editingQuote?.versionCurrent] as const,
  () => { savedPreview.value = previewContent.value },
  { immediate: true, flush: 'post' },
)
const officialPreviewVersion = computed(() =>
  editingQuoteIsFormal.value
    && props.editingQuote?.status !== 'Cancelled'
    && props.editingQuote?.issuerContactName === issuerContactName.value
    && props.editingQuote?.issuerContactEmail === issuerContactEmail.value
    && savedPreview.value === previewContent.value
    ? props.editingQuote?.versionCurrent
    : undefined,
)

function validateForm(status: 'Draft' | 'Generated') {
  const tempErrors: Record<string, string> = {}
  const targetQuoteNo =
    status === 'Draft' ? draftSubmittedQuoteNo.value : quoteNo.value
  if (!targetQuoteNo.trim()) {
    tempErrors.quoteNo = t('quotation.pages.create.errors.quoteNoRequired')
  }
  if (
    targetQuoteNo.trim() &&
    quoteNoMode.value === 'custom' &&
    !isQuotationNumberUnique(
      targetQuoteNo,
      props.quotations,
      props.editingQuote?.id,
    )
  ) {
    tempErrors.quoteNo = t('quotation.pages.create.errors.quoteNoDuplicate')
  }
  if (!paymentTerms.value.trim()) {
    tempErrors.paymentTerms = t('quotation.pages.create.errors.paymentTermsRequired')
  }
  if (!isPaymentTermValid(paymentTermOption.value, paymentTermsCustom.value)) {
    tempErrors.paymentTerms = t('quotation.pages.create.errors.paymentTermsCustomRequired')
  }
  if (
    !validEnteredDecimal(vatRateInput.value) ||
    !Number.isFinite(parsedVatRate.value) ||
    parsedVatRate.value < 0 ||
    parsedVatRate.value > 100
  ) {
    tempErrors.vatRate = t('quotation.pages.create.errors.vatRateInvalid')
  }
  if (!normalizeTaxLabel(taxLabel.value)) {
    tempErrors.taxLabel = t('quotation.pages.create.errors.taxLabelRequired')
  }
  if (grandTotal.value < 0) {
    tempErrors.deductionAmount = t(
      'quotation.pages.create.errors.deductionAmountTooLarge',
    )
  }
  if (!projectName.value.trim()) {
    tempErrors.projectName = t('quotation.pages.create.errors.projectNameRequired')
  }
  if (!clientCompany.value.trim()) {
    tempErrors.clientCompany = t('quotation.pages.create.errors.clientCompanyRequired')
  }
  if (!contactPerson.value.trim()) {
    tempErrors.contactPerson = t('quotation.pages.create.errors.contactPersonRequired')
  }
  if (!issuerContactName.value.trim()) {
    tempErrors.issuerContactName = t('quotation.pages.create.errors.issuerContactRequired')
  }

  const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
  if (!email.value.trim()) {
    tempErrors.email = t('quotation.pages.create.errors.emailRequired')
  } else if (!emailRegex.test(email.value)) {
    tempErrors.email = t('quotation.pages.create.errors.emailInvalid')
  }

  if (!emailRegex.test(issuerContactEmail.value)) {
    tempErrors.issuerContactEmail = t('quotation.pages.create.errors.issuerEmailRequired')
  }

  if (![deductionAmountInput.value, customTotalAmountInput.value].every(validEnteredDecimal)) {
    tempErrors.decimalPrecision = t('quotation.common.enteredDecimalInvalid')
  }
  items.value.forEach((item, index) => {
    if (!isPositiveIntegerQuantity(item.inputDecimals?.qty ?? item.qty)) {
      tempErrors[`itemQty-${index}`] = t('quotation.pages.create.errors.itemQtyInteger', {
        line: index + 1,
      })
    }
    if (!Object.values(item.inputDecimals ?? {}).every(validEnteredDecimal) ||
        item.discountPercent < 0 || item.discountPercent > 100) {
      tempErrors[`itemDecimals-${index}`] = t('quotation.common.enteredDecimalInvalid')
    }
    if (!(item.description || item.name).trim()) {
      tempErrors[`item-${index}`] = t('quotation.pages.create.errors.itemDescriptionRequired', {
        line: index + 1,
      })
    }
    if (item.listPrice <= 0) {
      tempErrors[`itemPrice-${index}`] = t('quotation.pages.create.errors.itemPriceRequired', {
        line: index + 1,
      })
    }
  })

  errors.value = tempErrors
  return tempErrors
}

function handleSubmit(status: 'Draft' | 'Generated') {
  if (props.saving) return
  const validationErrors = validateForm(status)
  if (Object.keys(validationErrors).length > 0) {
    const firstErrorMsg =
      Object.values(validationErrors)[0] ||
      t('quotation.pages.create.alertValidationDefault')
    alert(
      t('quotation.pages.create.alertValidationFailed', { message: firstErrorMsg }),
    )
    return
  }

  const today = new Date()
  const formattedDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')} ${String(today.getHours()).padStart(2, '0')}:${String(today.getMinutes()).padStart(2, '0')}:${String(today.getSeconds()).padStart(2, '0')}`
  const normalizedTaxLabel = resolveTaxLabel(taxLabel.value)
  taxLabelHistory.value = rememberTaxLabel(normalizedTaxLabel, props.currentUser?.email)

  const newQuote: Quotation = {
    id: props.editingQuote ? props.editingQuote.id : `quote-${Date.now()}`,
    quoteNo: status === 'Draft' ? draftSubmittedQuoteNo.value : quoteNo.value,
    quoteNoMode: quoteNoMode.value,
    productLine: productLine.value,
    productLineName: selectedProductLineOption.value?.label || '',
    projectName: projectName.value,
    clientCompany: clientCompany.value,
    contactPerson: contactPerson.value,
    email: email.value,
    billingCompany: billingCompany.value || clientCompany.value,
    billingContact: billingContact.value || contactPerson.value,
    billingEmail: billingEmail.value || email.value,
    region: region.value,
    industry: industry.value,
    salesperson: issuerContactName.value.trim() || salesperson.value,
    createdByEmail: props.editingQuote?.createdByEmail || props.currentUser?.email,
    currency: currency.value,
    paymentTermOption: paymentTermOption.value,
    paymentTerms: paymentTerms.value,
    quoteDate: quoteDate.value,
    expireDate: expireDate.value,
    remarksDisclaimer: remarksDisclaimer.value,
    issuerCompanyName: issuerCompanyName.value,
    issuerContactName: issuerContactName.value,
    issuerContactEmail: issuerContactEmail.value,
    issuerContactTitle: issuerContactTitle.value,
    issuerSignature: issuerSignature.value,
    status,
    items: items.value,
    softwareSubtotal: softwareSubtotal.value,
    othersSubtotal: othersSubtotal.value,
    subtotalBeforeVat: subtotalBeforeVat.value,
  taxLabel: normalizedTaxLabel,
  taxCalculationMode: taxCalculationMode.value,
  inputDecimals: quoteInputDecimals(),
  vatRate: quotationTotals.value.vatRate,
  vatAmount: vatAmount.value,
  deductionAmount: quotationTotals.value.deductionAmount,
  grandTotal: grandTotal.value,
  customTotalLabel: customTotalLabel.value.trim(),
  customTotalAmount: Number(customTotalAmountInput.value) || 0,
  customTotalCurrency: customTotalCurrency.value,
    createdAt: props.editingQuote ? props.editingQuote.createdAt : formattedDate,
  }

  emit('saveQuote', newQuote)
}

function autoItemNumber(index: number, type: ItemType) {
  return items.value
    .slice(0, index + 1)
    .filter((row) => (type === 'Software' ? row.type === 'Software' : row.type !== 'Software')).length
}

function onProductLineSelect(selectedValue: string) {
  if (selectedValue === ADD_PRODUCT_LINE_OPTION) {
    isAddingProductLine.value = true
    productLineError.value = ''
    return
  }
  productLine.value = selectedValue
}

const itemErrorEntries = computed(() =>
  Object.entries(errors.value).filter(([key]) => key.startsWith('item')),
)
</script>

<template>
  <div id="create-quote-root" class="quotation-create-layout mx-auto w-full space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3 dm-card p-4 shadow-xs">
      <div>
        <h2 class="text-base font-bold text-dm-text">
          {{ editingQuote ? t('quotation.pages.create.titleEdit') : t('quotation.pages.create.titleCreate') }}
        </h2>
        <p class="mt-0.5 text-sm text-dm-text-tertiary">
          {{
            editingQuote
              ? t('quotation.pages.create.subtitleEdit')
              : t('quotation.pages.create.subtitleCreate')
          }}
        </p>
      </div>
      <div class="text-right">
        <div class="mb-2 flex justify-end">
          <QuotationNotesPopover
            :quotation="editingQuote"
            :guide-user-key="currentUser?.email || currentUser?.name"
          />
        </div>
        <span class="block text-xs font-medium text-dm-text-tertiary">
          {{ t('quotation.pages.create.currentQuoteNo') }}
        </span>
        <span
          class="rounded-md px-3 py-1 font-mono text-sm font-bold"
          :class="quoteNoIsUnique ? 'bg-dm-primary-bg text-dm-primary' : 'bg-red-50 text-red-600'"
        >
          {{ quoteNo }}
        </span>
      </div>
    </div>

    <div
      ref="resizeContainerRef"
      class="quotation-create-panes"
      :style="{ '--preview-pane-width': `${previewWidthPercent}%` }"
    >
      <div
        data-testid="quote-form-pane"
        class="quotation-form-pane min-w-0 space-y-6"
      >
        <div class="space-y-6">
          <!-- Step 1 -->
          <div class="space-y-4 dm-card p-5 shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <Hash class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step1Title') }}</h3>
            </div>

            <div class="text-sm">
              <label class="mb-1 block font-semibold text-dm-text-tertiary">
                {{ t('quotation.pages.create.issuerCompany') }}
              </label>
              <input
                v-model="issuerCompanyName"
                type="text"
                :placeholder="t('quotation.pages.create.issuerCompanyPlaceholder')"
                class="w-full rounded-lg border border-dm-border p-2 focus:border-blue-500 focus:outline-hidden"
              />
            </div>

            <div class="grid grid-cols-1 gap-4 text-sm quotation-form-grid-two">
              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.quoteDate') }}
                </label>
                <BaseDatePicker
                  v-model="quoteDate"
                  :clearable="false"
                  input-class="w-full rounded-lg border border-dm-border p-2 text-dm-text focus:border-blue-500 focus:outline-hidden h-auto"
                />
              </div>
              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.expireDate') }}
                </label>
                <BaseDatePicker
                  v-model="expireDate"
                  :clearable="false"
                  input-class="w-full rounded-lg border border-dm-border p-2 text-dm-text focus:border-blue-500 focus:outline-hidden h-auto"
                />
              </div>
            </div>

            <div class="space-y-3 rounded-lg border border-dm-border-light bg-[#fafafa]/60 p-3 text-sm">
              <div class="flex items-center justify-between gap-3">
                <span class="text-xs font-bold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.numberingSettings') }}
                </span>
                <span v-if="editingQuoteIsFormal" class="text-xs font-semibold text-dm-primary">
                  {{ t('quotation.pages.create.revisionAutoSuffix') }}
                </span>
              </div>

              <div class="grid grid-cols-1 gap-3 quotation-form-grid-two">
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.productLine') }}
                  </label>
                  <div class="flex gap-2">
                    <FormSelect
                      test-id="quote-product-line-select"
                      class-name="min-w-0 flex-1"
                      :model-value="productLine"
                      :options="productLineSelectOptions"
                      panel-class-name="qmp-dropdown-panel--product-line"
                      @update:model-value="onProductLineSelect"
                    />
                    <button
                      type="button"
                      data-testid="quote-product-line-delete-button"
                      :disabled="productLineDeleteDisabled"
                      :title="productLineDeleteHint"
                      :aria-label="t('quotation.pages.create.deleteProductLine')"
                      class="flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-lg border transition"
                      :class="
                        productLineDeleteDisabled
                          ? 'cursor-not-allowed border-dm-border bg-[#fafafa] text-slate-300'
                          : 'cursor-pointer border-red-100 bg-white text-red-500 hover:border-red-200 hover:bg-red-50'
                      "
                      @click="handleDeleteProductLine"
                    >
                      <Trash2 class="h-4 w-4" />
                    </button>
                  </div>
                </div>

                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.numberingMode') }}
                  </label>
                  <div class="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      class="cursor-pointer rounded-lg border p-2 font-bold transition"
                      :disabled="editingQuoteIsFormal"
                      :class="
                        quoteNoMode === 'auto'
                          ? 'border-blue-500 bg-dm-primary-bg text-dm-primary'
                          : 'border-dm-border bg-white text-dm-text-secondary hover:bg-[#fafafa]'
                      "
                      @click="
                        () => {
                          quoteNoMode = 'auto'
                          regenerateQuoteNo()
                        }
                      "
                    >
                      {{ t('quotation.pages.create.numberingAuto') }}
                    </button>
                    <button
                      type="button"
                      class="cursor-pointer rounded-lg border p-2 font-bold transition"
                      :disabled="editingQuoteIsFormal"
                      :class="
                        quoteNoMode === 'custom'
                          ? 'border-blue-500 bg-dm-primary-bg text-dm-primary'
                          : 'border-dm-border bg-white text-dm-text-secondary hover:bg-[#fafafa]'
                      "
                      @click="quoteNoMode = 'custom'"
                    >
                      {{ t('quotation.pages.create.numberingCustom') }}
                    </button>
                  </div>
                </div>
              </div>

              <div
                v-if="isAddingProductLine"
                class="space-y-2 rounded-lg border border-[#91caff] bg-dm-primary-bg/40 p-3"
              >
                <div class="flex items-center justify-between gap-3">
                  <span class="text-xs font-bold text-blue-700">
                    {{ t('quotation.pages.create.addProductLine') }}
                  </span>
                  <button
                    type="button"
                    :aria-label="t('quotation.pages.create.closeAddProductLine')"
                    class="flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-dm-text-tertiary hover:bg-white hover:text-dm-text-secondary"
                    @click="
                      () => {
                        isAddingProductLine = false
                        productLineError = ''
                      }
                    "
                  >
                    <X class="h-3.5 w-3.5" />
                  </button>
                </div>
                <div class="grid grid-cols-1 gap-3 quotation-form-grid-two">
                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.productLineName') }}
                    </label>
                    <input
                      v-model="newProductLineLabel"
                      type="text"
                      :placeholder="t('quotation.pages.create.productLineNamePlaceholder')"
                      class="w-full rounded-lg border border-dm-border bg-white p-2 text-dm-text focus:border-blue-500 focus:outline-hidden"
                    />
                  </div>
                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.productLinePrefix') }}
                    </label>
                    <input
                      v-model="newProductLinePrefix"
                      type="text"
                      :placeholder="t('quotation.pages.create.productLinePrefixPlaceholder')"
                      class="w-full rounded-lg border border-dm-border bg-white p-2 font-mono text-dm-text focus:border-blue-500 focus:outline-hidden"
                    />
                  </div>
                </div>
                <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <p
                    class="text-xs font-medium"
                    :class="productLineError ? 'text-red-500' : 'text-dm-text-tertiary'"
                  >
                    {{
                      productLineError ||
                      t('quotation.pages.create.productLineRule')
                    }}
                  </p>
                  <button
                    type="button"
                    class="dm-btn-primary shrink-0 cursor-pointer px-3 py-1.5 text-xs font-bold"
                    @click="handleAddProductLine"
                  >
                    {{ t('quotation.actions.saveProductLine') }}
                  </button>
                </div>
              </div>

              <div>
                <div class="mb-1 flex items-center justify-between gap-3">
                  <label class="block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.quoteNumber') }}
                  </label>
                  <button
                    v-if="quoteNoMode === 'auto'"
                    type="button"
                    class="cursor-pointer text-xs font-semibold text-dm-primary hover:text-blue-700"
                    @click="regenerateQuoteNo()"
                  >
                    {{ t('quotation.actions.regenerate') }}
                  </button>
                </div>
                <input
                  v-model="quoteNo"
                  data-testid="quote-number-input"
                  type="text"
                  :readonly="quoteNoMode === 'auto' || editingQuoteIsFormal"
                  class="w-full rounded-lg border p-2 font-mono focus:border-blue-500 focus:outline-hidden"
                  :class="[
                    quoteNoIsUnique
                      ? 'border-dm-border bg-white text-dm-text'
                      : 'border-red-400 bg-red-50/30 text-red-700',
                    quoteNoMode === 'auto' || editingQuoteIsFormal
                      ? 'cursor-default'
                      : '',
                  ]"
                />
                <p
                  class="mt-1 text-xs font-medium"
                  :class="quoteNoIsUnique ? 'text-dm-text-tertiary' : 'text-red-500'"
                >
                  {{
                    draftLifecycleForm
                      ? t('quotation.pages.create.quoteNumberHintDraft')
                      : quoteNoIsUnique
                      ? t('quotation.pages.create.quoteNumberHintUnique')
                      : t('quotation.pages.create.quoteNumberHintDuplicate')
                  }}
                </p>
                <p v-if="errors.quoteNo" class="mt-1 text-xs text-red-500">{{ errors.quoteNo }}</p>
              </div>
            </div>
          </div>

          <!-- Step 2 -->
          <div class="space-y-4 dm-card p-5 shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <User class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step2Title') }}</h3>
            </div>

            <div class="grid grid-cols-1 gap-4 text-sm quotation-form-grid-two">
              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.customerCompany') }}
                  <span class="text-red-500">*</span>
                </label>
                <HistoryTextInput
                  test-id="customer-company-input"
                  panel-class-name="qmp-dropdown-panel--customer-company"
                  :model-value="clientCompany"
                  :options="
                    customerCompanyOptions.map((record) => ({
                      value: record.clientCompany,
                      label: historyContactLabel(getCompanyOptionContactCount(customerHistory, record.clientCompany)),
                      key: record.clientCompany,
                      meta: record,
                    }))
                  "
                  :placeholder="t('quotation.pages.create.customerCompanyPlaceholder')"
                  :helper-text="t('quotation.pages.create.customerCompanyHelper')"
                  :error="errors.clientCompany"
                  @update:model-value="handleClientCompanyInput"
                  @select-option="handleClientCompanySelect"
                  :has-more="historyHasMore"
                  :loading-more="historyLoading"
                  @load-more="$emit('loadHistoryMore')"
                />
              </div>

              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.customerContact') }}
                  <span class="text-red-500">*</span>
                </label>
                <HistoryTextInput
                  test-id="customer-contact-input"
                  :model-value="contactPerson"
                  :options="
                    customerContactOptions.map((record) => ({
                      value: record.contactPerson,
                      label: record.email,
                      key: `${record.clientCompany}-${record.contactPerson}-${record.email}`,
                      meta: record,
                    }))
                  "
                  :placeholder="t('quotation.pages.create.customerContactPlaceholder')"
                  :error="errors.contactPerson"
                  @update:model-value="handleContactPersonInput"
                  @select-option="handleContactPersonSelect"
                  :has-more="historyHasMore"
                  :loading-more="historyLoading"
                  @load-more="$emit('loadHistoryMore')"
                />
              </div>

              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.customerEmail') }}
                  <span class="text-red-500">*</span>
                </label>
                <HistoryTextInput
                  test-id="customer-email-input"
                  type="email"
                  :model-value="email"
                  :options="
                    customerEmailOptions.map((record) => ({
                      value: record.email,
                      label: record.contactPerson,
                      key: `${record.clientCompany}-${record.contactPerson}-${record.email}`,
                      meta: record,
                    }))
                  "
                  :placeholder="t('quotation.pages.create.customerEmailPlaceholder')"
                  :error="errors.email"
                  @update:model-value="handleEmailInput"
                  @select-option="handleEmailSelect"
                  :has-more="historyHasMore"
                  :loading-more="historyLoading"
                  @load-more="$emit('loadHistoryMore')"
                />
              </div>

              <div
                class="grid grid-cols-1 gap-3 rounded-lg border border-dm-border-light bg-[#fafafa]/60 p-3 quotation-form-span-two quotation-form-grid-three"
              >
                <div class="flex items-center justify-between col-span-full">
                  <span class="text-xs font-bold uppercase tracking-wider text-dm-text-tertiary">
                    {{ t('quotation.pages.create.billToSection') }}
                  </span>
                  <button
                    type="button"
                    class="cursor-pointer text-xs font-semibold text-dm-primary hover:text-blue-700"
                    @click="
                      () => {
                        billingCompany = clientCompany
                        billingContact = contactPerson
                        billingEmail = email
                      }
                    "
                  >
                    {{ t('quotation.actions.syncShipTo') }}
                  </button>
                </div>
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.billToCompany') }}
                  </label>
                  <HistoryTextInput
                    test-id="billing-company-input"
                    panel-class-name="qmp-dropdown-panel--customer-company"
                    :model-value="billingCompany"
                    :options="
                      billingCompanyOptions.map((record) => ({
                        value: record.billingCompany,
                        label: historyContactLabel(getBillingCompanyOptionContactCount(billingHistory, record.billingCompany)),
                        key: record.billingCompany,
                        meta: record,
                      }))
                    "
                    :placeholder="t('quotation.pages.create.billToCompanyPlaceholder')"
                    @update:model-value="handleBillingCompanyInput"
                    @select-option="handleBillingCompanySelect"
                    :has-more="historyHasMore"
                    :loading-more="historyLoading"
                    @load-more="$emit('loadHistoryMore')"
                  />
                </div>
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.billToContact') }}
                  </label>
                  <HistoryTextInput
                    test-id="billing-contact-input"
                    :model-value="billingContact"
                    :options="
                      billingContactOptions.map((record) => ({
                        value: record.billingContact,
                        label: record.billingEmail,
                        key: `${record.billingCompany}-${record.billingContact}-${record.billingEmail}`,
                        meta: record,
                      }))
                    "
                    :placeholder="t('quotation.pages.create.billToContactPlaceholder')"
                    @update:model-value="handleBillingContactInput"
                    @select-option="handleBillingContactSelect"
                    :has-more="historyHasMore"
                    :loading-more="historyLoading"
                    @load-more="$emit('loadHistoryMore')"
                  />
                </div>
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.billToEmail') }}
                  </label>
                  <HistoryTextInput
                    test-id="billing-email-input"
                    type="email"
                    :model-value="billingEmail"
                    :options="
                      billingEmailOptions.map((record) => ({
                        value: record.billingEmail,
                        label: `${record.billingCompany} / ${record.billingContact}`,
                        key: `${record.billingCompany}-${record.billingContact}-${record.billingEmail}`,
                        meta: record,
                      }))
                    "
                    :placeholder="t('quotation.pages.create.billToEmailPlaceholder')"
                    @update:model-value="handleBillingEmailInput"
                    @select-option="handleBillingEmailSelect"
                    :has-more="historyHasMore"
                    :loading-more="historyLoading"
                    @load-more="$emit('loadHistoryMore')"
                  />
                </div>
              </div>
            </div>
          </div>

          <!-- Step 3 -->
          <div class="space-y-4 dm-card p-5 text-sm shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <Briefcase class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step3Title') }}</h3>
            </div>

            <div class="grid grid-cols-1 gap-4 quotation-form-grid-three">
              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.contactPerson') }}
                  <span class="text-red-500">*</span>
                </label>
                <input
                  :value="issuerContactName"
                  data-testid="quotation-saver-name"
                  readonly
                  type="text"
                  :placeholder="currentUser?.name || t('quotation.pages.create.contactPersonPlaceholder')"
                  class="w-full rounded-lg border p-2 focus:border-blue-500 focus:outline-hidden"
                  :class="errors.issuerContactName ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
                />
                <p class="mt-1 text-xs text-dm-text-tertiary">
                  {{ t('quotation.pages.create.contactPersonHelper') }}
                </p>
                <p v-if="errors.issuerContactName" class="mt-1 text-xs text-red-500">
                  {{ errors.issuerContactName }}
                </p>
              </div>

              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.issuerContactTitle') }}
                </label>
                <input
                  v-model="issuerContactTitle"
                  type="text"
                  :placeholder="t('quotation.pages.create.issuerContactTitlePlaceholder')"
                  class="w-full rounded-lg border border-dm-border p-2 focus:border-blue-500 focus:outline-hidden"
                />
              </div>

              <div>
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.issuerEmail') }}
                  <span class="text-red-500">*</span>
                </label>
                <input
                  :value="issuerContactEmail"
                  data-testid="quotation-saver-email"
                  readonly
                  type="email"
                  :placeholder="currentUser?.email || t('quotation.pages.create.issuerEmailPlaceholder')"
                  class="w-full rounded-lg border p-2 focus:border-blue-500 focus:outline-hidden"
                  :class="errors.issuerContactEmail ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
                />
                <p v-if="errors.issuerContactEmail" class="mt-1 text-xs text-red-500">
                  {{ errors.issuerContactEmail }}
                </p>
              </div>

              <div class="col-span-full">
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.projectName') }}
                  <span class="text-red-500">*</span>
                </label>
                <input
                  v-model="projectName"
                  type="text"
                  :placeholder="t('quotation.pages.create.projectNamePlaceholder')"
                  class="w-full rounded-lg border p-2 focus:border-blue-500 focus:outline-hidden"
                  :class="errors.projectName ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
                />
                <p v-if="errors.projectName" class="mt-1 text-xs text-red-500">{{ errors.projectName }}</p>
              </div>
            </div>

            <div>
              <label class="mb-1 block font-semibold text-dm-text-tertiary">
                {{ t('quotation.pages.create.paymentTerm') }}
              </label>
              <FormSelect
                test-id="payment-term-select"
                :model-value="paymentTermOption"
                :options="paymentTermSelectOptions"
                @update:model-value="(value) => (paymentTermOption = value as PaymentTermOption)"
              />
              <textarea
                v-if="paymentTermOption === 'Others'"
                v-model="paymentTermsCustom"
                data-testid="payment-term-custom-input"
                :placeholder="t('quotation.pages.create.paymentTermCustomPlaceholder')"
                rows="3"
                class="mt-2 w-full resize-y rounded-lg border p-2 focus:border-blue-500 focus:outline-hidden"
                :class="errors.paymentTerms ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
              />
              <p v-if="errors.paymentTerms" class="mt-1 text-xs text-red-500">{{ errors.paymentTerms }}</p>
            </div>

            <div>
              <label class="mb-1 block font-semibold text-dm-text-tertiary">
                {{ t('quotation.pages.create.currency') }}
              </label>
              <div
                data-testid="currency-summary"
                class="rounded-lg border border-dm-border bg-slate-100 p-2 font-mono text-dm-text"
              >
                {{ currency || 'USD' }}
              </div>
            </div>
          </div>

          <!-- Step 4 -->
          <div class="quotation-line-items-section space-y-4 dm-card p-5 shadow-xs">
            <div class="flex items-center justify-between border-b border-slate-50 pb-2">
              <div class="flex items-center gap-2">
                <Layers class="h-4 w-4 text-dm-text-tertiary" />
                <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step4Title') }}</h3>
              </div>
            </div>

            <div
              v-if="itemErrorEntries.length"
              class="space-y-1 rounded-lg border border-red-100 bg-red-50 p-3 text-sm text-red-600"
            >
              <p class="font-semibold">{{ t('quotation.pages.create.lineItemErrorsTitle') }}</p>
              <ul class="list-disc space-y-0.5 pl-4">
                <li v-for="[key, msg] in itemErrorEntries" :key="key">{{ msg }}</li>
              </ul>
            </div>

            <div class="space-y-4">
              <div
                v-for="(item, index) in items"
                :key="item.id"
                class="group relative space-y-3 rounded-xl border border-dm-border-light bg-[#fafafa]/40 p-4 transition duration-150 hover:bg-[#fafafa]"
              >
                <span
                  class="absolute -left-1.5 -top-1.5 flex h-6 w-6 items-center justify-center rounded-full border border-white bg-slate-200 text-sm font-bold text-dm-text"
                >
                  {{ index + 1 }}
                </span>
                <button
                  type="button"
                  class="absolute right-2 top-2 cursor-pointer rounded-sm p-1.5 text-dm-text-tertiary transition duration-150 hover:bg-red-50 hover:text-red-500"
                  @click="handleRemoveLineItem(item.id)"
                >
                  <Trash2 class="h-4 w-4" />
                </button>

                <div class="quotation-line-item-grid text-sm">
                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemCategory') }}
                    </label>
                    <FormSelect
                      test-id="line-item-category-select"
                      :model-value="item.type"
                      :options="[
                        { value: 'Software', label: t('quotation.pages.create.lineItemSoftware') },
                        { value: 'Other', label: t('quotation.pages.create.lineItemOthers') },
                      ]"
                      @update:model-value="
                        (nextType) => handleRowChange(item.id, { type: nextType as ItemType })
                      "
                    />
                  </div>

                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemCurrency') }}
                    </label>
                    <FormSelect
                      test-id="line-item-currency-select"
                      :model-value="item.currency || currency"
                      :options="currencyOptions"
                      @update:model-value="handleLineCurrencyChange($event as LineItemCurrency)"
                    />
                    <p class="mt-1 text-xs text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemCurrencyHint') }}
                    </p>
                  </div>

                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemNumber') }}
                    </label>
                    <div
                      data-testid="line-item-auto-number"
                      class="w-full rounded-lg border border-dm-border bg-slate-100 p-2 font-mono text-dm-text"
                    >
                      {{ autoItemNumber(index, item.type) }}
                    </div>
                    <p class="mt-1 text-xs text-dm-text-tertiary">
                      {{
                        t('quotation.pages.create.lineItemAutoNumberHint', {
                          type:
                            item.type === 'Software'
                              ? t('quotation.pages.create.lineItemSoftware')
                              : t('quotation.pages.create.lineItemOthers'),
                        })
                      }}
                    </p>
                  </div>

                  <div class="quotation-line-item-description">
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemDescription') }}
                    </label>
                    <HistoryTextInput
                      multiline
                      :rows="2"
                      removable
                      :removing="removingDescription"
                      test-id="line-item-description-input"
                      @remove-option="(option) => removeDescriptionOption(item.type, option)"
                      :placeholder="t('quotation.pages.create.lineItemDescriptionPlaceholder')"
                      :model-value="item.description || ''"
                      :options="descriptionOptionsFor(item.type)"
                      :helper-text="t('quotation.pages.create.lineItemDescriptionHelper')"
                      @update:model-value="(value) => handleDescriptionTyping(item, value)"
                      @select-option="(option) => handleDescriptionSelect(item, option)"
                      :has-more="historyHasMore"
                      :loading-more="historyLoading"
                      @load-more="$emit('loadHistoryMore')"
                    />
                    <p v-if="catalogItemForLine(item)" class="mt-1 text-xs text-dm-text-tertiary" data-testid="catalog-reference-price">
                      {{ catalogItemForLine(item)?.name }} · {{ t('quotation.pages.create.catalogReferencePrice') }}:
                      {{ listPriceForCurrency(item, currency as LineItemCurrency) ?? t('quotation.pages.create.catalogPriceMissing') }} {{ currency }}
                    </p>
                    <div
                      v-if="visibleSpellIssues(`item-${item.id}`, item.description || '').length"
                      data-testid="line-item-spell-issues"
                      class="mt-2 space-y-1 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900"
                    >
                      <p class="font-semibold">
                        {{ t('quotation.pages.create.spellCheck.found') }}
                      </p>
                      <div
                        v-for="issue in visibleSpellIssues(`item-${item.id}`, item.description || '')"
                        :key="spellIssueKey(`item-${item.id}`, issue)"
                        class="flex items-center justify-between gap-2"
                      >
                        <span>
                          {{ issue.word }} → <strong>{{ issue.suggestion }}</strong>
                        </span>
                        <span class="flex gap-2">
                          <button
                            type="button"
                            class="font-semibold underline"
                            @click="replaceItemSpellIssue(item, issue)"
                          >
                            {{ t('quotation.pages.create.spellCheck.replace') }}
                          </button>
                          <button
                            type="button"
                            class="underline"
                            @click="dismissSpellIssue(`item-${item.id}`, issue)"
                          >
                            {{ t('quotation.pages.create.spellCheck.ignore') }}
                          </button>
                        </span>
                      </div>
                    </div>
                  </div>

                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{
                        t('quotation.pages.create.lineItemListPriceCurrency', {
                          currency: item.currency || currency,
                        })
                      }}
                    </label>
                    <div class="relative">
                      <span class="pointer-events-none absolute inset-y-0 left-3 flex items-center font-mono text-dm-text-tertiary">
                        {{ getCurrencySymbol(item.currency || currency) }}
                      </span>
                      <input
                        type="number"
                        min="0"
                        step="0.0001"
                        data-testid="quote-item-list-price-input"
                        :value="item.inputDecimals?.list_price ?? (item.listPrice || '')"
                        placeholder="0.00"
                        class="w-full rounded-lg border border-dm-border bg-white py-2 pl-8 pr-2 font-mono text-dm-text focus:border-blue-500 focus:outline-hidden"
                        @input="updateEnteredItem(item, 'list_price', $event)"
                      />
                    </div>
                    <p
                      v-if="hasMissingCatalogPrice(item)"
                      class="mt-1 text-xs text-amber-600"
                    >
                      {{
                        t('quotation.pages.create.lineItemMissingCatalogPrice', {
                          currency: item.currency || currency,
                        })
                      }}
                    </p>
                  </div>

                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemDiscount') }}
                    </label>
                    <input
                      type="number"
                      min="0"
                      max="100"
                      step="0.0001"
                      data-testid="quote-item-discount-input"
                      :value="item.inputDecimals?.discount_percent ?? (item.discountPercent || '')"
                      placeholder="0"
                      class="w-full rounded-lg border border-dm-border bg-white p-2 font-mono text-dm-text focus:border-blue-500 focus:outline-hidden"
                      @input="updateEnteredItem(item, 'discount_percent', $event)"
                    />
                  </div>

                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemQty') }}
                    </label>
                    <input
                      type="number"
                      min="1"
                      step="1"
                      data-testid="quote-item-qty-input"
                      :value="quantityInputText(item.inputDecimals?.qty ?? (item.qty || ''))"
                      class="w-full rounded-lg border border-dm-border bg-white p-2 font-mono text-dm-text focus:outline-hidden"
                      @input="updateEnteredItem(item, 'qty', $event)"
                    />
                  </div>

                  <div class="flex flex-col justify-end">
                    <span class="text-xs font-medium text-dm-text-tertiary">
                      {{ t('quotation.pages.create.lineItemSubtotal') }}
                    </span>
                    <p class="pt-2 font-mono text-sm font-bold text-dm-text">
                      {{ item.listPrice <= 0 ? t('quotation.pages.create.pricePending') : getCurrencySymbol(item.currency || currency) + item.extendedPrice.toLocaleString() }}
                    </p>
                    <p class="font-mono text-xs text-emerald-500">
                      {{
                        t('quotation.pages.create.lineItemNetUnit', {
                          amount: isUnpricedItem(item) ? t('quotation.pages.create.pricePending') : `${getCurrencySymbol(item.currency || currency)}${item.netUnitPrice.toLocaleString()}`,
                        })
                      }}
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div class="border-t border-dm-border-light pt-3">
              <button
                type="button"
                class="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-dashed border-blue-200 bg-blue-50/40 px-4 py-2.5 text-sm font-semibold text-dm-primary transition duration-150 hover:border-blue-300 hover:bg-blue-50"
                @click="handleAddLineItem"
              >
                <Plus class="h-4 w-4" />
                {{ t('quotation.actions.addLineItem') }}
              </button>
            </div>
          </div>
        </div>

        <div class="space-y-6">
          <!-- Step 5 -->
          <div class="relative space-y-4 overflow-visible dm-card p-5 text-sm shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <DollarSign class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step5Title') }}</h3>
            </div>

            <div class="space-y-2 font-medium text-dm-text-secondary">
              <div class="flex justify-between">
                <span>{{ t('quotation.pages.create.summarySoftware') }}</span>
                <span class="font-mono font-bold text-dm-text">
                  {{ hasUnpricedSoftware ? t('quotation.pages.create.pricePending') : currencySymbol + softwareSubtotal.toLocaleString() }}
                </span>
              </div>
              <div class="flex justify-between">
                <span>{{ t('quotation.pages.create.summaryOthers') }}</span>
                <span class="font-mono font-bold text-dm-text">
                  {{ hasUnpricedOthers ? t('quotation.pages.create.pricePending') : currencySymbol + othersSubtotal.toLocaleString() }}
                </span>
              </div>
              <div class="flex justify-between">
                <span>
                  {{
                    t('quotation.pages.create.summaryBeforeTax', {
                      taxLabel: resolveTaxLabel(taxLabel),
                    })
                  }}
                </span>
                <span class="font-mono font-bold text-dm-text">
                  {{ hasUnpricedItems ? t('quotation.pages.create.pricePending') : currencySymbol + subtotalBeforeVat.toLocaleString() }}
                </span>
              </div>
              <div
                class="space-y-3 rounded-lg border border-dm-border-light bg-[#fafafa]/70 p-3"
              >
                <div class="grid grid-cols-1 items-end gap-3 quotation-form-grid-custom-total">
                <div class="min-w-0 space-y-3">
                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.taxLabel') }}
                    </label>
                    <HistoryTextInput
                      test-id="quote-tax-label-input"
                      v-model="taxLabel"
                      :options="taxLabelHistory"
                      :placeholder="t('quotation.pages.create.taxLabelPlaceholder')"
                      :error="errors.taxLabel"
                      :helper-text="t('quotation.pages.create.taxLabelHelper')"
                    />
                  </div>
                  <div>
                    <label class="mb-1 block font-semibold text-dm-text-tertiary">
                      {{
                        t('quotation.pages.create.taxRate', {
                          taxLabel: resolveTaxLabel(taxLabel),
                        })
                      }}
                    </label>
                    <input
                      v-model="vatRateInput"
                      @input="handleVatRateInput"
                      data-testid="quote-vat-rate-input"
                      type="text"
                      inputmode="decimal"
                      pattern="[0-9]*[.]?[0-9]{0,4}"
                      maxlength="8"
                      :placeholder="t('quotation.pages.create.taxRatePlaceholder')"
                      class="w-full rounded-lg border bg-white p-2 font-mono text-dm-text placeholder:text-slate-300 focus:border-blue-500 focus:outline-hidden"
                      :class="errors.vatRate ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
                    />
                    <p v-if="errors.vatRate" class="mt-1 text-xs text-red-500">{{ errors.vatRate }}</p>
                    <p class="mt-1 text-xs font-medium text-dm-text-tertiary">
                      {{ t('quotation.pages.create.taxRateHelper') }}
                    </p>
                  </div>
                  <div class="flex items-center justify-between gap-3">
                    <label class="font-semibold text-dm-text-tertiary">
                      {{ t('quotation.pages.create.taxCalculation') }}
                    </label>
                    <div class="inline-flex shrink-0 overflow-hidden rounded-lg border border-dm-border bg-white">
                      <button
                        type="button"
                        data-testid="quote-tax-add"
                        class="min-w-9 px-3 py-1.5 text-base font-bold transition"
                        :class="taxCalculationMode === 'add' ? 'bg-dm-primary text-white' : 'text-dm-text-secondary hover:bg-slate-50'"
                        :aria-label="t('quotation.pages.create.taxAdd')"
                        @click="taxCalculationMode = 'add'"
                      >+</button>
                      <button
                        type="button"
                        data-testid="quote-tax-subtract"
                        class="min-w-9 border-l border-dm-border px-3 py-1.5 text-base font-bold transition"
                        :class="taxCalculationMode === 'subtract' ? 'bg-dm-primary text-white' : 'text-dm-text-secondary hover:bg-slate-50'"
                        :aria-label="t('quotation.pages.create.taxSubtract')"
                        @click="taxCalculationMode = 'subtract'"
                      >−</button>
                    </div>
                  </div>
                </div>
                <div class="min-w-0 w-full text-right 2xl:w-[220px]">
                  <span class="block truncate text-xs font-semibold text-dm-text-tertiary">
                    {{
                      t('quotation.pages.create.taxAmount', {
                        taxLabel: resolveTaxLabel(taxLabel),
                      })
                    }}
                  </span>
                  <span class="font-mono font-bold text-dm-text">
                    {{ hasUnpricedItems ? t('quotation.pages.create.pricePending') : currencySymbol + vatAmount.toLocaleString() }}
                  </span>
                </div>
                </div>
              <div class="border-t border-dm-border-light pt-3">
                <label class="mb-1 block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.deductionAmount') }}
                </label>
                <input
                  v-model="deductionAmountInput"
                  data-testid="quote-deduction-amount-input"
                  type="text"
                  inputmode="decimal"
                  min="0"
                  :max="maxDeductionAmount"
                  step="0.01"
                  @input="handleDeductionAmountInput"
                  class="w-full rounded-lg border bg-white p-2 font-mono text-dm-text placeholder:text-slate-300 focus:border-blue-500 focus:outline-hidden"
                  :class="errors.deductionAmount ? 'border-red-400 bg-red-50/20' : 'border-dm-border'"
                  :placeholder="t('quotation.pages.create.deductionAmountPlaceholder')"
                />
                <p
                  v-if="errors.deductionAmount"
                  class="mt-1 text-xs text-red-500"
                >
                  {{ errors.deductionAmount }}
                </p>
                <p class="mt-1 text-xs font-medium text-dm-text-tertiary">
                  {{ t('quotation.pages.create.deductionAmountHelper') }}
                </p>
              </div>
              </div>
              <div class="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,120px)_minmax(0,80px)] items-end gap-3 rounded-lg border border-dm-border-light bg-white p-3">
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.customTotalLabel') }}
                  </label>
                  <input
                    v-model="customTotalLabel"
                    type="text"
                    maxlength="120"
                    :placeholder="t('quotation.pages.create.customTotalLabelPlaceholder')"
                    class="w-full rounded-lg border border-dm-border bg-white p-2 text-dm-text placeholder:text-slate-300 focus:border-blue-500 focus:outline-hidden"
                  />
                </div>
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.customTotalAmount') }}
                  </label>
                  <input
                    v-model="customTotalAmountInput"
                    type="text"
                    inputmode="decimal"
                    min="0"
                    step="0.01"
                    class="w-full rounded-lg border border-dm-border bg-white p-2 font-mono text-dm-text placeholder:text-slate-300 focus:border-blue-500 focus:outline-hidden"
                  />
                </div>
                <div>
                  <label class="mb-1 block font-semibold text-dm-text-tertiary">
                    {{ t('quotation.pages.create.customTotalCurrency') }}
                  </label>
                  <FormSelect
                    test-id="quote-custom-total-currency"
                    :model-value="customTotalCurrency"
                    :options="currencyOptions"
                    @update:model-value="customTotalCurrency = $event"
                  />
                </div>
                <p class="col-span-3 min-w-0 text-xs font-medium text-dm-text-tertiary">
                  {{ t('quotation.pages.create.customTotalHelper') }}
                </p>
              </div>
              <div
                class="my-2 flex justify-between border-t border-dm-border-light pt-2 text-base font-extrabold text-dm-text"
              >
                <span class="text-dm-primary">{{ t('quotation.pages.create.grandTotal') }}</span>
                <span class="font-mono text-dm-primary">
                  {{ hasUnpricedItems ? t('quotation.pages.create.pricePending') : currencySymbol + grandTotal.toLocaleString() }}
                </span>
              </div>
            </div>
          </div>

          <!-- Step 6 -->
          <div class="space-y-4 dm-card p-5 text-sm shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <FileText class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step6Title') }}</h3>
            </div>
            <div>
              <div class="mb-1 flex items-center justify-between gap-3">
                <label class="block font-semibold text-dm-text-tertiary">
                  {{ t('quotation.pages.create.remarksLabel') }}
                </label>
                <button
                  type="button"
                  class="cursor-pointer text-xs font-semibold text-dm-primary hover:text-blue-700"
                  @click="remarksDisclaimer = DEFAULT_REMARKS_DISCLAIMER"
                >
                  {{ t('quotation.actions.showTemplate') }}
                </button>
              </div>
              <textarea
                v-model="remarksDisclaimer"
                rows="8"
                :placeholder="t('quotation.pages.create.remarksPlaceholder')"
                class="w-full rounded-lg border border-dm-border p-2 leading-relaxed text-dm-text focus:border-blue-500 focus:outline-hidden"
              />
              <div
                v-if="visibleSpellIssues('remarks', remarksDisclaimer).length"
                data-testid="remarks-spell-issues"
                class="mt-2 space-y-1 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900"
              >
                <p class="font-semibold">
                  {{ t('quotation.pages.create.spellCheck.found') }}
                </p>
                <div
                  v-for="issue in visibleSpellIssues('remarks', remarksDisclaimer)"
                  :key="spellIssueKey('remarks', issue)"
                  class="flex items-center justify-between gap-2"
                >
                  <span>
                    {{ issue.word }} → <strong>{{ issue.suggestion }}</strong>
                  </span>
                  <span class="flex gap-2">
                    <button
                      type="button"
                      class="font-semibold underline"
                      @click="replaceRemarksSpellIssue(issue)"
                    >
                      {{ t('quotation.pages.create.spellCheck.replace') }}
                    </button>
                    <button
                      type="button"
                      class="underline"
                      @click="dismissSpellIssue('remarks', issue)"
                    >
                      {{ t('quotation.pages.create.spellCheck.ignore') }}
                    </button>
                  </span>
                </div>
              </div>
              <p class="mt-1 text-xs font-medium text-dm-text-tertiary">
                {{ t('quotation.pages.create.remarksHint') }}
              </p>
            </div>
          </div>

          <p
            v-if="spellIssueCount"
            data-testid="spell-check-summary"
            class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900"
          >
            {{ t('quotation.pages.create.spellCheck.summary', { count: spellIssueCount }) }}
          </p>

          <div class="space-y-3 dm-card p-5 shadow-xs">
            <div class="flex items-center gap-2 border-b border-slate-50 pb-2">
              <PenLine class="h-4 w-4 text-dm-text-tertiary" />
              <h3 class="text-sm font-bold text-dm-text">{{ t('quotation.pages.create.step7Title') }}</h3>
            </div>
            <SignaturePicker
              :model-value="issuerSignature"
              :user-email="currentUser?.email"
              @update:model-value="
                (signature) => {
                  issuerSignature = signature
                  if (currentUser?.email) {
                    rememberUserSignature(currentUser.email, signature)
                  }
                }
              "
            />
            <p class="text-xs font-medium text-dm-text-tertiary">
              {{ t('quotation.pages.create.signatureHint') }}
            </p>
          </div>

          <div class="space-y-2 pt-2">
            <button
              type="button"
              class="dm-btn-primary w-full cursor-pointer py-3 text-sm font-bold"
              :disabled="saving"
              @click="handleSubmit('Generated')"
            >
              <FileSpreadsheet class="h-4 w-4" />
              {{ t('quotation.actions.saveAndGenerate') }}
            </button>
            <button
              type="button"
              class="flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg border border-dm-border bg-[#fafafa] py-2.5 text-sm font-semibold text-dm-text transition duration-150 hover:bg-slate-100"
              :disabled="saving"
              @click="handleSubmit('Draft')"
            >
              <Save class="h-4 w-4" />
              {{ t('quotation.actions.saveDraft') }}
            </button>
            <button
              type="button"
              class="block w-full cursor-pointer py-1 text-center text-xs font-semibold text-dm-text-tertiary transition duration-150 hover:text-dm-text-secondary"
              @click="emit('navigateToTab', 'list')"
            >
              {{ t('quotation.actions.cancelAndReturn') }}
            </button>
          </div>
        </div>
      </div>

      <button
        type="button"
        data-testid="quote-preview-resizer"
        class="quotation-preview-resizer group relative hidden w-6 shrink-0 cursor-col-resize items-center justify-center"
        :aria-label="t('quotation.pages.create.previewResizeLabel')"
        :title="t('quotation.pages.create.previewResizeTitle')"
        @pointerdown="handleResizeStart"
      >
        <span
          class="h-full w-0.5 rounded-full bg-slate-200 transition group-hover:bg-dm-primary group-active:bg-dm-primary"
        />
        <span
          class="absolute top-1/2 h-20 w-1.5 -translate-y-1/2 rounded-full bg-slate-400 shadow-sm transition group-hover:bg-dm-primary group-active:bg-dm-primary"
        />
      </button>

      <div
        data-testid="quote-preview-pane"
        class="quotation-preview-pane min-w-0"
      >
        <div class="flex w-full flex-col">
          <div
            class="max-h-[calc(100vh-96px)] overflow-x-auto overflow-y-auto rounded-xl border border-dm-border bg-slate-100 p-3 shadow-inner"
          >
            <p v-if="hasUnpricedItems" class="mb-2 text-sm text-amber-600" role="status">{{ t('quotation.pages.create.pricePending') }}</p>
            <QuotationPreview
              v-else
              :quote="previewQuote"
              :current-user="currentUser"
              fill-width
              adaptive-spacing
              :official-version="officialPreviewVersion"
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style>
.quotation-create-layout {
  container: quotation-create / inline-size;
}

.quotation-create-panes {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1.5rem;
}

.quotation-form-pane {
  container: quotation-form / inline-size;
}

@container quotation-create (min-width: 940px) {
  .quotation-create-panes {
    grid-template-columns: minmax(0, 1fr) 24px
      clamp(480px, calc(var(--preview-pane-width) - 12px), calc(100% - 444px));
    align-items: start;
    gap: 0;
  }

  .quotation-preview-resizer {
    display: flex;
    position: sticky;
    top: 1.5rem;
    height: calc(100vh - 3rem);
  }

  .quotation-preview-pane {
    position: sticky;
    top: 1.5rem;
  }
}

@container quotation-form (min-width: 400px) {
  .quotation-form-grid-two {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .quotation-form-span-two {
    grid-column: span 2;
  }

  .quotation-form-grid-three {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@container quotation-form (min-width: 680px) {
  .quotation-form-grid-custom-total {
    grid-template-columns: minmax(0, 1fr) 220px;
  }
}

.quotation-line-items-section {
  container: quotation-line-items / inline-size;
}

.quotation-line-item-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1rem;
}

.quotation-line-item-description {
  grid-column: span 1;
  min-width: 0;
}

@container quotation-line-items (min-width: 400px) {
  .quotation-line-item-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .quotation-line-item-description {
    grid-column: span 2;
  }
}

@container quotation-line-items (min-width: 560px) {
  .quotation-line-item-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .quotation-line-item-description {
    grid-column: span 3;
  }
}
</style>
