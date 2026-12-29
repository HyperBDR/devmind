import { expect, test } from '@playwright/test'

const prefix = '/api/v1/quotation'
const endpoint = prefix + '/catalog/remarks-templates'
const email = 'remarks-test@example.test'
const standardBody = 'Standard conditions.\n\nPrices exclude tax.'
const licenseBody = 'Software license conditions.\nSupport included.'
const rows = [
  {
    id: 1,
    name: 'Standard terms',
    body: standardBody,
    enabled: true,
    is_default: true
  },
  {
    id: 2,
    name: 'License terms',
    body: licenseBody,
    enabled: true,
    is_default: false
  },
  {
    id: 3,
    name: 'Retired terms',
    body: 'Old text',
    enabled: false,
    is_default: false
  }
]

async function setup(page, language, admin = true) {
  let templates = rows.map((row) => ({ ...row }))
  const writes = []
  await page.addInitScript((language) => {
    localStorage.setItem('access_token', 'e2e-token')
    if (!localStorage.getItem('userLanguage')) {
      localStorage.setItem('userLanguage', language)
    }
  }, language)
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const p = url.pathname.replace(/\/$/, '')
      if (p === '/api/v1/auth/user') {
        return route.fulfill({
          json: {
            id: 1,
            username: 'remarks-qa',
            email,
            is_staff: admin,
            is_superuser: admin,
            profile: { nickname: 'QA Sales' },
            access_profile: {
              visible_features: ['quotation_management'],
              quotation_role: admin ? 'quotation_admin' : 'quotation_user',
              available_platforms: [
                { key: 'quotation_management', default_path: '/quotation/list' }
              ],
              landing_path: '/quotation/list'
            }
          }
        })
      }
      if (p === endpoint && request.method() === 'GET') {
        const manage = admin && url.searchParams.get('manage') === '1'
        return route.fulfill({
          json: templates.filter((x) => manage || x.enabled)
        })
      }
      if (p === endpoint && request.method() === 'POST') {
        const fields = request.postDataJSON()
        const item = { id: 4, ...fields }
        writes.push(fields)
        if (item.is_default)
          templates.forEach((x) => {
            x.is_default = false
          })
        templates.push(item)
        return route.fulfill({ status: 201, json: item })
      }
      if (p.startsWith(endpoint + '/') && request.method() === 'PATCH') {
        const fields = request.postDataJSON()
        const id = Number(p.split('/').pop())
        const item = templates.find((x) => x.id === id)
        writes.push(fields)
        if (fields.is_default)
          templates.forEach((x) => {
            x.is_default = false
          })
        Object.assign(item, fields)
        return route.fulfill({ json: item })
      }
      if (p === prefix + '/catalog')
        return route.fulfill({
          json: {
            version: 'qa',
            initialized: true,
            products: [],
            services: [],
            discounts: [],
            product_lines: [{ value: 'BDR', label: 'HyperBDR' }],
            payment_terms: []
          }
        })
      if (p === prefix + '/quotations/form-context')
        return route.fulfill({
          json: {
            items: [],
            quote_numbers: [],
            line_item_history: [],
            page: 1,
            has_more: false
          }
        })
      if (p === prefix + '/quotations')
        return route.fulfill({ json: { items: [], total: 0 } })
      return route.fulfill({ json: [] })
    }
  )
  return writes
}

for (const language of ['en', 'zh-CN']) {
  const zh = language === 'zh-CN'
  test(
    'quote terms selection, cancellation, draft and locale ' + language,
    async ({ page }) => {
      await setup(page, language, false)
      await page.goto('/quotation/create')
      const selector = page.getByTestId('remarks-template-choice')
      const notes = page.getByPlaceholder(
        zh ? /请手动填写报价补充说明/ : /Notes, disclaimers/
      )
      const menu = page.getByTestId('remarks-template-choice-menu')
      await expect(selector).toBeEnabled()
      await selector.scrollIntoViewIfNeeded()
      await selector.click()
      await expect(menu.getByText(/Standard terms/)).toBeVisible()
      await expect(menu.getByText('Retired terms')).toHaveCount(0)
      const trigger = await selector.boundingBox()
      const panel = await menu.boundingBox()
      expect(panel.y + panel.height).toBeLessThanOrEqual(trigger.y + 1)
      await menu.getByText(/Standard terms/).click()
      await expect(notes).toHaveValue(standardBody)
      await selector.click()
      await menu.getByText('License terms').click()
      await expect(
        page.getByText(
          zh ? '替换补充说明与免责条款？' : 'Replace notes and disclaimers?'
        )
      ).toBeVisible()
      await page
        .getByTestId('remarks-template-replace')
        .getByRole('button', { name: zh ? '取消' : 'Cancel', exact: true })
        .click()
      await expect(notes).toHaveValue(standardBody)
      await expect(selector).toContainText('Standard terms')
      await selector.click()
      await menu.getByText('License terms').click()
      await page
        .getByRole('button', {
          name: zh ? '替换正文' : 'Replace text',
          exact: true
        })
        .click()
      await expect(notes).toHaveValue(licenseBody)
      await notes.fill(licenseBody + '\nManual note')
      await expect
        .poll(() =>
          page.evaluate(
            (key) => localStorage.getItem(key),
            'qmp_create_quote_draft_' + email
          )
        )
        .toContain('Manual note')
      await page.reload()
      await expect(notes).toHaveValue(licenseBody + '\nManual note')
      await page.getByTitle(/^(Language|语言)$/).click()
      await page
        .getByRole('button', { name: zh ? /English/ : /简体中文/ })
        .click()
      await expect(
        page.getByPlaceholder(
          zh ? /Notes, disclaimers/ : /请手动填写报价补充说明/
        )
      ).toHaveValue(licenseBody + '\nManual note')
    }
  )

  test('admin shared terms management ' + language, async ({ page }) => {
    const writes = await setup(page, language)
    await page.goto('/quotation/catalog')
    await page.getByTestId('remarks-template-catalog').click()
    const table = page.getByTestId('remarks-template-table')
    const getRow = (name) => table.getByRole('row').filter({ hasText: name })
    await expect(getRow('Retired terms')).toBeVisible()
    await getRow('License terms')
      .getByRole('button', {
        name: zh ? '设为默认' : 'Set default',
        exact: true
      })
      .click()
    await expect(getRow('License terms')).toContainText(
      zh ? '默认模板' : 'Default'
    )
    await getRow('Standard terms')
      .getByRole('button', { name: zh ? '停用' : 'Disable', exact: true })
      .click()
    await expect(getRow('Standard terms')).toContainText(
      zh ? '已停用' : 'Disabled'
    )
    await page
      .getByRole('button', { name: zh ? '新建模板' : 'New template' })
      .click()
    const dialog = page.getByTestId('remarks-edit-modal')
    await dialog.locator('input[required]').fill('Migration terms')
    await dialog.locator('textarea').fill('Preserve line breaks.\nSecond line.')
    await dialog
      .getByRole('button', { name: zh ? '保存模板' : 'Save template' })
      .click()
    await expect(getRow('Migration terms')).toBeVisible()
    await getRow('Migration terms')
      .getByRole('button', { name: zh ? '编辑' : 'Edit' })
      .click()
    await dialog.locator('textarea').fill('Updated migration terms.')
    await dialog
      .getByRole('button', { name: zh ? '保存模板' : 'Save template' })
      .click()
    await expect(getRow('Migration terms')).toContainText(
      'Updated migration terms.'
    )
    expect(writes).toContainEqual({ is_default: true })
    expect(writes).toContainEqual({ enabled: false })
  })
}

test('template toolbar and table geometry remain stable across UI locales', async ({
  page
}) => {
  await setup(page, 'en')
  await page.goto('/quotation/catalog')
  await page.getByTestId('remarks-template-catalog').click()
  const table = page.getByTestId('remarks-template-table')
  await expect(table.getByRole('row')).toHaveCount(4)
  const measure = () =>
    page.evaluate(() => {
      const box = (el) => {
        const r = el.getBoundingClientRect()
        return [r.x, r.y, r.width, r.height]
      }
      const header = document.querySelector(
        '[data-testid="remarks-template-header"]'
      )
      const table = document.querySelector(
        '[data-testid="remarks-template-table"]'
      )
      return [
        box(header),
        box(header.querySelector('input')),
        box(document.querySelector('[data-testid="remarks-template-new"]')),
        box(table),
        ...Array.from(table.querySelectorAll('th, tbody tr')).map(box)
      ]
    })
  async function switchTo(language) {
    await page.getByTitle(/^(Language|语言)$/).click()
    await page
      .getByRole('button', { name: language === 'en' ? /English/ : /简体中文/ })
      .click()
    await expect(page.getByTestId('remarks-template-new')).toHaveText(
      language === 'en' ? 'New template' : '新建模板'
    )
  }
  for (const width of [1280, 1440, 1536, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    const en = await measure()
    await switchTo('zh-CN')
    const zh = await measure()
    expect(zh.length).toEqual(en.length)
    for (let i = 0; i < en.length; i++) {
      for (let j = 0; j < 4; j++) {
        expect(
          Math.abs(en[i][j] - zh[i][j]),
          'layout width=' + width + ', item=' + i + ', dimension=' + j
        ).toBeLessThanOrEqual(1)
      }
    }
    await switchTo('en')
  }
})

test('an already-open quote refreshes changed and disabled templates before applying', async ({
  page
}) => {
  await setup(page, 'en')
  await page.goto('/quotation/create')
  const selector = page.getByTestId('remarks-template-choice')
  await expect(selector).toBeEnabled()
  const notes = page.getByPlaceholder(/Notes, disclaimers/)
  const fresh = { ...rows[0], body: 'Revised terms', name: 'Updated standard' }
  let queried = 0
  await page.route(
    (url) => url.pathname === endpoint,
    async (route) => {
      queried++
      await route.fulfill({ json: [fresh] })
    }
  )
  await selector.click()
  const menu = page.getByTestId('remarks-template-choice-menu')
  await expect(menu.getByText(/Updated standard/)).toBeVisible()
  await expect(menu.getByText('License terms')).toHaveCount(0)
  await menu.getByText(/Updated standard/).click()
  await expect(notes).toHaveValue('Revised terms')
  expect(queried).toBeGreaterThan(0)
})
