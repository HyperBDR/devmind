<script setup lang="ts">
import { MessageSquareText } from 'lucide-vue-next'
import { useQuotationI18n } from '../composables/useQuotationI18n'

defineProps<{ note?: string }>()
const { t } = useQuotationI18n()
</script>

<template>
  <section
    v-if="note"
    class="rounded-lg bg-blue-50/80 p-3.5 text-sm text-slate-700"
    data-testid="approval-note"
  >
    <h3 class="mb-1 flex items-center gap-2 font-semibold text-slate-900">
      <MessageSquareText :size="16" class="text-blue-600" />
      {{ t('quotation.approval.note.title') }}
    </h3>
    <p class="whitespace-pre-wrap leading-relaxed [overflow-wrap:anywhere]">{{ note }}</p>
  </section>
</template>
