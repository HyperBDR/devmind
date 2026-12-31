<script setup lang="ts">
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'
import { CircleAlert, X } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import type { Quotation } from '../types'

const props = defineProps<{
  quote: Quotation
  initial?: string
  reason?: string
  busy: boolean
  failed: boolean
}>()
const emit = defineEmits<{
  close: []
  save: [note: string, submit: boolean]
}>()
const { t, locale } = useQuotationI18n()
const note = ref(props.initial || '')
const total = computed(() => new Intl.NumberFormat(locale.value, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
}).format(props.quote.grandTotal))

function close() {
  if (props.failed) emit('close')
  else save(false)
}

function save(submit: boolean) {
  if (!props.busy) emit('save', note.value.trim(), submit)
}
</script>

<template>
  <Dialog :open="true" class="relative z-[100]" @close="close">
    <div class="fixed inset-0 bg-slate-950/40" aria-hidden="true" />
    <div class="fixed inset-0 overflow-y-auto p-4">
      <div class="flex min-h-full items-center justify-center">
        <DialogPanel
          class="w-full max-w-[532px] rounded-2xl bg-white text-sm text-slate-900 shadow-2xl"
        >
          <div class="p-6">
            <header class="flex items-center justify-between">
              <DialogTitle class="text-lg font-semibold">
                {{ t('quotation.approval.note.heading') }}
              </DialogTitle>
              <button
                type="button"
                :aria-label="t('quotation.pages.list.drawerClose')"
                :disabled="busy"
                @click="close"
              >
                <X :size="20" class="text-slate-500" />
              </button>
            </header>
            <p class="mt-1 text-slate-500">{{ t('quotation.approval.note.intro') }}</p>
            <div class="mt-5 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-50 p-4">
              <div class="min-w-0 [overflow-wrap:anywhere]">
                <strong class="text-base">{{ quote.clientCompany }}</strong>
                <p class="mt-1 text-xs text-slate-500">
                  {{ [quote.quoteNo, quote.projectName].filter(Boolean).join(' · ') }}
                </p>
              </div>
              <strong class="text-lg">{{ quote.currency }} {{ total }}</strong>
            </div>
            <p v-if="reason" class="mt-3 flex gap-2 text-amber-700">
              <CircleAlert :size="16" class="mt-0.5 shrink-0" />
              {{ reason }}
            </p>
            <label class="mt-6 block font-semibold" for="approval-note">
              {{ t('quotation.approval.note.label') }}
            </label>
            <div class="mt-2 rounded-lg border border-slate-300 focus-within:border-blue-600 focus-within:ring-2 focus-within:ring-blue-100">
              <textarea
                id="approval-note"
                v-model="note"
                rows="4"
                maxlength="1000"
                class="block w-full resize-none rounded-lg border-0 px-3 py-2 leading-relaxed outline-none focus:ring-0"
                :disabled="busy"
                :placeholder="t('quotation.approval.note.placeholder')"
                aria-describedby="approval-note-hint"
              />
              <p class="px-3 pb-2 text-right text-xs text-slate-500">
                {{ note.length }} / 1000
              </p>
            </div>
            <p id="approval-note-hint" class="mt-2 text-xs text-slate-500">
              {{ t('quotation.approval.note.hint') }}
            </p>
            <p v-if="failed" role="alert" class="mt-3 text-rose-700">
              {{ t('quotation.approval.note.error') }}
            </p>
          </div>
          <footer class="flex justify-end gap-3 border-t border-slate-200 px-6 py-4">
            <button
              type="button"
              class="rounded-lg border border-slate-300 px-4 py-2 hover:bg-slate-50 disabled:opacity-50"
              :disabled="busy"
              @click="save(false)"
            >{{ t('quotation.approval.note.later') }}</button>
            <button
              type="button"
              class="dm-btn-primary px-5 py-2 disabled:opacity-50"
              :disabled="busy"
              @click="save(true)"
            >{{ t('quotation.approval.note.submit') }}</button>
          </footer>
        </DialogPanel>
      </div>
    </div>
  </Dialog>
</template>
