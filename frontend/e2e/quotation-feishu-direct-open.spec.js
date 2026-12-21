import { expect, test } from '@playwright/test'
import { importedQuote, setupImportedList } from './quotation-import-fixture'

test('imported Feishu file opens the trusted Feishu page directly', async ({
  page,
  context
}) => {
  const quote = importedQuote('pdf')
  await setupImportedList(page, [quote])
  const url = 'https://tenant.feishu.cn/file/imported_token'
  await context.route('https://tenant.feishu.cn/**', (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: '<h1>Feishu permission page</h1>'
    })
  )
  const audits = []
  const proxyRequests = []
  context.on('request', (request) => {
    if (request.url().includes('/content')) proxyRequests.push(request.url())
  })
  const id = quote.latest_pdf_document_id
  await page.route(
    `**/api/v1/quotation/feishu/documents/${id}/access`,
    (route) => {
      audits.push(route.request().headers()['x-quotation-audit-source'])
      return route.fulfill({
        json: {
          exists: true,
          document_id: id,
          direct_access_allowed: true,
          url
        }
      })
    }
  )

  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/quotation/list')
  const row = page.locator('[data-quotation-row]').filter({
    hasText: quote.quote_no
  })
  const open = row.getByTitle('Open Feishu PDF')
  await expect(open).toBeVisible()
  const popupPromise = page.waitForEvent('popup')
  await open.click()
  const popup = await popupPromise
  await expect(popup).toHaveURL(url)
  await expect(
    popup.getByRole('heading', {
      name: 'Feishu permission page'
    })
  ).toBeVisible()
  expect(await popup.evaluate(() => window.opener === null)).toBe(true)
  expect(audits.filter((source) => source === 'user')).toHaveLength(1)
  expect(proxyRequests).toEqual([])
  await expect(page).toHaveURL(/\/quotation\/list$/)
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth
    )
  ).toBe(true)
  await popup.close()
})
