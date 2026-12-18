import { expect, test } from '@playwright/test'

const customerName = '本地验收客户'
const projectName = 'Synthetic bilingual quote'
const itemText = '本地产品真实描述'
const quote = {
  id: 'quote-i18n',
  quote_no: 'QA-I18N-01',
  product_line: 'BDR',
  source_type: 'manual',
  version_current: 1,
  project_name: projectName,
  currency: 'USD',
  quote_date: '2026-12-18',
  expire_date: '2027-01-18',
  client_company: customerName,
  billing_company: customerName,
  contact_person: '张三',
  email: 'customer@example.test',
  created_by_email: 'sales@example.test',
  status: 'generated',
  created_at: '2026-12-18T01:00:00Z',
  updated_at: '2026-12-18T01:00:00Z',
  items: [{
    id: 'item-i18n', type: 'software', item_id: 'I18N-001',
    description: itemText, quantity: 1, unit_price: '100', discount_rate: '0',
  }],
  versions: [],
}

async function setup(page) {
  await page.addInitScript(() => {
    localStorage.setItem('access_token', 'e2e-token')
    if (!localStorage.getItem('userLanguage')) {
      localStorage.setItem('userLanguage', 'en')
    }
  })
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user') {
      return route.fulfill({ json: {
        id: 1,
        username: 'sales',
        email: 'sales@example.test',
        profile: { nickname: 'QA Sales' },
        is_staff: true,
        access_profile: {
          visible_features: ['quotation_management'],
          available_platforms: [
            { key: 'quotation_management', default_path: '/quotation/list' },
          ],
          landing_path: '/quotation/list',
        },
      } })
    }

    const prefix = '/api/v1/quotation'
    const fixtures = {
      [`${prefix}/catalog`]: {
        version: 'i18n-fixture', initialized: true, products: [], services: [],
        discounts: [], product_lines: [{ value: 'BDR', label: 'BDR' }],
        payment_terms: [],
      },
      [`${prefix}/customers/summary`]: { customers: [{
        company: customerName,
        contacts: [
          { name: '张三', email: 'customer@example.test', phone: '', record_count: 1 },
          { name: '李四', email: 'contact@example.test', phone: '', record_count: 1 },
        ],
        record_count: 2,
      }] },
      [`${prefix}/quotations`]: { items: [quote], total: 1 },
      [`${prefix}/quotations/${quote.id}`]: quote,
      [`${prefix}/quotations/form-context`]: {
        customers: [
          { client_company: customerName, contact_person: '张三', email: 'customer@example.test' },
          { client_company: customerName, contact_person: '李四', email: 'contact@example.test' },
        ],
        line_items: [],
      },
    }
    return route.fulfill({ json: fixtures[path] ?? [] })
  })
}

async function switchLanguage(page, language) {
  await page.locator('button').filter({
    has: page.locator('span').getByText(/^(🇺🇸|🇨🇳)$/),
  }).first().click()
  await page.getByRole('button', {
    name: language === 'en' ? /English/ : /简体中文/,
  }).click()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('userLanguage')))
    .toBe(language)
}

async function capture(page, testInfo, name) {
  const path = testInfo.outputPath(`${name}.png`)
  await page.screenshot({ path, animations: 'disabled' })
  await testInfo.attach(name, { path })
}

async function assertNoChineseSystemCopy(page) {
  const visibleText = await page.locator('#app-scroll-stage').innerText()
  const withoutBusinessData = [customerName, itemText, '张三', '李四']
    .reduce((value, business) => value.replaceAll(business, ''), visibleText)
  expect(withoutBusinessData).not.toMatch(/\p{Script=Han}/u)
}

test('workbench navigation, filters, customers and editor follow UI language', async ({
  page,
}, testInfo) => {
  await setup(page)
  await page.goto('/quotation/dashboard')
  await expect(page.locator('#app-header')).toContainText('Quote overview')
  await assertNoChineseSystemCopy(page)

  await page.locator('a[href="/quotation/list"]').first().click()
  await expect(page.getByLabel('Quote filters')).toBeVisible()
  await expect(page.getByText(customerName).first()).toBeVisible()
  await assertNoChineseSystemCopy(page)
  await capture(page, testInfo, 'quotation-list-en')

  await switchLanguage(page, 'zh-CN')
  await expect(page.getByLabel('报价筛选')).toBeVisible()
  await expect(page.getByText(customerName).first()).toBeVisible()
  await capture(page, testInfo, 'quotation-list-zh-CN')
  await switchLanguage(page, 'en')
  await expect(page.getByLabel('Quote filters')).toBeVisible()

  await page.goto('/quotation/customers')
  await expect(page.getByRole('heading', { name: 'Customer records' })).toBeVisible()
  await expect(page.getByText(customerName).first()).toBeVisible()
  await assertNoChineseSystemCopy(page)
  await switchLanguage(page, 'zh-CN')
  await expect(page.locator('#app-header')).toContainText('客户')
  await expect(page.getByText(customerName).first()).toBeVisible()
  await switchLanguage(page, 'en')

  await page.goto('/quotation/create')
  await expect(page.locator('#app-scroll-stage')).toContainText('New Quote')
  await assertNoChineseSystemCopy(page)
  await capture(page, testInfo, 'quotation-create-en')
  await switchLanguage(page, 'zh-CN')
  await expect(page.locator('#app-header')).not.toContainText('New Quote')
  await capture(page, testInfo, 'quotation-create-zh-CN')
})

test('document preview keeps original business text and document language', async ({ page }) => {
  await setup(page)
  await page.goto(`/quotation/details/${quote.id}`)
  await expect(page.getByText(itemText).first()).toBeVisible()
  await expect(page.getByText(customerName).first()).toBeVisible()
  await expect(page.locator('#app-header')).toContainText('Quotation document')
  await assertNoChineseSystemCopy(page)
  await switchLanguage(page, 'zh-CN')
  await expect(page.locator('#app-header')).not.toContainText('Quotation document')
  await expect(page.getByText(itemText).first()).toBeVisible()
  await expect(page.getByText(customerName).first()).toBeVisible()
  await expect(page.getByText('Additional Notes & Disclaimers:').first()).toBeVisible()
})

test('mobile host header shows the localized customer page title', async ({ page }) => {
  await setup(page)
  await page.setViewportSize({ width: 780, height: 850 })
  await page.goto('/quotation/customers')
  await expect(page.getByRole('heading', { level: 1, name: 'Customers' })).toBeVisible()
  await switchLanguage(page, 'zh-CN')
  await expect(page.getByRole('heading', { level: 1, name: '客户中心' })).toBeVisible()
})
