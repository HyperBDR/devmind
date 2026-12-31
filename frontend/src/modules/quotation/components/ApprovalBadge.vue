<script setup lang="ts">
import { computed } from 'vue'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import { isApprovalInFlight } from '../utils/approval'

const props = defineProps<{ status: string }>()
const { t } = useQuotationI18n()
const tone = computed(() => {
  const status = props.status
  if (status === 'approved') return 'bg-emerald-50 text-emerald-700'
  if (status === 'exempt') return 'bg-blue-50 text-blue-700'
  if (['rejected', 'failed', 'config_error'].includes(status)) {
    return 'bg-rose-50 text-rose-700'
  }
  if (isApprovalInFlight(status)) return 'bg-amber-50 text-amber-700'
  return 'bg-slate-100 text-slate-600'
})
</script>

<template>
  <span
    class="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-semibold"
    :class="tone"
    data-approval-status
  >
    <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-current" />
    {{ t(`quotation.approval.states.${status}`) }}
  </span>
</template>
