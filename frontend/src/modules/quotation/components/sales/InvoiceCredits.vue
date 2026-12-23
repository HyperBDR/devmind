<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus } from 'lucide-vue-next'
import { getCreditSummary, type CreditSummary } from '../../api/credits'
import type { InvoiceRecord } from '../../api/invoices'
import { cents, money } from '../../utils/creditMath'
type Source = Pick<InvoiceRecord, 'id' | 'invoice_no' | 'customer_name' | 'credit_summary'>
const props = withDefaults(
  defineProps<{ invoice: Source; showSummary?: boolean }>(),
  {
    showSummary: false
  }
)
const { locale } = useI18n()
const t = (en: string, cn: string) => (locale.value.startsWith('zh') ? cn : en)
const summary = ref<CreditSummary>()
const error = ref(false)
const noCreditBalance = computed(() => !!props.invoice.credit_summary && cents(props.invoice.credit_summary.remaining) <= 0n)
async function load() {
  if (!props.showSummary) return
  error.value = false
  try {
    summary.value = await getCreditSummary(props.invoice.id)
  } catch {
    error.value = true
  }
}
onMounted(load)
watch(() => props.invoice.id, load)
</script>
<template>
  <section v-if="showSummary" class="dm-card space-y-4 p-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="text-sm font-semibold">
        {{ t('Credit notes', '贷项通知单') }}
      </h2>
      <RouterLink
        v-if="summary && Number(summary.remaining) > 0"
        class="dm-btn-primary px-3 py-2 text-xs"
        :to="{
          path: '/quotation/sales/credits/create',
          query: { invoice: invoice.id }
        }"
      >
        {{ t('Create credit note', '创建冲减') }}
      </RouterLink>
    </div>
    <p v-if="error" class="text-xs text-rose-600">
      {{ t('Could not load credit notes.', '无法加载冲减记录。') }}
    </p>
    <template v-if="summary">
      <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div
          v-for="[label, value] in [
            [t('Original invoice amount', '原发票金额'), summary.total],
            [t('Total credited', '累计冲减'), summary.credited],
            [t('Invoice total after credits', '发票净额'), summary.remaining],
            [t('Amount available for credit', '可冲减余额'), summary.remaining]
          ]"
          :key="label"
          class="rounded-lg bg-slate-50 p-3"
        >
          <p class="text-xs text-dm-text-secondary">{{ label }}</p>
          <b class="text-sm">{{ money(value, summary.currency) }}</b>
        </div>
      </div>
      <div v-if="summary.notes.length" class="divide-y divide-dm-border">
        <RouterLink
          v-for="note in summary.notes"
          :key="note.id"
          :to="'/quotation/sales/credits/' + note.id"
          class="flex flex-wrap justify-between gap-2 py-2 text-sm text-dm-primary"
        >
          <span
            >{{ note.number || t('Draft', '草稿') }} ·
            {{
              note.state === 'void'
                ? t('Voided', '已作废')
                : note.state === 'draft'
                  ? t('Draft', '草稿')
                  : t('Issued', '已开具')
            }}</span
          ><span>{{ money(note.amount, note.currency) }}</span>
        </RouterLink>
      </div>
    </template>
  </section>
  <button
    v-else-if="noCreditBalance"
    type="button"
    class="dm-credit-action"
    :aria-label="t('No remaining credit balance', '无可冲减余额')"
    :title="t('No remaining credit balance', '无可冲减余额')"
    data-testid="invoice-credit-action"
    disabled
  >
    <Plus class="h-3.5 w-3.5" aria-hidden="true" />
    {{ t('Credit', '冲减') }}
  </button>
  <RouterLink
    v-else
    class="dm-credit-action"
    :to="{
      path: '/quotation/sales/credits/create',
      query: { invoice: invoice.id }
    }"
    :aria-label="t('Create credit note', '创建贷项通知单')"
    :title="t('Create credit note', '创建贷项通知单')"
    data-testid="invoice-credit-action"
    @click.stop
    @keydown.enter.stop
  >
    <Plus class="h-3.5 w-3.5" aria-hidden="true" />
    {{ t('Credit', '冲减') }}
  </RouterLink>
</template>
