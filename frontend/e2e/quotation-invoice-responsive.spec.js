import { expect, test } from '@playwright/test'

const invoices = Array.from({ length: 23 }, (_, index) => ({
  id: String(index + 1),
  invoice_no: 'QA-INVOICE-' + String(index + 1).padStart(2, '0'),
  document_kind: 'invoice',
  status: 'issued',
  source_type: 'manual',
  invoice_date: '2026-12-23',
  currency: index % 2 ? 'MYR' : 'USD',
  total_amount: index % 2 ? '12000240.00' : '85.22',
  customer_name: 'Responsive layout fixture customer with a long name',
  contact_person: 'QA Sales',
  contact_email: 'qa@example.test',
  feishu_archive: index % 2 ? { status: 'completed' } : null,
  pdf_available: true,
  items: []
}))

async function setup(page, language) {
  await page.addInitScript((lang) => {
    localStorage.setItem('access_token', 'invoice-layout-fixture')
    localStorage.setItem('userLanguage', lang)
  }, language)
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user') {
      return route.fulfill({
        json: {
          id: 1,
          username: 'qa',
          email: 'qa@example.test',
          is_staff: false,
          is_superuser: false,
          access_profile: {
            visible_features: ['quotation_management'],
            available_platforms: [
              {
                key: 'quotation_management',
                default_path: '/quotation/dashboard'
              }
            ],
            landing_path: '/quotation/dashboard',
            quotation_role: 'quotation_user',
            invoice_access: {
              enabled: true,
              role: 'invoice_user',
              capabilities: ['view', 'edit', 'issue']
            }
          }
        }
      })
    }
    if (path === '/api/v1/invoice/invoices') {
      const pageNumber = Number(url.searchParams.get('page') || 1)
      const pageSize = Number(url.searchParams.get('page_size') || 10)
      const keyword = (url.searchParams.get('search') || '').toLowerCase()
      const matches = invoices.filter((invoice) =>
        invoice.invoice_no.toLowerCase().includes(keyword)
      )
      return route.fulfill({
        json: {
          items: matches.slice(
            (pageNumber - 1) * pageSize,
            pageNumber * pageSize
          ),
          page: pageNumber,
          page_size: pageSize,
          total: matches.length,
          total_pages: Math.ceil(matches.length / pageSize),
          facets: { currencies: ['USD', 'MYR'] }
        }
      })
    }
    const detail = invoices.find(
      (invoice) => path === '/api/v1/invoice/invoices/' + invoice.id
    )
    if (detail) return route.fulfill({ json: detail })
    if (path === '/api/v1/invoice/invoices/1/pdf') {
      return route.fulfill({
        contentType: 'application/pdf',
        body: '%PDF-1.4\n%%EOF\n'
      })
    }
    return route.fulfill({ json: [] })
  })
  await page.goto('/quotation/sales/invoices')
  await expect(page.locator('.dm-invoice-list-table tbody tr')).toHaveCount(10)
}

const viewports = [
  [1280, 720],
  [1366, 768],
  [1440, 900],
  [1512, 982],
  [1920, 1080],
  [2560, 1440]
]

async function geometry(page) {
  return page.evaluate(() => {
    const shell = document.querySelector('.quotation-sales-shell')
    const card = shell.querySelector('.dm-card')
    const table = card.querySelector('table')
    const scroller = table?.parentElement
    const rect = (node) => node.getBoundingClientRect()
    const shellStyle = getComputedStyle(shell)
    const availableWidth =
      shell.clientWidth -
      parseFloat(shellStyle.paddingLeft) -
      parseFloat(shellStyle.paddingRight)
    const bottom =
      rect(shell).top +
      shell.clientHeight -
      parseFloat(shellStyle.paddingBottom)
    return {
      pageOverflow:
        document.documentElement.scrollWidth >
        document.documentElement.clientWidth + 1,
      widthGap: Math.round(availableWidth - rect(card).width),
      bottomGap: Math.round(bottom - rect(card).bottom),
      rowHeight: table ? rect(table.querySelector('tbody tr')).height : 0,
      scrollerOverflow: scroller
        ? scroller.scrollWidth - scroller.clientWidth
        : 0,
      tableOverflow: table ? rect(table).right - rect(scroller).right : 0,
      clipped: [
        ...card.querySelectorAll('.dm-document-amount, .dm-document-actions')
      ].some((el) => rect(el).width > el.closest('td').clientWidth + 1)
    }
  })
}

for (const language of ['en', 'zh-CN']) {
  test(
    'full invoice page fits normal desktop viewports (' + language + ')',
    async ({ page }, testInfo) => {
      await setup(page, language)
      for (const [width, height] of viewports) {
        await page.setViewportSize({ width, height })
        const metrics = await geometry(page)
        await page.screenshot({
          path: testInfo.outputPath(width + 'x' + height + '.png')
        })
        console.log(language, width, height, JSON.stringify(metrics))
        expect.soft(metrics.widthGap).toBeLessThanOrEqual(2)
        expect.soft(metrics.pageOverflow).toBe(false)
        expect.soft(metrics.clipped).toBe(false)
        expect.soft(metrics.bottomGap).toBeLessThanOrEqual(3)
        expect.soft(metrics.rowHeight).toBeGreaterThanOrEqual(51)
        if (width >= 1920) {
          expect.soft(metrics.scrollerOverflow).toBeLessThanOrEqual(2)
          expect.soft(metrics.rowHeight).toBeGreaterThan(52)
        }
      }
      await page.setViewportSize({ width: 1280, height: 720 })
      await expect
        .poll(async () => (await geometry(page)).widthGap)
        .toBeLessThanOrEqual(2)
      await page.setViewportSize({ width: 1920, height: 1080 })
      await expect
        .poll(async () => (await geometry(page)).bottomGap)
        .toBeLessThanOrEqual(3)
    }
  )
}

test('short pages, page-size changes, filtering and column settings remain usable', async ({
  page
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await setup(page, 'en')
  const rows = page.locator('.dm-invoice-list-table tbody tr')
  const sidebar = page.locator('.sidebar-toggle')
  await sidebar.click()
  await expect
    .poll(async () => (await geometry(page)).widthGap)
    .toBeLessThanOrEqual(2)
  await sidebar.click()
  await expect
    .poll(async () => (await geometry(page)).bottomGap)
    .toBeLessThanOrEqual(3)
  const next = page.getByRole('button', { name: 'Next', exact: true })
  await next.click()
  await expect(rows).toHaveCount(10)
  await expect(rows.first()).toContainText('QA-INVOICE-11')
  await next.click()
  await expect(rows).toHaveCount(3)
  expect((await geometry(page)).rowHeight).toBeLessThan(65)
  expect((await geometry(page)).bottomGap).toBeGreaterThan(100)
  await page.getByTestId('invoice-page-size').click()
  await page
    .getByTestId('invoice-page-size-menu')
    .getByText('20', { exact: true })
    .click()
  await expect(rows).toHaveCount(20)
  await page.getByTestId('invoice-page-size').click()
  await page
    .getByTestId('invoice-page-size-menu')
    .getByText('50', { exact: true })
    .click()
  await expect(rows).toHaveCount(23)
  await page.getByTestId('invoice-page-size').click()
  await page
    .getByTestId('invoice-page-size-menu')
    .getByText('10', { exact: true })
    .click()
  await expect(rows).toHaveCount(10)
  const search = page.locator('[data-invoice-filters] input[type="search"]')
  await search.fill('QA-INVOICE-23')
  await expect(rows).toHaveCount(1)
  expect((await geometry(page)).rowHeight).toBeLessThan(65)
  await search.fill('no matching invoice')
  await expect(page.getByText('No invoices found')).toBeVisible()
  await search.fill('')
  await expect(rows).toHaveCount(10)
  const picker = page.locator('[data-invoice-column-picker]')
  await picker.getByRole('button', { name: 'Columns' }).click()
  await picker.locator('input[value="customerAddress"]').check()
  await expect(
    page.locator('col[data-column-key="customerAddress"]')
  ).toHaveCount(1)
  await picker.getByRole('button', { name: /reset to default/i }).click()
  await expect(
    page.locator('col[data-column-key="customerAddress"]')
  ).toHaveCount(0)
  await picker.getByRole('button', { name: 'Columns' }).click()
  const resize = page.locator(
    '[data-column-resizer][data-column-key="customer"]'
  )
  const savedWidth = Number(await resize.getAttribute('aria-valuenow'))
  await resize.focus()
  await resize.press('ArrowRight')
  await expect(resize).toHaveAttribute('aria-valuenow', String(savedWidth + 16))
  await rows.first().click()
  const drawer = page.locator('[data-invoice-detail-drawer]')
  await expect(drawer).toBeVisible()
  await drawer.locator('header button').click()
  await expect(drawer).toBeHidden()
  const downloaded = page.waitForEvent('download')
  await rows
    .first()
    .getByRole('button', { name: /download pdf/i })
    .click()
  expect((await downloaded).suggestedFilename()).toContain('QA-INVOICE-01')
  await rows
    .first()
    .getByRole('button', { name: /edit invoice/i })
    .click()
  await expect(page).toHaveURL(/\/quotation\/sales\/invoices\/1\/edit$/)
})
