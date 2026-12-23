<script setup lang="ts">
import { ref } from 'vue'
import {
  Dialog,
  DialogDescription,
  DialogPanel,
  DialogTitle
} from '@headlessui/vue'
import { Ban, FileCheck2, Trash2 } from 'lucide-vue-next'
import { useQuotationI18n } from '../composables/useQuotationI18n'

const props = defineProps<{
  title: string
  description: string
  details: { label: string; value: string; mono?: boolean }[]
  confirmDisabled?: boolean
  busy?: boolean
  error?: string
  intent?: 'delete' | 'issue' | 'void'
  confirmLabel?: string
}>()
const emit = defineEmits<{ cancel: []; confirm: [] }>()
const cancelButton = ref<HTMLButtonElement | null>(null)
const { t } = useQuotationI18n()

function cancel() {
  if (!props.busy) emit('cancel')
}
</script>

<template>
  <Dialog
    :open="true"
    role="alertdialog"
    :initial-focus="cancelButton"
    class="fixed inset-0 z-50"
    @close="cancel"
  >
    <div
      class="fixed inset-0 dm-modal-overlay backdrop-blur-[2px]"
      aria-hidden="true"
    />
    <div class="fixed inset-0 overflow-y-auto p-4">
      <div class="flex min-h-full items-center justify-center">
        <DialogPanel
          class="w-full max-w-sm space-y-4 rounded-xl border border-dm-border-light bg-white p-6 shadow-2xl"
        >
          <div class="flex items-start gap-3">
            <div
              class="flex h-10 w-10 shrink-0 items-center justify-center rounded-full"
              :class="intent === 'issue' ? 'bg-blue-50' : 'bg-red-50'"
            >
              <component
                :is="
                  intent === 'issue'
                    ? FileCheck2
                    : intent === 'void'
                      ? Ban
                      : Trash2
                "
                class="h-5 w-5"
                :class="intent === 'issue' ? 'text-dm-primary' : 'text-red-600'"
              />
            </div>
            <div class="min-w-0 space-y-1">
              <DialogTitle class="text-sm font-bold text-dm-text">{{
                title
              }}</DialogTitle>
              <DialogDescription
                class="text-sm leading-relaxed text-dm-text-tertiary"
              >
                {{ description }}
              </DialogDescription>
            </div>
          </div>

          <dl
            class="space-y-2 rounded-lg border border-dm-border-light bg-[#fafafa] p-3.5 text-sm font-medium"
          >
            <div
              v-for="detail in details"
              :key="detail.label"
              class="flex justify-between gap-3"
            >
              <dt class="shrink-0 text-dm-text-tertiary">{{ detail.label }}</dt>
              <dd
                class="min-w-0 break-words text-right text-dm-text"
                :class="{ 'font-mono font-bold': detail.mono }"
              >
                {{ detail.value }}
              </dd>
            </div>
          </dl>

          <slot />

          <p v-if="error" class="text-sm text-red-700" role="alert">
            {{ error }}
          </p>

          <div class="flex items-center justify-end gap-2.5 pt-2">
            <button
              ref="cancelButton"
              type="button"
              class="rounded-lg border border-dm-border bg-slate-100 px-4 py-2 text-sm font-semibold text-dm-text transition hover:bg-slate-200 disabled:opacity-50"
              :disabled="busy"
              @click="cancel"
            >
              {{ t('quotation.common.cancel') }}
            </button>
            <button
              type="button"
              class="rounded-lg px-4 py-2 text-sm font-semibold text-white shadow-sm transition disabled:opacity-50"
              :class="
                intent === 'issue'
                  ? 'dm-btn-primary'
                  : 'bg-red-600 hover:bg-red-700'
              "
              :disabled="confirmDisabled || busy"
              @click="emit('confirm')"
            >
              {{ confirmLabel || t('quotation.actions.confirmDelete') }}
            </button>
          </div>
        </DialogPanel>
      </div>
    </div>
  </Dialog>
</template>
