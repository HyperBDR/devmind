<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronRight, ExternalLink, LoaderCircle, X } from 'lucide-vue-next'
import { getQuoteApproval, type QuoteApprovalDetail } from '../api/approval'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import { isApprovalInFlight } from '../utils/approval'
import type { Quotation } from '../types'
import ApprovalTimeline from './ApprovalTimeline.vue'
import ApprovalBadge from './ApprovalBadge.vue'
import ApprovalNoteButton from './ApprovalNoteButton.vue'

const props = defineProps<{ quote: Quotation }>()
const emit = defineEmits<{ view: []; changed: [] }>()
const { t } = useQuotationI18n()
const trigger = ref<HTMLButtonElement>()
const panel = ref<HTMLElement>()
const opened = ref(false)
const detail = ref<QuoteApprovalDetail>()
const error = ref('')
let request = 0
let observer: ResizeObserver | undefined

function position() {
  if (!panel.value || !trigger.value || !opened.value) return
  const rect = trigger.value.getBoundingClientRect()
  const box = panel.value
  const center = rect.left + rect.width / 2
  const left = Math.max(
    12,
    Math.min(center - box.offsetWidth / 2, innerWidth - box.offsetWidth - 12)
  )
  const below = innerHeight - rect.bottom - 24
  const above = rect.top - 24
  const flip =
    below < (box.firstElementChild?.scrollHeight || box.scrollHeight) &&
    above > below
  box.style.maxHeight = Math.max(90, flip ? above : below) + 'px'
  box.style.left = left + 'px'
  box.style.top =
    (flip ? rect.top - box.offsetHeight - 12 : rect.bottom + 12) + 'px'
  box.style.setProperty('--arrow', center - left + 'px')
  box.classList.toggle('above', flip)
}

function view() {
  close()
  emit('view')
}
let closeTimer: number | undefined
function keepOpen() {
  window.clearTimeout(closeTimer)
}
function leave(event: PointerEvent) {
  if (event.pointerType === 'mouse') {
    keepOpen()
    closeTimer = window.setTimeout(close, 220)
  }
}
function close() {
  keepOpen()
  request++
  opened.value = false
  observer?.disconnect()
  panel.value?.hidePopover()
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('keydown', escape)
  window.removeEventListener('resize', position)
  window.removeEventListener('scroll', onScroll, true)
}
function outside(e: Event) {
  const node = e.target as Node
  if (!panel.value?.contains(node) && !trigger.value?.contains(node)) close()
}
function escape(e: KeyboardEvent) {
  if (e.key === 'Escape') close()
}
function onScroll(e: Event) {
  if (panel.value?.contains(e.target as Node)) return
  // A queued table scroll can arrive after the pointer enters the badge.
  if (trigger.value?.matches(':hover')) {
    position()
    return
  }
  close()
}
async function open() {
  keepOpen()
  if (opened.value) return
  const id = ++request
  detail.value = undefined
  error.value = ''
  opened.value = true
  await nextTick()
  if (!panel.value || id !== request) return
  panel.value.showPopover()
  position()
  observer = new ResizeObserver(position)
  observer.observe(panel.value)
  document.addEventListener('pointerdown', outside)
  document.addEventListener('keydown', escape)
  window.addEventListener('resize', position)
  window.addEventListener('scroll', onScroll, true)
  try {
    const data = await getQuoteApproval(props.quote.id)
    if (id !== request) return
    if (data.version && data.version !== props.quote.versionCurrent) {
      error.value = t('quotation.approval.issues.stale_quotation_revision')
      emit('changed')
      return
    }
    detail.value = data
    if (data.status && data.status !== props.quote.approvalStatus)
      emit('changed')
  } catch {
    if (id === request)
      error.value = t('quotation.approval.issues.request_failed')
  }
}
watch(() => [props.quote.id, props.quote.versionCurrent].join(':'), close)
onBeforeUnmount(close)
</script>

<template>
  <div class="flex max-w-full flex-nowrap items-center gap-2">
  <button
    ref="trigger"
    type="button"
    class="flex max-w-full items-center gap-3 text-left"
    :aria-expanded="opened"
    :data-approval-trigger="opened"
    @pointerenter="$event.pointerType === 'mouse' && open()"
    @pointerleave="leave"
    @click.stop="open"
    @keydown.stop
    @keydown.esc="close"
  >
    <ApprovalBadge :status="quote.approvalStatus!" class="shrink-0" />
  </button>
    <ApprovalNoteButton v-if="quote.approvalNote" :note="quote.approvalNote" />
  </div>
  <div
    ref="panel"
    popover="manual"
    role="dialog"
    :aria-label="t('quotation.approval.progress')"
    class="approval-popup fixed inset-auto m-0 w-[min(378px,calc(100vw-24px))] overflow-visible rounded-xl border border-slate-200 bg-white text-sm text-slate-900 shadow-xl"
    data-row-action
    @pointerenter="keepOpen"
    @pointerleave="leave"
    @focusin="keepOpen"
    @click.stop
    @keydown.stop
    @keydown.esc="close"
  >
    <div
      v-if="opened"
      class="overflow-y-auto overscroll-contain rounded-xl"
      style="max-height: inherit"
    >
      <header
        class="flex items-center gap-3 border-b border-slate-200 px-5 py-4"
      >
        <strong>{{ t('quotation.approval.progress') }}</strong>
        <span class="min-w-0 flex-1 truncate text-xs text-slate-500">{{
          quote.quoteNo
        }}</span>
        <button
          type="button"
          :aria-label="t('quotation.pages.list.drawerClose')"
          @click="close"
        >
          <X :size="17" />
        </button>
      </header>
      <div class="p-5">
        <p v-if="error" class="text-rose-700">{{ error }}</p>
        <p v-else-if="!detail" class="flex items-center gap-2 text-slate-500" role="status">
          <LoaderCircle :size="16" class="animate-spin" aria-hidden="true" />
          {{ t('quotation.approval.loadingProgress') }}
        </p>
        <ApprovalTimeline v-else-if="detail.status" :detail="detail" />
        <p v-if="detail && !detail.submitted_at && detail.status !== 'exempt'">
          {{ t('quotation.approval.emptyHistory') }}
        </p>
      </div>
      <footer
        v-if="!isApprovalInFlight(quote.approvalStatus)"
        class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-5 py-4 text-xs font-semibold text-blue-600"
      >
        <a
          v-if="detail?.instance_url"
          :href="detail.instance_url"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center gap-1"
        >
          {{ t('quotation.approval.openFeishu') }} <ExternalLink :size="14" />
        </a>
        <button
          type="button"
          class="ml-auto inline-flex items-center"
          @click="view"
        >
          {{ t('quotation.approval.viewQuote') }} <ChevronRight :size="14" />
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.approval-popup::before {
  content: '';
  position: absolute;
  left: var(--arrow);
  top: 0;
  width: 14px;
  height: 14px;
  transform: translate(-50%, -50%) rotate(45deg);
  background: white;
  border: 1px solid #dce3ef;
  border-width: 1px 0 0 1px;
}
.approval-popup.above::before {
  top: 100%;
  transform: translate(-50%, -50%) rotate(225deg);
}
</style>
