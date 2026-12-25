<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import {
  Copy,
  Eye,
  FileText,
  KeyRound,
  LockKeyhole,
  Pencil,
  Plus,
  Receipt,
  Search,
  ShieldCheck,
  Trash2,
  Users,
  X
} from 'lucide-vue-next'
import { useUserStore } from '@/store/user'
import { apiRequest } from '../api/client'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import { createMcpRobotCredential } from '../api/mcpRobots'
import FormSelect from './FormSelect.vue'

const { locale, t: translate } = useQuotationI18n()
const t = (key, params) =>
  translate('quotation.permissionCenter.' + key, params)
const store = useUserStore()
const users = ref([])
const auth = ref({ plans: [], groups: [], members: {}, default_plan: null })
const tabs = ref('members')
const busy = ref(false)
const failure = ref('')
const msg = ref('')
const savedMemberName = ref('')
const authorizationReady = ref(false)
const err = ref('')
const edit = ref(null)
const ruleEditor = ref(null)
const preview = ref(null)
const targetSearch = ref('')
const token = ref(null)
const copyState = ref('')
const tokenField = ref(null)
const search = ref('')
const filter = ref('')
const module = ref('')
const currentPage = ref(1)
const pageSize = ref('10')
const kind = ['quote', 'invoice']
const codes = ['USD', 'MYR', 'HKD', 'CNY', 'EUR']
const roles = ['No access', 'Viewer', 'User', 'Admin']
const scope = ['Existing access', 'Own only', 'All records']
const names = computed(() => [t('quote'), t('invoice')])
const roleKeys = {
  'No access': 'noAccess',
  Viewer: 'viewer',
  User: 'user',
  Admin: 'admin',
  'Own only': 'ownOnly',
  'Existing access': 'existingAccess',
  'All records': 'allRecords'
}
const tr = (value) => (roleKeys[value] ? t(roleKeys[value]) : value)
const visibleScope = (value) =>
  tr(value === 'Existing access' ? 'Own only' : value)
const color = (r) =>
  ({ Viewer: 'blue', User: 'green', Admin: 'purple' })[r] || 'gray'
const person = (name) =>
  (name || '?')
    .split(' ')
    .filter(Boolean)
    .map((w) => w[0])
    .join('')
    .slice(0, 2)
const email = (u) => u.email
const tokenExpiry = computed(() => {
  if (!token.value?.expires) return '—'
  const date = new Date(token.value.expires)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat(locale.value, {
    dateStyle: 'medium',
    timeStyle: 'short'
  }).format(date)
})
const writes = (u) => ['Admin', 'User'].includes(u.quote)
const invoiceWriter = (u) => ['Admin', 'User'].includes(u.invoice)
const creditAllowed = (u) => u.credit_enabled
const selectable = (u) => writes(u) && u.eligible && store.user?.id !== u.id
const toRole = (r) =>
  r?.endsWith('_admin')
    ? 'Admin'
    : r?.endsWith('_viewer')
      ? 'Viewer'
      : r
        ? 'User'
        : 'No access'
const fromServer = (u) => ({
  ...u,
  quote: toRole(u.quote),
  invoice: toRole(u.invoice),
  quoteScope: !u.quote
    ? '—'
    : u.quote_all == null
      ? 'Existing access'
      : u.quote_all
        ? 'All records'
        : 'Own only',
  invoiceScope: !u.invoice
    ? '—'
    : u.invoice_all == null
      ? 'Existing access'
      : u.invoice_all
        ? 'All records'
        : 'Own only'
})
const roleKey = (r, prefix) =>
  r === 'No access' ? '' : prefix + '_' + r.toLowerCase()
const roleOptions = computed(() =>
  roles.map((value) => ({ value, label: tr(value) }))
)
const scopeOptions = computed(() =>
  scope.map((value) => ({ value, label: tr(value) }))
)
const roleFilterOptions = computed(() => [
  { value: '', label: t('allRoles') },
  ...roleOptions.value
])
const moduleOptions = computed(() => [
  { value: '', label: t('allModules') },
  ...kind.map((value, i) => ({ value, label: names.value[i] }))
])
const members = computed(() =>
  users.value.filter(
    (u) =>
      (u.name + ' ' + u.email)
        .toLowerCase()
        .includes(search.value.trim().toLowerCase()) &&
      kind.some(
        (k) =>
          (!module.value || module.value === k) &&
          (filter.value
            ? u[k] === filter.value
            : !module.value || u[k] !== 'No access')
      )
  )
)
const pageCount = computed(() =>
  Math.max(1, Math.ceil(members.value.length / Number(pageSize.value)))
)
const visibleMembers = computed(() =>
  members.value.slice(
    (currentPage.value - 1) * Number(pageSize.value),
    currentPage.value * Number(pageSize.value)
  )
)
watch(
  () => [search.value, filter.value, module.value, pageSize.value],
  () => {
    currentPage.value = 1
  }
)
watch(pageCount, () => {
  currentPage.value = Math.min(currentPage.value, pageCount.value)
})
function reset() {
  search.value = filter.value = module.value = ''
}
function errorKey(error) {
  const detail = (
    JSON.stringify(error?.data || '') +
    ' ' +
    (error?.message || '')
  ).toLowerCase()
  if (
    detail.includes('already exists') ||
    detail.includes('reserved rule name')
  )
    return 'duplicateRule'
  if (
    /refresh member permissions|authorization changed|preview expired|stale authorization/.test(
      detail
    )
  )
    return 'staleRule'
  if (
    /invalid or unavailable target|select an active authorization plan/.test(
      detail
    )
  )
    return 'unavailableTarget'
  if (
    /at least one limit|invalid currency|built-in rules|unlimited authorization/.test(
      detail
    )
  )
    return 'invalidRule'
  if (error?.status === 401) return 'sessionExpired'
  if (error?.status === 403) return 'forbidden'
  return 'requestFailed'
}
async function loadAuth() {
  auth.value = await apiRequest('/desk/authorizations')
  authorizationReady.value = true
}
async function reloadAfterSave() {
  authorizationReady.value = false
  try {
    await loadAuth()
  } catch {
    failure.value = 'savedRefreshFailed'
  }
}
onMounted(async () => {
  try {
    users.value = (await apiRequest('/desk/members')).map(fromServer)
    await loadAuth()
  } catch (e) {
    failure.value = errorKey(e)
  }
})
const effective = (u) =>
  auth.value.members[u.id] || {
    source: 'default',
    plans: [],
    conflict: false,
    group_names: []
  }
function bucket(e) {
  if (e.conflict) return 'legacy'
  const p = e.plans[0]
  if (!p) return 'always'
  if (p.unrestricted) return 'exempt'
  if (!Object.keys(p.limits || {}).length && p.discount == null) return 'always'
  return p.id ?? 'legacy'
}
function ruleName(e) {
  const key = bucket(e)
  if (key === 'always') return t('allQuotesRequireApproval')
  if (key === 'exempt') return t('noApprovalRequired')
  if (key === 'legacy') return t('existingAuthorization')
  return e.plans[0]?.name || t('allQuotesRequireApproval')
}
function formatLimit(amount) {
  const [whole, fractional] = String(amount).split('.')
  return (
    whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') +
    (fractional && fractional.replace(/0+$/, '')
      ? '.' + fractional.replace(/0+$/, '')
      : '')
  )
}
function triggerLabel(p) {
  if (!p) return t('everyQuote')
  if (p.unrestricted) return t('noApproval')
  const amount = Object.keys(p.limits || {}).length
  const discount = p.discount != null
  if (amount && discount)
    return p.trigger_mode === 'all'
      ? t('bothLimitsExceeded')
      : t('eitherLimitExceeded')
  if (amount) return t('amountExceeded')
  if (discount) return t('discountExceeded')
  return t('everyQuote')
}
function ruleSummary(e) {
  const details = e.plans.map((p) => {
    const limits = Object.entries(p.limits || {}).map(
      ([currency, amount]) => currency + ' ' + formatLimit(amount)
    )
    if (p.discount != null)
      limits.push(t('discountSummary', { value: formatLimit(p.discount) }))
    limits.push(triggerLabel(p))
    return limits.join(' · ')
  })
  return [ruleName(e), ...details].join(' · ')
}
const ruleMembers = (key) =>
  users.value.filter((u) => writes(u) && bucket(effective(u)) === key)
const displayedRules = computed(() => [
  {
    id: 'always',
    name: t('allQuotesRequireApproval'),
    plan: null
  },
  {
    id: 'exempt',
    name: t('noApprovalRequired'),
    plan: { unrestricted: true }
  },
  ...auth.value.plans
    .filter((p) => p.active && bucket({ plans: [p], conflict: false }) === p.id)
    .map((p) => ({ id: p.id, name: p.name, plan: p })),
  ...(ruleMembers('legacy').length
    ? [
        {
          id: 'legacy',
          name: t('existingAuthorization'),
          plan: null
        }
      ]
    : [])
])
const defaultWarning = computed(
  () => auth.value.default_plan != null || auth.value.groups.length > 0
)
function setRole(k, r) {
  const e = edit.value
  e[k] = r
  if (r === 'Admin') e[k + 'Scope'] = 'All records'
  else if (r === 'No access') e[k + 'Scope'] = '—'
  else if (e[k + 'Scope'] === '—') e[k + 'Scope'] = 'Own only'
}
function closePanels() {
  if (busy.value) return
  edit.value = token.value = ruleEditor.value = preview.value = null
  err.value = ''
}
function open(u) {
  if (busy.value || !authorizationReady.value || store.user?.id === u.id) return
  closePanels()
  edit.value = { ...u }
  err.value = msg.value = ''
}
async function save() {
  if (busy.value || !edit.value || !authorizationReady.value) return
  const e = edit.value
  busy.value = true
  try {
    const result = await apiRequest('/desk/members/' + e.id, {
      method: 'PUT',
      body: JSON.stringify({
        quote: roleKey(e.quote, 'quotation'),
        invoice: roleKey(e.invoice, 'invoice'),
        quote_all:
          e.quoteScope === 'Existing access'
            ? null
            : e.quoteScope === 'All records',
        invoice_all:
          e.invoiceScope === 'Existing access'
            ? null
            : e.invoiceScope === 'All records',
        credit_enabled: e.credit_enabled,
        revision: auth.value.revision
      })
    })
    Object.assign(
      users.value.find((u) => u.id === e.id),
      fromServer(result)
    )
    edit.value = null
    savedMemberName.value = e.name
    msg.value = 'memberSaved'
    await reloadAfterSave()
  } catch (ex) {
    err.value = errorKey(ex)
  } finally {
    busy.value = false
  }
}
const targetMembers = computed(() => {
  const p = ruleEditor.value
  if (!p) return []
  const eligible = p.readonly
    ? ruleMembers(p.id)
    : users.value.filter(selectable)
  return eligible.filter((u) =>
    (u.name + ' ' + u.email)
      .toLowerCase()
      .includes(targetSearch.value.trim().toLowerCase())
  )
})
function openRule(row = null) {
  if (busy.value || !authorizationReady.value) return
  closePanels()
  const p = row?.plan
  ruleEditor.value = {
    id: row?.id ?? null,
    revision: auth.value.revision,
    name: row?.name ?? '',
    description: p?.description ?? '',
    exempt: row?.id === 'exempt',
    readonly: ['always', 'legacy'].includes(row?.id),
    limits: p?.limits
      ? Object.entries(p.limits).map(([code, value]) => ({ code, value }))
      : [{ code: 'USD', value: '' }],
    discount: p?.discount ?? '',
    trigger_mode: p?.trigger_mode || 'any',
    user_ids: row
      ? ruleMembers(row.id)
          .filter(selectable)
          .map((u) => u.id)
      : []
  }
  targetSearch.value = err.value = ''
}
function addLimit() {
  const p = ruleEditor.value
  const code = codes.find((c) => !p.limits.some((l) => l.code === c))
  if (code) p.limits.push({ code, value: '' })
}
const planCurrencies = (current) =>
  codes.map((value) => ({
    value,
    label: value,
    disabled: ruleEditor.value.limits.some(
      (l) => l !== current && l.code === value
    )
  }))
const hasBoth = computed(
  () =>
    ruleEditor.value &&
    ruleEditor.value.limits.some((l) => l.value !== '') &&
    ruleEditor.value.discount !== ''
)
async function reviewRule() {
  if (
    busy.value ||
    !authorizationReady.value ||
    !ruleEditor.value ||
    ruleEditor.value.readonly
  )
    return
  const p = ruleEditor.value
  const payload = {
    kind: p.exempt ? 'exempt' : 'conditional',
    revision: p.revision,
    user_ids: [...p.user_ids]
  }
  if (!p.exempt) {
    const amounts = p.limits.filter((l) => l.value !== '')
    const discount = p.discount === '' ? null : p.discount
    if (
      !p.name.trim() ||
      (!amounts.length && discount === null) ||
      amounts.some((l) => !(Number(l.value) > 0)) ||
      (discount != null && !(Number(discount) >= 0 && Number(discount) <= 100))
    ) {
      err.value = 'invalidRule'
      return
    }
    if (amounts.length && amounts.length !== p.limits.length) {
      err.value = 'incompleteCurrency'
      return
    }
    payload.plan_id = p.id
    payload.rule = {
      name: p.name.trim(),
      description: p.description,
      limits: Object.fromEntries(amounts.map((l) => [l.code, l.value])),
      discount,
      unrestricted: false,
      trigger_mode: hasBoth.value ? p.trigger_mode : 'any'
    }
  }
  busy.value = true
  err.value = ''
  try {
    const response = await apiRequest('/desk/authorizations', {
      method: 'POST',
      body: JSON.stringify({ operation: 'save_rule', payload })
    })
    preview.value = { ...response, payload }
  } catch (ex) {
    err.value = errorKey(ex)
  } finally {
    busy.value = false
  }
}
async function confirmRule() {
  if (busy.value || !preview.value) return
  busy.value = true
  err.value = ''
  try {
    const { payload, token: confirm } = preview.value
    await apiRequest('/desk/authorizations', {
      method: 'POST',
      body: JSON.stringify({ operation: 'save_rule', payload, confirm })
    })
    preview.value = ruleEditor.value = null
    msg.value = 'ruleSaved'
    await reloadAfterSave()
  } catch (ex) {
    err.value = errorKey(ex)
  } finally {
    busy.value = false
  }
}
async function generate(u) {
  if (busy.value) return
  busy.value = true
  copyState.value = err.value = ''
  try {
    // Token authorization always reflects the persisted member, not the draft.
    const saved = users.value.find((member) => member.id === u.id)
    const result = await createMcpRobotCredential({
      name: 'MCP - ' + saved.name,
      user_id: saved.id,
      expires_in_days: 90
    })
    token.value = {
      user: saved,
      expires: result.expires_at,
      scopes: result.scopes || [],
      value: result.token
    }
  } catch (ex) {
    err.value = errorKey(ex)
  } finally {
    busy.value = false
  }
}
async function copyToken() {
  try {
    await navigator.clipboard.writeText(token.value.value)
    copyState.value = 'ok'
  } catch {
    tokenField.value?.select()
    copyState.value = 'manual'
  }
}
</script>
<template>
  <div
    id="design"
    class="unified"
    @keydown.esc="token ? (token = null) : closePanels()"
  >
    <div class="sb">
      <h2 class="flexy">
        <ShieldCheck :size="21" color="#2563eb" />{{ t('accessManagement') }}
      </h2>
      <span v-if="msg" role="status" class="text-emerald-700">{{
        t(msg, { name: savedMemberName })
      }}</span>
    </div>
    <div class="tabs" role="tablist">
      <button
        role="tab"
        id="member-permissions-tab"
        aria-controls="member-permissions-panel"
        :aria-selected="tabs === 'members'"
        :class="{ on: tabs === 'members' }"
        @click="tabs = 'members'"
      >
        {{ t('memberPermissions') }}
      </button>
      <button
        role="tab"
        id="approval-rules-tab"
        aria-controls="approval-rules-panel"
        :aria-selected="tabs === 'rules'"
        :class="{ on: tabs === 'rules' }"
        @click="tabs = 'rules'"
      >
        {{ t('approvalRules') }}
      </button>
    </div>
    <p v-if="failure" role="alert" class="text-red-600">{{ t(failure) }}</p>
    <div
      v-if="tabs === 'members'"
      id="member-permissions-panel"
      role="tabpanel"
      aria-labelledby="member-permissions-tab"
      class="panel"
    >
      <div class="bar sb">
        <div class="flexy">
          <Users :size="17" /><b>{{ t('workspaceMembers') }}</b
          ><span class="role gray">{{ members.length }}</span>
        </div>
        <div class="controls">
          <label class="find"
            ><Search :size="15" /><input
              type="search"
              v-model="search"
              :placeholder="t('nameOrEmail')"
          /></label>
          <FormSelect
            v-model="module"
            :options="moduleOptions"
            :aria-label="t('module')"
            class-name="w-[124px]"
            trigger-class-name="h-10"
            test-id="desk-module-filter"
          />
          <FormSelect
            v-model="filter"
            :options="roleFilterOptions"
            :aria-label="t('role')"
            class-name="w-[124px]"
            trigger-class-name="h-10"
            test-id="desk-role-filter"
          />
          <button @click="reset" :disabled="!(search || filter || module)">
            {{ t('reset') }}
          </button>
        </div>
      </div>
      <div class="table-scroll">
        <table class="accessTable">
          <thead>
            <tr>
              <th>{{ t('member') }}</th>
              <th>{{ names[0] }}</th>
              <th>{{ names[1] }}</th>
              <th>{{ t('creditNotes') }}</th>
              <th>{{ t('actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(u, i) in visibleMembers"
              :key="u.id"
              class="clickable"
              @click="open(u)"
            >
              <td>
                <div class="person">
                  <span
                    class="avatar"
                    :class="['blue', 'purple', 'green', 'amber'][i % 4]"
                    >{{ person(u.name) }}</span
                  >
                  <div>
                    {{ u.name }}<small>{{ email(u) }}</small>
                  </div>
                </div>
              </td>
              <td v-for="k in kind" :key="k">
                <span class="role" :class="color(u[k])"
                  ><Eye v-if="u[k] === 'Viewer'" :size="14" />{{
                    tr(u[k])
                  }}</span
                ><small
                  v-if="u[k] !== 'No access'"
                  :title="
                    u[k + 'Scope'] === 'Existing access'
                      ? t('legacyScopeHint')
                      : undefined
                  "
                  >{{ visibleScope(u[k + 'Scope']) }}</small
                >
              </td>
              <td>
                <span
                  v-if="invoiceWriter(u)"
                  class="role"
                  :class="creditAllowed(u) ? 'green' : 'gray'"
                  >{{ creditAllowed(u) ? t('allowed') : t('disabled') }}</span
                ><span v-else class="dim">—</span>
              </td>
              <td>
                <button
                  class="link"
                  :disabled="
                    busy || !authorizationReady || store.user?.id === u.id
                  "
                  @click.stop="open(u)"
                >
                  <Pencil :size="14" />{{ t('edit') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="members.length" class="foot sb">
        <small
          >{{ t('members') }} {{ members.length }} · {{ currentPage }} /
          {{ pageCount }}</small
        >
        <div class="controls">
          <FormSelect
            v-model="pageSize"
            :options="
              ['10', '20', '50'].map((value) => ({ value, label: value }))
            "
            :aria-label="t('rowsPerPage')"
            panel-class-name="!bottom-full !top-auto !mb-1 !mt-0"
            test-id="desk-page-size"
          />
          <button :disabled="currentPage === 1" @click="currentPage--">
            {{ t('previous') }}
          </button>
          <button :disabled="currentPage === pageCount" @click="currentPage++">
            {{ t('next') }}
          </button>
        </div>
      </div>
      <div v-else class="empty">
        {{ t('noMatchingMembers') }}
      </div>
    </div>
    <div
      v-else
      id="approval-rules-panel"
      role="tabpanel"
      aria-labelledby="approval-rules-tab"
      class="rules-page"
    >
      <div class="rule-page-head sb">
        <div>
          <h2>{{ t('quoteApprovalRules') }}</h2>
          <small>{{
            defaultWarning ? t('legacyRuleHint') : t('defaultRuleHint')
          }}</small>
        </div>
        <button
          class="primary"
          :disabled="busy || !authorizationReady"
          @click="openRule()"
        >
          <Plus :size="16" />{{ t('newRule') }}
        </button>
      </div>
      <p class="text-sm text-slate-600">{{ t('approvalIntegrationHint') }}</p>
      <div class="panel table-scroll">
        <table class="ruleTable">
          <thead>
            <tr>
              <th>{{ t('ruleName') }}</th>
              <th>{{ t('taxInclusiveAmountLimit') }}</th>
              <th>{{ t('itemDiscountLimit') }}</th>
              <th>{{ t('trigger') }}</th>
              <th>{{ t('membersColumn') }}</th>
              <th>{{ t('actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in displayedRules" :key="r.id">
              <td>
                <b>{{ r.name }}</b>
                <span
                  v-if="r.id === 'always' && !auth.default_plan"
                  class="role blue"
                  >{{ t('default') }}</span
                >
              </td>
              <td>
                <template v-if="Object.keys(r.plan?.limits || {}).length"
                  ><div
                    class="money"
                    v-for="(amount, currency) in r.plan.limits"
                    :key="currency"
                  >
                    {{ currency }} {{ formatLimit(amount) }}
                  </div></template
                ><span v-else class="dim">—</span>
              </td>
              <td>
                {{
                  r.plan?.discount != null
                    ? formatLimit(r.plan.discount) + '%'
                    : '—'
                }}
              </td>
              <td>
                {{
                  r.id === 'legacy' ? t('existingRule') : triggerLabel(r.plan)
                }}
              </td>
              <td>
                <button
                  class="link member-count-link"
                  :disabled="busy || !authorizationReady"
                  @click="openRule(r)"
                >
                  {{ t('memberCount', ruleMembers(r.id).length) }}
                </button>
              </td>
              <td>
                <button
                  class="link"
                  :disabled="busy || !authorizationReady"
                  @click="openRule(r)"
                >
                  {{
                    ['always', 'legacy'].includes(r.id)
                      ? t('viewMembers')
                      : r.id === 'exempt'
                        ? t('editMembers')
                        : t('edit')
                  }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="foot">
          <small>{{ t('ruleCount', displayedRules.length) }}</small>
        </div>
      </div>
    </div>
    <div class="side" v-if="edit" @click.self="closePanels">
      <form
        class="sheet member-sheet"
        aria-modal="true"
        role="dialog"
        @submit.prevent="save"
        @input="err = ''"
      >
        <div class="head sb">
          <h3>{{ t('editMemberPermissions') }}</h3>
          <button
            type="button"
            :disabled="busy"
            @click="closePanels"
            :aria-label="t('close')"
          >
            <X :size="18" />
          </button>
        </div>
        <div class="body">
          <div class="person">
            <span class="avatar blue">{{ person(edit.name) }}</span>
            <div>
              {{ edit.name }}<small>{{ email(edit) }}</small>
            </div>
          </div>
          <div class="block">
            <h3>{{ t('modulePermissions') }}</h3>
            <div class="perm muted">
              <span>{{ t('module') }}</span
              ><span>{{ t('role') }}</span
              ><span>{{ t('visibleRecords') }}</span>
            </div>
            <div class="perm" v-for="(k, i) in kind">
              <span class="flexy"
                ><component
                  :is="[FileText, Receipt][i]"
                  :size="16"
                  color="#64748b"
                />{{ names[i] }}</span
              >
              <FormSelect
                :aria-label="names[i]"
                :disabled="
                  (k === 'quote' && !edit.eligible) ||
                  (k === 'invoice' && edit.automatic)
                "
                :model-value="edit[k]"
                :options="roleOptions"
                class-name="min-w-0"
                trigger-class-name="h-10"
                :test-id="'desk-' + k + '-role'"
                @change="setRole(k, $event)"
              />
              <FormSelect
                :aria-label="names[i] + ' ' + t('scope')"
                v-model="edit[k + 'Scope']"
                :options="
                  edit[k] === 'No access'
                    ? [{ value: '—', label: '—' }]
                    : scopeOptions
                "
                :disabled="['Admin', 'No access'].includes(edit[k])"
                class-name="min-w-0"
                trigger-class-name="h-10"
                :test-id="'desk-' + k + '-scope'"
              />
            </div>
            <div class="credit-link sb" v-if="invoiceWriter(edit)">
              <div>
                <b>{{ t('allowInvoiceCredits') }}</b>
                <small>{{ t('creditToggleHint') }}</small>
              </div>
              <button
                type="button"
                class="credit-switch"
                role="switch"
                :aria-label="t('allowInvoiceCredits')"
                :aria-checked="edit.credit_enabled"
                @click="edit.credit_enabled = !edit.credit_enabled"
              >
                <span />
              </button>
            </div>
            <small
              v-if="kind.some((k) => edit[k] === 'Viewer')"
              style="margin-top: 12px"
              >{{ t('viewerHint') }}</small
            >
          </div>
          <div class="block" v-if="writes(edit)">
            <div class="sb">
              <h3>{{ t('quoteApprovalRule') }}</h3>
              <small class="flexy"
                ><LockKeyhole :size="14" />{{ t('readOnly') }}</small
              >
            </div>
            <div class="rule-card readonly-rule">
              <strong>{{ ruleName(effective(edit)) }}</strong>
              <small v-if="effective(edit).conflict">{{
                t('conflictHint')
              }}</small>
              <template
                v-for="p in effective(edit).plans"
                :key="p.id || p.name"
              >
                <div v-if="Object.keys(p.limits || {}).length" class="rule-row">
                  {{ t('taxInclusiveAmountLimit') }}
                  <div>
                    <b v-for="(amount, currency) in p.limits" :key="currency"
                      >{{ currency }} {{ formatLimit(amount) }}</b
                    >
                  </div>
                </div>
                <div v-if="p.discount != null" class="rule-row">
                  {{ t('maximumItemDiscount')
                  }}<b>{{ formatLimit(p.discount) }}%</b>
                </div>
                <div class="rule-row">
                  {{ t('triggerCondition') }}<b>{{ triggerLabel(p) }}</b>
                </div>
              </template>
              <div v-if="!effective(edit).plans.length" class="rule-row">
                {{ t('everyQuoteNeedsApproval') }}
              </div>
            </div>
            <small>{{ t('changeRuleHint') }}</small>
          </div>
          <div class="block sb">
            <h3>MCP Token</h3>
            <button
              type="button"
              :disabled="
                busy ||
                !kind.some(
                  (k) =>
                    users.find((u) => u.id === edit.id)?.[k] !== 'No access'
                )
              "
              @click="generate(edit)"
            >
              <KeyRound :size="15" />{{ t('generateToken') }}
            </button>
          </div>
        </div>
        <div class="foot controls">
          <small role="alert" style="color: #bf3737">{{
            err ? t(err) : ''
          }}</small
          ><button type="button" :disabled="busy" @click="closePanels">
            {{ t('cancel') }}</button
          ><button class="primary" type="submit" :disabled="busy || !!failure">
            {{ t('save') }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="ruleEditor" class="side" @click.self="closePanels">
      <section class="sheet rule-sheet" role="dialog" aria-modal="true">
        <div class="head sb">
          <h3>
            {{
              preview
                ? t('reviewChanges')
                : ruleEditor.readonly
                  ? t('viewMembers')
                  : ruleEditor.exempt
                    ? t('editExemptMembers')
                    : ruleEditor.id
                      ? t('editApprovalRule')
                      : t('newApprovalRule')
            }}
          </h3>
          <button
            :disabled="busy"
            @click="closePanels"
            :aria-label="t('close')"
          >
            <X :size="18" />
          </button>
        </div>
        <div class="body auth-body">
          <p v-if="err" role="alert" class="text-red-600">
            {{ err ? t(err) : '' }}
          </p>
          <template v-if="preview">
            <div class="note">
              {{
                t('affectedSummary', {
                  count: preview.impact.filter((r) => r.changed).length
                })
              }}
              {{ t('futureOnlyHint') }}
            </div>
            <div v-if="preview.payload.rule" class="auth-card">
              <b>{{ preview.payload.rule.name }}</b>
              <small>{{
                ruleSummary({
                  plans: [{ ...preview.payload.rule, id: ruleEditor.id || -1 }],
                  conflict: false
                })
              }}</small>
            </div>
            <div v-for="r in preview.impact" :key="r.id" class="auth-card">
              <b>{{ r.name }}</b>
              <small>{{
                t('beforeSummary', { rule: ruleSummary(r.before) })
              }}</small>
              <small class="text-blue-600">{{
                t('afterSummary', { rule: ruleSummary(r.after) })
              }}</small>
            </div>
          </template>
          <form v-else id="approval-rule-form" @submit.prevent="reviewRule">
            <template v-if="!ruleEditor.readonly && !ruleEditor.exempt">
              <label
                >{{ t('ruleName')
                }}<input
                  v-model.trim="ruleEditor.name"
                  required
                  maxlength="120"
              /></label>
              <div class="sb rule-field">
                <b>{{ t('taxInclusiveAmountLimit') }}</b
                ><button
                  type="button"
                  class="link"
                  @click="addLimit"
                  :disabled="ruleEditor.limits.length >= codes.length"
                >
                  <Plus :size="15" />{{ t('addCurrency') }}
                </button>
              </div>
              <div class="limit" v-for="(l, i) in ruleEditor.limits" :key="i">
                <FormSelect
                  v-model="l.code"
                  :options="planCurrencies(l)"
                  :aria-label="t('currency')"
                />
                <input
                  type="number"
                  min="0.01"
                  step="0.01"
                  v-model="l.value"
                  :aria-label="l.code"
                />
                <button
                  type="button"
                  :aria-label="t('removeCurrency')"
                  @click="ruleEditor.limits.splice(i, 1)"
                >
                  <Trash2 :size="15" />
                </button>
              </div>
              <label
                >{{ t('maximumItemDiscountPercent')
                }}<input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  v-model="ruleEditor.discount"
                  :aria-label="t('maximumDiscount')"
              /></label>
              <div v-if="hasBoth" class="rule-field">
                <b>{{ t('approvalTrigger') }}</b>
                <div class="seg">
                  <button
                    type="button"
                    v-for="v in ['any', 'all']"
                    :key="v"
                    :class="{ sel: ruleEditor.trigger_mode === v }"
                    @click="ruleEditor.trigger_mode = v"
                  >
                    {{
                      v === 'any'
                        ? t('eitherLimitExceeded')
                        : t('bothLimitsExceeded')
                    }}
                  </button>
                </div>
              </div>
              <small v-if="ruleEditor.limits.some((l) => l.value !== '')">{{
                t('unlistedCurrencyHint')
              }}</small>
            </template>
            <div v-if="ruleEditor.exempt" class="note">
              {{ t('exemptHint') }}
            </div>
            <div class="block">
              <div class="sb">
                <h3>{{ t('applicableMembers') }}</h3>
                <small v-if="!ruleEditor.readonly" class="text-blue-600">{{
                  t('selectedCount', ruleEditor.user_ids.length)
                }}</small>
              </div>
              <label class="find target-search"
                ><Search :size="15" /><input
                  type="search"
                  v-model="targetSearch"
                  :placeholder="t('nameOrEmail')"
              /></label>
              <div class="auth-targets">
                <label
                  v-for="(u, i) in targetMembers"
                  :key="u.id"
                  class="target-member"
                >
                  <input
                    v-if="!ruleEditor.readonly"
                    type="checkbox"
                    v-model="ruleEditor.user_ids"
                    :value="u.id"
                    :aria-label="u.name"
                  />
                  <span
                    class="avatar"
                    :class="['blue', 'purple', 'green', 'amber'][i % 4]"
                    >{{ person(u.name) }}</span
                  ><span class="target-person"
                    >{{ u.name }}<small>{{ u.email }}</small></span
                  >
                  <small class="current-rule">{{
                    ruleName(effective(u))
                  }}</small>
                </label>
                <small v-if="!targetMembers.length">{{
                  t('noMatchingMembers')
                }}</small>
              </div>
            </div>
          </form>
        </div>
        <div class="foot controls">
          <button
            :disabled="busy"
            @click="preview ? (preview = null) : closePanels()"
          >
            {{
              preview
                ? t('back')
                : ruleEditor.readonly
                  ? t('close')
                  : t('cancel')
            }}
          </button>
          <button
            v-if="preview"
            class="primary"
            :disabled="busy"
            @click="confirmRule"
          >
            {{ t('confirmChange') }}
          </button>
          <button
            v-else-if="!ruleEditor.readonly"
            class="primary"
            form="approval-rule-form"
            type="submit"
            :disabled="busy"
          >
            {{ t('saveRule') }}
          </button>
        </div>
      </section>
    </div>
    <div v-if="token" class="side token-overlay" @click.self="token = null">
      <div role="dialog" aria-modal="true" class="token-modal">
        <div class="sb">
          <h3 class="flexy">
            <KeyRound :size="19" color="#2563eb" />MCP Token
          </h3>
          <button @click="token = null" :aria-label="t('close')">
            <X :size="16" />
          </button>
        </div>
        <div class="person">
          <span class="avatar blue">{{ person(token.user.name) }}</span>
          <div>
            {{ token.user.name }}<small>{{ email(token.user) }}</small>
          </div>
        </div>
        <div class="flexy">
          <template v-for="(k, i) in kind"
            ><span
              class="role blue"
              v-if="
                token.scopes.includes(
                  k === 'quote' ? 'quotation:read' : 'invoice:read'
                )
              "
              >{{ names[i] }} · {{ tr('Viewer') }} ·
              {{ tr(token.user[k + 'Scope']) }}</span
            ></template
          >
        </div>
        <small>{{ t('tokenExpiration', { date: tokenExpiry }) }}</small>
        <label
          >MCP Token<input
            ref="tokenField"
            readonly
            :value="token.value"
            @click="$event.target.select()"
        /></label>
        <small>{{ t('tokenOnce') }}</small>
        <div class="sb">
          <small role="status">{{
            copyState === 'manual' ? t('selectAndCopyManually') : ''
          }}</small
          ><button class="primary" @click="copyToken">
            <Copy :size="14" />{{
              copyState === 'ok' ? t('copied') : t('copyToken')
            }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
#design {
  color: #202939;
  font-size: 14px;
  line-height: 20px;
}
#design * {
  box-sizing: border-box;
}
#design svg {
  display: inline-block;
  vertical-align: middle;
  flex-shrink: 0;
}
#design .flexy,
#design button,
#design .person,
#design .controls,
#design .tabs {
  display: flex;
  align-items: center;
  gap: 9px;
}
#design .spread {
  justify-content: space-between;
}
#design h3 {
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.3px;
}
#design .tabs {
  gap: 27px;
  border-bottom: 1px solid #dfe4ed;
  margin-top: 14px;
}
#design .tabs span {
  padding: 13px 0;
  color: #566278;
  font-weight: 500;
  display: flex;
  gap: 8px;
  align-items: center;
  border-bottom: 2px solid transparent;
}
#design .tabs .on {
  color: #205ce9;
  border-color: #2465ef;
  font-weight: 600;
}
#design .tabs em {
  font-style: normal;
  background: #ebeff6;
  color: #49556b;
  font-size: 11px;
  border-radius: 6px;
  padding: 0 6px;
}
#design .panel {
  margin-top: 22px;
  background: white;
  border: 1px solid #dfe5ed;
  border-radius: 9px;
  box-shadow: 0 1px 3px #14223705;
}
#design .bar {
  padding: 18px 20px;
  flex-wrap: wrap;
  gap: 12px;
}
#design small,
#design .muted {
  font-size: 13px;
  color: #68758b;
  font-weight: 400;
}
#design small {
  display: block;
  line-height: 18px;
  margin-top: 3px;
}
#design button,
#design .input {
  border: 1px solid #d9e0ea;
  padding: 8px 12px;
  background: white;
  border-radius: 7px;
  line-height: 20px;
  font-size: 13px;
  font-weight: 500;
  min-height: 38px;
}
#design button svg {
  color: #65738b;
}
#design .search {
  width: 237px;
  color: #8491a6;
  font-weight: 400;
}
#design .primary {
  background: #255fec;
  color: white;
  border-color: #255fec;
}
#design .primary svg {
  color: white;
}
#design table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
  text-align: left;
}
#design td,
#design th {
  border-top: 1px solid #e8ecf2;
  padding: 0 20px;
  height: 64px;
  white-space: nowrap;
}
#design th {
  height: 44px;
  background: #f7f9fc;
  font-weight: 550;
  color: #526078;
  font-size: 13px;
}
#design td:last-child,
#design th:last-child {
  text-align: right;
  width: 100px;
}
#design .person {
  gap: 12px;
  font-weight: 550;
}
#design .person small {
  font-size: 12px;
  margin-top: 1px;
}
#design .avatar {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 13px;
  font-weight: 600;
}
#design .role {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 550;
}
#design .blue {
  background: #edf4ff;
  color: #205cd5;
}
#design .green {
  background: #e8f8f2;
  color: #077659;
}
#design .purple {
  background: #f2edff;
  color: #7444c4;
}
#design .gray {
  background: #f1f3f7;
  color: #68748a;
}
#design .amber {
  background: #fff4df;
  color: #a45a06;
}
#design .link {
  color: #205ee3;
  font-weight: 500;
  font-size: 13px;
}
#design .link svg {
  margin-right: 6px;
}
#design .foot {
  border-top: 1px solid #e8ecf2;
  padding: 14px 20px;
}
#design .foot button {
  min-height: 30px;
  padding: 4px 9px;
}
#design .note {
  padding: 13px 16px;
  background: #f0f6ff;
  border: 1px solid #d7e6ff;
  border-radius: 8px;
  margin-top: 20px;
  color: #355782;
  font-size: 13px;
}
#design .note svg {
  color: #2866e8;
}
#design .money {
  font-variant-numeric: tabular-nums;
}
#design .money b {
  font-weight: 500;
}
#design .side {
  position: fixed;
  inset: 0;
  z-index: 10000;
  background: #101b304d;
  display: flex;
  justify-content: end;
}
#design .sheet {
  width: 494px;
  background: white;
  height: 100%;
  box-shadow: -10px 0 32px #1e293b14;
  display: flex;
  flex-direction: column;
}
#design .body {
  padding: 22px 25px;
  flex: 1;
}
#design .head {
  padding: 22px 25px;
  border-bottom: 1px solid #e6eaf1;
}
#design .block {
  border-top: 1px solid #e6eaf1;
  margin-top: 23px;
  padding-top: 22px;
}
#design .label {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 12px;
}
#design .chosen {
  background: #f5f9ff;
  border-color: #3977f8;
}
#design .chosen i {
  border: 5px solid #2965ec;
}
#design .input {
  font-weight: 400;
  font-size: 14px;
}
#design .seg {
  display: flex;
  padding: 4px;
  gap: 4px;
  background: #f2f5f9;
  border-radius: 8px;
}
#design .seg span {
  flex: 1;
  text-align: center;
  font-weight: 500;
  padding: 7px 0;
  color: #62718a;
  font-size: 13px;
}
#design .seg .sel {
  background: white;
  color: #245de5;
  border-radius: 5px;
  box-shadow: 0 1px 4px #17284120;
}
#design .primary:hover {
  background: #164bd3;
  color: white;
}
#design .link:hover {
  text-decoration: underline;
}
#design tr:hover td {
  background: #f9fbff;
}
#design input,
#design select,
#design textarea {
  border: 1px solid #dae1ec;
  background: #fff;
  border-radius: 7px;
  padding: 9px 11px;
  min-width: 0;
  font-size: 13px;
  line-height: 19px;
  color: #27354b;
  outline: none;
  max-width: 100%;
}
#design input:focus,
#design select:focus,
#design textarea:focus {
  border-color: #2665f0;
  box-shadow: 0 0 0 2px #eaf1ff;
}
#design h2 {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: -0.4px;
}
#design .sheet {
  overflow: auto;
}
#design .sheet .foot {
  position: sticky;
  bottom: 0;
  background: white;
  justify-content: flex-end;
  padding: 16px 22px;
}
#design .sheet .foot button {
  padding: 8px 14px;
}
#design .tabs {
  overflow: auto;
  white-space: nowrap;
}
#design .table-scroll {
  overflow-x: auto;
}
#design .role {
  white-space: nowrap;
}
#design .sheet select,
#design .sheet input,
#design label input,
#design label select,
#design textarea {
  display: block;
  width: 100%;
  margin-top: 5px;
}
#design label {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: #53627a;
}
#design .sb {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}
#design .dim {
  color: #8390a4;
}
#design .alert {
  background: #fffaeb;
  color: #975b0d;
  border-color: #f8e3ab;
}
#design .ok {
  background: #eaf9f3;
  color: #08775b;
  border-color: #c7f0de;
}
#design .card {
  background: white;
  border: 1px solid #dfe5ed;
  border-radius: 9px;
  padding: 18px;
  min-width: 0;
}
#design .card h4 {
  font-weight: 600;
  border-bottom: 1px solid #edf1f7;
  padding-bottom: 11px;
  margin-bottom: 14px;
}
#design .total {
  font-weight: 650;
  border-top: 1px solid #d9e2ef;
  padding-top: 12px;
  font-size: 16px;
  color: #175cd9;
}
#design button:disabled {
  opacity: 0.45;
  cursor: default;
}
#design .bar {
  gap: 14px;
  flex-wrap: wrap;
}
#design .hint {
  font-size: 12px;
  line-height: 17px;
  color: #697991;
  margin-top: 5px;
}
#design .accessTable td,
#design .accessTable th {
  padding: 0 14px;
}
#design .side {
  z-index: 1100;
}
#design h2 {
  line-height: 30px;
}
#design .sheet .body {
  padding: 18px 24px;
}
#design .sheet .block {
  margin-top: 16px;
  padding-top: 16px;
}
#design .sheet .head {
  padding: 14px 24px;
}
#design .person .avatar {
  border-radius: 50%;
  height: 36px;
  width: 36px;
}
#design .sheet .foot {
  flex-shrink: 0;
}
#design .sheet .head button {
  border: 0;
}
#design .role svg {
  width: 14px;
  height: 14px;
}
#design.unified .sheet {
  width: 540px;
  max-width: 100vw;
}
#design.unified .panel {
  margin-top: 16px;
}
#design.unified .controls {
  flex-wrap: wrap;
}
#design .find {
  position: relative;
}
#design .find svg {
  position: absolute;
  left: 10px;
  top: 12px;
  color: #8491a6;
}
#design .find input {
  margin: 0;
  padding-left: 32px;
  width: 205px;
}
#design.unified .bar select {
  min-width: 114px;
}
#design.unified button.link {
  background: transparent;
  border: none;
  gap: 0;
  padding: 0;
  min-height: 24px;
  margin-left: auto;
}
#design.unified button.link svg {
  color: inherit;
}
#design.unified .sheet .body {
  overflow: auto;
}
#design .perm {
  display: grid;
  grid-template-columns: 1fr 1fr 1.2fr;
  align-items: center;
  gap: 14px;
  margin-bottom: 7px;
}
#design .perm select:disabled {
  background: #f6f8fb;
  color: #8290a5;
}
#design .seg button {
  flex: 1;
  justify-content: center;
  border: none;
  background: transparent;
  min-height: 32px;
  color: #52617a;
}
#design .seg button.sel {
  color: #215de8;
  background: white;
}
#design .limit {
  display: grid;
  grid-template-columns: 116px 1fr 36px;
  align-items: center;
  gap: 10px;
  margin-top: 7px;
}
#design .limit button {
  border: none;
  padding: 8px;
}
#design.unified .limit input,
#design.unified .limit select {
  margin: 0;
}
#design.unified td,
#design.unified th {
  padding: 0 15px;
}
#design.unified .role {
  font-weight: 500;
}
#design.unified .note {
  margin-top: 14px;
}
#design.unified .bar .controls select {
  width: auto;
  flex: 0 0 auto;
  min-width: 122px;
}
#design.unified .bar .controls {
  width: auto;
  max-width: 100%;
}
#design.unified .bar .find {
  width: auto;
}
#design .credit-link {
  background: #f6f9fd;
  padding: 12px 14px;
  border-radius: 9px;
  margin-top: 12px;
}
#design .credit-link b {
  font-weight: 550;
}
#design button.credit-switch {
  border: 0;
  min-height: 0;
  height: 23px;
  width: 42px;
  padding: 3px;
  border-radius: 14px;
  background: #abb7c8;
  flex-shrink: 0;
}
#design button.credit-switch span {
  background: white;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  box-shadow: 0 1px 3px #35446644;
}
#design button.credit-switch[aria-checked='true'] {
  background: #2563eb;
  justify-content: flex-end;
}
#design .token-modal {
  margin: auto;
  width: 490px;
  background: white;
  border-radius: 14px;
  padding: 22px 24px;
  box-shadow: 0 14px 40px #0f172a22;
}
#design .token-modal .person,
#design .token-modal label,
#design .token-modal .sb:last-child {
  margin-top: 20px;
}
#design .token-modal .person {
  margin-bottom: 14px;
}
#design .token-modal > small {
  margin-top: 10px;
}
#design .token-modal input {
  font-family: monospace;
  background: #f7f9fc;
}
#design .token-modal .sb:first-child button {
  padding: 4px;
  min-height: 24px;
  border: none;
}
#design .auth-body {
  overflow-y: auto;
  min-height: 0;
}
#design .auth-body label {
  display: block;
  font-weight: 600;
  margin: 14px 0 7px;
}
#design .auth-body label.flexy {
  display: flex;
  align-items: center;
  gap: 10px;
}
#design .auth-body input[type='checkbox'] {
  width: 16px;
  height: 16px;
  accent-color: #2563eb;
  padding: 0;
}
#design .auth-body textarea {
  display: block;
  border: 1px solid #d9e0ea;
  border-radius: 7px;
  padding: 9px 11px;
  width: 100%;
}
#design .auth-card {
  border: 1px solid #dfe5ed;
  border-radius: 9px;
  padding: 14px;
  margin: 12px 0;
}
#design .auth-card .controls {
  margin-top: 8px;
  flex-wrap: wrap;
}
#design .auth-targets {
  max-height: 270px;
  overflow-y: auto;
}
#design .auth-body .seg button {
  flex: 1;
  justify-content: center;
}

#design .member-sheet h3 {
  font-size: 17px;
  font-weight: 650;
  color: #192233;
}
#design .member-sheet .block h3 {
  margin-bottom: 12px;
  font-size: 16px;
}
#design .member-sheet .perm:not(.muted) {
  padding: 4px 0 10px;
  border-bottom: 1px solid #e6eaf1;
}
#design .member-sheet .person {
  font-size: 15px;
}
#design .member-sheet .credit-link {
  background: none;
  padding: 0;
}
#design .member-sheet .rule-card {
  background: #f4f7fc;
  border-radius: 10px;
  padding: 8px 14px;
  margin-top: 14px;
  font-size: 13px;
  color: #53627a;
  line-height: 1.5;
}
#design .rule-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
}
#design .rule-row + .rule-row {
  border-top: 1px solid #dce4ef;
}
#design .rule-row b {
  display: block;
  text-align: right;
  color: #172033;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  max-width: 280px;
}
#design .rule-row .trigger {
  color: #2563eb;
}
#design .member-sheet .foot .primary {
  min-width: 80px;
  justify-content: center;
}

#design .tabs button {
  border: 0;
  border-radius: 0;
  background: transparent;
  border-bottom: 2px solid transparent;
  padding: 11px 2px;
  color: #566278;
  font-size: 14px;
}
#design .tabs button.on {
  border-bottom-color: #2563eb;
  color: #205ce9;
  font-weight: 600;
}
#design .rule-page-head {
  margin-top: 20px;
  align-items: flex-start;
}
#design .rule-page-head h2 {
  font-size: 19px;
  margin-bottom: 3px;
}
#design .ruleTable td {
  height: 72px;
}
#design .ruleTable td b {
  font-weight: 500;
}
#design .ruleTable th:last-child {
  min-width: 110px;
}
#design.unified button.member-count-link {
  margin-left: 0;
}
#design .clickable {
  cursor: pointer;
}
#design .empty {
  padding: 42px;
  text-align: center;
  color: #68758b;
}
#design.unified .sheet {
  width: min(640px, 100vw);
}
#design .sheet .body {
  min-height: 0;
  overflow-y: auto;
}
#design .member-sheet .rule-card {
  margin-top: 12px;
}
#design .readonly-rule > strong {
  display: block;
  margin-bottom: 7px;
}
#design .rule-field {
  margin: 16px 0 7px;
}
#design .rule-field .seg {
  margin-top: 9px;
}
#design .rule-sheet .auth-targets {
  max-height: 350px;
}
#design .rule-sheet .auth-targets .target-member {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 2px;
  margin: 0;
  border-bottom: 1px solid #ecf0f5;
  cursor: pointer;
}
#design .target-member input[type='checkbox'] {
  flex: none;
  width: 16px;
  margin: 0;
}
#design .target-person {
  flex: 1;
  min-width: 0;
  color: #27354b;
  overflow-wrap: anywhere;
}
#design .target-person small {
  font-weight: 400;
  overflow-wrap: anywhere;
}
#design .current-rule {
  margin-left: auto;
  text-align: right;
  max-width: 35%;
}
#design .rule-sheet .target-search {
  margin-top: 12px;
}
#design .rule-sheet .target-search input {
  width: 100%;
}
#design .token-overlay {
  z-index: 1110;
}
#design .rule-card .rule-row {
  margin-top: 6px;
}
@media (max-width: 720px) {
  #design .rule-page-head {
    flex-wrap: wrap;
  }
  #design.unified .sheet {
    width: 100vw;
  }
  #design .current-rule {
    font-size: 11px;
  }
  #design .limit {
    grid-template-columns: 92px 1fr 34px;
  }
}
</style>
