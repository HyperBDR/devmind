import { expect, test } from '@playwright/test'

const email = 'description-qa@example.test'
const quote = {
  id: 'description-quote',
  quote_no: 'QA-DESC-001',
  source_type: 'manual',
  version_current: 1,
  product_line: 'BDR',
  project_name: 'Description fixture',
  currency: 'USD',
  quote_date: '2026-12-18',
  expire_date: '2027-01-18',
  client_company: '示例客户公司',
  contact_person: '示例联系人',
  email: 'customer@example.test',
  created_by_email: email,
  status: 'generated',
  created_at: '2026-12-18T08:00:00Z',
  updated_at: '2026-12-18T08:00:00Z',
  items: [
    { id: 'line-a', type: 'Software', description: '保留真实的中文软件描述', qty: 2, list_price: 100 },
    { id: 'line-b', type: 'Other', description: 'No description', qty: 1, list_price: 200 },
  ],
  versions: [],
}
const quotePath = '/api/v1/quotation/quotations'
const descriptionField = 'line-item-description-input'

async function setup(page, initialLanguage, initialProducts = []) {
  const state = { catalogWrites: [], quoteWrites: [], hidden: [], rejectHide: false, prices: [] }
  let catalog = {
    version: 'description-fixture',
    initialized: true,
    products: initialProducts,
    services: [],
    discounts: [],
    product_lines: [{ value: 'BDR', label: 'HyperBDR' }],
    payment_terms: [],
  }
  await page.addInitScript((locale) => {
    localStorage.setItem('access_token', 'e2e-token')
    if (!localStorage.getItem('userLanguage')) {
      localStorage.setItem('userLanguage', locale)
    }
  }, initialLanguage)
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user') {
      return route.fulfill({ json: {
        id: 1,
        username: 'description-qa',
        email,
        is_staff: true,
        profile: { nickname: 'QA Sales' },
        access_profile: {
          visible_features: ['quotation_management'],
          available_platforms: [
            { key: 'quotation_management', default_path: '/quotation/list' },
          ],
          landing_path: '/quotation/list',
        },
      } })
    }
    if (path === '/api/v1/quotation/catalog') {
      if (request.method() === 'PUT') {
        const next = request.postDataJSON()
        state.catalogWrites.push(next)
        catalog = { ...catalog, ...next }
      }
      return route.fulfill({ json: catalog })
    }
    if (path === quotePath) {
      if (request.method() === 'POST') {
        const payload = request.postDataJSON()
        state.quoteWrites.push(payload)
        for (const item of payload.items || []) {
          if (!item.remember_list_price) continue
          const candidate_key = item.price_candidate_key || 'history:' + item.description.toLowerCase()
          const category = item.type === 'Software' ? 'Software' : 'Others'
          const currency = item.currency || payload.currency
          state.prices = state.prices.filter(entry =>
            entry.candidate_key !== candidate_key || entry.category !== category || entry.currency !== currency)
          state.prices.push({ category, currency, candidate_key,
            candidate_label: item.description, entered_price: String(item.list_price) })
        }
        return route.fulfill({ json: { ...quote, ...payload, id: 'generated-description-quote' } })
      }
      return route.fulfill({ json: { items: [quote], total: 1 } })
    }
    if (path === quotePath + '/description-prices') {
      return route.fulfill({ json: state.prices })
    }
    if (path === quotePath + '/hidden-descriptions') {
      if (request.method() !== 'POST') return route.fulfill({ json: state.hidden })
      if (state.rejectHide) return route.fulfill({ status: 500 })
      state.hidden.push(request.postDataJSON())
      return route.fulfill({ status: 204 })
    }
    if (path === quotePath + '/form-context') {
      return route.fulfill({ json: {
        items: [],
        quote_numbers: [quote.quote_no],
        line_item_history: [{
          type: 'Software',
          description: '技术支持。 VM Quantity: 1 - 25. Cost: 2,300.50.',
          list_price: 2300.5,
          currency: 'USD',
        }, {
          type: 'Other',
          description: '技术支持。 VM Quantity: 1 - 25. Cost: 2,300.50.',
          list_price: 2300.5,
          currency: 'USD',
        }],
        page: 1,
        has_more: false,
      } })
    }
    if (path === quotePath + '/generated-description-quote/generate'
      || path === quotePath + '/generated-description-quote') {
      return route.fulfill({ json: {
        ...quote,
        ...state.quoteWrites.at(-1),
        id: 'generated-description-quote',
        status: 'generated',
      } })
    }
    if (path === quotePath + '/' + quote.id) return route.fulfill({ json: quote })
    return route.fulfill({ json: [] })
  })
  return state
}

async function selectLanguage(page, locale) {
  await page.getByTitle(/^(Language|语言)$/).click()
  const language = locale === 'en' ? /English/ : /简体中文/
  await page.getByRole('button', { name: language }).click()
  await expect.poll(
    () => page.evaluate(() => localStorage.getItem('userLanguage')),
  ).toBe(locale)
}

async function addCatalogEntry(page, { name, description, others = false }) {
  const category = others ? 'services' : 'products'
  await page.locator('[data-catalog-child="' + category + '"]').click()
  await page.locator('[data-catalog-add]').click()
  const form = page.locator('#catalog-manager-root form')
  await form.locator('input:not([type])').fill(name)
  await form.locator('input[type=number]').first().fill('100')
  if (description !== undefined) await form.locator('textarea').fill(description)
  await form.locator('button[type=submit]').click()
}

async function capture(page, testInfo, name) {
  const path = testInfo.outputPath(name + '.png')
  await page.screenshot({ path })
  await testInfo.attach(name, { path })
}

for (const [initial, next, emptyLabel, otherLabel] of [
  ['zh-CN', 'en', '无详细描述内容', 'No description'],
  ['en', 'zh-CN', 'No description', '无详细描述内容'],
]) {
  test('empty software created in ' + initial + ' stays empty in ' + next, async ({ page }, testInfo) => {
    const state = await setup(page, initial)
    await page.goto('/quotation/catalog')
    await addCatalogEntry(page, { name: 'QA-Empty-Product' })
    await addCatalogEntry(page, { name: 'QA-Chinese-Product', description: '中文维护与支持，不翻译' })
    await expect.poll(() => Object.fromEntries(
      (state.catalogWrites.at(-1)?.products || [])
        .map(({ name, description }) => [name, description]),
    )).toEqual({
      'QA-Empty-Product': '',
      'QA-Chinese-Product': '中文维护与支持，不翻译',
    })
    const emptyRow = page.getByRole('row').filter({ hasText: 'QA-Empty-Product' })
    await expect(emptyRow.getByText(emptyLabel, { exact: true })).toBeVisible()
    await capture(page, testInfo, 'catalog-' + initial)
    await selectLanguage(page, next)
    await expect(emptyRow.getByText(otherLabel, { exact: true })).toBeVisible()
    await expect(page.getByText('中文维护与支持，不翻译', { exact: true })).toBeVisible()

    await page.goto('/quotation/create')
    const description = page.getByTestId(descriptionField)
    await description.click()
    const options = page.getByTestId(descriptionField + '-history')
    await expect(options.getByText(emptyLabel, { exact: true })).toHaveCount(0)
    await expect(options.getByText(otherLabel, { exact: true })).toHaveCount(0)
    await options.getByText('QA-Empty-Product', { exact: true }).click()
    await expect(description).toHaveValue('QA-Empty-Product')
    await page.getByTestId('customer-company-input').fill('合成报价客户')
    await page.getByTestId('customer-contact-input').fill('合成联系人')
    await page.getByTestId('customer-email-input').fill('buyer@example.test')
    await page.getByPlaceholder(/^(Full project name for this quote|请输入本次报价对应的项目全称)$/)
      .fill('Catalog description verification')
    await page.getByRole('button', { name: /^(Save Quote|保存报价单)$/ }).click()
    await expect.poll(() => state.quoteWrites.at(-1)?.items[0]?.description)
      .toBe('QA-Empty-Product')
    expect(state.quoteWrites.at(-1)?.client_company).toBe('合成报价客户')
    expect(state.quoteWrites.at(-1)?.will_generate).toBe(true)
    await expect(page).toHaveURL(/\/quotation\/details\/generated-description-quote$/)
  })
}

test('Others keep empty descriptions and the opposite locale renders the empty state', async ({ page }) => {
  const state = await setup(page, 'en')
  await page.goto('/quotation/catalog')
  await addCatalogEntry(page, { name: 'QA-Empty-Service', description: '  ', others: true })
  await expect.poll(() => state.catalogWrites.at(-1)?.services[0]?.description).toBe('')
  const row = page.getByRole('row').filter({ hasText: 'QA-Empty-Service' })
  await expect(row.getByText('No details', { exact: true })).toBeVisible()
  await selectLanguage(page, 'zh-CN')
  await expect(row.getByText('无详细说明', { exact: true })).toBeVisible()

  await page.goto('/quotation/create')
  await page.getByTestId('line-item-category-select').click()
  await page.getByTestId('line-item-category-select-menu')
    .getByRole('button', { name: '其他服务', exact: true }).click()
  const description = page.getByTestId(descriptionField)
  await description.click()
  const options = page.getByTestId(descriptionField + '-history')
  await expect(options.getByText('无详细说明', { exact: true })).toHaveCount(0)
  await options.getByText('QA-Empty-Service', { exact: true }).click()
  await expect(description).toHaveValue('QA-Empty-Service')
})

test('quote draft, editing, and copying preserve business descriptions and customer data', async ({ page }) => {
  const state = await setup(page, 'en')
  await page.goto('/quotation/create')
  const customer = page.getByTestId('customer-company-input')
  const description = page.getByTestId(descriptionField)
  await customer.fill('草稿专用客户名')
  await description.click()
  await page.getByTestId(descriptionField + '-history').getByText(/技术支持.*VM Quantity/).click()
  await expect(description).toHaveValue('技术支持。')
  const draftKey = 'qmp_create_quote_draft_' + email
  await expect.poll(() => page.evaluate((key) => localStorage.getItem(key), draftKey))
    .toContain('技术支持。')
  await selectLanguage(page, 'zh-CN')
  await page.reload()
  await expect(customer).toHaveValue('草稿专用客户名')
  await expect(description).toHaveValue('技术支持。')
  await selectLanguage(page, 'en')

  for (const title of ['Edit quote', 'Copy quote']) {
    await page.goto('/quotation/list')
    await page.getByRole('row').filter({ hasText: quote.quote_no })
      .getByTitle(title, { exact: true }).click()
    await expect(page).toHaveURL(/\/quotation\/create/)
    await expect(customer).toHaveValue(quote.client_company)
    await expect(description.nth(0)).toHaveValue(quote.items[0].description)
    await expect(description.nth(1)).toHaveValue(quote.items[1].description)
  }
  expect(state.quoteWrites).toEqual([])
})

test('description × hides only the selected category without editing a quote', async ({ page }, testInfo) => {
  const state = await setup(page, 'en')
  await page.goto('/quotation/create')
  const description = page.getByTestId(descriptionField).first()
  const dropdown = page.getByTestId(descriptionField + '-history')
  const hide = dropdown.getByRole('button', { name: /^Remove 技术支持/ })
  await description.click()
  await expect(hide).toBeVisible()
  const row = dropdown.locator('li').filter({
    has: page.getByRole('button', { name: /^Remove 技术支持/ }),
  })
  const choice = row.locator('.qmp-dropdown-option')
  const idleBackground = await row.evaluate((el) => getComputedStyle(el).backgroundColor)
  await choice.hover()
  await expect(row).not.toHaveCSS('background-color', idleBackground)
  await expect(choice).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await hide.hover()
  await expect(row).not.toHaveCSS('background-color', idleBackground)
  await choice.hover()
  await capture(page, testInfo, 'description-remove-icon')

  page.once('dialog', (d) => d.dismiss())
  await hide.press('Enter')
  await expect(hide).toBeVisible()
  expect(state.hidden).toEqual([])
  await expect(description).toHaveValue('')

  state.rejectHide = true
  page.on('dialog', async function handle(d) {
    if (d.type() === 'confirm') await d.accept()
    else {
      expect(d.message()).toContain('Please try again')
      await d.accept()
      page.off('dialog', handle)
    }
  })
  await hide.click()
  await expect(hide).toBeEnabled()
  expect(state.hidden).toEqual([])
  await expect(description).toHaveValue('')

  state.rejectHide = false
  page.once('dialog', (d) => d.accept())
  await hide.click()
  await expect(hide).toHaveCount(0)
  await expect(description).toHaveValue('')
  expect(state.hidden[0].category).toBe('Software')

  await page.reload()
  await description.click()
  await expect(hide).toHaveCount(0)
  await page.goto('/quotation/list')
  await page.getByRole('row').filter({ hasText: quote.quote_no })
    .getByTitle('Edit quote', { exact: true }).click()
  await expect(description).toHaveValue(quote.items[0].description)
  await selectLanguage(page, 'zh-CN')
  const otherDescription = page.getByTestId(descriptionField).nth(1)
  await otherDescription.click()
  const otherRemove = dropdown.getByRole('button', { name: /^从我的候选列表移除 技术支持/ })
  await expect(otherRemove).toBeVisible()
  page.once('dialog', (d) => d.accept())
  await otherRemove.click()
  await expect(otherRemove).toHaveCount(0)
  await expect(otherDescription).toHaveValue(quote.items[1].description)
  expect(state.hidden[1].category).toBe('Others')
  expect(state.quoteWrites).toEqual([])
  expect(state.catalogWrites).toEqual([])
})

test('saved manual price is reused exactly and only quantity rejects fractions', async ({ page }) => {
  const state = await setup(page, 'en')
  await page.goto('/quotation/create')
  const description = page.getByTestId(descriptionField)
  const option = page.getByTestId(descriptionField + '-history')
  const price = page.getByTestId('quote-item-list-price-input')
  const qty = page.getByTestId('quote-item-qty-input')
  const discount = page.getByTestId('quote-item-discount-input')
  await description.click()
  await option.getByText(/技术支持。 VM Quantity:/).click()
  await expect(price).toHaveValue('2300.5')
  await price.fill('55.1234')
  await discount.fill('12.3456')
  await qty.fill('1.5')
  await page.getByTestId('quote-vat-rate-input').fill('8.1234')
  await page.getByTestId('quote-deduction-amount-input').fill('1.2345')
  await page.getByTestId('customer-company-input').fill('QA company')
  await page.getByTestId('customer-contact-input').fill('QA contact')
  await page.getByTestId('customer-email-input').fill('buyer@example.test')
  await page.getByPlaceholder('Full project name for this quote').fill('Personal price')
  let message = ''
  page.once('dialog', async (dialog) => {
    message = dialog.message()
    await dialog.accept()
  })
  await page.getByRole('button', { name: 'Save Quote', exact: true }).click()
  expect(message).toMatch(/positive integer/)
  expect(state.quoteWrites).toHaveLength(0)
  await qty.fill('3')
  await page.getByRole('button', { name: 'Save Quote', exact: true }).click()
  await expect.poll(() => state.quoteWrites.length).toBe(1)
  const saved = state.quoteWrites[0]
  expect(saved.items[0]).toMatchObject({ qty: '3', list_price: '55.1234',
    discount_percent: '12.3456', remember_list_price: true })
  expect(saved.vat_rate).toBe('8.1234')
  expect(saved.deduction_amount).toBe('1.2345')
  await expect(page).toHaveURL(/quotation\/details/)
  await page.goto('/quotation/create')
  await description.click()
  await expect(option.getByText('USD 55.1234', { exact: true })).toBeVisible()
  await option.getByText('USD 55.1234', { exact: true }).click()
  await expect(price).toHaveValue('55.1234')
})

for (const locale of ['en', 'zh-CN']) {
  test('tax subtotal format stays consistent when switching tax names in ' + locale, async ({ page }) => {
    const state = await setup(page, locale)
    await page.goto('/quotation/create')
    const taxLabel = page.getByTestId('quote-tax-label-input')
    const rate = page.getByTestId('quote-vat-rate-input')
    const preview = page.locator('[data-quotation-pages]')
    await rate.fill('10')
    for (const label of ['VAT', 'GST', 'SST', 'Digital Service Tax (DST)', 'Service Tax']) {
      await taxLabel.fill(label)
      await taxLabel.press('Tab')
      const subtotal = 'Subtotal (excl. ' + label + '):'
      await expect(preview.getByText(subtotal, { exact: true })).toBeVisible()
      if (locale === 'en') {
        await expect(page.getByText(subtotal, { exact: true }).and(page.locator('span')).first()).toBeVisible()
      } else {
        await expect(page.getByText('税前小计 (Subtotal (excl. ' + label + ')):', { exact: true })).toBeVisible()
      }
      await expect(rate).toHaveValue('10')
      await expect(preview.getByText('Subtotal before ' + label + ':', { exact: true })).toHaveCount(0)
    }
    expect(state.quoteWrites).toHaveLength(0)
    expect(state.catalogWrites).toHaveLength(0)
  })
}

test('catalog multi-currency pricing is consistent across quote currency switches', async ({ page }) => {
  const state = await setup(page, 'en')
  await page.goto('/quotation/catalog')
  await page.locator('[data-catalog-child="products"]').click()
  await page.locator('[data-catalog-add]').click()
  const form = page.locator('#catalog-manager-root form')
  await expect(form.locator('input[type=number]')).toHaveCount(1)
  await form.locator('input:not([type])').fill('QA Multi Currency')
  await form.locator('textarea').fill('QA Monthly License')
  await form.locator('input[type=number]').first().fill('100')
  await form.getByRole('button', { name: '+ Add currency' }).click()
  await form.getByLabel('CNY', { exact: true }).fill('700')
  await form.getByRole('button', { name: '+ Add currency' }).click()
  await form.getByLabel('EUR', { exact: true }).fill('95')
  await form.locator('button[type=submit]').click()
  await expect.poll(() => state.catalogWrites.at(-1)?.products[0]?.prices).toEqual({ CNY: 700, EUR: 95 })
  await expect(page.getByRole('row').filter({ hasText: 'QA Multi Currency' })).toContainText('CNY 700.00')
  await page.goto('/quotation/create')
  const description = page.getByTestId(descriptionField)
  await description.click()
  await page.getByTestId(descriptionField + '-history').getByText('QA Monthly License', { exact: true }).click()
  const price = page.getByTestId('quote-item-list-price-input')
  await page.getByTestId('quote-item-qty-input').fill('2')
  await page.getByTestId('quote-item-discount-input').fill('10')
  const preview = page.locator('[data-quotation-pages]')
  await expect(price).toHaveValue('100')
  await expect(preview).toContainText('180')
  const changeCurrency = async (code) => {
    await page.getByTestId('line-item-currency-select').click()
    await page.getByTestId('line-item-currency-select-menu').getByText(code, { exact: true }).click()
  }
  await changeCurrency('CNY')
  await expect(price).toHaveValue('700')
  await expect(preview).toContainText('1,260')
  await changeCurrency('EUR')
  await expect(price).toHaveValue('95')
  await expect(preview).toContainText('171')
  await changeCurrency('MYR')
  await expect(price).toHaveValue('')
  await expect(page.getByText('This item has no MYR catalog price; enter it manually.')).toBeVisible()
  await price.fill('450')
  await expect(preview).toContainText('810')
  await changeCurrency('USD')
  await expect(price).toHaveValue('100')
  await expect(preview).toContainText('180')
  expect(state.catalogWrites).toHaveLength(1)
})

test('legacy conflicting price is shown consistently and mixed priced lines wait for input', async ({ page }) => {
  const products = [
    { id: 'a', name: 'Legacy plan', description: 'Legacy license', currency: 'USD', listPrice: 100, prices: { USD: 90, CNY: 700 } },
    { id: 'b', name: 'Second plan', description: 'Second license', currency: 'USD', listPrice: 50, prices: {} },
  ]
  const state = await setup(page, 'en', products)
  await page.goto('/quotation/catalog')
  const legacy = page.getByRole('row').filter({ hasText: 'Legacy plan' })
  await expect(legacy).toContainText('USD 90.00')
  await expect(legacy).toContainText('Legacy price conflict')
  await page.goto('/quotation/create')
  await page.getByTestId(descriptionField).first().click()
  await page.getByTestId(descriptionField + '-history').getByText('Legacy license', { exact: true }).click()
  const prices = page.getByTestId('quote-item-list-price-input')
  await expect(prices.first()).toHaveValue('90')
  await page.getByRole('button', { name: 'Add line item' }).click()
  await page.getByTestId(descriptionField).nth(1).click()
  await page.getByTestId(descriptionField + '-history').getByText('Second license', { exact: true }).click()
  await expect(prices.nth(1)).toHaveValue('50')
  await page.getByTestId('line-item-currency-select').first().click()
  await page.getByTestId('line-item-currency-select-menu').getByText('CNY', { exact: true }).click()
  await expect(prices.first()).toHaveValue('700')
  await expect(prices.nth(1)).toHaveValue('')
  await expect(page.getByText('Awaiting price input').first()).toBeVisible()
  await prices.nth(1).fill('350')
  await expect(page.locator('[data-quotation-pages]')).toContainText('1,050')
  expect(state.catalogWrites).toEqual([])
})

for (const language of ['en', 'zh-CN']) {
  test('quotation layout adapts to common desktop widths (' + language + ')', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 2560, height: 1440 })
    await setup(page, language)
    await page.goto('/quotation/create')
    const root = page.locator('#create-quote-root')
    const form = page.getByTestId('quote-form-pane')
    const preview = page.getByTestId('quote-preview-pane')
    await expect(root).toBeVisible()
    await page.getByRole('button', { name: /^(Got it|知道了)$/ }).click()
    await page.getByTestId('customer-company-input').fill('Responsive QA')
    const size = () => page.evaluate(() => {
      const stage = document.querySelector('#app-scroll-stage')
      const style = getComputedStyle(stage)
      const rect = (selector) => document.querySelector(selector).getBoundingClientRect()
      const root = rect('#create-quote-root')
      const form = rect('[data-testid=quote-form-pane]')
      const preview = rect('[data-testid=quote-preview-pane]')
      const paper = rect('[data-quotation-pages]')
      return {
        available: stage.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
        root: root.width,
        form: form.width,
        preview: preview.width,
        paper: paper.width,
        split: preview.left >= form.right - 1,
        overflow: stage.scrollWidth > stage.clientWidth + 1,
      }
    })
    await expect.poll(async () => (await size()).root / (await size()).available).toBeGreaterThan(0.98)
    await expect.poll(async () => (await size()).paper / (await size()).preview).toBeGreaterThan(0.94)
    await expect.poll(async () => (await size()).form).toBeLessThan(1000)
    for (const [width, height] of [[2560, 1440], [1920, 1080],
      [1728, 1117], [1536, 864], [1512, 982], [1440, 900], [1366, 768], [1280, 720]]) {
      await page.setViewportSize({ width, height })
      await expect.poll(async () => (await size()).overflow).toBe(false)
      await expect.poll(async () => (await size()).root / (await size()).available).toBeGreaterThan(0.98)
      await expect.poll(async () => (await size()).paper / (await size()).preview).toBeGreaterThan(0.92)
      await expect.poll(async () => {
        const layout = await size()
        return layout.available >= 940 ? layout.split : !layout.split
      }).toBe(true)
      await expect(form).toBeVisible()
      await expect(preview).toBeVisible()
      await expect(page.getByTestId('customer-company-input')).toHaveValue('Responsive QA')
      if (width >= 1280) {
        const billing = ['billing-company-input', 'billing-contact-input', 'billing-email-input']
        await expect.poll(async () => {
          const boxes = await Promise.all(billing.map(id => page.getByTestId(id).boundingBox()))
          return boxes.every(box => Math.abs(box.y - boxes[0].y) < 2) &&
            boxes[0].x < boxes[1].x && boxes[1].x < boxes[2].x
        }).toBe(true)
      }
      if (width >= 1512) {
        await expect.poll(async () => (await size()).form / (await size()).root).toBeLessThan(0.45)
      }
      await capture(page, testInfo, 'responsive-' + width + 'x' + height)
    }
    await page.setViewportSize({ width: 1920, height: 1080 })
    const sidebar = page.locator('.quotation-sidebar')
    const toggle = sidebar.locator('.sidebar-toggle')
    await expect(toggle).toBeVisible()
    await toggle.click()
    await expect(sidebar).toHaveCSS('width', '64px')
    await expect.poll(async () => (await size()).overflow).toBe(false)
    await expect(page.getByTestId('customer-company-input')).toHaveValue('Responsive QA')
    await toggle.click()
    await expect(sidebar).toHaveCSS('width', '256px')
    await expect(page.getByTestId('customer-company-input')).toHaveValue('Responsive QA')
    const handle = page.getByTestId('quote-preview-resizer')
    await expect(handle).toBeVisible()
    const before = await size()
    const box = await handle.boundingBox()
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 - 100, box.y + box.height / 2, { steps: 5 })
    await page.mouse.up()
    await expect.poll(async () => (await size()).preview).toBeGreaterThan(before.preview + 60)
    const notesTrigger = root.getByRole('button', { name: /^(Notes|便笺)$/ })
    await expect.poll(() => notesTrigger.evaluate(el =>
      getComputedStyle(el.parentElement).position)).toBe('relative')
    const triggerBox = await notesTrigger.boundingBox()
    await page.mouse.move(triggerBox.x + triggerBox.width / 2, triggerBox.y + triggerBox.height / 2)
    await page.mouse.down()
    await page.mouse.move(triggerBox.x + triggerBox.width / 2 - 200, triggerBox.y + triggerBox.height / 2 + 20, { steps: 5 })
    await page.mouse.up()
    await expect.poll(() => notesTrigger.evaluate(el =>
      getComputedStyle(el.parentElement).position)).toBe('fixed')

    await page.setViewportSize({ width: 1366, height: 768 })
    let savedNote = null
    const noteFixture = {
      id: 'responsive-note', author_name: 'QA Sales', author_email: email,
      created_at: '2026-12-18T08:00:00Z',
      updated_at: '2026-12-18T08:00:00Z', can_edit: true,
    }
    await page.route(/\/api\/v1\/quotation\/quotations\/description-quote\/notes\/?$/, route => {
      if (route.request().method() === 'POST') {
        savedNote = { ...noteFixture, ...route.request().postDataJSON() }
        return route.fulfill({ json: savedNote })
      }
      return route.fulfill({ json: {
        items: savedNote ? [savedNote] : [], total: savedNote ? 1 : 0,
      } })
    })
    await page.route(/\/api\/v1\/quotation\/quotations\/description-quote\/notes\/responsive-note\/?$/, route => {
      if (route.request().method() === 'DELETE') {
        savedNote = null
        return route.fulfill({ status: 204 })
      }
      savedNote = { ...savedNote, ...route.request().postDataJSON() }
      return route.fulfill({ json: savedNote })
    })
    await page.route(/\/api\/v1\/quotation\/quotations\/description-quote\/?$/, route =>
      route.fulfill({ json: { ...quote, status: 'draft', version_current: 0 } }))
    await page.goto('/quotation/list')
    await page.locator('[data-quotation-row]').first().click()
    const drawer = page.locator('[data-quotation-detail-drawer]')
    const notes = page.getByTestId('quotation-notes-popover')
    await expect(drawer).toBeVisible()
    await expect(notes).toBeVisible()
    await expect.poll(async () => {
      const box = await drawer.boundingBox()
      return box.x >= 0 && box.x + box.width <= 1366
    }).toBe(true)
    const scroll = page.locator('[data-quotation-drawer-scroll]')
    await expect.poll(async () => {
      const [noteBox, detailBox] = await Promise.all([notes.boundingBox(), scroll.boundingBox()])
      return noteBox.x + noteBox.width <= detailBox.x + 1 ||
        detailBox.x + detailBox.width <= noteBox.x + 1 ||
        noteBox.y + noteBox.height <= detailBox.y + 1
    }).toBe(true)
    await expect(notes.getByText(/Cannot read properties/)).toHaveCount(0)
    await capture(page, testInfo, 'responsive-drawer-1366x768')
    await notes.getByRole('button', { name: /^(Close quote notes|关闭报价便笺)$/ }).click()
    await expect(notes).not.toBeVisible()
    await drawer.getByRole('button', { name: /^(Notes|便笺)$/ }).click()
    await expect(notes).toBeVisible()
    await page.setViewportSize({ width: 960, height: 720 })
    await expect.poll(async () => {
      const [noteBox, detailBox] = await Promise.all([notes.boundingBox(), scroll.boundingBox()])
      return noteBox.y + noteBox.height <= detailBox.y + 1
    }).toBe(true)
    await expect(scroll).toBeVisible()
    const composer = notes.getByPlaceholder(/^(Write a note…|添加报价便笺…)$/)
    await composer.fill('Responsive note')
    await notes.getByRole('button', { name: /^(Add note|添加便笺)$/i }).click()
    await expect(notes.getByText('Responsive note', { exact: true })).toBeVisible()
    await notes.getByRole('button', { name: /^(Edit|编辑)$/ }).click()
    await notes.locator('article textarea').fill('Updated responsive note')
    await notes.getByRole('button', { name: /^(Save|保存)$/ }).click()
    await expect(notes.getByText('Updated responsive note', { exact: true })).toBeVisible()
    page.once('dialog', dialog => dialog.accept())
    await notes.getByRole('button', { name: /^(Delete|删除)$/ }).click()
    await expect(notes.getByText('Updated responsive note', { exact: true })).toHaveCount(0)
    expect(savedNote).toBeNull()
  })
}

for (const language of ['en', 'zh-CN']) {
  test('quote workspace pages fit common desktop viewports (' + language + ')', async ({ page }, testInfo) => {
    test.setTimeout(180_000)
    const longCompany = 'International Enterprise Customer - 亚太区域云计算与灾难恢复服务'
    const longDescription = 'Annual disaster recovery licence and managed maintenance for the international customer'
    const detail = {
      ...quote, status: 'draft', version_current: 0,
      client_company: longCompany,
      items: [{ ...quote.items[0], description: longDescription, list_price: '1552.1234' }],
    }
    const state = await setup(page, language, [{
      id: 'responsive-product', name: longDescription,
      description: longDescription, currency: 'USD', listPrice: 1552.1234,
    }])
    if (language === 'zh-CN') {
      await page.addInitScript(() => {
        Object.defineProperty(navigator, 'standalone', { value: true })
      })
    }
    await page.route((url) => url.pathname.replace(/\/$/, '') === quotePath, route => {
      if (route.request().method() !== 'GET') return route.fallback()
      return route.fulfill({ json: { items: [detail], total: 1 } })
    })
    await page.route((url) => url.pathname.replace(/\/$/, '') === quotePath + '/' + quote.id,
      route => route.fulfill({ json: detail }))
    await page.route((url) => url.pathname.replace(/\/$/, '') === '/api/v1/quotation/customers/summary',
      route => route.fulfill({ json: { customers: [{
        company: longCompany,
        contacts: [{ name: 'QA contact', email: 'contact@example.test', record_count: 1 }],
        record_count: 1,
      }] } }))
    await page.route((url) => url.pathname.replace(/\/$/, '') === '/api/v1/quotation/audit-events',
      route => route.fulfill({ json: { items: [], total: 0, can_export: true } }))
    await page.route((url) => url.pathname.replace(/\/$/, '') === quotePath + '/' + quote.id + '/notes',
      route => route.fulfill({ json: { items: [], total: 0 } }))

    const viewports = [[1280, 720], [1366, 768], [1440, 900],
      [1512, 982], [1536, 864], [1728, 1117], [1920, 1080],
      [2560, 1440]]
    const pages = [
      ['/quotation/details/' + quote.id, '#quote-details-root', 'detail'],
      ['/quotation/list', '#quote-list-root', 'list'],
      ['/quotation/dashboard', '#dashboard-root', 'dashboard'],
      ['/quotation/customers', '#app-scroll-stage section', 'customers'],
      ['/quotation/catalog', '#catalog-manager-root', 'catalog'],
      ['/quotation/audit', '#app-scroll-stage section', 'audit'],
    ]
    for (const [path, selector, name] of pages) {
      await page.goto(path)
      const root = page.locator(selector).first()
      await expect(root).toBeVisible()
      if (name === 'detail') {
        await expect(page.locator('[data-quotation-pages]')).toBeVisible()
        await expect(root).toContainText(longDescription)
      }
      if (name === 'list' || name === 'customers') {
        await expect(root).toContainText(longCompany)
      }
      for (const [width, height] of viewports) {
        await page.setViewportSize({ width, height })
        await expect.poll(() => root.evaluate((element) => {
          const stage = document.querySelector('#app-scroll-stage')
          const rect = element.getBoundingClientRect()
          const bounds = stage.getBoundingClientRect()
          const style = getComputedStyle(stage)
          const usable = stage.clientWidth - parseFloat(style.paddingLeft)
            - parseFloat(style.paddingRight)
          return rect.width >= usable * 0.98
            && stage.scrollWidth <= stage.clientWidth + 1
            && document.documentElement.scrollWidth <= innerWidth + 1
            && rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1
        }), { message: name + ' at ' + width + 'x' + height }).toBe(true)
        if (name === 'detail' || width === 1366 || (width === 2560 && height === 1440)) {
          await capture(page, testInfo, name + '-' + width + 'x' + height)
        }
      }
    }
    expect(state.quoteWrites).toEqual([])
    expect(state.catalogWrites).toEqual([])
  })
}
