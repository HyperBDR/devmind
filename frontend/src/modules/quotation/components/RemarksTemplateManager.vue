<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'
import { Pencil, Plus, Search, X } from 'lucide-vue-next'
import {
  createRemarksTemplate,
  getRemarksTemplates,
  updateRemarksTemplate,
  type RemarksTemplate,
  type RemarksTemplateFields
} from '../api/remarksTemplates'
import { useQuotationI18n } from '../composables/useQuotationI18n'

const emit = defineEmits<{ count: [value: number] }>()
const { t } = useQuotationI18n()
const key = 'quotation.pages.remarksTemplates.'
const rows = ref<RemarksTemplate[]>([])
const query = ref('')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const editorError = ref('')
const editing = ref<RemarksTemplate | null>(null)
const draft = ref<RemarksTemplateFields | null>(null)

const visibleRows = computed(() => {
  const search = query.value.trim().toLowerCase()
  return rows.value.filter(
    (item) =>
      item.name.toLowerCase().includes(search) ||
      item.body.toLowerCase().includes(search)
  )
})
const validDraft = computed(
  () => !!draft.value?.name.trim() && !!draft.value?.body.trim()
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = await getRemarksTemplates(true)
    emit('count', rows.value.length)
  } catch {
    error.value = 'loadFailed'
  } finally {
    loading.value = false
  }
}

function open(item?: RemarksTemplate) {
  editing.value = item ?? null
  editorError.value = ''
  draft.value = item
    ? {
        name: item.name,
        body: item.body,
        enabled: item.enabled,
        is_default: item.is_default
      }
    : { name: '', body: '', enabled: true, is_default: false }
}

function close() {
  if (!busy.value) draft.value = null
}

async function save() {
  if (!draft.value || !validDraft.value || busy.value) return
  busy.value = true
  editorError.value = ''
  try {
    const fields = { ...draft.value, name: draft.value.name.trim() }
    if (editing.value) {
      await updateRemarksTemplate(editing.value.id, fields)
    } else {
      await createRemarksTemplate(fields)
    }
    draft.value = null
    await load()
  } catch {
    editorError.value = 'saveFailed'
  } finally {
    busy.value = false
  }
}

async function update(
  item: RemarksTemplate,
  fields: Partial<RemarksTemplateFields>
) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await updateRemarksTemplate(item.id, fields)
    await load()
  } catch {
    error.value = 'saveFailed'
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>

<template>
  <div class="remarks-manager">
    <div
      data-testid="remarks-template-header"
      class="remarks-header border-b border-dm-border-light px-5 py-4"
    >
      <div class="min-w-0">
        <h3 class="text-base font-bold text-dm-text">{{ t(key + 'title') }}</h3>
        <p class="remarks-description mt-1 text-sm text-dm-text-tertiary">
          {{ t(key + 'description') }}
        </p>
      </div>
      <div class="remarks-toolbar">
        <label class="relative block min-w-0">
          <Search
            class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-dm-text-tertiary"
          />
          <input
            v-model="query"
            :aria-label="t(key + 'search')"
            :placeholder="t(key + 'search')"
            class="h-9 w-full rounded-lg border border-dm-border bg-white pl-9 pr-3 text-sm text-dm-text outline-none focus:border-dm-primary"
          />
        </label>
        <button
          type="button"
          data-testid="remarks-template-new"
          class="dm-btn-primary h-9 justify-center whitespace-nowrap px-3 text-sm font-semibold"
          :disabled="busy || loading"
          @click="open()"
        >
          <Plus class="h-4 w-4" />{{ t(key + 'new') }}
        </button>
      </div>
    </div>
    <div
      v-if="error"
      role="alert"
      class="flex items-center gap-3 border-b border-rose-100 bg-rose-50 px-5 py-3 text-sm text-rose-700"
    >
      {{ t(key + error) }}
      <button
        type="button"
        class="font-semibold underline"
        :disabled="busy"
        @click="load"
      >
        {{ t(key + 'retry') }}
      </button>
    </div>
    <div
      v-if="loading"
      class="px-5 py-6 text-sm text-dm-text-tertiary"
      role="status"
    >
      {{ t(key + 'loading') }}
    </div>
    <div v-else class="overflow-x-auto">
      <table
        class="w-full min-w-[640px] table-fixed text-left text-sm"
        data-testid="remarks-template-table"
      >
        <colgroup>
          <col class="w-[22%]" />
          <col />
          <col class="w-[100px]" />
          <col class="w-[260px]" />
        </colgroup>
        <thead>
          <tr
            class="border-b border-dm-border-light bg-[#fafafa] text-xs font-semibold text-dm-text-tertiary"
          >
            <th class="px-5 py-3">{{ t(key + 'name') }}</th>
            <th class="px-4 py-3">{{ t(key + 'contentPreview') }}</th>
            <th class="whitespace-nowrap px-4 py-3">{{ t(key + 'status') }}</th>
            <th class="whitespace-nowrap px-4 py-3 text-right">
              {{ t(key + 'actions') }}
            </th>
          </tr>
        </thead>
        <tbody class="divide-y divide-dm-border-light">
          <tr
            v-for="item in visibleRows"
            :key="item.id"
            class="hover:bg-slate-50"
          >
            <td class="px-5 py-4">
              <p
                class="truncate font-semibold leading-5 text-dm-text"
                :title="item.name"
              >
                {{ item.name }}
              </p>
              <span
                v-if="item.is_default"
                class="mt-1 inline-block w-20 whitespace-nowrap rounded-md bg-blue-50 px-2 py-0.5 text-center text-xs leading-4 text-blue-700"
                >{{ t(key + 'default') }}</span
              >
            </td>
            <td class="px-4 py-4 text-dm-text-tertiary">
              <div class="line-clamp-2 min-h-10 break-words leading-5">
                {{ item.body }}
              </div>
            </td>
            <td class="px-4 py-4">
              <span
                class="inline-block w-[68px] whitespace-nowrap rounded-md px-2 py-1 text-center text-xs leading-4"
                :class="
                  item.enabled
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-slate-100 text-slate-500'
                "
                >{{ t(key + (item.enabled ? 'enabled' : 'disabled')) }}</span
              >
            </td>
            <td class="whitespace-nowrap px-4 py-4 text-right">
              <div class="flex justify-end gap-2">
                <button
                  type="button"
                  class="inline-flex w-14 items-center justify-center gap-1 text-dm-primary hover:underline disabled:opacity-50"
                  :disabled="busy"
                  @click="open(item)"
                >
                  <Pencil class="h-3.5 w-3.5" />{{ t(key + 'edit') }}
                </button>
                <button
                  v-if="!item.is_default && item.enabled"
                  type="button"
                  class="w-[88px] text-center text-dm-text-tertiary hover:text-dm-text disabled:opacity-50"
                  :disabled="busy"
                  @click="update(item, { is_default: true })"
                >
                  {{ t(key + 'setDefault') }}
                </button>
                <button
                  v-if="!item.is_default"
                  type="button"
                  class="w-14 text-center text-dm-text-tertiary hover:text-dm-text disabled:opacity-50"
                  :disabled="busy"
                  @click="update(item, { enabled: !item.enabled })"
                >
                  {{ t(key + (item.enabled ? 'disable' : 'enable')) }}
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="!visibleRows.length">
            <td colspan="4" class="px-5 py-8 text-center text-dm-text-tertiary">
              {{ t(key + 'empty') }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p
      class="border-t border-dm-border-light px-5 py-3 text-xs text-dm-text-tertiary"
    >
      {{ t(key + 'historyHint') }}
    </p>
  </div>
  <Dialog v-if="draft" :open="true" class="fixed inset-0 z-50" @close="close">
    <div class="fixed inset-0 dm-modal-overlay" aria-hidden="true" />
    <div class="fixed inset-0 overflow-y-auto p-4">
      <div class="flex min-h-full items-center justify-center">
        <DialogPanel
          data-testid="remarks-edit-modal"
          class="w-full max-w-2xl overflow-hidden rounded-xl border border-dm-border-light bg-white shadow-xl"
        >
          <header
            class="flex items-center justify-between border-b border-dm-border-light px-6 py-4"
          >
            <div>
              <DialogTitle class="text-lg font-semibold text-dm-text">{{
                t(key + (editing ? 'editTitle' : 'newTitle'))
              }}</DialogTitle>
              <p class="mt-1 text-sm text-dm-text-tertiary">
                {{ t(key + 'languageHint') }}
              </p>
            </div>
            <button
              type="button"
              class="rounded p-1 text-dm-text-tertiary hover:bg-slate-100"
              :aria-label="t(key + 'cancel')"
              :disabled="busy"
              @click="close"
            >
              <X class="h-5 w-5" />
            </button>
          </header>
          <form class="space-y-4 px-6 py-5 text-sm" @submit.prevent="save">
            <label class="block font-medium text-dm-text">
              {{ t(key + 'name') }} <span class="text-red-500">*</span>
              <input
                v-model="draft.name"
                maxlength="120"
                required
                class="mt-2 h-10 w-full rounded-lg border border-dm-border px-3 font-normal outline-none focus:border-dm-primary"
              />
            </label>
            <label class="block font-medium text-dm-text">
              {{ t(key + 'body') }} <span class="text-red-500">*</span>
              <textarea
                v-model="draft.body"
                maxlength="20000"
                rows="8"
                required
                class="mt-2 w-full resize-y rounded-lg border border-dm-border p-3 font-normal leading-relaxed outline-none focus:border-dm-primary"
              />
            </label>
            <div class="flex flex-wrap items-center gap-6">
              <label class="flex items-center gap-2">
                <input
                  v-model="draft.enabled"
                  type="checkbox"
                  :disabled="draft.is_default"
                  class="!h-4 !w-4 !appearance-auto accent-blue-600"
                />
                {{ t(key + 'enableTemplate') }}
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="draft.is_default"
                  type="checkbox"
                  :disabled="!!editing?.is_default || !draft.enabled"
                  class="!h-4 !w-4 !appearance-auto accent-blue-600"
                />
                {{ t(key + 'setDefault') }}
              </label>
            </div>
            <p v-if="editing?.is_default" class="text-xs text-dm-text-tertiary">
              {{ t(key + 'defaultHint') }}
            </p>
            <p class="rounded-lg bg-blue-50 px-3 py-2 text-xs text-blue-700">
              {{ t(key + 'applyHint') }}
            </p>
            <p v-if="editorError" role="alert" class="text-sm text-rose-600">
              {{ t(key + editorError) }}
            </p>
            <footer class="flex justify-end gap-2 pt-2">
              <button
                type="button"
                class="rounded-md border border-dm-border px-4 py-2"
                :disabled="busy"
                @click="close"
              >
                {{ t(key + 'cancel') }}
              </button>
              <button
                type="submit"
                class="dm-btn-primary px-5 py-2 disabled:opacity-50"
                :disabled="busy || !validDraft"
              >
                {{ t(key + 'save') }}
              </button>
            </footer>
          </form>
        </DialogPanel>
      </div>
    </div>
  </Dialog>
</template>

<style scoped>
.remarks-manager {
  container-type: inline-size;
}

.remarks-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: center;
  gap: 12px;
}

.remarks-description {
  min-height: 40px;
  line-height: 20px;
}

.remarks-toolbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 148px;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 348px;
}

@container (min-width: 720px) {
  .remarks-header {
    grid-template-columns: minmax(0, 1fr) 348px;
  }

  .remarks-description {
    min-height: 20px;
  }
}
</style>
