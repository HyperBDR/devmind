<script setup lang="ts">
import { quantityInputText } from '../utils/quotationQuantities'
import { formatEnteredDecimal } from "../utils/enteredDecimals"
import { computed } from 'vue'
import type { Quotation } from '../types'
import type { PreviewLineItem } from '../utils/quotationPreviewModel'

const props = defineProps<{
  title: string
  items: PreviewLineItem[]
  layoutShowDiscount: boolean
  showDiscount: boolean
  subtotal: number
  currency: Quotation['currency']
  textSize: string
  sectionTitleSize: string
  totalsLabelSpan: number
  changedLineIds: Set<string>
  pendingPriceLineIds: Set<string>
}>()

const totalsSpacerSpan = computed(() => 6 - props.totalsLabelSpan)
const hasPendingPrices = computed(() => props.items.some(item => props.pendingPriceLineIds.has(item.id)))

function money(value: number): string {
  if (!value) return ''
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 })
}

function percent(value: number): string {
  return value ? `${value}%` : '0%'
}

function rowHasContent(item: PreviewLineItem): boolean {
  return Boolean(item.name || item.description)
}

function rowDescription(item: PreviewLineItem): string {
  return item.description || item.name || ''
}

function isLineChanged(id: string): boolean {
  return props.changedLineIds.has(id)
}

function highlightCellClass(changed: boolean): string {
  return changed ? 'bg-rose-50 text-rose-700 font-semibold' : ''
}

const moneyCellClass =
  'whitespace-nowrap border border-slate-300 px-1.5 py-1 text-right tabular-nums align-middle'
const moneyTotalCellClass =
  'whitespace-nowrap border border-slate-300 px-1.5 py-1 text-right font-semibold tabular-nums align-middle'
const headerCellClass =
  'whitespace-normal break-normal border border-slate-300 px-1.5 py-1 text-center text-[0.9em] font-semibold leading-tight align-middle'
</script>

<template>
  <table class="quotation-pdf-section w-full table-fixed border-collapse leading-snug" :class="textSize">
    <colgroup v-if="layoutShowDiscount">
      <col class="w-[12%]" />
      <col class="w-[24%]" />
      <col class="w-[8%]" />
      <col class="w-[12%]" />
      <col class="w-[10%]" />
      <col class="w-[17%]" />
      <col class="w-[17%]" />
    </colgroup>
    <colgroup v-else>
      <col class="w-[12%]" />
      <col class="w-[32%]" />
      <col class="w-[8%]" />
      <col class="w-[8%]" />
      <col class="w-[8%]" />
      <col class="w-[9%]" />
      <col class="w-[23%]" />
    </colgroup>
    <tbody>
      <tr>
        <td colspan="7" class="border border-slate-300 bg-slate-200 px-1.5 py-1 text-left font-semibold align-middle" :class="sectionTitleSize">
          {{ title }}
        </td>
      </tr>
      <tr class="bg-slate-50">
        <td :class="headerCellClass">Item</td>
        <td :class="headerCellClass">Description</td>
        <td :class="headerCellClass">Qty</td>
        <td :colspan="showDiscount ? 1 : 3" :class="headerCellClass">List Price</td>
        <td v-if="showDiscount" :class="headerCellClass">Discount (%)</td>
        <td v-if="showDiscount" :class="headerCellClass">Discounted Price</td>
        <td :class="headerCellClass">Extended Price</td>
      </tr>
      <tr
        v-for="item in items"
        :key="item.id"
        data-preview-item
        class="h-[21px]"
        :class="isLineChanged(item.id) ? 'bg-rose-50' : ''"
      >
        <td class="border border-slate-300 px-1.5 py-1 text-center align-middle" :class="highlightCellClass(isLineChanged(item.id))">
          {{ rowHasContent(item) ? item.lineNo : '' }}
        </td>
        <td class="whitespace-pre-line break-words border border-slate-300 px-1.5 py-1 align-middle" :class="isLineChanged(item.id) ? 'bg-rose-50 font-semibold text-rose-700' : 'text-slate-900'">
          {{ rowDescription(item) }}
        </td>
        <td class="border border-slate-300 px-1.5 py-1 text-center align-middle" :class="highlightCellClass(isLineChanged(item.id))">
          {{ rowHasContent(item) ? quantityInputText(item.inputDecimals?.qty ?? item.qty) : '' }}
        </td>
        <td :colspan="showDiscount ? 1 : 3" :class="[moneyCellClass, highlightCellClass(isLineChanged(item.id))]">
          {{ pendingPriceLineIds.has(item.id) ? '' : (rowHasContent(item) ? (item.inputDecimals?.list_price ? formatEnteredDecimal(item.inputDecimals.list_price) : money(item.listPrice)) : '') }}
        </td>
        <td v-if="showDiscount" class="border border-slate-300 px-1.5 py-1 text-center align-middle" :class="highlightCellClass(isLineChanged(item.id))">
          {{ rowHasContent(item) && Number(item.discountPercent) > 0 ? (item.inputDecimals?.discount_percent ? `${item.inputDecimals.discount_percent}%` : percent(item.discountPercent)) : '' }}
        </td>
        <td v-if="showDiscount" :class="[moneyCellClass, highlightCellClass(isLineChanged(item.id))]">
          {{ pendingPriceLineIds.has(item.id) ? '' : (rowHasContent(item) && item.netUnitPrice ? item.netUnitPrice.toLocaleString(undefined, { maximumFractionDigits: 4 }) : '') }}
        </td>
        <td :class="[moneyCellClass, highlightCellClass(isLineChanged(item.id))]">
          {{ pendingPriceLineIds.has(item.id) ? '' : (rowHasContent(item) ? money(item.extendedPrice) : '') }}
        </td>
      </tr>
      <tr>
        <td :colspan="totalsSpacerSpan" class="px-1.5 py-1 align-middle" />
        <td :colspan="totalsLabelSpan" class="whitespace-normal break-words border border-slate-300 px-1.5 py-1 text-right font-semibold leading-tight align-middle">
          {{ title === 'Software' ? 'Software subscription subtotal:' : 'Others Subtotal:' }}
        </td>
        <td :class="moneyTotalCellClass">{{ hasPendingPrices ? '' : money(subtotal) }}</td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
.quotation-pdf-section td {
  padding: 2px 2px;
}
</style>
