<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import oneProLogo from '../../assets/onepro-logo.png'
import type { CreditSource } from '../../api/credits'
import { creditReasonLabel, money } from '../../utils/creditMath'

const props = defineProps<{
  source: CreditSource
  signature?: string
  number: string
  date: string
  reason: string
  description: string
  terms: string
  base: string
  tax: string
  total: string
  draft: boolean
}>()
const frame = ref<HTMLElement>()
const zoom = ref(1)
let observer: ResizeObserver | undefined
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    zoom.value = entry.contentRect.width / 794
  })
  observer.observe(frame.value!)
})
onUnmounted(() => observer?.disconnect())

const amount = (value: string) =>
  money(value, props.source.currency).replace(/^US\$/, '$')
const unit = (value: string) => {
  const [whole, fraction = ''] = value.split('.')
  const shown = amount(whole + '.' + fraction.padEnd(2, '0').slice(0, 2))
  return shown + fraction.slice(2).replace(/0+$/, '')
}
const displayDate = (value: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? value.slice(8, 10) + '.' + value.slice(5, 7) + '.' + value.slice(2, 4)
    : value || '—'
const bankFields = [
  ['Account Name', 'bank_account_name'],
  ['Bank Name', 'bank_name'],
  ['Bank Address', 'bank_address'],
  ['Account Number', 'bank_account_number'],
  ['Bank Code', 'bank_code'],
  ['Branch Code', 'bank_branch_code'],
  ['SWIFT Code', 'bank_swift_code']
] as const
</script>
<template>
  <div ref="frame" class="paper-frame">
    <article
      :style="{ zoom }"
      class="credit-paper"
      data-testid="credit-preview"
    >
      <div class="paper-heading">
        <img :src="oneProLogo" alt="OnePro" />
        <div class="text-center">
          <h2>{{ source.seller_name }}</h2>
          <h3>Credit Note</h3>
        </div>
      </div>
      <div class="paper-meta">
        <div class="paper-seller">
          <b>{{ source.seller_name }}</b>
          <div class="seller-address" data-testid="credit-seller-address">
            {{ source.seller_address }}
          </div>
          <p v-if="source.seller_website">{{ source.seller_website }}</p>
          <p v-if="source.seller_email">{{ source.seller_email }}</p>
          <p v-if="source.seller_tax_id">Tax ID: {{ source.seller_tax_id }}</p>
        </div>
        <div class="paper-document-meta text-right">
          <div data-testid="credit-note-date">
            Date: <span>{{ displayDate(date) }}</span>
          </div>
          <div>
            Original Invoice No.: <span>{{ source.invoice_no }}</span>
          </div>
          <div data-testid="credit-note-number">
            Credit Note No.:
            <span>{{
              number ||
              (date ? 'CN_' + displayDate(date).replace(/\./g, '') : '—')
            }}</span>
          </div>
          <div>
            Original Invoice Date:
            <span>{{ displayDate(source.invoice_date) }}</span>
          </div>
        </div>
      </div>
      <table class="credit-to">
        <thead>
          <tr>
            <th>Bill to:</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>
              Company: {{ source.customer_name }}
              <p v-if="source.customer_contact_person">
                Name: {{ source.customer_contact_person }}
              </p>
              <p v-if="source.customer_address">
                Address: {{ source.customer_address }}
              </p>
              <p v-if="source.customer_contact_phone">
                Contact#: {{ source.customer_contact_phone }}
              </p>
              <p v-if="source.customer_contact_email">
                Email:
                <span class="link">{{ source.customer_contact_email }}</span>
              </p>
              <p v-if="source.customer_tax_id">
                Tax ID: {{ source.customer_tax_id }}
              </p>
            </td>
          </tr>
        </tbody>
      </table>
      <table class="paper-table contact-table">
        <thead>
          <tr>
            <th>Contact Person</th>
            <th>Email</th>
            <th>Contract Number</th>
            <th>Currency</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>{{ source.contact_person }}</td>
            <td class="link">{{ source.contact_email }}</td>
            <td>{{ source.contract_number }}</td>
            <td>{{ source.currency }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="source.purchase_order_no">
        PO No.: {{ source.purchase_order_no }}
      </p>
      <table class="paper-table item-table">
        <thead>
          <tr>
            <th class="w-[6%]">Item</th>
            <th class="w-[64%]">Description</th>
            <th class="w-[6%]">Qty</th>
            <th class="w-[11%]">Price</th>
            <th class="w-[13%]">Extended Price</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, i) in source.lines" :key="'item-' + i">
            <td>{{ i + 1 }}</td>
            <td class="text-left whitespace-pre-line">
              <b>{{ item.product_name }}</b>
              <div v-if="item.description">{{ item.description }}</div>
            </td>
            <td>{{ item.quantity || '—' }}</td>
            <td class="text-right">{{ unit(item.unit_price || '0') }}</td>
            <td class="text-right">{{ amount(item.extended || '0') }}</td>
          </tr>
          <tr v-if="!source.lines?.length">
            <td>1</td>
            <td class="text-left">
              {{ description || creditReasonLabel(reason, false) }}
            </td>
            <td>1</td>
            <td
              class="text-right money-cell"
              :style="{
                fontSize: amount(base).length > 15 ? '0.7em' : undefined
              }"
            >
              {{ amount(base) }}
            </td>
            <td
              class="text-right money-cell"
              :style="{
                fontSize: amount(base).length > 15 ? '0.7em' : undefined
              }"
            >
              {{ amount(base) }}
            </td>
          </tr>
          <tr
            v-for="n in Math.max(0, 4 - (source.lines?.length || 1))"
            :key="n"
            aria-hidden="true"
          >
            <td v-for="cell in 5" :key="cell">&nbsp;</td>
          </tr>
        </tbody>
      </table>
      <table class="paper-totals">
        <tbody>
          <tr v-if="Number(source.tax_rate) || Number(tax)">
            <td>Subtotal</td>
            <td>{{ amount(base) }}</td>
          </tr>
          <tr v-if="Number(source.tax_rate) || Number(tax)">
            <td>
              {{ source.tax_label || 'Tax' }} ({{ Number(source.tax_rate) }}%)
            </td>
            <td>{{ amount(tax) }}</td>
          </tr>
          <tr class="font-semibold">
            <td>Total Credit Amount:</td>
            <td>{{ amount(total) }}</td>
          </tr>
        </tbody>
      </table>
      <section class="paper-terms">
        <b>Reason for Credit Note / Additional Notes:</b>
        <p>{{ creditReasonLabel(reason, false) }}</p>
        <p class="whitespace-pre-wrap">{{ terms }}</p>
      </section>
      <section class="paper-remarks">
        <p class="whitespace-pre-wrap"><b>Remarks:</b> {{ source.remarks }}</p>
        <div class="paper-bank">
          <p
            v-for="[label, key] in bankFields"
            :key="key"
            v-show="source[key]"
          >
            {{ label }}: {{ source[key] }}
          </p>
        </div>
        <p class="italic">{{ source.remittance_instruction }}</p>
      </section>
      <section class="paper-signature">
        <b>{{ source.seller_name }}</b>
        <div class="signature-line">
          <img
            v-if="signature"
            :src="signature"
            class="h-full max-w-full object-contain"
            alt="Signature"
          />
        </div>
        <p>Name: {{ source.signatory_name }}</p>
        <p>Title: {{ source.signatory_title }}</p>
        <p>Date: {{ displayDate(date) }}</p>
      </section>
      <p v-if="draft" class="mt-8 text-center text-amber-700">
        Draft · Not for accounting purposes · Final number assigned on issue
      </p>
    </article>
  </div>
</template>
<style scoped>
.paper-frame {
  max-width: 1000px;
  margin: auto;
  width: 100%;
}
.credit-paper {
  width: 794px;
  margin: auto;
  min-height: 1123px;
  padding: 40px 60px;
  background: white;
  color: #171717;
  font-family: Arial, sans-serif;
  font-size: 10px;
  line-height: 1.45;
  box-shadow: 0 2px 12px #0f172a15;
  overflow-wrap: anywhere;
}
.paper-heading {
  display: grid;
  grid-template-columns: 1fr;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}
.paper-heading img {
  width: 105px;
  max-width: 100%;
}
.paper-heading h2 {
  font-size: 18px;
  font-weight: 500;
}
.paper-heading h3 {
  font-size: 15px;
  font-weight: 500;
  text-decoration: underline;
}
.paper-meta {
  display: grid;
  grid-template-columns: 42% 1fr;
  align-items: start;
  gap: 16px;
  margin-bottom: 20px;
}
.paper-seller {
  min-width: 0;
  overflow-wrap: anywhere;
}
.seller-address {
  white-space: pre-line;
}
.paper-document-meta {
  display: grid;
  grid-template-columns: max-content minmax(8em, auto);
  justify-content: end;
  overflow-wrap: normal;
  font-size: 0.9em;
}
.paper-document-meta > div {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: subgrid;
  column-gap: 6px;
  font-weight: 600;
}
.paper-document-meta span {
  border-bottom: 1px solid #888;
  text-align: center;
  overflow-wrap: anywhere;
  font-weight: 400;
}
.credit-to {
  width: 67%;
  margin: 22px 0 18px;
}
.credit-to td {
  height: 64px;
  text-align: left;
  vertical-align: top;
}
.paper-table {
  width: 100%;
  margin-top: 28px;
  table-layout: fixed;
}
.credit-paper table {
  border-collapse: collapse;
}
.credit-paper th {
  background: #8a8a8a;
  color: #fff;
  font-weight: 600;
}
.credit-paper th,
.credit-paper td {
  border: 1px solid #888;
  padding: 1px 3px;
  text-align: center;
}
.credit-paper .credit-to td {
  text-align: left;
}
.money-cell {
  white-space: nowrap;
}
.credit-paper td.text-left {
  text-align: left;
}
.credit-paper td.text-right {
  text-align: right;
}
.contact-table {
  width: 78%;
  margin-bottom: 6px;
}
.contact-table th:nth-child(1) {
  width: 31%;
}
.contact-table th:nth-child(2) {
  width: 34%;
}
.contact-table th:nth-child(3) {
  width: 24%;
}
.item-table th:first-child {
  white-space: nowrap;
  padding-inline: 1px;
}
.item-table td,
.item-table th {
  font-size: 1em;
  padding-inline: 2px;
}
.item-table th {
  background: #dadada;
  color: #222;
}
.item-table td {
  height: 20px;
}
.link,
.paper-seller p:first-of-type,
.paper-seller p:nth-of-type(2) {
  color: #1548b3;
  text-decoration: underline;
}
.paper-remarks {
  width: 72%;
  margin-top: 20px;
}
.paper-bank {
  min-height: 12px;
  border: 1px solid #888;
  padding: 4px;
  white-space: pre-wrap;
}
.paper-signature {
  width: 29%;
  margin: 16px 0 0 auto;
}
.signature-line {
  height: 35px;
  border-bottom: 1px solid #888;
}

.paper-totals {
  width: 42%;
  margin: 8px 0 12px auto;
}
.paper-totals td {
  border: 0;
  text-align: right;
}
.paper-totals tr:last-child td:last-child {
  border-bottom: 1px solid #777;
}
.paper-terms {
  font-style: italic;
  border: 1px solid #888;
  min-height: 60px;
  padding: 6px;
  white-space: pre-wrap;
}
</style>
