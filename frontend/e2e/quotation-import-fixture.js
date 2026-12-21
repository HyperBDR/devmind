// The list receives linked quotations after the background sync has finished.
export function importedQuote(format, overrides = {}) {
  const id = 'imported-' + format
  const documentId = id + '-document'
  const created = '2026-07-22T09:00:00Z'
  return {
    id,
    quote_no: 'PARSE-DEMO-001',
    source_type: 'document_import',
    version_current: 1,
    product_line: 'BDR',
    project_name: 'Document Parsing Demo',
    client_company: 'QA Customer',
    contact_person: 'QA Contact',
    issuer_contact_name: 'QA Sales',
    currency: 'USD',
    grand_total: '1080.00',
    quote_date: '2026-07-22',
    status: 'generated',
    created_at: created,
    item_count: 1,
    source_document_type: format,
    source_document: {
      id: documentId,
      doc_type: format,
      file_name:
        format === 'excel' ? 'Parsing Demo.xlsx' : 'Imported quote.pdf',
      version_no: 1
    },
    available_versions: [
      { version_no: 1, status: 'generated', created_at: created }
    ],
    [`latest_${format}_document_id`]: documentId,
    ...overrides
  }
}

export async function setupImportedList(page, quotes) {
  await page.addInitScript(() => {
    localStorage.setItem('access_token', 'e2e-token')
    localStorage.setItem('userLanguage', 'en')
  })
  await page.route('**/api/v1/auth/user', (route) =>
    route.fulfill({
      json: {
        id: 1,
        username: 'sales',
        email: 'sales@example.test',
        access_profile: {
          visible_features: ['quotation_management'],
          available_platforms: [
            { key: 'quotation_management', default_path: '/quotation/list' }
          ]
        }
      }
    })
  )
  await page.route('**/api/v1/quotation/feishu/sync-on-login', (route) =>
    route.fulfill({
      json: { sync_job_id: 'sync-1', sync_status: 'queued', reused: false }
    })
  )
  await page.route('**/api/v1/quotation/feishu/status', (route) =>
    route.fulfill({ json: { configured: true, connected: false } })
  )
  await page.route('**/api/v1/quotation/quotations?**', (route) => {
    const url = new URL(route.request().url())
    const search = url.searchParams.get('search') || ''
    const items = quotes.filter((item) => item.quote_no.includes(search))
    return route.fulfill({
      json: {
        items,
        total: items.length,
        page: 1,
        page_size: 10,
        total_pages: 1
      }
    })
  })
}
