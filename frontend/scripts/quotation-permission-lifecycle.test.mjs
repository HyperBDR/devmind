import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

async function optionalSource(path) {
  try {
    return await readFile(new URL(path, import.meta.url), 'utf8')
  } catch {
    return ''
  }
}

const permissionPage = await optionalSource(
  '../src/modules/quotation/components/ViewPermissionPage.vue'
)
const permissionCenter = await optionalSource(
  '../src/modules/quotation/components/PermissionCenter.vue'
)
const deskMembers = await optionalSource(
  '../src/modules/quotation/components/DeskMembers.vue'
)
const viewGrantSection = await optionalSource(
  '../src/modules/quotation/components/ViewGrantSection.vue'
)
const viewGrantForm = await optionalSource(
  '../src/modules/quotation/components/ViewGrantForm.vue'
)
const viewGrantTable = await optionalSource(
  '../src/modules/quotation/components/ViewGrantTable.vue'
)
const permissionApi = await optionalSource(
  '../src/modules/quotation/api/viewPermissions.ts'
)
const invoicePermissionApi = await optionalSource(
  '../src/modules/quotation/api/invoicePermissions.ts'
)
const quotationApp = await optionalSource('../src/modules/quotation/App.vue')
const sidebar = await optionalSource('../src/components/layout/AppSidebar.vue')
const english = JSON.parse(
  await optionalSource('../src/modules/quotation/locales/en.json')
)
const chinese = JSON.parse(
  await optionalSource('../src/modules/quotation/locales/zh-CN.json')
)

test('permission API supports role assignment and role changes', () => {
  assert.match(permissionApi, /getMembershipContext/)
  assert.match(permissionApi, /assignMembership/)
  assert.match(permissionApi, /updateMembershipRole/)
  assert.match(permissionApi, /'\/memberships'/)
  assert.match(permissionApi, /`\/memberships\/\$\{id\}`/)
  assert.match(permissionApi, /method: 'PATCH'/)
})

test('member permissions have a single editor and no legacy workspace table', () => {
  assert.doesNotMatch(
    permissionCenter,
    /ViewPermissionPage|UserPermissionSection|<details/
  )
  assert.match(deskMembers, /desk-' \+ k \+ '-role/)
  assert.match(deskMembers, /visibleScope/)
  assert.match(deskMembers, /roleKey\(e.quote, 'quotation'\)/)
  assert.match(deskMembers, /roleKey\(e.invoice, 'invoice'\)/)
  assert.match(deskMembers, /@submit.prevent="save"/)
  assert.match(invoicePermissionApi, /role: InvoiceAccessRole/)
})

test('view grants support create, expiry edit, status, and revocation', () => {
  assert.match(permissionApi, /expires_at\?: string \| null/)
  assert.match(permissionApi, /updateViewPermissionExpiry/)
  assert.match(viewGrantSection, /ViewGrantForm/)
  assert.match(viewGrantSection, /ViewGrantTable/)
  assert.match(viewGrantForm, /type="datetime-local"/)
  assert.match(viewGrantTable, /permission\.status === 'expired'/)
  assert.match(viewGrantTable, /@click="saveExpiry/)
  assert.match(viewGrantTable, /@click="revoke/)
})

test('existing file authorization remains admin-only but is not mounted in permission center', () => {
  assert.match(quotationApp, /currentTab === 'permissions'/)
  assert.doesNotMatch(
    quotationApp,
    /currentTab === 'permissions' && isViewPermissionAdmin/
  )
  assert.doesNotMatch(sidebar, /v-if="quotationViewPermissionAdmin"/)
  assert.match(permissionPage, /<template v-if="isAdmin">/)
  assert.doesNotMatch(permissionCenter, /ViewPermissionPage/)
  assert.doesNotMatch(deskMembers, /v-html/)
  assert.doesNotMatch(viewGrantSection, /v-html/)
  assert.doesNotMatch(viewGrantForm, /v-html/)
  assert.doesNotMatch(viewGrantTable, /v-html/)
})

test('permission lifecycle copy is complete in both languages', () => {
  for (const copy of [
    english.quotation.pages.permissions,
    chinese.quotation.pages.permissions
  ]) {
    for (const key of [
      'userPermissionsTitle',
      'assignRole',
      'changeRole',
      'expiryLabel',
      'neverExpires',
      'expired',
      'saveExpiry',
      'editFailed',
      'invoiceRoleColumn',
      'invoiceRoleUser',
      'invoiceRoleAdmin'
    ]) {
      assert.equal(typeof copy[key], 'string')
      assert.notEqual(copy[key].trim(), '')
    }
  }
})
