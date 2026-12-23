<template>
  <Transition name="notice" appear>
    <aside
      v-if="available"
      class="update-card fixed z-50 rounded-2xl border border-slate-200 bg-white p-5 text-slate-900"
      aria-live="polite"
    >
      <div class="flex items-center gap-3">
        <img
          :src="quoteDeskLogo"
          alt=""
          class="h-10 w-10 rounded-xl ring-1 ring-slate-200"
        />
        <div class="flex-1">
          <div class="text-xs font-medium text-slate-500">Quote Desk</div>
          <div class="mt-0.5 flex items-center gap-2">
            <h2 class="text-base font-semibold">
              {{ t('quoteUpdate.title') }}
            </h2>
            <span
              class="rounded-md bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-700"
              >{{ available }}</span
            >
          </div>
        </div>
        <button
          class="self-start rounded-md p-1 text-slate-500 hover:bg-slate-100"
          :aria-label="t('common.close')"
          @click="dismiss"
        >
          <X :size="17" />
        </button>
      </div>
      <p class="mt-4 text-sm leading-6 text-slate-600">
        {{ t(editing ? 'quoteUpdate.editor' : 'quoteUpdate.hint') }}
      </p>
      <div class="mt-4 flex justify-end gap-2">
        <button
          class="rounded-lg px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100"
          @click="later"
        >
          {{ t('quoteUpdate.later') }}
        </button>
        <button
          class="flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          :disabled="editing || checking"
          @click="check(true)"
        >
          <RefreshCw :size="15" />
          {{ t('quoteUpdate.now') }}
        </button>
      </div>
      <p v-if="failed" class="mt-2 text-sm text-red-600">
        {{ t('quoteUpdate.error') }}
      </p>
    </aside>
  </Transition>
</template>

<script setup>
import { useEventListener, useIntervalFn } from '@vueuse/core'
import { RefreshCw, X } from 'lucide-vue-next'
import { computed, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'

import quoteDeskLogo from '@/assets/quote-desk-logo.svg'

const { t } = useI18n()
const route = useRoute()
const editing = computed(() =>
  [
    'QuotationCreate',
    'QuoteDeskInvoiceCreate',
    'QuoteDeskInvoiceEdit',
    'QuoteDeskCreditCreate',
    'QuoteDeskCreditDetail'
  ].includes(route.name)
)
const available = ref('')
const checking = ref(false)
const failed = ref(false)
const minute = 60_000
const reminderKey = 'quoteDesk.remindAfter'
const entry = document.querySelector('script[type="module"][src]')?.src
let request
let reminder

function defer(until) {
  available.value = ''
  sessionStorage.setItem(reminderKey, String(until))
  scheduleReminder(until)
}

function scheduleReminder(until) {
  clearTimeout(reminder)
  if (Number.isFinite(until) && until > Date.now()) {
    reminder = setTimeout(() => check(), until - Date.now())
  }
}

function later() {
  defer(Date.now() + 30 * minute)
}

function dismiss() {
  defer(Infinity)
}

async function check(reload = false) {
  if (document.hidden || checking.value || !entry) return
  if (Number(sessionStorage.getItem(reminderKey)) > Date.now()) return
  checking.value = true
  request = new AbortController()
  const timeout = setTimeout(() => request.abort(), 10000)
  try {
    const response = await fetch('/quote-desk-release.json', {
      cache: 'no-store',
      signal: request.signal
    })
    if (!response.ok) throw new Error('Release unavailable')
    const release = await response.json()
    if (
      typeof release.version !== 'string' ||
      !release.version ||
      !release.entry?.startsWith('/assets/js/')
    ) {
      throw new Error('Invalid release')
    }

    if (
      request.signal.aborted ||
      Number(sessionStorage.getItem(reminderKey)) > Date.now()
    ) {
      return
    }
    failed.value = false
    available.value =
      new URL(release.entry, location.origin).href === entry
        ? ''
        : release.version
    if (reload && available.value && !editing.value) location.reload()
  } catch {
    // Keep the current page usable while offline or during a rollout.
    if (reload) failed.value = true
  } finally {
    clearTimeout(timeout)
    checking.value = false
  }
}

scheduleReminder(Number(sessionStorage.getItem(reminderKey)))
const poll = () => check()
useIntervalFn(poll, 5 * minute, { immediateCallback: true })
useEventListener(document, 'visibilitychange', poll)
useEventListener(window, 'online', poll)
onUnmounted(() => {
  request?.abort()
  clearTimeout(reminder)
})
</script>

<style scoped>
.update-card {
  top: 76px;
  right: clamp(12px, 2vw, 28px);
  width: min(374px, calc(100vw - 24px));
  box-shadow:
    0 12px 36px #0f172a1a,
    0 2px 6px #0f172a08;
}
.notice-enter-active,
.notice-leave-active {
  transition:
    opacity 180ms,
    transform 180ms;
}
.notice-enter-from,
.notice-leave-to {
  opacity: 0;
  transform: translateY(-8px);
}
@media (prefers-reduced-motion: reduce) {
  .notice-enter-active,
  .notice-leave-active {
    animation: none;
    transition: none;
  }
}
</style>
