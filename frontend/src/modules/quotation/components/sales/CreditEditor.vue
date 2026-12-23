<script setup lang="ts">
import { useUserStore } from '@/store/user'
import CreditFields from './CreditFields.vue'
import { defaults, extended } from './creditFields'
import SignaturePicker from '../SignaturePicker.vue'
import type { CreditLine } from '../../api/credits'
import { cents, decimal } from '../../utils/creditMath'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowLeft, Download, Eye, X } from 'lucide-vue-next'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import {
  getCredit,
  getCreditSources,
  getCreditSummary,
  saveCredit,
  voidCredit,
  downloadCredit,
  getCreditPdf,
  type CreditNote,
  type CreditSource,
  type CreditSummary
} from '../../api/credits'
import {
  creditAmounts,
  creditRequestKey,
  creditReasons,
  creditReasonLabel,
  money
} from '../../utils/creditMath'
import BaseSearchableSelect from '@/components/ui/BaseSearchableSelect.vue'
import BaseDatePicker from '@/components/ui/BaseDatePicker.vue'
import CreditPreview from './CreditPreview.vue'
import FormSelect from '../FormSelect.vue'
import DocumentDeleteDialog from '../DocumentDeleteDialog.vue'
import QuotationPdfPages from '../QuotationPdfPages.vue'

const route = useRoute(),
  router = useRouter()
const { locale } = useI18n()
const t = (en: string, cn: string) => (locale.value.startsWith('zh') ? cn : en)
const sources = ref<CreditSource[]>([]),
  sourceId = ref('')
const sourceOptions = computed(() =>
  sources.value.map((item) => ({
    value: item.id,
    label: `${item.currency} · ${item.invoice_no} · ${item.customer_name}`,
    description: `${item.invoice_date} · ${money(item.total, item.currency)}`
  }))
)
const summary = ref<CreditSummary>(),
  note = ref<CreditNote>()
const officialPdf = ref<Blob>(),
  pdfError = ref(false)
const loading = ref(true),
  busy = ref(false),
  error = ref('')
type ConfirmationAction = 'issue' | 'delete' | 'void'
const enlarged = ref(false),
  confirmation = ref<ConfirmationAction | null>(null),
  voidReason = ref('')
const today = () => new Date().toLocaleDateString('sv-SE')
const date = ref(today()),
  reason = ref<string>(creditReasons[0][0]),
  customReason = ref('')
const reasonOptions = computed(() =>
  creditReasons.map(([value, cn]) => ({ value, label: t(value, cn) }))
)
const description = ref(''),
  terms = ref(''),
  amount = ref(''),
  full = ref(false)
const requestKey = ref(creditRequestKey())
let sourceRequest = 0
const readOnly = computed(() => !!note.value && note.value.state !== 'draft')
const effectiveReason = computed(() =>
  reason.value === 'Other'
    ? customReason.value.trim() || (readOnly.value ? note.value!.reason : '')
    : reason.value
)
const source = computed(() =>
  readOnly.value ? note.value?.invoice : summary.value?.invoice
)
const userStore = useUserStore()
const fields = ref<Record<string, string>>({})
const signer = ref(''),
  title = ref(''),
  signature = ref('')
const missingSignatureFields = computed(() =>
  [
    !signer.value.trim() && t('signer name', '签署人姓名'),
    !title.value.trim() && t('job title', '职位'),
    !signature.value && t('signature', '签名')
  ].filter(Boolean)
)
const readyToIssue = computed(
  () => valid.value && !missingSignatureFields.value.length
)
const lines = ref<CreditLine[]>([])
const byItem = ref(false)
const calculated = computed(() =>
  lines.value.map((line) => ({ ...line, extended: extended(line) }))
)
const lineSum = computed(() =>
  decimal(
    calculated.value.reduce((sum, line) => sum + cents(line.extended), 0n)
  )
)
const documentSource = computed(() =>
  source.value
    ? {
        ...source.value,
        ...fields.value,
        signatory_name: signer.value,
        signatory_title: title.value,
        lines: byItem.value ? calculated.value : []
      }
    : undefined
)
const blank = (): CreditLine => ({
  product_name: '',
  description: '',
  quantity: '1',
  unit_price: ''
})
function populate(result: CreditSummary, saved = note.value) {
  const data = saved?.invoice ?? result.invoice
  fields.value = defaults(data)
  if (!result.invoice.invoice_date)
    fields.value.invoice_date = data.invoice_date || ''
  signer.value = saved?.signatory_name ?? data.signatory_name ?? ''
  title.value = saved?.signatory_title ?? data.signatory_title ?? ''
  signature.value = saved?.issuer_signature ?? ''
  lines.value =
    (saved ? data.lines : result.items)?.map((line) => ({ ...line })) ?? []
  byItem.value = !!lines.value.length
  if (!lines.value.length) lines.value = [blank()]
}
function changeLines(index?: number) {
  if (index === undefined) lines.value.push(blank())
  else lines.value.splice(index, 1)
  full.value = false
}
function enterAmount(event: Event) {
  amount.value = (event.target as HTMLInputElement).value
  full.value = false
}
function setMode(items: boolean) {
  if (byItem.value === items) return
  byItem.value = items
  full.value = false
  if (!items) amount.value = lineSum.value
}
const remaining = computed(() => summary.value?.remaining || '0.00')
const amounts = computed(() =>
  source.value
    ? creditAmounts(
        byItem.value ? lineSum.value : amount.value,
        source.value.tax_rate,
        remaining.value,
        full.value
      )
    : null
)
const valid = computed(
  () =>
    !!source.value &&
    !!date.value &&
    !!effectiveReason.value &&
    !!amounts.value?.valid &&
    (!byItem.value ||
      calculated.value.every(
        (row) =>
          row.extended && (row.product_name.trim() || row.description.trim())
      )) &&
    !busy.value
)
const shownBase = computed(() =>
  readOnly.value ? note.value!.base : amounts.value?.base || '0.00'
)
const shownTax = computed(() =>
  readOnly.value ? note.value!.tax : amounts.value?.tax || '0.00'
)
const shownTotal = computed(() =>
  readOnly.value ? note.value!.amount : amounts.value?.total || '0.00'
)
const shownNet = computed(() =>
  readOnly.value ? remaining.value : amounts.value?.net || remaining.value
)

const confirmationCopy = computed(() => {
  switch (confirmation.value) {
    case 'issue':
      return {
        title: t('Issue credit note', '开具贷项通知单'),
        description: t(
          'Once issued, this credit note cannot be edited.',
          '正式开具后，贷项通知单不可再编辑。'
        ),
        confirmLabel: t('Confirm issue', '确认开具')
      }
    case 'void':
      return {
        title: t('Void credit note', '作废贷项通知单'),
        description: t(
          'Voiding this credit note restores the amount available for credit on the original invoice.',
          '作废贷项通知单后，将恢复原发票的相应可冲减额度。'
        ),
        confirmLabel: t('Confirm void', '确认作废')
      }
    default:
      return {
        title: t('Delete draft credit note', '删除贷项通知单草稿'),
        description: t(
          'This draft will be permanently deleted. The original invoice will not be affected.',
          '该草稿将被永久删除，原发票不受影响。'
        ),
        confirmLabel: t('Confirm delete', '确认删除')
      }
  }
})
const confirmationDetails = computed(() =>
  source.value
    ? [
        ...(note.value?.number
          ? [
              {
                label: t('Credit note no.', '贷项通知单编号'),
                value: note.value.number,
                mono: true
              }
            ]
          : []),
        {
          label: t('Original invoice no.', '原发票编号'),
          value: source.value.invoice_no,
          mono: true
        },
        {
          label: t('Customer', '客户'),
          value: source.value.customer_name || '—'
        },
        {
          label: t('Total credit amount', '冲减总额'),
          value: money(shownTotal.value, source.value.currency),
          mono: true
        }
      ]
    : []
)
const confirmationDisabled = computed(
  () =>
    busy.value ||
    (confirmation.value === 'issue' && !readyToIssue.value) ||
    (confirmation.value === 'void' && !voidReason.value.trim())
)
function openConfirmation(action: ConfirmationAction) {
  if (busy.value || !source.value) return
  if (action === 'issue' && !readyToIssue.value) return
  if (action === 'delete' && note.value?.state !== 'draft') return
  if (action === 'void' && note.value?.state !== 'issued') return
  error.value = ''
  voidReason.value = ''
  confirmation.value = action
}
function cancelConfirmation() {
  if (busy.value) return
  confirmation.value = null
  voidReason.value = ''
  error.value = ''
}
function confirmAction() {
  if (confirmationDisabled.value) return
  if (confirmation.value === 'issue') void save('issue')
  else if (confirmation.value === 'delete') void removeDraft()
  else if (confirmation.value === 'void') void submitVoid()
}

function reset() {
  confirmation.value = null
  voidReason.value = ''
  note.value = undefined
  officialPdf.value = undefined
  pdfError.value = false
  summary.value = undefined
  sourceId.value = ''
  date.value = today()
  reason.value = creditReasons[0][0]
  customReason.value = ''
  description.value = terms.value = amount.value = ''
  full.value = false
  requestKey.value = creditRequestKey()
  error.value = ''
}
function onPdfFailed() {
  officialPdf.value = undefined
  pdfError.value = true
}
function displayError(
  action: 'load' | 'save' | 'delete' | 'void' | 'download'
) {
  const messages = {
    load: [
      'Could not load the credit note or invoice. Please try again.',
      '无法加载贷项通知单或发票，请重试。'
    ],
    save: [
      'Could not save the credit note. Check the available credit amount and invoice status, then try again.',
      '无法保存贷项通知单，请检查冲减额度和发票状态后重试。'
    ],
    delete: [
      'Could not delete the draft credit note. Please try again.',
      '无法删除贷项通知单草稿，请重试。'
    ],
    void: [
      'Could not void the credit note. Refresh its status and try again.',
      '无法作废贷项通知单，请刷新状态后重试。'
    ],
    download: [
      'Could not download the PDF. Please try again.',
      '无法下载 PDF，请重试。'
    ]
  }
  const [en, cn] = messages[action]
  error.value = t(en, cn)
}
function onSourceChange(id: string) {
  if (sourceId.value === id) return
  sourceId.value = id
  description.value = terms.value = customReason.value = ''
  reason.value = creditReasons[0][0]
  requestKey.value = creditRequestKey()
  void selectSource(id)
}
async function selectSource(id: string, keep = false) {
  const current = ++sourceRequest
  if (!keep) {
    amount.value = ''
    full.value = false
  }
  summary.value = undefined
  if (!id) return
  try {
    const result = await getCreditSummary(id)
    if (current === sourceRequest) {
      summary.value = result
      populate(result)
    }
  } catch {
    if (current === sourceRequest) displayError('load')
  }
}
async function load() {
  ++sourceRequest
  reset()
  loading.value = true
  try {
    const id = String(route.params.creditId || '')
    const copyId = String(route.query.copy || '')
    if (id || copyId) {
      const result = await getCredit(id || copyId)
      const copying = !id
      if (copying) sources.value = await getCreditSources()
      else note.value = result
      sourceId.value = result.invoice.id
      if (!copying) date.value = result.date
      if (creditReasons.some(([value]) => value === result.reason)) {
        reason.value = result.reason
      } else {
        reason.value = 'Other'
        customReason.value = result.reason
      }
      description.value = result.description
      terms.value = result.terms
      amount.value = result.base
      await selectSource(sourceId.value, true)
      if (copying) {
        if (!summary.value) return
        populate(summary.value, result)
        signature.value = ''
        return
      }
      full.value = !!result.full && result.state === 'draft'
      if (full.value) fillFull()
      if (result.state !== 'draft') {
        try {
          officialPdf.value = await getCreditPdf(result.id)
        } catch {
          pdfError.value = true
        }
      }
    } else {
      sources.value = await getCreditSources()
      sourceId.value = String(route.query.invoice || '')
      if (sources.value.some((item) => item.id === sourceId.value)) {
        await selectSource(sourceId.value, true)
      } else sourceId.value = ''
    }
    if (note.value?.state === 'draft') sources.value = await getCreditSources()
  } catch {
    displayError('load')
  } finally {
    loading.value = false
    if (route.hash === '#signature' && !readOnly.value) {
      await nextTick()
      document.getElementById('signature')?.scrollIntoView({ block: 'center' })
    }
  }
}
function fillFull() {
  if (!source.value) return
  const computedAmount = creditAmounts(
    '0',
    source.value.tax_rate,
    remaining.value,
    true
  )
  if (computedAmount?.valid) {
    full.value = true
    if (byItem.value && lineSum.value !== computedAmount.base)
      byItem.value = false
    amount.value = computedAmount.base
  }
}
async function save(action: 'draft' | 'issue') {
  if (!valid.value || !sourceId.value) return
  if (action === 'issue' && !readyToIssue.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await saveCredit(sourceId.value, {
      action,
      request_key: requestKey.value,
      draft_id: note.value?.id,
      amount: byItem.value ? shownBase.value : amount.value,
      fields_override: fields.value,
      lines: byItem.value ? calculated.value : [],
      signatory_name: signer.value,
      signatory_title: title.value,
      issuer_signature: signature.value,
      full: full.value,
      issue_date: date.value,
      reason: effectiveReason.value,
      description: description.value,
      terms: terms.value,
      language: 'en'
    })
    if (!result.note) throw new Error('Missing note')
    confirmation.value = null
    await router.replace('/quotation/sales/credits')
  } catch {
    displayError('save')
  } finally {
    busy.value = false
  }
}
async function removeDraft() {
  if (note.value?.state !== 'draft' || busy.value || !sourceId.value) return
  busy.value = true
  try {
    await saveCredit(sourceId.value, {
      action: 'delete',
      draft_id: note.value.id
    })
    confirmation.value = null
    await router.push('/quotation/sales/credits')
  } catch {
    displayError('delete')
  } finally {
    busy.value = false
  }
}
async function submitVoid() {
  if (note.value?.state !== 'issued' || busy.value || !voidReason.value.trim())
    return
  busy.value = true
  try {
    await voidCredit(note.value, voidReason.value.trim())
    confirmation.value = null
    voidReason.value = ''
    await load()
  } catch {
    displayError('void')
  } finally {
    busy.value = false
  }
}
async function download() {
  if (!note.value || busy.value) return
  try {
    await downloadCredit(note.value)
  } catch {
    displayError('download')
  }
}
onMounted(load)
watch(() => route.fullPath, load)
</script>

<template>
  <section class="min-w-0 space-y-3" data-testid="credit-editor">
    <div class="flex items-center gap-3">
      <RouterLink
        to="/quotation/sales/credits"
        :aria-label="t('Back', '返回')"
        class="text-dm-text-secondary"
        ><ArrowLeft class="h-5 w-5"
      /></RouterLink>
      <h1 class="text-xl font-semibold">
        {{
          readOnly
            ? note?.number
            : note
              ? t('Edit draft credit note', '编辑贷项通知单草稿')
              : t('Create credit note', '创建贷项通知单')
        }}
      </h1>
      <span v-if="note" class="rounded-full bg-slate-100 px-3 py-1 text-xs">{{
        note.state === 'issued'
          ? t('Issued', '已开具')
          : note.state === 'void'
            ? t('Voided', '已作废')
            : t('Draft', '草稿')
      }}</span>
    </div>
    <p
      v-if="error && !confirmation"
      role="alert"
      class="rounded-lg bg-rose-50 p-3 text-sm text-rose-700"
    >
      {{ error }}
    </p>
    <p v-if="loading" class="dm-card p-8 text-center text-dm-text-secondary">
      {{ t('Loading…', '加载中…') }}
    </p>
    <div
      v-else
      class="grid min-w-0 items-start gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]"
    >
      <div class="min-w-0 space-y-4">
        <div class="dm-card space-y-2.5 p-4">
          <h2 class="font-semibold">
            1. {{ t('Original invoice', '原发票') }}
          </h2>
          <BaseSearchableSelect
            v-if="!readOnly && !note"
            :model-value="sourceId"
            :options="sourceOptions"
            :aria-label="t('Original invoice', '原发票')"
            :placeholder="
              t(
                'Search by invoice number, customer or currency',
                '搜索发票编号、客户名称或币种'
              )
            "
            :empty-text="t('No matching invoices', '没有匹配的发票')"
            :clearable="false"
            wrap-labels
            input-class="dm-input !pr-10"
            panel-class="qmp-dropdown-panel"
            test-id="credit-source"
            @change="onSourceChange"
          />
          <RouterLink
            v-else-if="source"
            class="text-sm text-dm-primary"
            :to="'/quotation/sales/invoices/' + source.id"
            >{{ source.currency }} · {{ source.invoice_no }} ·
            {{ source.customer_name }}</RouterLink
          >
          <template v-if="source">
            <label
              v-if="!summary?.invoice.invoice_date"
              class="block text-xs text-dm-text-secondary"
            >
              {{ t('Original invoice date', '原发票日期') }}
              <BaseDatePicker
                v-model="fields.invoice_date"
                :disabled="readOnly"
                input-class="dm-input w-full mt-1"
              />
            </label>
            <div class="flex justify-between text-xs text-dm-text-secondary">
              <span
                >{{ source.invoice_date || fields.invoice_date || '—' }} ·
                {{ source.currency }}</span
              ><span
                >{{ t('Tax rate', '税率') }}
                {{ Number(source.tax_rate) }}%</span
              >
            </div>
            <div class="flex justify-between text-sm">
              <span>{{ t('Original invoice amount', '发票金额') }}</span
              ><span>{{
                money(summary?.total || source.total, source.currency)
              }}</span>
            </div>
            <div class="flex justify-between text-sm">
              <span>{{ t('Total credited', '已冲减') }}</span
              ><span>{{
                money(summary?.credited || '0.00', source.currency)
              }}</span>
            </div>
            <div
              class="flex justify-between rounded-lg bg-blue-50 p-3 text-sm font-semibold text-blue-700"
            >
              <span>{{ t('Amount available for credit', '可冲减余额') }}</span
              ><span data-testid="credit-remaining">{{
                money(remaining, source.currency)
              }}</span>
            </div>
          </template>
        </div>
        <CreditFields
          v-if="source"
          v-model="fields"
          :group="0"
          :disabled="readOnly"
        />
        <CreditFields
          v-if="source"
          v-model="fields"
          :group="1"
          :disabled="readOnly"
        />
        <div v-if="source" class="dm-card space-y-3 p-4">
          <h2 class="font-semibold">
            4. {{ t('Credit note details', '冲减明细') }}
          </h2>
          <div class="grid gap-3 sm:grid-cols-2">
            <div class="min-w-0 text-xs text-dm-text-secondary">
              <label class="mb-1 block">{{
                t('Issue date', '开具日期')
              }}</label>
              <BaseDatePicker
                v-model="date"
                :disabled="readOnly"
                :clearable="false"
                input-class="dm-input h-10 w-full"
              />
            </div>
            <div class="min-w-0 text-xs text-dm-text-secondary">
              <span>{{ t('Reason for credit', '冲减原因') }}</span>
              <FormSelect
                v-model="reason"
                :options="reasonOptions"
                :aria-label="t('Reason for credit', '冲减原因')"
                :disabled="readOnly"
                class-name="mt-1"
                trigger-class-name="h-10"
                test-id="credit-reason"
              />
            </div>
          </div>
          <label
            v-if="reason === 'Other'"
            class="block text-xs text-dm-text-secondary"
          >
            {{ t('Specify reason for credit', '请填写冲减原因') }}
            <span v-if="!readOnly" class="text-rose-600">*</span>
            <input
              v-model="customReason"
              :disabled="readOnly"
              :required="!readOnly"
              maxlength="500"
              class="dm-input mt-1 w-full"
              :placeholder="t('Enter a specific reason', '请输入具体冲减原因')"
              data-testid="credit-custom-reason"
            />
          </label>
          <div
            v-if="!readOnly"
            class="flex rounded-lg bg-slate-100 p-1 text-sm"
          >
            <button
              v-for="mode in [true, false]"
              type="button"
              :key="String(mode)"
              class="flex-1 py-2 rounded-md"
              :class="
                byItem === mode ? 'bg-white text-dm-primary shadow-sm' : ''
              "
              @click="setMode(mode)"
            >
              {{
                mode
                  ? t('By item', '按明细冲减')
                  : t('By amount', '按金额冲减')
              }}
            </button>
          </div>
          <template v-if="byItem">
            <section
              v-for="(line, i) in lines"
              :key="i"
              class="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
              @input="full = false"
            >
              <div class="flex items-center justify-between">
                <b>{{ t('Item', '产品') }} {{ i + 1 }}</b>
                <button
                  type="button"
                  v-if="!readOnly && lines.length > 1"
                  class="text-rose-600"
                  @click="changeLines(i)"
                >
                  {{ t('Remove', '移除') }}
                </button>
              </div>
              <label class="block"
                >{{ t('Product name', '产品名称')
                }}<input
                  class="dm-input mt-1 w-full"
                  v-model="line.product_name"
                  maxlength="255"
                  :disabled="readOnly"
              /></label>
              <label class="block"
                >{{ t('Description', '产品描述')
                }}<textarea
                  class="dm-input mt-1 w-full !h-auto"
                  rows="2"
                  v-model="line.description"
                  maxlength="4000"
                  :disabled="readOnly"
                />
              </label>
              <div class="grid grid-cols-2 gap-3">
                <label
                  >{{ t('Qty', '数量')
                  }}<input
                    class="dm-input mt-1 w-full"
                    v-model="line.quantity"
                    inputmode="decimal"
                    :disabled="readOnly"
                /></label>
                <label
                  >{{ t('Unit price', '单价')
                  }}<input
                    class="dm-input mt-1 w-full"
                    v-model="line.unit_price"
                    inputmode="decimal"
                    :disabled="readOnly"
                /></label>
              </div>
              <div class="text-right font-semibold">
                {{ t('Extended price', '小计') }} ·
                {{ money(calculated[i].extended, source.currency) }}
              </div>
            </section>
            <button
              v-if="!readOnly && lines.length < 200"
              type="button"
              class="w-full rounded-lg border border-dashed border-blue-300 p-2 text-dm-primary"
              @click="changeLines()"
            >
              ＋ {{ t('Add item', '添加明细') }}
            </button>
          </template>
          <label v-else class="block text-xs text-dm-text-secondary"
            >{{ t('Description', '说明')
            }}<input
              v-model="description"
              :disabled="readOnly"
              maxlength="500"
              class="dm-input mt-1 w-full"
              :placeholder="t('Optional description', '填写冲减说明（选填）')"
          /></label>
        </div>
        <div v-if="source" class="dm-card space-y-3 p-4">
          <h2 class="font-semibold">5. {{ t('Totals', '金额汇总') }}</h2>
          <label class="block text-xs text-dm-text-secondary">
            <span
              >{{ t('Credit amount before tax', '未税冲减金额') }} ({{
                source.currency
              }})</span
            >
            <button
              v-if="!readOnly"
              type="button"
              @click="fillFull"
              class="float-right font-semibold text-dm-primary"
            >
              {{ t('Credit remaining balance', '全额冲减') }}
            </button>
            <input
              :value="byItem ? lineSum : amount"
              :readonly="byItem"
              :disabled="readOnly"
              inputmode="decimal"
              data-testid="credit-base-input"
              class="dm-input mt-1 w-full"
              @input="enterAmount"
            />
          </label>
          <div class="flex justify-between text-sm">
            <span>{{ t('Tax', '税额') }} ({{ Number(source.tax_rate) }}%)</span
            ><span data-testid="credit-tax">{{
              money(shownTax, source.currency)
            }}</span>
          </div>
          <div class="flex justify-between font-semibold">
            <span>{{ t('Total credit amount', '冲减总额') }}</span
            ><span data-testid="credit-total">{{
              money(shownTotal, source.currency)
            }}</span>
          </div>
          <div
            class="flex justify-between rounded-lg bg-blue-50 p-3 text-sm font-semibold text-blue-700"
          >
            <span>{{
              t('Invoice total after credits', '冲减后发票净额')
            }}</span
            ><span>{{ money(shownNet, source.currency) }}</span>
          </div>
          <p
            v-if="!readOnly && (byItem || amount) && !amounts?.valid"
            class="text-xs text-rose-600"
          >
            {{
              t(
                'Enter a valid credit amount within the available balance.',
                '冲减金额无效或超出可冲减余额。'
              )
            }}
          </p>
          <p v-if="note?.state === 'void'" class="text-sm text-rose-700">
            {{ t('Reason for voiding', '作废原因') }}: {{ note.void_reason }}
          </p>
        </div>
        <CreditFields
          v-if="source"
          v-model="fields"
          :group="2"
          :disabled="readOnly"
        />
        <section v-if="source" id="signature" class="dm-card space-y-3 p-4">
          <h2 class="font-semibold">
            7. {{ t('Additional notes & signature', '补充说明及签名') }}
          </h2>
          <label class="block text-xs text-dm-text-secondary"
            >{{ t('Additional notes and disclaimers', '补充说明与免责声明')
            }}<textarea
              v-model="terms"
              :disabled="readOnly"
              maxlength="2000"
              rows="3"
              class="dm-input mt-1 w-full"
              :placeholder="
                t(
                  'Optional; shown at the bottom of the credit note',
                  '选填，内容将显示在贷项通知单底部'
                )
              "
            />
          </label>
          <div class="grid grid-cols-2 gap-3 text-xs">
            <label
              >{{ t('Name', '签署人')
              }}<input
                class="dm-input mt-1 w-full"
                v-model="signer"
                name="signatory_name"
                maxlength="120"
                :disabled="readOnly"
            /></label>
            <label
              >{{ t('Title', '职位')
              }}<input
                class="dm-input mt-1 w-full"
                v-model="title"
                name="signatory_title"
                maxlength="120"
                :disabled="readOnly"
            /></label>
          </div>
          <SignaturePicker
            v-if="!readOnly"
            :key="sourceId"
            v-model="signature"
            :user-email="userStore.user?.email || userStore.user?.username"
          />
          <p
            v-if="!readOnly && missingSignatureFields.length"
            role="status"
            class="text-xs text-amber-700"
            data-testid="credit-missing-signature"
          >
            {{
              t(
                'Required to issue: ' +
                  missingSignatureFields.join(', ') +
                  '. You can still save a draft.',
                '正式开具前请补充' +
                  missingSignatureFields.join('、') +
                  '。可先保存草稿。'
              )
            }}
          </p>
        </section>
        <div v-if="source" class="flex flex-wrap justify-end gap-2">
          <RouterLink
            class="dm-btn-default px-4 py-2"
            to="/quotation/sales/credits"
            >{{ t('Back', '返回') }}</RouterLink
          >
          <template v-if="!readOnly">
            <button
              v-if="note"
              class="dm-btn-default px-4 py-2 text-rose-600"
              :disabled="busy"
              @click="openConfirmation('delete')"
            >
              {{ t('Delete draft', '删除草稿') }}
            </button>
            <button
              class="dm-btn-default px-4 py-2"
              :disabled="!valid"
              @click="save('draft')"
            >
              {{ t('Save draft', '保存草稿') }}
            </button>
            <button
              class="dm-btn-primary px-4 py-2"
              :disabled="!readyToIssue"
              v-if="userStore.userHasInvoiceCapability('issue')"
              @click="openConfirmation('issue')"
            >
              {{ t('Issue credit note', '正式开具') }}
            </button>
          </template>
          <template v-else>
            <button
              v-if="
                note?.state === 'issued' &&
                userStore.userHasInvoiceCapability('issue')
              "
              :disabled="busy"
              class="dm-btn-default px-4 py-2 text-rose-600"
              @click="openConfirmation('void')"
            >
              {{ t('Void', '作废') }}
            </button>
            <button
              class="dm-btn-primary inline-flex items-center gap-2 px-4 py-2"
              v-if="note?.state === 'issued'"
              @click="download"
            >
              <Download class="h-4 w-4" />{{ t('Download PDF', '下载 PDF') }}
            </button>
          </template>
        </div>
      </div>
      <div
        class="min-w-0 rounded-xl bg-slate-100 p-4 lg:sticky lg:top-0 lg:max-h-[calc(100vh-7rem)] lg:overflow-auto"
      >
        <div class="mb-4 flex items-center justify-between">
          <h2 class="text-sm font-semibold">
            {{ t('PDF preview', 'PDF 预览') }}
          </h2>
          <button
            v-if="source"
            type="button"
            @click="enlarged = true"
            class="inline-flex items-center gap-2 text-sm font-semibold text-dm-primary"
          >
            <Eye class="h-4 w-4" />{{ t('Enlarge preview', '放大预览') }}
          </button>
        </div>
        <p
          v-if="pdfError"
          class="mb-3 rounded bg-amber-50 p-2 text-xs text-amber-700"
        >
          {{
            t(
              'The issued PDF is unavailable. Showing the document preview instead.',
              '正式 PDF 暂无法预览，显示单据信息。'
            )
          }}
        </p>
        <QuotationPdfPages
          v-if="officialPdf"
          :pdf="officialPdf"
          @failed="onPdfFailed"
        />
        <CreditPreview
          v-else-if="source"
          :source="documentSource!"
          :signature="signature"
          :number="note?.number || ''"
          :date="date"
          :reason="effectiveReason"
          :description="description"
          :terms="terms"
          :base="shownBase"
          :tax="shownTax"
          :total="shownTotal"
          :draft="!readOnly"
        />
        <p v-else class="p-16 text-center text-dm-text-secondary">
          {{
            t(
              'Select an invoice to preview the credit note.',
              '选择原发票后即可预览。'
            )
          }}
        </p>
      </div>
    </div>
    <DocumentDeleteDialog
      v-if="confirmation"
      :title="confirmationCopy.title"
      :description="confirmationCopy.description"
      :details="confirmationDetails"
      :intent="confirmation"
      :confirm-label="confirmationCopy.confirmLabel"
      :confirm-disabled="confirmationDisabled"
      :busy="busy"
      :error="error"
      @cancel="cancelConfirmation"
      @confirm="confirmAction"
    >
      <label v-if="confirmation === 'void'" class="block text-sm text-dm-text">
        {{ t('Reason for voiding', '作废原因') }}
        <textarea
          v-model="voidReason"
          :disabled="busy"
          data-testid="credit-void-reason"
          maxlength="500"
          class="dm-input mt-1 w-full"
          rows="3"
        />
      </label>
    </DocumentDeleteDialog>
    <Teleport to="body">
      <div
        v-if="enlarged && source"
        class="fixed inset-0 z-[1100] overflow-auto bg-slate-900/50 p-5"
        @click.self="enlarged = false"
      >
        <div class="mx-auto max-w-4xl rounded-xl bg-slate-100 p-4">
          <button
            type="button"
            class="mb-3 ml-auto flex"
            :aria-label="t('Close preview', '关闭预览')"
            @click="enlarged = false"
          >
            <X class="h-5 w-5" />
          </button>
          <QuotationPdfPages
            v-if="officialPdf"
            :pdf="officialPdf"
            @failed="onPdfFailed"
          />
          <CreditPreview
            v-else
            :source="documentSource!"
            :signature="signature"
            :number="note?.number || ''"
            :date="date"
            :reason="effectiveReason"
            :description="description"
            :terms="terms"
            :base="shownBase"
            :tax="shownTax"
            :total="shownTotal"
            :draft="!readOnly"
          />
        </div>
      </div>
    </Teleport>
  </section>
</template>
