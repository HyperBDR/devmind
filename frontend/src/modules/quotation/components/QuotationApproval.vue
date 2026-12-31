<script setup lang="ts">
import ApprovalBadge from './ApprovalBadge.vue'
import ApprovalTimeline from './ApprovalTimeline.vue'
import ApprovalNoteButton from './ApprovalNoteButton.vue'
import ApprovalNoteDialog from './ApprovalNoteDialog.vue'
import { ExternalLink, RefreshCw } from 'lucide-vue-next'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useUserStore } from '@/store/user'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import {
  approvalError,
  actOnQuoteApproval,
  getQuoteApproval,
  type QuoteApprovalDetail
} from '../api/approval'
import { isApprovalInFlight, withdrawalFeedback } from '../utils/approval'
import type { Quotation } from '../types'

const props = defineProps<{
  quote: Quotation
  panel?: boolean
  autoOpenNote?: boolean
}>()
const emit = defineEmits<{
  state: [status: string]
  autoNoteConsumed: []
  toast: [message: string, type: 'success' | 'info' | 'error']
}>()
const user = useUserStore()
const { t } = useQuotationI18n()
const detail = ref<QuoteApprovalDetail>()
const busy = ref(false)
const errorCode = ref('')
const noteOpened = ref(false)
const noteFailed = ref(false)
let timer: number | undefined
let generation = 0

function accept(next: QuoteApprovalDetail) {
  if (next.version && next.version !== props.quote.versionCurrent) {
    errorCode.value = 'stale_quotation_revision'
    return
  }
  errorCode.value = ''
  detail.value = next.status ? next : undefined
  if (next.status) emit('state', next.status)
}
async function load() {
  const request = ++generation
  if (
    !props.quote.approvalStatus ||
    ['draft', 'legacy'].includes(props.quote.approvalStatus)
  ) {
    detail.value = undefined
    return
  }
  try {
    const data = await getQuoteApproval(props.quote.id)
    if (generation === request) accept(data)
  } catch (error) {
    if (generation === request) errorCode.value = approvalError(error).code
  }
}
async function saveNote(note: string, submit: boolean, userId?: string) {
  if (!detail.value?.can_submit || busy.value) return
  const request = ++generation
  busy.value = true
  noteFailed.value = false
  try {
    const data = await actOnQuoteApproval(props.quote.id, detail.value.version, submit ? 'submit' : 'save_note', note, userId)
    if (generation === request) { accept(data); noteOpened.value = false }
  } catch {
    if (generation === request) noteFailed.value = true
  } finally { busy.value = false }
}
async function act(action: string) {
  if (!detail.value || busy.value) return
  if (
    action === 'withdraw' &&
    !window.confirm(t('quotation.approval.confirmWithdraw'))
  )
    return
  const request = ++generation
  busy.value = true
  errorCode.value = ''
  try {
    const data = await actOnQuoteApproval(
      props.quote.id,
      detail.value.version,
      action
    )
    if (generation === request) {
      accept(data)
      if (action === 'withdraw') {
        const notice = withdrawalFeedback(data.status)
        emit('toast', t(`quotation.approval.withdrawFeedback.${notice.key}`), notice.type)
      }
    }
  } catch (error) {
    if (generation !== request) return
    const code = approvalError(error).code
    if (action !== 'withdraw') { errorCode.value = code; return }
    const latest = await getQuoteApproval(props.quote.id).catch(() => undefined)
    if (generation !== request) return
    const current = latest?.version === detail.value?.version ? latest : undefined
    if (current) accept(current)
    const notice = withdrawalFeedback(current?.status)
    if (notice.key !== 'unconfirmed' || ['withdraw_unconfirmed', 'request_failed'].includes(code)) {
      emit('toast', t(`quotation.approval.withdrawFeedback.${notice.key}`), notice.type)
    } else {
      emit('toast', t(`quotation.approval.issues.${code}`), 'error')
    }
  } finally {
    busy.value = false
  }
}
watch(
  () => [props.quote.id, props.quote.versionCurrent],
  () => {
    detail.value = undefined
    errorCode.value = ''
    noteOpened.value = false
    noteFailed.value = false
    void load()
  },
  { immediate: true }
)
watch(
  () => [props.autoOpenNote, detail.value] as const,
  ([autoOpen, current]) => {
    if (!autoOpen || !current || current.version !== props.quote.versionCurrent) return
    if (current.status === 'unsubmitted' && current.can_submit) {
      noteFailed.value = false
      noteOpened.value = true
    }
    emit('autoNoteConsumed')
  },
  { immediate: true }
)
onMounted(() => {
  timer = window.setInterval(() => {
    if (
      !busy.value &&
      isApprovalInFlight(detail.value?.status || props.quote.approvalStatus) &&
      document.visibilityState === 'visible'
    )
      void load()
  }, 8000)
})
onBeforeUnmount(() => {
  ++generation
  window.clearInterval(timer)
})
function money(value: string | number) {
  return Number(value).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  })
}
function time(value?: string | null) {
  if (!value) return '—'
  const date = new Date(/^\d+$/.test(value) ? Number(value) : value)
  return Number.isNaN(date.valueOf()) ? '—' : date.toLocaleString()
}
</script>

<template>
  <section
    v-if="
      quote.approvalStatus &&
      !['draft', 'legacy'].includes(quote.approvalStatus)
    "
    class="flex min-h-0 flex-col bg-white text-sm"
    :class="panel ? 'flex-1' : 'dm-card'"
    aria-live="polite"
    data-quote-approval
  >
    <div
      class="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-4"
    >
      <h2 v-if="!panel" class="font-semibold">
        {{ t('quotation.approval.progress') }}
      </h2>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0">
          <strong class="break-all text-base">{{ quote.quoteNo }}</strong>
          <span class="ml-1 text-xs text-slate-500"
            >V{{ quote.versionCurrent }}</span
          >
        </div>
        <div class="flex flex-nowrap items-center gap-2">
          <ApprovalBadge :status="detail?.status || quote.approvalStatus" />
          <ApprovalNoteButton v-if="detail?.approval_note" :note="detail.approval_note" />
        </div>
      </div>
      <p class="break-words text-slate-600">{{ quote.clientCompany }}</p>
      <p v-if="errorCode" class="text-rose-700" role="alert">
        {{ t(`quotation.approval.issues.${errorCode}`) }}
      </p>
      <p
        v-if="detail?.issue?.code"
        class="rounded bg-amber-50 p-2 text-amber-900"
      >
        {{ t(`quotation.approval.issues.${detail.issue.code}`) }}
        {{ detail.issue.field }}
        <template v-if="!user.userHasQuotationAdminAccess()">
          · {{ t('quotation.approval.contactAdmin') }}</template
        >
      </p>
      <ul
        v-if="detail?.issue?.issues?.length"
        class="list-disc pl-4 text-amber-900"
      >
        <li v-for="(issue, i) in detail.issue.issues" :key="i">
          {{ t(`quotation.approval.issues.${issue.code}`) }}
          {{ issue.field || issue.business || '' }}
        </li>
      </ul>
      <div v-if="detail" class="space-y-2 rounded-lg bg-slate-50 p-3 text-xs">
        <p v-if="detail.authorization.reasons.length" class="font-semibold">
          {{ t('quotation.approval.reasons') }} ·
          {{
            detail.authorization.reasons
              .map((r) => t(`quotation.approval.reasonsLabel.${r}`))
              .join(' · ')
          }}
        </p>
        <p class="flex justify-between gap-2 text-slate-600">
          {{ t('quotation.pages.list.tableTotal') }}
          <strong class="text-slate-900"
            >{{ quote.currency }} {{ money(quote.grandTotal) }}</strong
          >
        </p>
        <div
          v-for="(plan, i) in detail.authorization.authorization.plans"
          :key="i"
          class="space-y-1 text-slate-600"
        >
          <p
            v-if="plan.limits?.[quote.currency]"
            class="flex justify-between gap-2"
            :title="plan.name"
          >
            {{ t('quotation.approval.limit') }}
            <span
              >{{ quote.currency }}
              {{ money(plan.limits[quote.currency]) }}</span
            >
          </p>
          <p
            v-if="plan.discount != null"
            class="flex justify-between"
            :title="plan.name"
          >
            {{ t('quotation.approval.discountLimit') }}
            <span>{{ plan.discount }}%</span>
          </p>
        </div>
      </div>
      <div class="flex items-center justify-between gap-2">
        <strong>{{ t('quotation.approval.record') }}</strong>
        <button
          v-if="detail?.can_refresh && user.userHasQuotationWriteAccess()"
          type="button"
          class="inline-flex items-center gap-1 text-xs font-medium text-blue-600"
          :disabled="busy"
          @click="act('refresh')"
        >
          <RefreshCw :size="14" :class="busy && 'animate-spin'" />
          {{ t('quotation.approval.refresh') }}
        </button>
      </div>
      <ApprovalTimeline v-if="detail" :detail="detail" />
      <p
        v-if="detail && !detail.submitted_at && detail.status !== 'exempt'"
        class="text-xs text-slate-500"
      >
        {{ t('quotation.approval.emptyHistory') }}
      </p>
      <ul
        v-if="detail?.progress.comments?.length"
        class="space-y-1 rounded bg-slate-50 p-2"
      >
        <li v-for="(comment, i) in detail.progress.comments" :key="i">
          {{ comment.text }} · {{ time(comment.created_at) }}
        </li>
      </ul>
      <p
        v-if="detail?.progress.synced_at"
        class="border-t pt-3 text-xs text-slate-500"
      >
        {{ t('quotation.approval.lastCheck') }}
        {{ time(detail.progress.synced_at) }}
      </p>
    </div>
    <footer
      v-if="
        detail &&
        (detail.instance_url || detail.can_retry || detail.can_withdraw || detail.can_submit)
      "
      class="flex shrink-0 flex-wrap items-center gap-2 border-t border-slate-200 p-4"
    >
      <template v-if="user.userHasQuotationWriteAccess()">
        <button v-if="detail.can_submit" type="button" data-testid="approval-submit-button"
          class="dm-btn-primary rounded px-3 py-1.5" :disabled="busy"
          @click="noteFailed = false; noteOpened = true"
        >{{ t('quotation.approval.submit') }}</button>
        <button
          v-if="detail.can_withdraw"
          type="button"
          class="dm-btn-default rounded px-3 py-1.5"
          :disabled="busy"
          @click="act('withdraw')"
        >
          {{ t('quotation.approval.withdrawShort') }}
        </button>
        <button
          v-if="detail.can_retry"
          type="button"
          class="dm-btn-primary rounded px-3 py-1.5"
          :disabled="busy"
          @click="act('retry')"
        >
          {{
            t(
              detail.status === 'review'
                ? 'quotation.approval.reconcile'
                : 'quotation.approval.retry'
            )
          }}
        </button>
      </template>
      <a
        v-if="detail.instance_url"
        :href="detail.instance_url"
        target="_blank"
        rel="noopener noreferrer"
        class="inline-flex min-h-10 flex-1 items-center justify-center gap-2 rounded-lg dm-btn-primary px-3 py-2 font-semibold text-white"
      >
        {{ t('quotation.approval.openFeishu') }} <ExternalLink :size="15" />
      </a>
    </footer>
    <ApprovalNoteDialog v-if="noteOpened && detail"
      :quote="quote" :initial="detail.approval_note"
      :busy="busy" :failed="noteFailed"
      @close="noteOpened = false" @save="saveNote" />
  </section>
</template>
