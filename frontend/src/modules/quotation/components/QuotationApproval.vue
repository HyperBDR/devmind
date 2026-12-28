<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useUserStore } from '@/store/user'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import {
  approvalError,
  actOnQuoteApproval,
  getQuoteApproval,
  type QuoteApprovalDetail
} from '../api/approval'
import { isApprovalInFlight } from '../utils/approval'
import type { Quotation } from '../types'

const props = defineProps<{ quote: Quotation }>()
const emit = defineEmits<{ state: [status: string] }>()
const user = useUserStore()
const { t } = useQuotationI18n()
const detail = ref<QuoteApprovalDetail>()
const busy = ref(false)
const errorCode = ref('')
let timer: number | undefined
let generation = 0

function accept(next: QuoteApprovalDetail) {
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
    if (generation === request) accept(data)
  } catch (error) {
    if (generation === request) errorCode.value = approvalError(error).code
  } finally {
    busy.value = false
  }
}
watch(
  () => [props.quote.id, props.quote.versionCurrent],
  () => {
    detail.value = undefined
    errorCode.value = ''
    void load()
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
    class="dm-card space-y-3 p-4 text-sm"
    aria-live="polite"
    data-quote-approval
  >
    <div class="flex flex-wrap items-center gap-3">
      <h2 class="font-semibold text-dm-text">
        {{ t('quotation.approval.progress') }}
      </h2>
      <span
        class="rounded bg-indigo-50 px-2 py-1 font-medium text-indigo-800"
        >{{
          t(
            `quotation.approval.states.${detail?.status || quote.approvalStatus}`
          )
        }}</span
      >
      <a
        v-if="detail?.instance_url"
        :href="detail.instance_url"
        target="_blank"
        rel="noopener noreferrer"
        class="font-medium text-dm-primary underline"
        >{{ t('quotation.approval.openFeishu') }}</a
      >
    </div>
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
    <p v-if="detail" class="text-dm-text-secondary">
      {{
        t('quotation.approval.round', {
          version: detail.version,
          round: detail.round
        })
      }}
      · {{ detail.submitter }} · {{ time(detail.submitted_at) }} ·
      {{ quote.currency }} {{ quote.grandTotal.toFixed(2) }}
    </p>
    <p v-if="detail?.authorization.reasons.length">
      {{ t('quotation.approval.reasons') }}:
      {{
        detail.authorization.reasons
          .map((reason) => t(`quotation.approval.reasonsLabel.${reason}`))
          .join(' · ')
      }}
    </p>
    <p
      v-for="(plan, i) in detail?.authorization.authorization.plans"
      :key="i"
      class="text-dm-text-secondary"
    >
      {{ plan.name }}
      <template v-if="plan.limits?.[quote.currency]">
        · {{ quote.currency }} ≤ {{ plan.limits[quote.currency] }}</template
      >
      <template v-if="plan.discount != null">
        · {{ t('quotation.approval.discountLimit') }} ≤
        {{ plan.discount }}%</template
      >
    </p>
    <ul v-if="detail?.progress.tasks?.length" class="flex flex-wrap gap-2">
      <li
        v-for="(task, i) in detail.progress.tasks"
        :key="i"
        class="rounded bg-slate-50 px-2 py-1"
      >
        {{ task.node_name || t('quotation.approval.step', { step: i + 1 }) }} ·
        {{ t(`quotation.approval.taskStates.${task.status}`, task.status) }}
      </li>
    </ul>
    <ul
      v-if="detail?.progress.comments?.length"
      class="space-y-1 rounded bg-slate-50 p-2"
    >
      <li v-for="(comment, i) in detail.progress.comments" :key="i">
        {{ comment.text }} · {{ time(comment.created_at) }}
      </li>
    </ul>
    <div
      v-if="detail && user.userHasQuotationWriteAccess()"
      class="flex flex-wrap gap-2"
    >
      <button
        v-if="detail.can_refresh"
        type="button"
        class="dm-btn-default rounded px-3 py-1.5"
        :disabled="busy"
        @click="act('refresh')"
      >
        {{ t('quotation.approval.refresh') }}
      </button>
      <button
        v-if="detail.can_withdraw"
        type="button"
        class="dm-btn-default rounded px-3 py-1.5"
        :disabled="busy"
        @click="act('withdraw')"
      >
        {{ t('quotation.approval.withdraw') }}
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
    </div>
    <p v-if="errorCode" class="text-rose-700" role="alert">
      {{ t(`quotation.approval.issues.${errorCode}`) }}
    </p>
  </section>
</template>
