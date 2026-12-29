<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  archiveQuotationVersion,
  retryQuotationUpload,
  waitForQuotationExport,
  type QuotationExportJob,
} from '../api/exports'
import { checkFeishuFileAccess } from '../api/feishu'
import {
  checkQuotationArchive,
  type QuotationArchiveCheck,
} from '../api/quotations'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import type { QuotationArchive } from '../types'

const props = defineProps<{
  quoteId: string
  versionNo?: number
  archive?: QuotationArchive
  verifyCurrent?: boolean
  allowRecovery?: boolean
  manualPdfId?: string
  compact?: boolean
}>()
const emit = defineEmits<{
  checked: [quoteId: string, result: QuotationArchiveCheck]
  settled: [quoteId: string]
}>()
const { t } = useQuotationI18n()
const updatedArchive = ref<QuotationArchive>()
const busy = ref(false)
const error = ref('')
const openingPdf = ref(false)
const completedWhileOpen = ref<string>()
let recovery: AbortController | undefined
onBeforeUnmount(() => recovery?.abort())

watch(() => props.archive, (archive) => {
  const local = updatedArchive.value
  if (!busy.value && (
    archive?.jobId !== local?.jobId || archive?.status === local?.status
  )) updatedArchive.value = undefined
})
const currentArchive = computed(() => {
  const result = updatedArchive.value ?? props.archive
  return result?.versionNo === props.versionNo ? result : undefined
})
const recoveryAllowed = computed(() => {
  const status = currentArchive.value?.status
  return props.allowRecovery && props.versionNo
    && (!status || status === 'render_failed' || status === 'upload_failed')
})
const statusKey = computed(() => {
  const archive = currentArchive.value
  if (!archive) return 'quotation.common.feishuArchiveNotArchived'
  if (archive.status === 'completed') {
    return archive.remoteStatus
      ? `quotation.common.feishuArchiveRemote.${archive.remoteStatus}`
      : 'quotation.common.feishuArchivePendingVerification'
  }
  if (archive.status === 'upload_failed'
    && archive.errorCode === 'archive_upload_unconfirmed') {
    return 'quotation.common.feishuArchiveUnconfirmed'
  }
  return `quotation.common.exportStatuses.${archive.status}`
})

const recoveryKey = computed(() => currentArchive.value?.status === 'upload_failed'
  ? 'quotation.pages.list.retryUpload' : 'quotation.common.feishuArchiveRecover')

const compactState = computed(() => {
  const archive = currentArchive.value
  if (!archive) return busy.value ? 'working' : 'notArchived'
  if (archive.status === 'completed') {
    if (archive.remoteStatus === 'present') return 'archived'
    if (archive.remoteStatus === 'missing') return 'missing'
    return 'unverified'
  }
  if (archive.status === 'upload_failed'
    && archive.errorCode === 'archive_upload_unconfirmed') return 'unverified'
  if (archive.status === 'render_failed' || archive.status === 'upload_failed') {
    return 'failed'
  }
  return archive.status === 'queued' || archive.status === 'upload_queued'
    ? 'queued' : 'working'
})
const compactColor = computed(() => {
  switch (compactState.value) {
    case 'archived': return 'bg-emerald-50 text-emerald-700 ring-emerald-200'
    case 'failed':
    case 'missing': return 'bg-rose-50 text-rose-700 ring-rose-200'
    case 'queued':
    case 'working': return 'bg-blue-50 text-blue-700 ring-blue-200'
    default: return 'bg-slate-50 text-slate-600 ring-slate-200'
  }
})
const compactTitle = computed(() => [
  t(statusKey.value),
  recoveryAllowed.value ? t(recoveryKey.value) : '',
  currentArchive.value?.errorMessage,
].filter(Boolean).join(' · '))

watch([
  () => props.verifyCurrent || (
    completedWhileOpen.value !== undefined
    && completedWhileOpen.value === currentArchive.value?.jobId
  ),
  () => props.quoteId,
  () => props.versionNo,
  () => currentArchive.value?.jobId,
  () => currentArchive.value?.status,
], async ([verify, quoteId, versionNo, jobId, status], _, onCleanup) => {
  if (!verify || !jobId || !versionNo || status !== 'completed') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  let result: QuotationArchiveCheck
  try {
    result = await checkQuotationArchive(quoteId, controller.signal, versionNo)
  } catch {
    result = { job_id: jobId, version_no: versionNo, remote_status: 'unknown' }
  }
  const current = currentArchive.value
  if (controller.signal.aborted || current?.jobId !== result.job_id
    || result.version_no !== props.versionNo || props.quoteId !== quoteId
    || !result.remote_status) return
  updatedArchive.value = { ...current, remoteStatus: result.remote_status }
  emit('checked', quoteId, result)
}, { immediate: true })

const inProgress = new Set([
  'queued', 'rendering_excel', 'converting_pdf', 'rendered',
  'upload_queued', 'uploading',
])

function showProgress(job: QuotationExportJob, quoteId: string, versionNo: number) {
  if (job.quotation_id !== quoteId || job.quotation_version !== versionNo
    || props.quoteId !== quoteId || props.versionNo !== versionNo) return
  if (job.status === 'completed') completedWhileOpen.value = job.job_id
  updatedArchive.value = {
    jobId: job.job_id,
    versionNo,
    status: job.status,
    documentId: job.status === 'completed'
      ? job.assets.find((asset) => asset.format === 'pdf')?.id : undefined,
    errorCode: job.error_code,
    errorMessage: job.error_message,
  }
}

watch([
  () => props.quoteId,
  () => props.versionNo,
  () => props.archive?.jobId,
  () => props.archive?.status,
  busy,
], async ([quoteId, versionNo, jobId, status, recovering], _, onCleanup) => {
  if (!versionNo || !jobId || !status || recovering || !inProgress.has(status)) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    await waitForQuotationExport(jobId, {
      pollMs: 3000,
      retryTransient: true,
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(600_000)]),
      onProgress: (job) => {
        if (!controller.signal.aborted && job.job_id === jobId) {
          showProgress(job, quoteId, versionNo)
        }
      },
    })
    if (!controller.signal.aborted) emit('settled', quoteId)
  } catch {
    // A poll timeout or network failure does not mean the upload failed.
  }
}, { immediate: true })

async function openManualPdf() {
  if (!props.manualPdfId || openingPdf.value) return
  const popup = window.open('', '_blank')
  if (!popup) return
  popup.opener = null
  openingPdf.value = true
  error.value = ''
  try {
    const file = await checkFeishuFileAccess(props.manualPdfId)
    const url = file.direct_access_allowed ? file.url : file.content_url
    if (!file.exists || !url) throw new Error(t('quotation.pages.list.toastFeishuOpenFailed'))
    popup.location.replace(url)
  } catch (cause) {
    popup.close()
    error.value = cause instanceof Error
      ? cause.message : t('quotation.pages.list.toastFeishuOpenFailed')
  } finally {
    openingPdf.value = false
  }
}

async function recover() {
  const { quoteId, versionNo } = props
  if (!versionNo || !recoveryAllowed.value || busy.value) return
  const controller = new AbortController()
  recovery = controller
  busy.value = true
  error.value = ''
  try {
    const existing = currentArchive.value
    const created = existing?.status === 'upload_failed'
      ? await retryQuotationUpload(existing.jobId, controller.signal)
      : await archiveQuotationVersion(quoteId, versionNo, controller.signal)
    updatedArchive.value = {
      jobId: created.job_id, versionNo, status: created.status,
    }
    await waitForQuotationExport(created.job_id, {
      signal: controller.signal,
      onProgress: (job) => {
        if (!controller.signal.aborted) showProgress(job, quoteId, versionNo)
      },
    })
  } catch (cause) {
    if (!controller.signal.aborted) {
      error.value = cause instanceof Error
        ? cause.message
        : t('quotation.pages.list.toastUploadFailed')
    }
  } finally {
    busy.value = false
    if (!controller.signal.aborted) emit('settled', quoteId)
  }
}
</script>

<template>
  <div class="flex flex-wrap items-center gap-x-2 text-xs text-dm-text-secondary">
    <component
      :is="recoveryAllowed ? 'button' : 'span'"
      v-if="compact"
      :type="recoveryAllowed ? 'button' : undefined"
      :disabled="recoveryAllowed ? busy : undefined"
      :role="recoveryAllowed ? undefined : 'status'"
      :aria-label="compactTitle"
      :title="compactTitle"
      class="inline-flex max-w-full items-center gap-1 rounded-md px-2 py-0.5 font-medium ring-1 ring-inset"
      :class="[compactColor, recoveryAllowed
        ? 'cursor-pointer hover:underline disabled:cursor-wait disabled:opacity-50' : '']"
      @click.stop="recoveryAllowed && void recover()"
    >
      <span aria-hidden="true" class="size-1.5 shrink-0 rounded-full bg-current" />
      {{ t(`quotation.common.archiveCompact.${compactState}`) }}
    </component>
    <span v-else :title="currentArchive?.errorMessage || undefined" role="status">
      {{ t(statusKey) }}
    </span>
    <button
      v-if="!compact && recoveryAllowed"
      type="button"
      class="cursor-pointer font-medium text-dm-primary hover:underline disabled:cursor-wait disabled:opacity-50"
      :disabled="busy"
      @click.stop="void recover()"
    >
      {{ t(recoveryKey) }}
    </button>
    <button
      v-if="manualPdfId"
      type="button"
      class="cursor-pointer font-medium text-dm-primary hover:underline"
      :disabled="openingPdf"
      @click.stop="void openManualPdf()"
    >
      {{ t('quotation.actions.openFeishuPdf') }}
    </button>
    <p v-if="error" role="alert" class="basis-full [overflow-wrap:anywhere] text-rose-700">{{ error }}</p>
  </div>
</template>
