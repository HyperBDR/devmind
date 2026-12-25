import { expect, test } from '@playwright/test'

const admin = {
  id: 1,
  username: 'desk-admin',
  email: 'admin@example.test',
  is_staff: false,
  is_superuser: false,
  access_profile: {
    visible_features: ['quotation_management'],
    available_platforms: [
      { key: 'quotation_management', default_path: '/quotation/dashboard' }
    ],
    landing_path: '/quotation/dashboard',
    quotation_role: 'quotation_admin'
  }
}
const base = {
  eligible: true,
  automatic: false,
  quote: 'quotation_user',
  invoice: 'invoice_user',
  quote_all: false,
  invoice_all: false,
  credit_enabled: true,
  mode: 'default',
  limits: {},
  discount: '0'
}
const fallback = {
  source: 'default',
  plans: [],
  conflict: false,
  group_names: []
}
const plan = {
  id: 1,
  name: 'Sales policy',
  description: '',
  active: true,
  revision: 1,
  limits: { USD: '10000.00' },
  discount: '20.00',
  unrestricted: false,
  trigger_mode: 'any'
}

async function switchLanguage(page, language, insideDrawer = false) {
  if (insideDrawer) {
    // Same application preference action without dismissing the drawer.
    await page.evaluate((lang) => {
      const pinia =
        document.querySelector('#app').__vue_app__.config.globalProperties
          .$pinia
      return pinia._s.get('preferences').setLanguage(lang, false)
    }, language)
  } else {
    await page
      .locator('button')
      .filter({
        has: page.locator('span').getByText(/^(🇺🇸|🇨🇳)$/)
      })
      .first()
      .click()
    await page
      .getByRole('button', { name: language === 'en' ? /English/ : /简体中文/ })
      .click()
  }
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem('userLanguage')))
    .toBe(language)
}

for (const language of ['en', 'zh-CN']) {
  test(
    'rule center and read-only member permissions ' + language,
    async ({ page }, testInfo) => {
      const users = Array.from({ length: 12 }, (_, i) => ({
        ...base,
        ...(i === 0 ? { quote_all: null, invoice_all: null } : {}),
        id: i + 2,
        name: 'Sales QA ' + (i + 1),
        email: 'sales' + i + '@example.test'
      }))
      const auth = {
        plans: [],
        groups: [],
        members: Object.fromEntries(users.map((u) => [u.id, fallback])),
        default_plan: null,
        revision: 1
      }
      const calls = [],
        roleCalls = [],
        tokenCalls = [],
        legacyWorkspaceCalls = []
      const otherLanguage = language === 'en' ? 'zh-CN' : 'en'
      const personal = (p) => ({
        source: 'personal',
        plans: [p],
        conflict: false,
        group_names: []
      })
      const matching = (e, p) =>
        p === 'exempt' ? e.plans[0]?.unrestricted : e.plans[0]?.id === p
      await page.setViewportSize({
        width: language === 'en' ? 1440 : 1920,
        height: language === 'en' ? 900 : 1080
      })
      await page.addInitScript((lang) => {
        localStorage.setItem('access_token', 'desk-test-token')
        localStorage.setItem('userLanguage', lang)
      }, language)
      await page.route('**/api/v1/**', async (route) => {
        const request = route.request()
        const p = new URL(request.url()).pathname.replace(/\/$/, '')
        if (p === '/api/v1/auth/user') return route.fulfill({ json: admin })
        if (
          [
            '/api/v1/quotation/access-requests',
            '/api/v1/quotation/view-permissions',
            '/api/v1/quotation/upload-permissions',
            '/api/v1/quotation/memberships',
            '/api/v1/invoice/access-permissions'
          ].includes(p)
        ) {
          legacyWorkspaceCalls.push(p)
          return route.fulfill({ json: {} })
        }
        if (p === '/api/v1/mcp/robots' && request.method() === 'POST') {
          tokenCalls.push(request.postDataJSON())
          return route.fulfill({
            json: {
              token: 'mock-token-only',
              scopes: ['quotation:read'],
              expires_at: '2027-03-25T06:00:00Z'
            }
          })
        }
        if (p === '/api/v1/quotation/desk/members')
          return route.fulfill({ json: users })
        if (
          p === '/api/v1/quotation/desk/members/2' &&
          request.method() === 'PUT'
        ) {
          const data = request.postDataJSON()
          roleCalls.push(data)
          auth.revision++
          users[0] = { ...users[0], ...data }
          return route.fulfill({ json: users[0] })
        }
        if (p === '/api/v1/quotation/desk/authorizations') {
          if (request.method() === 'GET') return route.fulfill({ json: auth })
          const data = request.postDataJSON()
          calls.push(data)
          const args = data.payload
          if (args.revision !== auth.revision) {
            return route.fulfill({
              status: 400,
              json: {
                detail: 'Stale authorization. Refresh member permissions.'
              }
            })
          }
          const exempt = args.kind === 'exempt'
          const id = exempt ? 99 : args.plan_id || 1
          const previous = auth.plans.find((p) => p.id === id)
          const next = exempt
            ? {
                ...plan,
                id,
                name: 'No approval required',
                limits: {},
                discount: null,
                unrestricted: true
              }
            : { ...plan, ...args.rule, id }
          const changed = users.filter(
            (u) =>
              args.user_ids.includes(u.id) ||
              matching(auth.members[u.id], exempt ? 'exempt' : id)
          )
          const impact = changed.map((u) => ({
            id: u.id,
            name: u.name,
            before: auth.members[u.id],
            after: args.user_ids.includes(u.id) ? personal(next) : fallback,
            changed: true
          }))
          if (data.confirm) {
            if (previous) Object.assign(previous, next)
            else auth.plans.push(next)
            for (const row of impact) auth.members[row.id] = row.after
            auth.revision++
            return route.fulfill({ json: { applied: true, impact } })
          }
          return route.fulfill({ json: { token: 'preview-token', impact } })
        }
        return route.fulfill({ json: [] })
      })
      await page.goto('/quotation/permissions')
      const row = page.getByRole('row', { name: /Sales QA 1 sales0/ })
      await expect(row).toBeVisible()
      await expect(row).toContainText(language === 'en' ? 'Own only' : '仅自己')
      await expect(row).not.toContainText(/Existing access|原有权限/)
      await expect(
        page.getByRole('tab', { name: /Member permissions|成员权限/ })
      ).toHaveAttribute('aria-selected', 'true')
      // Exercise the actual header language control on the same loaded page.
      await switchLanguage(page, otherLanguage)
      await expect(
        page.getByRole('tab', {
          name: otherLanguage === 'en' ? 'Member permissions' : '成员权限'
        })
      ).toBeVisible()
      await expect(row).toContainText(
        otherLanguage === 'en' ? 'User' : '普通用户'
      )
      await expect(row).toContainText(
        otherLanguage === 'en' ? 'Own only' : '仅自己'
      )
      await switchLanguage(page, language)
      await expect(
        page.getByText(
          /^(File and folder access|文件和目录授权|Existing file and access grants|原有文件和访问授权)$/
        )
      ).toHaveCount(0)
      await expect(page.locator('.workspace-access-table')).toHaveCount(0)
      expect(legacyWorkspaceCalls).toEqual([])
      await expect(page.locator('.accessTable tbody tr')).toHaveCount(10)
      await page.setViewportSize({ width: 1280, height: 720 })
      const pageSize = page.getByTestId('desk-page-size')
      await pageSize.scrollIntoViewIfNeeded()
      await pageSize.evaluate((el) => el.scrollIntoView({ block: 'end' }))
      await pageSize.click()
      const sizeMenu = page.getByTestId('desk-page-size-menu')
      await expect(sizeMenu).toBeVisible()
      const triggerBox = await pageSize.boundingBox()
      const menuBox = await sizeMenu.boundingBox()
      expect(menuBox.y).toBeGreaterThanOrEqual(0)
      expect(menuBox.y + menuBox.height).toBeLessThanOrEqual(triggerBox.y + 1)
      await expect(
        sizeMenu.getByRole('button', { name: '50', exact: true })
      ).toBeVisible()
      await sizeMenu.getByRole('button', { name: '20', exact: true }).click()
      await expect(page.locator('.accessTable tbody tr')).toHaveCount(12)
      await pageSize.click()
      await sizeMenu.getByRole('button', { name: '10', exact: true }).click()
      await expect(page.locator('.accessTable tbody tr')).toHaveCount(10)
      await page.setViewportSize({
        width: language === 'en' ? 1440 : 1920,
        height: language === 'en' ? 900 : 1080
      })
      await page.getByRole('button', { name: /^(Next|下一页)$/ }).click()
      await expect(page.locator('.accessTable tbody tr')).toHaveCount(2)
      await page.getByRole('button', { name: /^(Previous|上一页)$/ }).click()
      await page.getByTestId('desk-module-filter').click()
      await page
        .getByTestId('desk-module-filter-menu')
        .getByRole('button', { name: /^(Invoice|发票)$/ })
        .click()
      await page.getByTestId('desk-role-filter').click()
      await page
        .getByTestId('desk-role-filter-menu')
        .getByRole('button', { name: /^(Admin|管理员)$/ })
        .click()
      await expect(row).toBeHidden()
      await page.getByRole('button', { name: /^(Reset|重置)$/ }).click()
      await row.getByRole('button', { name: /^(Edit|编辑)$/ }).click()
      const dialog = page.getByRole('dialog')
      await expect(dialog).toContainText(/Read only|只读/)
      await expect(dialog.locator('.readonly-rule')).toContainText(
        /All quotes require approval|全部审批/
      )
      await expect(dialog.locator('input[type=radio]')).toHaveCount(0)
      // An open drawer updates without losing its active member or controls.
      await switchLanguage(page, otherLanguage, true)
      await expect(dialog).toContainText(
        otherLanguage === 'en' ? 'Edit member permissions' : '编辑成员权限'
      )
      await expect(dialog.locator('.readonly-rule')).toContainText(
        otherLanguage === 'en' ? 'All quotes require approval' : '全部审批'
      )
      await switchLanguage(page, language, true)

      await expect(
        dialog.getByRole('button', { name: /Generate token|生成 Token/ })
      ).toBeVisible()
      await page.getByTestId('desk-quote-role').click()
      await page
        .getByTestId('desk-quote-role-menu')
        .getByRole('button', { name: /^(Admin|管理员)$/ })
        .click()
      await expect(page.getByTestId('desk-quote-scope')).toBeDisabled()
      await dialog.getByRole('switch').click()
      await dialog.getByRole('button', { name: /^(Save|保存)$/ }).click()
      await expect(dialog).toHaveCount(0)
      expect(roleCalls[0]).toMatchObject({
        quote: 'quotation_admin',
        invoice_all: null,
        credit_enabled: false
      })
      expect(roleCalls[0]).not.toHaveProperty('authorization')
      await switchLanguage(page, otherLanguage)
      await expect(page.getByRole('status')).toContainText(
        otherLanguage === 'en' ? 'Permissions saved for' : '已保存权限'
      )
      await switchLanguage(page, language)

      await page.getByRole('tab', { name: /Approval rules|审批规则/ }).click()
      await expect(page.locator('.ruleTable tbody tr')).toHaveCount(2)
      await page.getByRole('button', { name: /^(New rule|新建规则)$/ }).click()
      await dialog.getByLabel(/Rule name|规则名称/).fill('Sales policy')
      await dialog.getByRole('button', { name: /Save rule|保存规则/ }).click()
      await expect(dialog.getByRole('alert')).toContainText(
        language === 'en'
          ? 'Enter a rule name and at least one valid limit'
          : '请输入规则名称并设置至少一项有效上限'
      )
      await switchLanguage(page, otherLanguage, true)
      await expect(dialog.getByRole('alert')).toContainText(
        otherLanguage === 'en'
          ? 'Enter a rule name and at least one valid limit'
          : '请输入规则名称并设置至少一项有效上限'
      )
      await switchLanguage(page, language, true)

      await dialog.getByRole('spinbutton', { name: 'USD' }).fill('10000')
      await dialog
        .getByRole('spinbutton', { name: /Maximum discount|最大折扣/ })
        .fill('20')
      await dialog
        .getByRole('button', { name: /Both limits exceeded|同时超限/ })
        .click()
      await dialog
        .getByRole('checkbox', { name: 'Sales QA 1', exact: true })
        .check()
      await dialog.getByRole('searchbox').fill('Sales QA 12')
      await dialog
        .getByRole('checkbox', { name: 'Sales QA 12', exact: true })
        .check()
      await dialog.getByRole('searchbox').fill('')
      await expect(
        dialog.getByRole('checkbox', { name: 'Sales QA 1', exact: true })
      ).toBeChecked()
      await switchLanguage(page, otherLanguage, true)
      await expect(
        dialog.getByLabel(otherLanguage === 'en' ? 'Rule name' : '规则名称')
      ).toHaveValue('Sales policy')
      await expect(dialog.getByRole('spinbutton', { name: 'USD' })).toHaveValue(
        '10000'
      )
      await expect(
        dialog.getByRole('checkbox', { name: 'Sales QA 1', exact: true })
      ).toBeChecked()
      await expect(dialog).toContainText(
        otherLanguage === 'en' ? '2 members selected' : '已选 2 人'
      )
      await switchLanguage(page, language, true)
      await dialog.screenshot({ path: testInfo.outputPath('new-rule.png') })
      await dialog.getByRole('button', { name: /Save rule|保存规则/ }).click()
      await expect(dialog).toContainText(/Review changes|确认变更/)
      expect(calls[0]).toMatchObject({
        operation: 'save_rule',
        payload: {
          kind: 'conditional',
          user_ids: [2, 13],
          rule: { trigger_mode: 'all', limits: { USD: 10000 }, discount: 20 }
        }
      })
      expect(calls[0]).not.toHaveProperty('confirm')
      await expect(dialog).toContainText('USD 10,000')
      await expect(dialog).toContainText('20%')
      await switchLanguage(page, otherLanguage, true)
      await expect(dialog).toContainText(
        otherLanguage === 'en' ? 'Review changes' : '确认变更'
      )
      await switchLanguage(page, language, true)

      await dialog
        .getByRole('button', { name: /Confirm change|确认变更/ })
        .click()
      await expect(dialog).toHaveCount(0)
      const ruleRow = page.getByRole('row', { name: /Sales policy/ })
      await expect(ruleRow).toContainText('10,000')
      await expect(ruleRow).toContainText(/2 members|2 人/)
      await ruleRow.getByRole('button', { name: /^(Edit|编辑)$/ }).click()
      await expect(
        dialog.getByRole('checkbox', { name: 'Sales QA 1', exact: true })
      ).toBeChecked()
      await dialog
        .getByRole('checkbox', { name: 'Sales QA 12', exact: true })
        .uncheck()
      await dialog.getByRole('button', { name: /Save rule|保存规则/ }).click()
      await dialog
        .getByRole('button', { name: /Confirm change|确认变更/ })
        .click()
      await expect(ruleRow).toContainText(/1 member|1 人/)
      await page.screenshot({ path: testInfo.outputPath('rules-table.png') })
      const exemptRow = page.getByRole('row', {
        name: /No approval required|免审批/
      })
      await exemptRow
        .getByRole('button', { name: /Edit members|编辑成员/ })
        .click()
      await dialog
        .getByRole('checkbox', { name: 'Sales QA 12', exact: true })
        .check()
      await dialog.getByRole('button', { name: /Save rule|保存规则/ }).click()
      await dialog
        .getByRole('button', { name: /Confirm change|确认变更/ })
        .click()
      await expect(exemptRow).toContainText(/1 member|1 人/)
      await page
        .getByRole('tab', { name: /Member permissions|成员权限/ })
        .click()
      await row.getByRole('button', { name: /^(Edit|编辑)$/ }).click()
      await expect(dialog.locator('.readonly-rule')).toContainText(
        'Sales policy'
      )
      await expect(dialog.locator('.readonly-rule')).toContainText('USD 10,000')
      await expect(dialog.locator('.readonly-rule')).toContainText('20%')
      await expect(dialog.locator('.readonly-rule input')).toHaveCount(0)
      const systemCopy = await dialog.innerText()
      expect(systemCopy).not.toContain('quotation.permissionCenter.')
      if (language === 'en') expect(systemCopy).not.toMatch(/\p{Script=Han}/u)
      await dialog.screenshot({ path: testInfo.outputPath('member.png') })
      // Token request is fully intercepted; no real credential is issued.
      await dialog
        .getByRole('button', { name: /Generate token|生成 Token/ })
        .click()
      const tokenModal = page.locator('.token-modal')
      await expect(tokenModal).toBeVisible()
      await expect(tokenModal.locator('.role')).toHaveCount(1)
      expect(tokenCalls).toEqual([
        { name: 'MCP - Sales QA 1', user_id: 2, expires_in_days: 90 }
      ])
      await switchLanguage(page, otherLanguage, true)
      await expect(tokenModal).toContainText(
        otherLanguage === 'en' ? 'Expires in 90 days' : '有效期 90 天'
      )
      await expect(tokenModal).toContainText(
        otherLanguage === 'en' ? 'Shown only once' : '仅显示一次'
      )
      await switchLanguage(page, language, true)
      await tokenModal.getByRole('button', { name: /^(Close|关闭)$/ }).click()

      await dialog.getByRole('button', { name: /^(Cancel|取消)$/ }).click()
      expect(roleCalls).toHaveLength(1)
    }
  )
}

test('quotation viewer cannot navigate to the create page or see its menu', async ({
  page
}) => {
  const viewer = {
    ...admin,
    id: 99,
    username: 'viewer-qa',
    access_profile: {
      ...admin.access_profile,
      quotation_role: 'quotation_viewer'
    }
  }
  await page.addInitScript(() => {
    localStorage.setItem('access_token', 'viewer-test-token')
    localStorage.setItem('userLanguage', 'en')
  })
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user') return route.fulfill({ json: viewer })
    if (path === '/api/v1/quotation/quotations')
      return route.fulfill({ json: { items: [], total: 0, total_pages: 0 } })
    return route.fulfill({ json: [] })
  })
  await page.goto('/quotation/create')
  await expect(page).toHaveURL(/\/quotation\/list$/)
  await expect(
    page.locator('.quotation-sidebar').getByText('New Quote', { exact: true })
  ).toHaveCount(0)
})
