<script setup lang="ts">
import { MessageSquareText, X } from 'lucide-vue-next'
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import ApprovalNote from './ApprovalNote.vue'

const props = defineProps<{ note: string }>()
const emit = defineEmits<{ opening: [] }>()
const { t } = useQuotationI18n()
const trigger = ref<HTMLButtonElement>()
const panel = ref<HTMLElement>()
const opened = ref(false)

function close() {
  if (panel.value?.matches(':popover-open')) panel.value.hidePopover()
  opened.value = false
}

function closeAndFocus() {
  close()
  trigger.value?.focus()
}

function onToggle() {
  opened.value = Boolean(panel.value?.matches(':popover-open'))
}

function position() {
  if (!trigger.value || !panel.value || !opened.value) return
  const rect = trigger.value.getBoundingClientRect()
  const box = panel.value
  const below = innerHeight - rect.bottom - 12
  const above = rect.top - 12
  const flip = box.scrollHeight > below && above > below
  box.style.maxHeight = Math.max(80, flip ? above : below) + 'px'
  box.style.left = Math.max(12, Math.min(
    rect.right - box.offsetWidth, innerWidth - box.offsetWidth - 12,
  )) + 'px'
  box.style.top = (flip
    ? rect.top - box.offsetHeight - 8 : rect.bottom + 8) + 'px'
}

async function toggle() {
  if (!panel.value) return
  if (panel.value.matches(':popover-open')) {
    close()
    return
  }
  emit('opening')
  panel.value.showPopover()
  opened.value = true
  await nextTick()
  position()
}

function onScroll(event: Event) {
  if (!opened.value || panel.value?.contains(event.target as Node)) return
  const rect = trigger.value?.getBoundingClientRect()
  if (!rect || rect.bottom <= 0 || rect.top >= innerHeight
    || rect.right <= 0 || rect.left >= innerWidth) close()
  else position()
}

watch(opened, value => {
  if (value) {
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', close)
  } else {
    window.removeEventListener('scroll', onScroll, true)
    window.removeEventListener('resize', close)
  }
})
watch(() => props.note, close)
onBeforeUnmount(() => {
  close()
  window.removeEventListener('scroll', onScroll, true)
  window.removeEventListener('resize', close)
})
defineExpose({ close })
</script>

<template>
  <button
    ref="trigger"
    type="button"
    class="grid size-6 shrink-0 place-items-center rounded text-dm-primary hover:bg-dm-primary-bg focus-visible:outline-2 focus-visible:outline-dm-primary"
    data-testid="approval-note-trigger"
    data-row-action
    :aria-label="t('quotation.approval.note.title')"
    :title="t('quotation.approval.note.title')"
    aria-haspopup="dialog"
    :aria-expanded="opened"
    @click.stop="toggle"
    @keydown.stop
    @keydown.esc="closeAndFocus"
  >
    <MessageSquareText :size="16" aria-hidden="true" />
  </button>
  <div
    ref="panel"
    popover="auto"
    role="dialog"
    :aria-label="t('quotation.approval.note.title')"
    class="fixed inset-auto m-0 w-[min(340px,calc(100vw-24px))] overflow-y-auto overscroll-contain rounded-xl border border-slate-200 bg-white p-3 shadow-xl"
    data-row-action
    @toggle="onToggle"
    @click.stop
    @keydown.stop
    @keydown.esc.prevent="closeAndFocus"
  >
    <button
      type="button"
      :aria-label="t('quotation.pages.list.drawerClose')"
      class="absolute right-5 top-5 rounded p-1 text-slate-600 hover:bg-slate-100"
      @click="closeAndFocus"
    >
      <X :size="16" />
    </button>
    <ApprovalNote v-if="opened" :note="note" />
  </div>
</template>
