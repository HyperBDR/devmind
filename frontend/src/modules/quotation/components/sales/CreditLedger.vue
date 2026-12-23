<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  Ban,
  CircleCheck,
  Copy,
  Download,
  Pencil,
  Trash2,
  Plus,
  RotateCcw,
  Search
} from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/store/user'
import DocumentDeleteDialog from '../DocumentDeleteDialog.vue'
import {
  downloadCredit,
  saveCredit,
  voidCredit,
  listCredits,
  type CreditNote
} from '../../api/credits'
import { creditReasonLabel, money } from '../../utils/creditMath'
import FormSelect from '../FormSelect.vue'
import CreditDetailsDrawer from './CreditDetailsDrawer.vue'
import BaseDatePicker from '@/components/ui/BaseDatePicker.vue'

const { locale } = useI18n()
const selectedNote = ref<CreditNote | null>(null)
function openRow(note: CreditNote, event: MouseEvent) {
  if (event.target instanceof Element && event.target.closest('a, button'))
    return
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
  selectedNote.value = note
}
const t = (en: string, cn: string) => (locale.value.startsWith('zh') ? cn : en)
const search = ref(''),
  state = ref(''),
  currency = ref(''),
  date = ref('')
const stateOptions = computed(() => [
  { value: '', label: t('All statuses', '全部状态') },
  { value: 'draft', label: t('Draft', '草稿') },
  { value: 'issued', label: t('Issued', '已开具') },
  { value: 'void', label: t('Voided', '已作废') }
])
const currencyOptions = computed(() => [
  { value: '', label: t('All currencies', '全部币种') },
  ...[
    'USD',
    'MYR',
    'SGD',
    'HKD',
    'CNY',
    'EUR',
    'GBP',
    'JPY',
    'AUD',
    'IDR',
    'THB',
    'VND'
  ].map((value) => ({ value, label: value }))
])
const busy = ref(false),
  error = ref(false)
const ledger = ref<{
  items: CreditNote[]
  page: number
  pages: number
  count: number
}>({
  items: [],
  page: 1,
  pages: 1,
  count: 0
})
async function load(page = 1) {
  if (busy.value) return
  busy.value = true
  error.value = false
  try {
    ledger.value = await listCredits({
      page,
      q: search.value,
      state: state.value,
      currency: currency.value,
      date: date.value
    })
  } catch {
    error.value = true
  } finally {
    busy.value = false
  }
}
function reset() {
  search.value = state.value = currency.value = date.value = ''
  void load()
}
function updateNote(note: CreditNote) {
  selectedNote.value = note
  void load(ledger.value.page)
}
function status(note: CreditNote) {
  return note.state === 'draft'
    ? t('Draft', '草稿')
    : note.state === 'void'
      ? t('Voided', '已作废')
      : t('Issued', '已开具')
}
const router = useRouter()
const user = useUserStore()
const canIssue = computed(() => user.userHasInvoiceCapability('issue'))
type Intent = 'issue' | 'delete' | 'void'
const pending = ref<{ note: CreditNote; action: Intent }>()
const reason = ref('')
const working = ref(false)
const actionError = ref('')
const needsSignature = computed(() => {
  const item = pending.value
  return (
    item?.action === 'issue' &&
    (!item.note.signatory_name?.trim() ||
      !item.note.signatory_title?.trim() ||
      !item.note.has_signature)
  )
})
const prompts = computed(() => ({
  issue: needsSignature.value
    ? {
        title: t('Signature details required', '请补充签署信息'),
        description: t(
          'Enter the signer’s name, job title and signature in section 7 before issuing.',
          '请在编辑页第 7 部分补齐签署人姓名、职位和签名，再正式开具。'
        ),
        confirm: t('Edit draft', '编辑草稿')
      }
    : {
        title: t('Issue credit note', '正式开具'),
        description: t(
          'Issuing locks this draft, generates the PDF and reduces the invoice balance.',
          '开具后将生成正式编号和 PDF，扣减原发票可冲减余额，单据不可再编辑。'
        ),
        confirm: t('Confirm issue', '确认开具')
      },
  delete: {
    title: t('Delete draft credit note', '删除贷项通知单草稿'),
    description: t(
      'This draft will be permanently deleted. The original invoice will not change.',
      '删除后无法恢复，原发票不受影响。'
    ),
    confirm: t('Confirm delete', '确认删除')
  },
  void: {
    title: t('Void credit note', '作废贷项通知单'),
    description: t(
      'Voiding restores the available credit on the original invoice.',
      '作废后将恢复原发票可冲减余额。'
    ),
    confirm: t('Confirm void', '确认作废')
  }
}))
function ask(note: CreditNote, action: Intent) {
  reason.value = actionError.value = ''
  pending.value = { note, action }
}
function cancelAction() {
  pending.value = undefined
  actionError.value = ''
}
async function confirmAction() {
  if (!pending.value || working.value || busy.value) return
  const { note, action } = pending.value
  if (needsSignature.value) {
    await router.push('/quotation/sales/credits/' + note.id + '#signature')
    return
  }
  if (action === 'void' && !reason.value.trim()) return
  working.value = true
  actionError.value = ''
  try {
    if (action === 'void') await voidCredit(note, reason.value.trim())
    else
      await saveCredit(note.invoice.id, {
        action,
        draft_id: note.id,
        expected_total: note.amount
      })
    pending.value = undefined
    await load(ledger.value.page)
  } catch {
    actionError.value = t(
      'Could not complete the action. Refresh the list and check the invoice balance.',
      '操作失败，请刷新列表并核对原发票可冲减余额。'
    )
  } finally {
    working.value = false
  }
}
async function download(note: CreditNote) {
  if (working.value || note.state !== 'issued') return
  working.value = true
  actionError.value = ''
  try {
    await downloadCredit(note)
  } catch {
    actionError.value = t('Could not download PDF.', '下载 PDF 失败。')
  } finally {
    working.value = false
  }
}
onMounted(() => load())
</script>

<template>
  <section class="min-w-0 space-y-4" data-testid="credit-ledger">
    <div class="dm-card">
      <form
        class="grid items-end gap-3 p-4 md:grid-cols-2 xl:grid-cols-[2fr_1fr_1fr_1fr_auto]"
        @submit.prevent="load()"
      >
        <label class="relative min-w-0 text-xs text-dm-text-secondary">
          {{ t('Search', '关键词') }}
          <div class="relative mt-1">
            <Search
              class="absolute left-3 top-2.5 h-4 w-4 text-dm-text-tertiary"
            />
            <input
              v-model="search"
              type="search"
              class="dm-input h-10 w-full !pl-9"
              :placeholder="
                t(
                  'Credit note no., invoice no. or customer',
                  '搜索贷项通知单、发票或客户'
                )
              "
            />
          </div>
        </label>
        <div class="min-w-0 text-xs text-dm-text-secondary">
          <span>{{ t('Status', '状态') }}</span>
          <FormSelect
            v-model="state"
            :options="stateOptions"
            :aria-label="t('Status', '状态')"
            class-name="mt-1"
            trigger-class-name="h-10"
            test-id="credit-status-filter"
            @change="load()"
          />
        </div>
        <div class="min-w-0 text-xs text-dm-text-secondary">
          <span>{{ t('Currency', '币种') }}</span>
          <FormSelect
            v-model="currency"
            :options="currencyOptions"
            :aria-label="t('Currency', '币种')"
            class-name="mt-1"
            trigger-class-name="h-10"
            test-id="credit-currency-filter"
            @change="load()"
          />
        </div>
        <div class="min-w-0 text-xs text-dm-text-secondary">
          <label class="mb-1 block">{{ t('Issue date', '开具日期') }}</label>
          <BaseDatePicker
            v-model="date"
            input-class="dm-input h-10 w-full"
            @update:model-value="load()"
          />
        </div>
        <RouterLink
          to="/quotation/sales/credits/create"
          class="dm-btn-primary inline-flex h-10 items-center justify-center gap-2 px-4 text-sm whitespace-nowrap"
        >
          <Plus class="h-4 w-4" />{{
            t('Create credit note', '创建贷项通知单')
          }}
        </RouterLink>
      </form>
      <div
        class="flex items-center justify-between border-t border-dm-border px-4 py-3 text-xs text-dm-text-secondary"
      >
        <span
          >{{ ledger.count }}
          {{
            t(
              ledger.count === 1 ? 'credit note' : 'credit notes',
              '张贷项通知单'
            )
          }}</span
        >
        <div class="flex gap-3">
          <button type="button" @click="load()" :disabled="busy">
            {{ t('Search', '查询') }}
          </button>
          <button type="button" class="flex items-center gap-1" @click="reset">
            <RotateCcw class="h-3.5 w-3.5" />{{
              t('Reset filters', '重置筛选')
            }}
          </button>
        </div>
      </div>
      <p v-if="actionError && !pending" class="p-4 text-rose-600" role="alert">
        {{ actionError }}
      </p>
      <p v-if="error" class="p-4 text-rose-600" role="alert">
        {{ t('Could not load credit notes.', '贷项通知单加载失败。') }}
      </p>
      <div v-else class="overflow-x-auto">
        <table class="w-full min-w-[860px] text-left text-sm">
          <thead class="bg-slate-50 text-dm-text-secondary">
            <tr>
              <th
                v-for="title in [
                  t('Credit note no.', '贷项通知单编号'),
                  t('Original invoice no.', '原发票'),
                  t('Customer', '客户'),
                  t('Reason for credit', '冲减原因'),
                  t('Issue date', '日期'),
                  t('Total credit amount', '冲减总额'),
                  t('Status', '状态'),
                  t('Actions', '操作')
                ]"
                :key="title"
                class="px-4 py-3 whitespace-nowrap"
              >
                {{ title }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="note in ledger.items"
              :key="note.id"
              tabindex="0"
              class="cursor-pointer border-t border-dm-border hover:bg-slate-50 focus:ring-2 focus:ring-inset focus:ring-blue-200"
              @click="openRow(note, $event)"
              @keydown.enter.self="selectedNote = note"
              @keydown.space.self.prevent="selectedNote = note"
            >
              <td class="px-4 py-4 font-semibold text-dm-primary">
                <button type="button" @click="selectedNote = note">
                  {{ note.number || t('Draft', '草稿') }}
                </button>
              </td>
              <td class="px-4 py-4 text-dm-primary">
                <RouterLink
                  :to="'/quotation/sales/invoices/' + note.invoice.id"
                  >{{ note.invoice.invoice_no }}</RouterLink
                >
              </td>
              <td class="px-4 py-4">{{ note.invoice.customer_name }}</td>
              <td class="px-4 py-4">
                {{ creditReasonLabel(note.reason, locale.startsWith('zh')) }}
              </td>
              <td class="px-4 py-4 whitespace-nowrap">{{ note.date }}</td>
              <td class="px-4 py-4 font-semibold whitespace-nowrap">
                {{ money(note.amount, note.currency) }}
              </td>
              <td class="px-4 py-4">
                <span
                  :class="
                    note.state === 'issued'
                      ? 'bg-emerald-50 text-emerald-700'
                      : note.state === 'draft'
                        ? 'bg-amber-50 text-amber-700'
                        : 'bg-rose-50 text-rose-700'
                  "
                  class="rounded-full px-2 py-1 text-xs whitespace-nowrap"
                  >{{ status(note) }}</span
                >
              </td>
              <td class="px-4 py-3" @click.stop>
                <div class="actions">
                  <RouterLink
                    v-if="note.state === 'draft'"
                    :to="'/quotation/sales/credits/' + note.id"
                    :title="t('Edit draft', '编辑草稿')"
                    :aria-label="t('Edit draft', '编辑草稿')"
                    ><Pencil
                  /></RouterLink>
                  <RouterLink
                    style="grid-column: 2"
                    :to="{
                      path: '/quotation/sales/credits/create',
                      query: { copy: note.id }
                    }"
                    :title="t('Copy to draft', '复制为草稿')"
                    :aria-label="t('Copy to draft', '复制为草稿')"
                    ><Copy
                  /></RouterLink>
                  <button
                    v-if="note.state === 'draft' && canIssue"
                    class="text-emerald-600"
                    :disabled="working || busy"
                    :title="t('Issue credit note', '正式开具')"
                    :aria-label="t('Issue credit note', '正式开具')"
                    @click="ask(note, 'issue')"
                  >
                    <CircleCheck />
                  </button>
                  <button
                    v-if="note.state === 'draft'"
                    class="danger"
                    style="grid-column: 4"
                    :disabled="working || busy"
                    :title="t('Delete draft', '删除草稿')"
                    :aria-label="t('Delete draft', '删除草稿')"
                    @click="ask(note, 'delete')"
                  >
                    <Trash2 />
                  </button>
                  <button
                    v-if="note.state === 'issued' && canIssue"
                    class="danger"
                    :disabled="working || busy"
                    :title="t('Void credit note', '作废贷项通知单')"
                    :aria-label="t('Void credit note', '作废贷项通知单')"
                    @click="ask(note, 'void')"
                  >
                    <Ban />
                  </button>
                  <button
                    v-if="note.state === 'issued' && note.pdf_available"
                    class="text-dm-primary"
                    style="grid-column: 4"
                    :disabled="working"
                    :title="t('Download PDF', '下载 PDF')"
                    :aria-label="t('Download PDF', '下载 PDF')"
                    @click="download(note)"
                  >
                    <Download />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p
          v-if="!busy && !ledger.items.length"
          class="p-12 text-center text-dm-text-secondary"
        >
          {{ t('No credit notes found.', '暂无贷项通知单') }}
        </p>
      </div>
      <footer
        v-if="ledger.pages > 1"
        class="flex items-center justify-end gap-3 p-4 text-sm"
      >
        <button
          class="dm-btn-default px-3 py-1"
          :disabled="busy || ledger.page <= 1"
          @click="load(ledger.page - 1)"
        >
          ‹
        </button>
        {{ ledger.page }} / {{ ledger.pages }}
        <button
          class="dm-btn-default px-3 py-1"
          :disabled="busy || ledger.page >= ledger.pages"
          @click="load(ledger.page + 1)"
        >
          ›
        </button>
      </footer>
    </div>
    <DocumentDeleteDialog
      v-if="pending"
      :title="prompts[pending.action].title"
      :description="prompts[pending.action].description"
      :confirm-label="prompts[pending.action].confirm"
      :intent="pending.action"
      :busy="working"
      :error="actionError"
      :confirm-disabled="busy || (pending.action === 'void' && !reason.trim())"
      :details="[
        {
          label: t('Credit note no.', '贷项通知单编号'),
          value: pending.note.number || t('Draft', '草稿')
        },
        {
          label: t('Original invoice no.', '原发票编号'),
          value: pending.note.invoice.invoice_no
        },
        {
          label: t('Customer', '客户'),
          value: pending.note.invoice.customer_name
        },
        { label: t('Issue date', '开具日期'), value: pending.note.date },
        {
          label: t('Total credit amount', '冲减总额'),
          value: money(pending.note.amount, pending.note.currency)
        }
      ]"
      @cancel="cancelAction"
      @confirm="confirmAction"
    >
      <label v-if="pending.action === 'void'" class="block text-sm"
        >{{ t('Reason for voiding', '作废原因') }}
        <textarea
          class="dm-input mt-1 w-full"
          v-model="reason"
          :disabled="working"
          maxlength="500"
          rows="3"
        />
      </label>
    </DocumentDeleteDialog>
    <CreditDetailsDrawer
      :note="selectedNote"
      @close="selectedNote = null"
      @changed="updateNote"
    />
  </section>
</template>

<style scoped>
th:last-child,
td:last-child {
  border-left: 1px solid var(--dm-border-light);
  width: 165px;
  text-align: right;
}
.actions {
  display: grid;
  grid-template-columns: repeat(4, 30px);
  gap: 4px;
  justify-content: end;
  color: var(--dm-text-tertiary);
}
.actions > * {
  display: grid;
  place-items: center;
  height: 30px;
  border-radius: 6px;
}
.actions svg {
  width: 16px;
  height: 16px;
}
.actions > *:hover {
  background: var(--dm-primary-bg);
  color: var(--dm-primary);
}
.actions .danger:hover {
  background: #fff1f2;
  color: #e11d48;
}
.actions button:disabled {
  opacity: 0.45;
}
</style>
