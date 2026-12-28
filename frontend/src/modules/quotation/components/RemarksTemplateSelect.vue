<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import {
  getRemarksTemplates,
  type RemarksTemplate
} from '../api/remarksTemplates'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import FormSelect from './FormSelect.vue'

const props = defineProps<{ modelValue: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const { t } = useQuotationI18n()
const key = 'quotation.pages.remarksTemplates.'
const templates = ref<RemarksTemplate[]>([])
const selected = ref('')
const pending = ref<RemarksTemplate | null>(null)
const loading = ref(false)
const failed = ref(false)

const options = computed(() =>
  templates.value.map((item) => ({
    value: String(item.id),
    label: item.is_default
      ? t(key + 'defaultOption', { name: item.name })
      : item.name
  }))
)

let refreshPromise: Promise<void> | null = null

function load(): Promise<void> {
  if (refreshPromise) return refreshPromise
  loading.value = templates.value.length === 0
  failed.value = false
  refreshPromise = getRemarksTemplates()
    .then((items) => {
      templates.value = items
      if (!items.some((item) => String(item.id) === selected.value)) {
        selected.value = ''
      }
    })
    .catch(() => {
      failed.value = true
    })
    .finally(() => {
      loading.value = false
      refreshPromise = null
    })
  return refreshPromise
}

function apply(template: RemarksTemplate) {
  selected.value = String(template.id)
  pending.value = null
  emit('update:modelValue', template.body)
}

async function choose(value: string) {
  // An option may have been disabled or edited since this form was opened.
  if (refreshPromise) await refreshPromise
  if (failed.value) return
  const template = templates.value.find((item) => String(item.id) === value)
  if (!template) return
  if (props.modelValue.trim() && props.modelValue !== template.body) {
    pending.value = template
  } else {
    apply(template)
  }
}

watch(
  () => props.modelValue,
  (body) => {
    const item = templates.value.find(
      (template) => String(template.id) === selected.value
    )
    if (item && body !== item.body) selected.value = ''
  }
)
onMounted(load)
</script>

<template>
  <div class="min-w-0 max-w-[52%]">
    <FormSelect
      test-id="remarks-template-choice"
      class-name="w-52 max-w-full"
      trigger-class-name="!h-8 !min-h-8 !py-1 !text-xs !font-medium"
      panel-class-name="!bottom-full !top-auto !mb-1 !mt-0"
      :model-value="selected"
      :options="options"
      :aria-label="t(key + 'select')"
      :placeholder="t(key + (loading ? 'loading' : 'select'))"
      :disabled="loading || failed || options.length === 0"
      @open="load"
      @update:model-value="choose"
    />
    <button
      v-if="failed"
      type="button"
      class="mt-1 text-xs text-dm-primary hover:underline"
      @click="load"
    >
      {{ t(key + 'retry') }}
    </button>
    <Teleport to="body">
      <div
        v-if="pending"
        data-testid="remarks-template-replace"
        role="alertdialog"
        :aria-label="t(key + 'replaceTitle')"
        aria-modal="true"
      >
        <ConfirmDialog
          :show="pending !== null"
          :title="t(key + 'replaceTitle')"
          :message="t(key + 'replaceMessage')"
          :confirm-text="t(key + 'replace')"
          @close="pending = null"
          @confirm="pending && apply(pending)"
        />
      </div>
    </Teleport>
  </div>
</template>
