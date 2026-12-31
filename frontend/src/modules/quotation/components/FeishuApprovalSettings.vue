<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { configuredBinding } from '../utils/approval'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import {
  approvalError,
  changeApprovalSettings,
  getApprovalSettings,
  type ApprovalIssue,
  type ApprovalSettings,
  type PreviewControl
} from '../api/approval'

const { t, locale } = useQuotationI18n()
const config = ref<ApprovalSettings>()
const proposal = ref<ApprovalSettings>()
const connection = ref('')
const code = ref('')
const currency = ref('USD')
const changes = ref<Record<string, string>>({})
const search = ref('')
const filter = ref('all')
const busy = ref(false)
const message = ref('')
const problem = ref<ApprovalIssue>()
const target = computed(() => code.value.trim())
watch(
  [target, connection],
  () => {
    proposal.value = undefined
    problem.value = undefined
    message.value = ''
    changes.value = {}
    filter.value = 'all'
    search.value = ''
  },
  { flush: 'sync' }
)
const bindingMatches = computed(
  () =>
    proposal.value?.scope?.connection_id === connection.value &&
    proposal.value.scope.approval_code === target.value
)
const issues = computed(
  () =>
    problem.value?.issues ||
    proposal.value?.issues ||
    config.value?.sync_issues ||
    []
)
const fields = computed(() => proposal.value?.definition?.fields || [])
const matches = computed(
  () => new Map(proposal.value?.mapping?.map((row) => [row.path, row]))
)
const registry = computed(
  () => new Map(proposal.value?.registry?.map((row) => [row.key, row]))
)
const problems = computed(
  () => new Set(issues.value.map((issue) => issue.path))
)
const visible = computed(() =>
  fields.value.filter((row) => {
    const match = matches.value.get(row.path)
    if (!match) return false
    if (filter.value === 'changed') return match.changed
    if (filter.value === 'issues')
      return (
        problems.value.has(row.path) ||
        ['conflict', 'unmatched', 'suggested'].includes(match.source)
      )
    return true
  })
)
const counts = computed(() =>
  (proposal.value?.mapping || []).reduce<Record<string, number>>(
    (result, row) => {
      const selected = changes.value[row.path]
      const state =
        selected === ''
          ? 'ignored'
          : selected || row.business_key
            ? 'matched'
            : row.source === 'suggested'
              ? 'suggested'
              : row.source
      result[state] = (result[state] || 0) + 1
      return result
    },
    {}
  )
)

function label(key: string) {
  const field = registry.value.get(key)
  return field ? (locale.value.startsWith('zh') ? field.zh : field.en) : key
}
function choices(path: string) {
  const match = matches.value.get(path)
  const query = search.value.trim().toLowerCase()
  return (match?.choices || []).filter((key) => {
    const field = registry.value.get(key)
    return (
      !query ||
      selected(path) === key ||
      `${field?.zh} ${field?.en} ${key}`.toLowerCase().includes(query)
    )
  })
}
function selected(path: string) {
  return changes.value[path] ?? matches.value.get(path)?.business_key ?? ''
}
function previewLabel(value: PreviewControl) {
  const range = value.value
  if (typeof range === 'object' && !Array.isArray(range)) {
    return [range.start, range.end].map((date) => date.slice(0, 10)).join(' – ')
  }
  const row = fields.value.find((field) => field.id === value.id)
  const key = row && selected(row.path)
  const option = row?.constraints?.option
  if (Array.isArray(option)) {
    const label = option.find((entry) => entry.value === value.value)?.text
    if (label) return label
  }
  const suffix =
    key &&
    registry.value.get(key)?.kind === 'percent' &&
    value.type === 'number'
      ? '%'
      : ''
  return `${value.value}${suffix}${value.currency ? ` ${value.currency}` : ''}`
}
function issueText(issue: ApprovalIssue) {
  const details = [
    issue.field,
    issue.business && label(issue.business),
    issue.provider_code
  ].filter(Boolean)
  return `${t(`quotation.approval.issues.${issue.code}`)}${details.length ? ` · ${details.join(' / ')}` : ''}`
}
function update(path: string, event: Event) {
  changes.value[path] = (event.target as HTMLSelectElement).value
  if (proposal.value) proposal.value.preview = []
}

async function run(action: string) {
  busy.value = true
  problem.value = undefined
  message.value = ''
  try {
    const payload = ['discover', 'preview', 'draft', 'activate'].includes(
      action
    )
      ? {
          connection_id: connection.value,
          approval_code: target.value,
          ...(action === 'discover'
            ? {}
            : {
                revision: config.value?.revision,
                fingerprint: proposal.value?.fingerprint,
                selections: Object.entries(changes.value).map(
                  ([path, business_key]) => ({ path, business_key })
                ),
                currency: currency.value
              })
        }
      : { revision: config.value?.revision }
    const response = await changeApprovalSettings({ ...payload, action })
    config.value = { ...response, connections: config.value?.connections }
    if (response.mapping) proposal.value = response
    if (action === 'discover') changes.value = {}
    if (action === 'sync') {
      proposal.value = undefined
      message.value = t('quotation.approval.synced')
    }
    if (action === 'activate') message.value = t('quotation.approval.activated')
    if (action === 'draft') message.value = t('quotation.approval.draftSaved')
    if (action === 'subscribe' || response.subscribed === true)
      message.value = t('quotation.approval.subscribed')
    if (response.subscribed === false)
      message.value += ` ${t('quotation.approval.pollingOnly')}`
    if (action === 'disable') message.value = t('quotation.approval.disabled')
  } catch (error) {
    problem.value = approvalError(error)
    if (['sync', 'activate', 'discover'].includes(action) && config.value) {
      const updated = await getApprovalSettings().catch(() => undefined)
      if (updated && updated.revision === config.value.revision)
        config.value = updated
    }
  } finally {
    busy.value = false
  }
}
async function load() {
  try {
    config.value = await getApprovalSettings()
    const binding = configuredBinding(config.value)
    connection.value =
      binding?.connection_id || config.value.connections?.[0]?.id || ''
    code.value = binding?.approval_code || ''
    if (binding) await run('discover')
  } catch (error) {
    problem.value = approvalError(error)
  }
}
onMounted(load)
</script>

<template>
  <section class="mx-auto max-w-6xl space-y-4" :aria-busy="busy">
    <header class="dm-card space-y-3 p-5">
      <h1 class="text-xl font-semibold text-dm-text">
        {{ t('quotation.approval.settings') }}
      </h1>
      <p class="text-sm text-dm-text-secondary">
        {{
          t(
            config?.inspection_only
              ? 'quotation.approval.inspectHint'
              : 'quotation.approval.intro'
          )
        }}
      </p>
      <div v-if="config" class="flex flex-wrap gap-4 text-sm">
        <span class="font-semibold">{{
          config.enabled
            ? t('quotation.approval.enabled')
            : t('quotation.approval.disabled')
        }}</span>
        <span v-if="config.active"
          >{{ config.active.name }} ·
          {{
            t('quotation.approval.mappingVersion', {
              version: config.active.version
            })
          }}</span
        >
        <span v-if="config.last_sync_at"
          >{{ t('quotation.approval.lastSync') }}
          {{ new Date(config.last_sync_at).toLocaleString() }}</span
        >
      </div>
      <div class="flex flex-wrap items-end gap-3">
        <template
          v-if="config && !config.inspection_only && !configuredBinding(config)"
        >
          <label class="min-w-56 text-sm"
            >{{ t('quotation.approval.app') }}
            <select
              v-model="connection"
              class="dm-input mt-1 block w-full rounded border p-2"
              :disabled="busy"
            >
              <option value="">{{ t('quotation.approval.select') }}</option>
              <option
                v-for="app in config?.connections"
                :key="app.id"
                :value="app.id"
              >
                {{ app.display_name }} · {{ app.external_tenant_id }}
              </option>
            </select>
          </label>
          <label class="min-w-64 flex-1 text-sm"
            >Approval Code
            <input
              v-model="code"
              class="dm-input mt-1 block w-full rounded border p-2"
              autocomplete="off"
              :disabled="busy"
            />
          </label>
        </template>
        <button
          v-if="config && (!config.inspection_only || target)"
          type="button"
          class="dm-btn-primary rounded px-3 py-2 text-sm"
          :disabled="busy || !connection || !target"
          @click="run('discover')"
        >
          {{ t('quotation.approval.discover') }}
        </button>
        <button
          v-if="config?.enabled && !config.inspection_only"
          type="button"
          class="dm-btn-default rounded px-3 py-2 text-sm"
          :disabled="busy"
          @click="run('sync')"
        >
          {{ t('quotation.approval.sync') }}
        </button>
        <button
          v-if="config?.enabled && !config.inspection_only"
          type="button"
          class="dm-btn-default rounded px-3 py-2 text-sm"
          :disabled="busy"
          @click="run('disable')"
        >
          {{ t('quotation.approval.disable') }}
        </button>
        <button
          v-if="config?.active && !config.inspection_only"
          type="button"
          class="dm-btn-default rounded px-3 py-2 text-sm"
          :disabled="busy"
          @click="run('subscribe')"
        >
          {{ t('quotation.approval.subscribe') }}
        </button>
      </div>
      <p v-if="busy" role="status" class="text-sm">
        {{ t('quotation.approval.loading') }}
      </p>
      <p v-if="message" role="status" class="text-sm text-emerald-700">
        {{ message }}
      </p>
      <p v-if="problem" role="alert" class="text-sm text-rose-700">
        {{ issueText(problem) }}
        <button
          v-if="problem.code === 'stale_configuration'"
          type="button"
          class="underline"
          @click="load"
        >
          {{ t('quotation.approval.reload') }}
        </button>
      </p>
      <ul
        v-if="issues.length"
        class="space-y-1 rounded bg-amber-50 p-3 text-sm text-amber-900"
      >
        <li v-for="(issue, index) in issues" :key="index">
          {{ issueText(issue) }}
        </li>
      </ul>
    </header>

    <div
      v-if="proposal?.definition && bindingMatches"
      class="dm-card space-y-4 p-5"
    >
      <h2 class="font-semibold text-dm-text">
        {{ proposal.definition.name }} ·
        {{ t('quotation.approval.fieldMapping') }}
      </h2>
      <details
        v-if="proposal.changes?.length"
        class="space-y-2 rounded bg-slate-50 p-3 text-sm"
      >
        <summary>{{ t('quotation.approval.changeSummary') }}</summary>
        <ul>
          <li v-for="(change, i) in proposal.changes" :key="i">
            {{ t(`quotation.approval.changes.${change.kind}`) }} ·
            {{ change.before }}
            {{ change.before && change.after ? ' → ' : '' }} {{ change.after }}
          </li>
        </ul>
      </details>
      <div class="flex flex-wrap items-center gap-3 text-sm">
        <span
          v-for="(count, state) in counts"
          :key="state"
          class="rounded bg-slate-100 px-2 py-1"
          >{{ t(`quotation.approval.matches.${state}`) }} {{ count }}</span
        >
      </div>
      <div class="flex flex-wrap items-center gap-3 text-sm">
        <input
          v-model="search"
          :aria-label="t('quotation.approval.search')"
          :placeholder="t('quotation.approval.search')"
          class="dm-input rounded border p-2"
        />
        <select
          v-model="filter"
          :aria-label="t('quotation.approval.filter')"
          class="dm-input rounded border p-2"
        >
          <option value="all">{{ t('quotation.approval.all') }}</option>
          <option value="issues">
            {{ t('quotation.approval.exceptions') }}
          </option>
          <option value="changed">{{ t('quotation.approval.changed') }}</option>
        </select>
      </div>
      <div class="overflow-auto">
        <table class="w-full text-left text-sm">
          <thead class="bg-slate-50">
            <tr>
              <th class="p-3">{{ t('quotation.approval.feishuField') }}</th>
              <th class="p-3">{{ t('quotation.approval.quoteField') }}</th>
              <th class="p-3">{{ t('quotation.approval.matchState') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in visible"
              :key="row.path"
              class="border-b border-dm-border-light"
              :class="problems.has(row.path) ? 'bg-amber-50' : ''"
            >
              <td
                class="p-3"
                :style="{ paddingLeft: `${12 + row.depth * 24}px` }"
              >
                {{ row.name }}
                <span v-if="row.required" class="text-rose-600">*</span>
                <details class="text-xs text-dm-text-tertiary">
                  <summary>{{ t('quotation.approval.advanced') }}</summary>
                  {{ row.type }} · {{ row.id }}
                  {{ row.custom ? `· ${row.custom}` : '' }}
                </details>
              </td>
              <td class="p-3">
                <select
                  v-if="matches.get(row.path)?.choices.length"
                  :aria-label="row.name"
                  class="dm-input rounded border p-2"
                  :value="selected(row.path)"
                  :disabled="busy"
                  @change="update(row.path, $event)"
                >
                  <option value="">
                    {{
                      t(
                        row.required
                          ? 'quotation.approval.select'
                          : 'quotation.approval.ignore'
                      )
                    }}
                  </option>
                  <option
                    v-for="key in choices(row.path)"
                    :key="key"
                    :value="key"
                  >
                    {{ label(key) }}
                  </option>
                </select>
                <span v-else>—</span>
                <p
                  v-if="
                    !selected(row.path) &&
                    matches.get(row.path)?.suggestions.length
                  "
                  class="mt-1 text-xs text-amber-800"
                >
                  {{ t('quotation.approval.suggestion') }}
                  {{
                    matches.get(row.path)?.suggestions.map(label).join(' / ')
                  }}
                </p>
              </td>
              <td class="p-3">
                {{
                  t(
                    `quotation.approval.matches.${row.path in changes ? (changes[row.path] ? 'manual' : 'ignored') : matches.get(row.path)?.source}`
                  )
                }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="flex flex-wrap items-center gap-3 text-sm">
        <button
          v-if="!config?.inspection_only"
          type="button"
          class="dm-btn-default rounded px-3 py-2"
          :disabled="busy"
          @click="run('draft')"
        >
          {{ t('quotation.approval.saveDraft') }}
        </button>
        <label
          >{{ t('quotation.approval.previewCurrency') }}
          <input
            v-model="currency"
            maxlength="3"
            class="dm-input w-16 rounded border p-2 uppercase"
        /></label>
        <button
          type="button"
          class="dm-btn-default rounded px-3 py-2"
          :disabled="busy"
          @click="run('preview')"
        >
          {{ t('quotation.approval.preview') }}
        </button>
        <button
          v-if="!config?.inspection_only"
          type="button"
          class="dm-btn-primary rounded px-3 py-2"
          :disabled="busy"
          @click="run('activate')"
        >
          {{ t('quotation.approval.activate') }}
        </button>
      </div>
      <div
        v-if="proposal.preview?.length"
        class="space-y-2 rounded bg-slate-50 p-4 text-sm"
        data-approval-preview
      >
        <h3 class="font-semibold">{{ t('quotation.approval.sampleOnly') }}</h3>
        <div v-for="value in proposal.preview" :key="value.id">
          <span class="font-medium"
            >{{ fields.find((row) => row.id === value.id)?.name }}:
          </span>
          <ol
            v-if="value.type === 'fieldList' && Array.isArray(value.value)"
            class="list-decimal space-y-1 pl-5"
          >
            <li v-for="(line, i) in value.value" :key="i">
              <span v-for="cell in line" :key="cell.id" class="mr-3"
                >{{ fields.find((row) => row.id === cell.id)?.name }}:
                {{ previewLabel(cell) }}</span
              >
            </li>
          </ol>
          <span v-else class="whitespace-pre-wrap">{{
            value.open_ids
              ? t('quotation.approval.samplePerson')
              : previewLabel(value)
          }}</span>
        </div>
        <details>
          <summary>{{ t('quotation.approval.advanced') }}</summary>
          <pre class="overflow-auto">{{
            JSON.stringify(proposal.preview, null, 2)
          }}</pre>
        </details>
      </div>
    </div>
  </section>
</template>
