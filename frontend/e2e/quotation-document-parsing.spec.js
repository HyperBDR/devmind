import { expect, test } from '@playwright/test'
import { importedQuote, setupImportedList } from './quotation-import-fixture'

test('lists and searches quotes parsed from Feishu Excel files', async ({
  page
}) => {
  const material = importedQuote('excel', {
    id: 'quote-material',
    quote_no: 'MATERIAL-001',
    project_name: 'Cloud DR VM inventory',
    contact_person: 'Not specified',
    grand_total: '0.00',
    item_count: 0,
    source_document: null,
    latest_excel_document_id: null
  })
  await setupImportedList(page, [importedQuote('excel'), material])
  const sync = page.waitForRequest('**/api/v1/quotation/feishu/sync-on-login')
  await page.goto('/quotation/list')
  expect((await sync).method()).toBe('POST')

  const rows = page.locator('[data-quotation-row]')
  const quote = rows.filter({ hasText: 'PARSE-DEMO-001' })
  await expect(quote).toBeVisible()
  await expect(quote).toHaveAttribute('data-source-type', 'document_import')
  await expect(quote.getByText('Document Parsing Demo')).toBeVisible()
  await expect(quote.getByText('$1,080')).toBeVisible()
  await expect(quote.getByTitle('PARSE-DEMO-001')).toHaveCSS(
    'text-overflow',
    'ellipsis'
  )
  await expect(page.locator('main').first()).toHaveCSS('overflow-y', 'hidden')
  await expect(page.locator('#app-scroll-stage')).toHaveCSS(
    'overflow-y',
    'auto'
  )
  await expect(quote.getByTitle('Open Feishu Excel')).toBeVisible()
  await expect(quote.getByTitle('Edit quote')).toHaveCount(0)
  await expect(quote.getByTitle('Copy quote')).toHaveCount(0)
  await expect(quote.getByTitle('Delete quote')).toHaveCount(0)
  await expect(quote.getByText('Generated')).toHaveCount(0)
  await expect(quote.getByText('V1')).toHaveCount(0)
  await quote.getByTitle('Download', { exact: true }).click()
  await expect(page.getByText('Revision v1')).toBeVisible()
  await expect(page.getByText('Download Excel')).toBeVisible()

  const picker = page.locator('[data-column-picker]')
  await picker.getByRole('button', { name: 'Columns' }).click()
  await picker.locator('input[value="contact"]').check()
  await picker.locator('input[value="source"]').check()
  await picker.getByRole('button', { name: 'Columns' }).click()
  await expect(quote.getByText('Imported from Feishu')).toBeVisible()
  await expect(quote.getByText('QA Contact')).toBeVisible()
  const other = rows.filter({ hasText: 'MATERIAL-001' })
  await expect(other.getByText('Not specified')).toHaveCount(0)
  await expect(other.getByText('$0')).toHaveCount(0)
  await expect(other.getByText('—', { exact: true })).toHaveCount(2)

  const search = page.getByPlaceholder('Quote number, project, customer')
  await search.fill('MATERIAL-001')
  await expect(quote).toHaveCount(0)
  await expect(other).toBeVisible()
  await page.getByRole('button', { name: 'Clear search' }).click()
  await expect(search).toHaveValue('')
  await expect(quote).toBeVisible()
  await expect(page.getByText('Review parsed quotation')).toHaveCount(0)
})
