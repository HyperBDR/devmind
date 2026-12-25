<script setup lang="ts">
import { computed, ref } from 'vue'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import DropdownOption from './DropdownOption.vue'
import DropdownPanel from './DropdownPanel.vue'
import { bindClickOutside } from './useClickOutside'
import { FORM_SELECT_CLASS, FORM_SELECT_DISABLED_CLASS } from '../utils/formFieldClasses'

const { t } = useQuotationI18n()

export interface FormSelectOption {
  value: string
  label: string
  disabled?: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue?: string
    value?: string
    options: FormSelectOption[]
    disabled?: boolean
    className?: string
    triggerClassName?: string
    panelClassName?: string
    testId?: string
    placeholder?: string
    ariaLabel?: string
    compact?: boolean
  }>(),
  {
    disabled: false,
    className: '',
    triggerClassName: '',
    panelClassName: '',
    compact: false,
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [value: string]
  open: []
}>()

const open = ref(false)
const containerRef = ref<HTMLElement | null>(null)
bindClickOutside(containerRef, () => {
  open.value = false
})

const currentValue = computed(() => props.modelValue ?? props.value ?? '')

const selectedOption = computed(() =>
  props.options.find((option) => option.value === currentValue.value),
)
const displayLabel = computed(() => selectedOption.value?.label || (props.placeholder ?? t('quotation.common.chooseOption')))

function toggleOpen() {
  if (props.disabled) return
  open.value = !open.value
  if (open.value) emit('open')
}

function selectOption(option: FormSelectOption) {
  if (option.disabled) return
  emit('update:modelValue', option.value)
  emit('change', option.value)
  open.value = false
}
</script>

<template>
  <div ref="containerRef" :class="`relative ${className}`">
    <button
      type="button"
      :data-testid="testId"
      :aria-label="ariaLabel"
      :disabled="disabled"
      :class="`${FORM_SELECT_CLASS} ${FORM_SELECT_DISABLED_CLASS} text-left ${
        compact ? 'qmp-select-field--compact flex items-center' : ''
      } ${triggerClassName} ${
        disabled ? 'cursor-not-allowed' : 'cursor-pointer'
      }`"
      @click="toggleOpen"
    >
      <span :class="compact ? 'leading-none' : 'block truncate'">
        {{ displayLabel }}
      </span>
    </button>

    <DropdownPanel
      v-if="open && !disabled"
      :test-id="testId ? `${testId}-menu` : undefined"
      :class-name="panelClassName"
    >
      <li v-for="option in options" :key="option.value">
        <DropdownOption
          :selected="option.value === currentValue"
          :compact="compact"
          @click="selectOption(option)"
        >
          {{ option.label }}
        </DropdownOption>
      </li>
    </DropdownPanel>
  </div>
</template>
