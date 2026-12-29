<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  Dialog,
  DialogPanel,
  DialogTitle,
  TransitionChild,
  TransitionRoot
} from '@headlessui/vue'
import { LoaderCircle, RefreshCw, X } from 'lucide-vue-next'
import { getQuotation, type QuotationArchiveCheck } from '../api/quotations'
import type { Quotation } from '../types'
import type { PreviewUser } from '../utils/quotationPreviewModel'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import QuotationDetails from './QuotationDetails.vue'
import QuotationApproval from './QuotationApproval.vue'
import QuotationNotesPopover from './QuotationNotesPopover.vue'

const props = defineProps<{
  quoteId: string | null
  currentUser?: PreviewUser
}>()

const emit = defineEmits<{
  close: []
  approvalChanged: []
  toast: [message: string, type: 'success' | 'info' | 'error']
  archiveChecked: [id: string, result: QuotationArchiveCheck]
  archiveSettled: [id: string]
  editQuote: [id: string]
  updateQuoteStatus: [
    id: string,
    updatedFields: Partial<Quotation>,
    notes?: string
  ]
}>()

const { t } = useQuotationI18n()
const quote = ref<Quotation | null>(null)
const showProgress = ref(false)
const hasApproval = computed(() => {
  const state = quote.value?.approvalStatus
  return state && !['draft', 'legacy'].includes(state)
})

function updateApproval(state: string) {
  if (!quote.value || quote.value.approvalStatus === state) return
  quote.value.approvalStatus = state
  emit('approvalChanged')
}

const loading = ref(false)
const error = ref('')
const closeButton = ref<HTMLButtonElement | null>(null)
let detailRequestId = 0
let returnFocusElement: HTMLElement | null = null
let returnFocusTimer: number | undefined

const open = computed(() => Boolean(props.quoteId))
const drawerSubtitle = computed(() => {
  if (!quote.value) {
    return t('quotation.pages.list.drawerLoading')
  }
  return t(
    quote.value.sourceType === 'document_import'
      ? 'quotation.pages.list.drawerSubtitleImported'
      : 'quotation.pages.list.drawerSubtitleLocal'
  )
})

async function loadQuote() {
  const quoteId = props.quoteId
  if (!quoteId) return

  const requestId = ++detailRequestId
  loading.value = true
  error.value = ''
  quote.value = null
  try {
    const result = await getQuotation(quoteId, true)
    if (requestId === detailRequestId) {
      quote.value = result
    }
  } catch (err: unknown) {
    if (requestId === detailRequestId) {
      error.value =
        err instanceof Error
          ? err.message
          : t('quotation.pages.list.drawerLoadFailed')
    }
  } finally {
    if (requestId === detailRequestId) {
      loading.value = false
    }
  }
}

function close() {
  detailRequestId += 1
  emit('close')
}

function handleEditQuote(id: string) {
  emit('editQuote', id)
  close()
}

function handleUpdateQuoteStatus(
  id: string,
  updatedFields: Partial<Quotation>,
  notes?: string
) {
  if (quote.value?.id === id) {
    quote.value = { ...quote.value, ...updatedFields }
  }
  emit('updateQuoteStatus', id, updatedFields, notes)
}

watch(
  () => props.quoteId,
  (quoteId, previousQuoteId) => {
    if (quoteId) {
      showProgress.value = window.innerWidth >= 1200
      window.clearTimeout(returnFocusTimer)
      if (!previousQuoteId && document.activeElement instanceof HTMLElement) {
        returnFocusElement = document.activeElement
      }
      void loadQuote()
      return
    }
    detailRequestId += 1
    quote.value = null
    error.value = ''
    loading.value = false
    if (previousQuoteId) {
      returnFocusTimer = window.setTimeout(() => {
        if (returnFocusElement?.isConnected) {
          returnFocusElement.focus({ preventScroll: true })
        }
        returnFocusElement = null
      }, 200)
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  window.clearTimeout(returnFocusTimer)
})
</script>

<template>
  <TransitionRoot as="template" :show="open">
    <Dialog
      as="div"
      class="relative z-[70]"
      :initial-focus="closeButton"
      @close="close"
    >
      <TransitionChild
        as="template"
        enter="ease-out duration-200"
        enter-from="opacity-0"
        enter-to="opacity-100"
        leave="ease-in duration-150"
        leave-from="opacity-100"
        leave-to="opacity-0"
      >
        <div class="fixed inset-0 bg-slate-950/35" />
      </TransitionChild>

      <div class="fixed inset-0 overflow-hidden">
        <div class="absolute inset-0 overflow-hidden">
          <div
            class="pointer-events-none fixed inset-y-0 right-1 flex max-w-full"
          >
            <TransitionChild
              as="template"
              enter="transform transition ease-out duration-200"
              enter-from="translate-x-full"
              enter-to="translate-x-0"
              leave="transform transition ease-in duration-150"
              leave-from="translate-x-0"
              leave-to="translate-x-full"
            >
              <DialogPanel
                class="pointer-events-auto relative flex h-full w-screen max-w-[1120px] flex-col bg-slate-50 shadow-2xl"
                :class="{ 'with-progress': hasApproval && showProgress }"
                data-quotation-detail-drawer
              >
                <aside
                  v-if="hasApproval && quote"
                  v-show="showProgress"
                  class="approval-side absolute z-[60] flex w-[min(340px,calc(100vw-24px))] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
                >
                  <header
                    class="flex shrink-0 items-center justify-between border-b border-slate-200 px-4 py-3"
                  >
                    <h2 class="text-sm font-semibold text-slate-900">
                      {{ t('quotation.approval.progress') }}
                    </h2>
                    <button
                      type="button"
                      class="rounded p-1 text-slate-500 hover:bg-slate-100"
                      :aria-label="t('quotation.pages.list.drawerClose')"
                      @click="showProgress = false"
                    >
                      <X :size="18" />
                    </button>
                  </header>
                  <QuotationApproval
                    :quote="quote"
                    panel
                    @state="updateApproval"
                    @toast="(message, type) => emit('toast', message, type)"
                  />
                </aside>
                <header
                  class="flex shrink-0 items-center justify-between gap-4 border-b border-dm-border bg-white px-4 py-3 sm:px-5"
                >
                  <div class="min-w-0">
                    <DialogTitle
                      class="truncate text-base font-semibold text-dm-text"
                    >
                      {{
                        quote?.quoteNo || t('quotation.pages.list.drawerTitle')
                      }}
                    </DialogTitle>
                    <p class="mt-0.5 text-xs text-dm-text-tertiary">
                      {{ drawerSubtitle }}
                    </p>
                  </div>
                  <div class="flex shrink-0 items-center gap-2">
                    <button
                      v-if="hasApproval && !showProgress"
                      type="button"
                      class="rounded-lg border bg-white px-2 py-2 text-xs font-medium text-blue-600"
                      @click="showProgress = true"
                    >
                      {{ t('quotation.approval.progress') }}
                    </button>
                    <QuotationNotesPopover
                      v-if="quote"
                      :quotation="quote"
                      display-mode="header"
                    />
                    <button
                      ref="closeButton"
                      type="button"
                      class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-dm-text-tertiary transition hover:bg-slate-100 hover:text-dm-text focus:outline-hidden focus:ring-2 focus:ring-blue-200"
                      :aria-label="t('quotation.pages.list.drawerClose')"
                      @click="close"
                    >
                      <X class="h-5 w-5" />
                    </button>
                  </div>
                </header>

                <div
                  class="quotation-drawer-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain p-3 sm:p-5"
                  data-quotation-drawer-scroll
                >
                  <div
                    v-if="loading"
                    class="flex min-h-64 items-center justify-center gap-2 rounded-xl border border-dm-border bg-white text-sm text-dm-text-tertiary"
                    role="status"
                  >
                    <LoaderCircle class="h-5 w-5 animate-spin" />
                    {{ t('quotation.pages.list.drawerLoading') }}
                  </div>

                  <div
                    v-else-if="error"
                    class="flex min-h-64 flex-col items-center justify-center gap-3 rounded-xl border border-rose-200 bg-white px-5 text-center"
                    role="alert"
                  >
                    <p class="max-w-lg text-sm font-medium text-rose-700">
                      {{ error }}
                    </p>
                    <button
                      type="button"
                      class="inline-flex items-center gap-1.5 rounded-lg border border-dm-border bg-white px-3 py-2 text-sm font-semibold text-dm-text transition hover:bg-slate-50 focus:outline-hidden focus:ring-2 focus:ring-blue-200"
                      @click="loadQuote"
                    >
                      <RefreshCw class="h-4 w-4" />
                      {{ t('quotation.pages.list.drawerRetry') }}
                    </button>
                  </div>

                  <QuotationDetails
                    v-else-if="quote"
                    embedded
                    :quote="quote"
                    :current-user="currentUser"
                    @back="close"
                    @edit-quote="handleEditQuote"
                    @approval-changed="loadQuote"
                    @archive-checked="
                      (id, result) => emit('archiveChecked', id, result)
                    "
                    @archive-settled="(id) => emit('archiveSettled', id)"
                    @update-quote-status="handleUpdateQuoteStatus"
                  />
                </div>
              </DialogPanel>
            </TransitionChild>
          </div>
        </div>
      </div>
    </Dialog>
  </TransitionRoot>
</template>

<style scoped>
.approval-side {
  top: min(76px, 10vh);
  bottom: 12px;
  left: 12px;
}
@media (min-width: 1200px) {
  .with-progress {
    width: min(1120px, calc(100vw - 368px));
  }
  .approval-side {
    left: auto;
    right: calc(100% + 10px);
  }
}

.quotation-drawer-scroll {
  scrollbar-width: none;
}

.quotation-drawer-scroll::-webkit-scrollbar {
  display: none;
}
</style>
