<script setup lang="ts">
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'
import { useUserStore } from '@/store/user'
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Ban, Download, X } from 'lucide-vue-next'
import { downloadCredit, getCreditPdf, voidCredit, type CreditNote } from '../../api/credits'
import { money } from '../../utils/creditMath'
import DocumentDeleteDialog from '../DocumentDeleteDialog.vue'
import QuotationPdfPages from '../QuotationPdfPages.vue'
import CreditPreview from './CreditPreview.vue'

const userStore = useUserStore()
const props = defineProps<{ note: CreditNote | null }>()
const emit = defineEmits<{ close: []; changed: [note: CreditNote] }>()
const { locale } = useI18n()
const t = (en: string, cn: string) => locale.value.startsWith('zh') ? cn : en
const pdf = ref<Blob>()
const failed = ref(false)
const busy = ref(false)
const confirmVoid = ref(false)
const voidReason = ref('')
const error = ref('')
function openVoid() {
  if (props.note?.state !== 'issued' || busy.value) return
  voidReason.value = ''
  error.value = ''
  confirmVoid.value = true
}
async function download() {
  if (!props.note?.pdf_available || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await downloadCredit(props.note)
  } catch {
    error.value = t('Could not download the PDF.', '无法下载 PDF。')
  } finally {
    busy.value = false
  }
}
async function submitVoid() {
  const note = props.note
  if (!note || note.state !== 'issued' || !voidReason.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const summary = await voidCredit(note, voidReason.value.trim())
    const updated = summary.notes.find(item => item.id === note.id)
    if (!updated) throw new Error('Credit note not returned')
    confirmVoid.value = false
    emit('changed', updated)
  } catch {
    error.value = t('Could not void the credit note. Please try again.', '无法作废贷项通知单，请重试。')
  } finally {
    busy.value = false
  }
}
function close() {
  if (!busy.value && !confirmVoid.value) emit('close')
}
watch(() => props.note, async (note, _, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  pdf.value = undefined
  failed.value = false
  error.value = ''
  confirmVoid.value = false
  if (!note?.pdf_available) return
  try {
    const result = await getCreditPdf(note.id)
    if (active) pdf.value = result
  } catch {
    if (active) failed.value = true
  }
}, { immediate: true })
</script>

<template>
  <Dialog :open="!!note" class="relative z-[70]" @close="close">
    <div class="fixed inset-0 bg-slate-950/35" aria-hidden="true" />
    <div class="fixed inset-0 flex justify-end overflow-hidden">
      <DialogPanel
        v-if="note"
        class="flex h-full w-screen max-w-[1120px] flex-col bg-slate-50 shadow-2xl"
        data-testid="credit-detail-drawer"
      >
        <header class="flex shrink-0 items-center justify-between gap-4 border-b border-dm-border bg-white px-5 py-3">
          <div class="min-w-0">
            <DialogTitle class="text-base font-semibold text-dm-text">
              {{ note.number || t('Draft credit note', '贷项通知单草稿') }}
            </DialogTitle>
            <p class="mt-0.5 text-xs text-dm-text-tertiary">
              {{ t('View credit note without leaving the list.', '无需离开列表即可查看贷项通知单。') }}
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-3">
            <RouterLink v-if="note.state === 'draft'" :to="'/quotation/sales/credits/' + note.id" class="text-sm text-dm-primary">
              {{ t('Edit draft', '编辑草稿') }}
            </RouterLink>
            <span v-if="note.state === 'void'" class="rounded-full bg-rose-50 px-2 py-1 text-xs text-rose-700">
              {{ t('Voided', '已作废') }}
            </span>
            <button
              v-if="note.pdf_available && note.state === 'issued'"
              type="button"
              class="inline-flex h-9 w-9 items-center justify-center rounded-lg text-dm-primary hover:bg-blue-50 disabled:opacity-50"
              :title="t('Download PDF', '下载 PDF')"
              :aria-label="t('Download PDF', '下载 PDF')"
              :disabled="busy"
              @click="download"
            ><Download class="h-5 w-5" /></button>
            <button
              v-if="note.state === 'issued' && userStore.userHasInvoiceCapability('issue')"
              type="button"
              class="inline-flex h-9 w-9 items-center justify-center rounded-lg text-red-600 hover:bg-red-50 disabled:opacity-50"
              :title="t('Void credit note', '作废贷项通知单')"
              :aria-label="t('Void credit note', '作废贷项通知单')"
              :disabled="busy"
              @click="openVoid"
            ><Ban class="h-5 w-5" /></button>
            <button
              type="button"
              class="inline-flex h-9 w-9 items-center justify-center rounded-lg text-dm-text-tertiary hover:bg-slate-100 focus:ring-2 focus:ring-blue-200"
              :aria-label="t('Close credit note', '关闭贷项通知单')"
              @click="close"
            ><X class="h-5 w-5" /></button>
          </div>
        </header>
        <div class="min-h-0 flex-1 overflow-y-auto overscroll-contain p-3 sm:p-5">
          <p v-if="error && !confirmVoid" class="mb-3 rounded bg-rose-50 p-2 text-xs text-rose-700" role="alert">{{ error }}</p>
          <p v-if="failed" class="mb-3 rounded bg-amber-50 p-2 text-xs text-amber-700">
            {{ t('Official PDF unavailable. Showing document preview instead.', '正式 PDF 暂无法预览，显示单据信息。') }}
          </p>
          <QuotationPdfPages v-if="pdf && !failed" :pdf="pdf" @failed="failed = true" />
          <CreditPreview
            v-else-if="!note.pdf_available || failed"
            :source="note.invoice"
            :number="note.number"
            :date="note.date"
            :reason="note.reason"
            :description="note.description"
            :terms="note.terms"
            :base="note.base"
            :tax="note.tax"
            :total="note.amount"
            :draft="note.state === 'draft'"
          />
          <p v-else class="p-12 text-center text-dm-text-secondary">
            {{ t('Loading credit note PDF…', '正在加载贷项通知单 PDF…') }}
          </p>
        </div>
        <DocumentDeleteDialog
          v-if="confirmVoid"
          class="!z-[80]"
          :title="t('Void credit note', '作废贷项通知单')"
          :description="t('Voiding this credit note restores the amount available for credit on the original invoice.', '作废后将恢复原发票可冲减额度。')"
          :details="[
            { label: t('Credit note no.', '贷项通知单编号'), value: note.number, mono: true },
            { label: t('Original invoice no.', '原发票编号'), value: note.invoice.invoice_no, mono: true },
            { label: t('Total credit amount', '冲减总额'), value: money(note.amount, note.currency), mono: true }
          ]"
          intent="void"
          :confirm-label="t('Confirm void', '确认作废')"
          :confirm-disabled="!voidReason.trim()"
          :busy="busy"
          :error="error"
          @cancel="confirmVoid = false; error = ''"
          @confirm="submitVoid"
        >
          <label class="block text-sm text-dm-text">
            {{ t('Reason for voiding', '作废原因') }}
            <textarea v-model="voidReason" :disabled="busy" maxlength="500" rows="3" class="dm-input mt-1 w-full" data-testid="drawer-void-reason" />
          </label>
        </DocumentDeleteDialog>
      </DialogPanel>
    </div>
  </Dialog>
</template>
