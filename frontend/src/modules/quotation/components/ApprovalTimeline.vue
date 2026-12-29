<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Check, Clock, Minus, Undo2, X } from 'lucide-vue-next'
import { approvalTimelineTasks } from '../utils/approval'
import type { QuoteApprovalDetail } from '../api/approval'
import { useQuotationI18n } from '../composables/useQuotationI18n'

const props = defineProps<{ detail: QuoteApprovalDetail }>()
const { t, locale } = useQuotationI18n()

const now = ref(Date.now())
let timer: number | undefined
watch(
  () => props.detail.status,
  status => {
    window.clearInterval(timer)
    if (status === 'pending') {
      now.value = Date.now()
      timer = window.setInterval(() => { now.value = Date.now() }, 60000)
    }
  },
  { immediate: true }
)
onBeforeUnmount(() => window.clearInterval(timer))

function timestamp(raw?: string | null) {
  if (!raw || raw === '0') return NaN
  if (!/^\d+$/.test(raw)) return Date.parse(raw)
  return Number(raw) * (raw.length === 10 ? 1000 : 1)
}

function waiting(raw?: string) {
  const minutes = Math.floor((now.value - timestamp(raw)) / 60000)
  if (!Number.isFinite(minutes) || minutes < 0) return ''
  if (!minutes) return t('quotation.approval.justReceived')
  if (minutes < 60) return t('quotation.approval.waitMinutes', { minutes })
  return t('quotation.approval.waitDuration', {
    hours: Math.floor(minutes / 60),
    minutes: minutes % 60
  })
}

function stamp(raw?: string | null) {
  if (!raw || raw === '0') return ''
  const d = new Date(timestamp(raw))
  if (Number.isNaN(d.getTime())) return ''
  if (locale.value.startsWith('en')) {
    return new Intl.DateTimeFormat('en', {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit'
    }).format(d)
  }
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const steps = computed(() => {
  const a = props.detail
  const rows = approvalTimelineTasks(a).map((task, i) => ({
    name: /^(审批|approval)$/i.test(task.node_name?.trim() || '')
      ? t('quotation.approval.genericNode')
      : task.node_name || (task.status === 'CANCELED'
        ? t('quotation.approval.states.canceled')
        : t('quotation.approval.step', { step: i + 1 })),
    person: task.approver_name || (task.is_submitter
      ? t('quotation.approval.sameSubmitter')
      : task.status === 'CANCELED' ? '' : t('quotation.approval.noName')),
    elapsed: task.status === 'PENDING' ? waiting(task.start_time) : '',
    state: task.status,
    label: task.status === 'CANCELED'
      ? t('quotation.approval.states.canceled')
      : t(`quotation.approval.taskStates.${task.status}`, task.status),
    time: stamp(task.end_time) || stamp(task.start_time),
    comment: task.comment
  }))
  if (a.submitted_at || a.status === 'exempt') {
    rows.unshift({
      name: t('quotation.approval.initiated'),
      person: a.submitter,
      elapsed: '',
      state: a.instance_url || a.status === 'exempt' ? 'DONE' : 'SUBMITTING',
      label: a.instance_url
        ? t('quotation.approval.submitted')
        : t(`quotation.approval.states.${a.status}`),
      time: stamp(a.submitted_at || a.finished_at),
      comment: ''
    })
  }
  return rows
})
const current = computed(() =>
  steps.value.filter(step => step.state === 'PENDING')
)
</script>

<template>
  <section
    v-if="detail.status === 'pending'"
    class="mb-4 space-y-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"
    data-current-approval
  >
    <strong>{{ t('quotation.approval.waitingFor') }}</strong>
    <p v-if="!current.length">{{ t('quotation.approval.noNode') }}</p>
    <div v-for="(step, i) in current" :key="i" class="break-words">
      <div>{{ step.name }} · {{ step.person }}</div>
      <p v-if="step.elapsed" class="mt-1 text-xs">{{ step.elapsed }}</p>
    </div>
  </section>
  <ol class="text-sm" data-approval-timeline>
    <li
      v-for="(step, i) in steps"
      :key="i"
      class="relative flex gap-3 pb-5 last:pb-0"
    >
      <span
        v-if="i + 1 < steps.length"
        class="absolute bottom-0 left-[10px] top-6 w-0.5"
        :class="steps[i + 1]?.state === 'CANCELED' ? 'bg-slate-200' : 'bg-emerald-100'"
      />
      <span
        class="grid h-[22px] w-[22px] shrink-0 place-items-center rounded-full"
        :class="
          ['DONE', 'APPROVED'].includes(step.state)
            ? 'bg-emerald-600 text-white'
            : step.state === 'PENDING'
              ? 'bg-amber-50 text-amber-600 ring-1 ring-amber-200'
              : step.state === 'REJECTED'
                ? 'bg-rose-600 text-white'
                : 'bg-slate-100 text-slate-500'
        "
      >
        <Check v-if="['DONE', 'APPROVED'].includes(step.state)" :size="15" />
        <Clock v-else-if="step.state === 'PENDING'" :size="15" />
        <X v-else-if="step.state === 'REJECTED'" :size="15" />
        <Undo2 v-else-if="step.state === 'CANCELED'" :size="15" />
        <Minus v-else :size="15" />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex items-start justify-between gap-2">
          <strong class="break-words text-slate-900">{{ step.name }}</strong>
          <span
            class="shrink-0 text-xs"
            :class="
              step.state === 'PENDING'
                ? 'text-amber-700'
                : step.state === 'REJECTED'
                  ? 'text-rose-700'
                  : ['DONE', 'APPROVED'].includes(step.state)
                    ? 'text-emerald-700'
                    : 'text-slate-600'
            "
            >{{ step.label }}</span
          >
        </div>
        <div
          class="mt-1.5 flex flex-wrap justify-between gap-1 text-xs text-slate-600"
        >
          <span class="break-all">{{ step.person }}</span>
          <time class="tabular-nums text-slate-500">{{ step.state === 'PENDING' && step.time
              ? t('quotation.approval.receivedAt', { time: step.time })
              : step.time }}</time>
        </div>
        <p
          v-if="step.comment"
          class="mt-2 whitespace-pre-wrap break-words rounded-md bg-slate-50 p-2 text-slate-600"
        >
          {{ step.comment }}
        </p>
      </div>
    </li>
  </ol>
</template>
