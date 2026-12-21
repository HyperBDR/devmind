<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import DropdownOption from './DropdownOption.vue'
import DropdownPanel from './DropdownPanel.vue'
import { bindClickOutside } from './useClickOutside'
import { getFormComboboxClass } from '../utils/formFieldClasses'

const { t } = useI18n()

export type HistoryOption =
  | string
  | {
      value: string
      label?: string
      key?: string
      meta?: unknown
    }

export interface NormalizedHistoryOption {
  value: string
  label?: string
  key: string
  meta?: unknown
}

const props = withDefaults(
  defineProps<{
    modelValue?: string
    value?: string
    options: HistoryOption[]
    placeholder?: string
    type?: 'text' | 'email'
    multiline?: boolean
    rows?: number
    className?: string
    inputClassName?: string
    panelClassName?: string
    error?: string
    helperText?: string
    testId?: string
    hasMore?: boolean
    loadingMore?: boolean
    removable?: boolean
    removing?: boolean
  }>(),
  {
    type: 'text',
    multiline: false,
    rows: 2,
    className: '',
    inputClassName: '',
    panelClassName: '',
    hasMore: false,
    loadingMore: false,
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [value: string]
  selectOption: [option: NormalizedHistoryOption]
  removeOption: [option: NormalizedHistoryOption]
  loadMore: []
}>()

const open = ref(false)
const isFiltering = ref(false)
const containerRef = ref<HTMLElement | null>(null)
bindClickOutside(containerRef, () => {
  open.value = false
})

const currentValue = computed(() => props.modelValue ?? props.value ?? '')

function normalizeOption(option: HistoryOption): NormalizedHistoryOption {
  if (typeof option === 'string') {
    return { value: option, key: option }
  }
  return {
    value: option.value,
    label: option.label,
    key: option.key || `${option.value}|${option.label || ''}`,
    meta: option.meta,
  }
}

const normalizedOptions = computed(() => props.options.map(normalizeOption))

const filteredOptions = computed(() => {
  if (!isFiltering.value) return normalizedOptions.value

  const normalized = currentValue.value.trim().toLowerCase()
  if (!normalized) return normalizedOptions.value

  return normalizedOptions.value.filter((option) => {
    const valueMatch = option.value.toLowerCase().includes(normalized)
    const labelMatch = option.label?.toLowerCase().includes(normalized) ?? false
    return valueMatch || labelMatch
  })
})

const showDropdown = computed(() =>
  open.value && (filteredOptions.value.length > 0 || (props.removable && props.hasMore)),
)
const resolvedInputClassName = computed(
  () => props.inputClassName || getFormComboboxClass(Boolean(props.error)),
)

function emitValue(next: string) {
  emit('update:modelValue', next)
  emit('change', next)
}

function openDropdown() {
  isFiltering.value = false
  open.value = true
}

function onInput(event: Event) {
  const target = event.target as HTMLInputElement | HTMLTextAreaElement
  isFiltering.value = true
  emitValue(target.value)
  open.value = true
}

function selectOption(option: NormalizedHistoryOption) {
  emitValue(option.value)
  emit('selectOption', option)
  isFiltering.value = false
  open.value = false
}

function toggleChevron() {
  if (open.value) {
    open.value = false
    return
  }
  openDropdown()
}

function handleDropdownScroll(event: Event) {
  if (props.loadingMore || !props.hasMore) return
  const element = event.currentTarget as HTMLElement
  if (element.scrollTop + element.clientHeight >= element.scrollHeight - 24) {
    emit('loadMore')
  }
}
</script>

<template>
  <div ref="containerRef" :class="`relative ${className}`">
    <textarea
      v-if="multiline"
      :data-testid="testId"
      :value="currentValue"
      :placeholder="placeholder"
      :rows="rows"
      :class="`${resolvedInputClassName} resize-none`"
      @input="onInput"
      @focus="openDropdown"
    />
    <input
      v-else
      :data-testid="testId"
      :type="type"
      :value="currentValue"
      :placeholder="placeholder"
      :class="resolvedInputClassName"
      @input="onInput"
      @focus="openDropdown"
    />

    <button
      type="button"
      :aria-label="t('quotation.common.showHistory')"
      class="absolute right-0 w-10 cursor-pointer"
      :class="multiline ? 'top-2 h-8' : 'inset-y-0'"
      @mousedown.prevent
      @click="toggleChevron"
    />

    <DropdownPanel
      v-if="showDropdown"
      :test-id="testId ? `${testId}-history` : undefined"
      :class-name="panelClassName || 'qmp-dropdown-panel--history'"
      @scroll.passive="handleDropdownScroll"
    >
      <li
        v-for="option in filteredOptions"
        :key="option.key"
        :class="{
          'qmp-history-option-row': removable,
          'qmp-history-option-row--selected': removable && option.value === currentValue.trim(),
        }"
      >
        <DropdownOption
          :class="removable ? 'min-w-0 flex-1' : undefined"
          :selected="option.value === currentValue.trim()"
          :subtitle="option.label"
          @click="selectOption(option)"
        >
          {{ option.value }}
        </DropdownOption>
        <button
          v-if="removable"
          type="button"
          :disabled="removing"
          :aria-label="t('quotation.descriptionRemoval.remove', { description: option.value })"
          :title="t('quotation.descriptionRemoval.tooltip')"
          class="mr-2 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded
            text-dm-text-tertiary hover:bg-red-50 hover:text-red-700
            focus-visible:outline focus-visible:outline-2 focus-visible:outline-red-700"
          @mousedown.prevent
          @click.stop="emit('removeOption', option)"
        >
          <X class="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </li>
      <li v-if="removable && hasMore">
        <button
          type="button"
          :disabled="loadingMore"
          class="w-full px-3 py-2 text-sm text-dm-text-tertiary hover:bg-dm-primary-bg"
          @mousedown.prevent
          @click="emit('loadMore')"
        >
          {{ t(loadingMore
            ? 'quotation.descriptionRemoval.loadingMore'
            : 'quotation.descriptionRemoval.loadMore') }}
        </button>
      </li>
    </DropdownPanel>

    <p v-if="error" class="mt-1 text-xs text-red-500">{{ error }}</p>
    <p v-if="helperText" class="mt-1 text-xs font-medium text-slate-400">{{ helperText }}</p>
  </div>
</template>
