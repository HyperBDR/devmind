import { expect, test } from '@playwright/test'

for (const approvalStatus of ['approved', 'exempt']) {
  test(`released ${approvalStatus} quote has no invoice conversion`, async ({ page }) => {
    const quote = {
      id: 'no-conversion-fixture', quote_no: 'QA-APPROVAL-001',
      source_type: 'manual', version_current: 1, status: 'generated',
      approval_status: approvalStatus, currency: 'USD', product_line: 'BDR',
      quote_date: '2026-12-28', expire_date: '2027-01-28',
      client_company: 'QA Customer', items: [], versions: []
    }
    await page.addInitScript(() => {
      localStorage.setItem('access_token', 'qa-test-token')
      localStorage.setItem('userLanguage', 'en')
    })
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
      if (path === '/api/v1/auth/user') {
        return route.fulfill({ json: {
          id: 1, username: 'qa-admin', is_staff: true,
          access_profile: {
            quotation_role: 'quotation_admin',
            invoice_access: { enabled: true, capabilities: ['edit'] },
            visible_features: ['quotation_management'],
            available_platforms: [{ key: 'quotation_management', default_path: '/quotation/list' }]
          }
        } })
      }
      if (path.endsWith('/quotations/' + quote.id)) {
        return route.fulfill({ json: quote })
      }
      if (path.endsWith('/quotations')) {
        return route.fulfill({ json: { items: [quote], total: 1 } })
      }
      if (path.endsWith('/catalog')) {
        return route.fulfill({ json: {
          initialized: true, products: [], services: [], discounts: [],
          product_lines: [], payment_terms: []
        } })
      }
      return route.fulfill({ json: [] })
    })
    await page.goto('/quotation/details/' + quote.id)
    await expect(page.getByRole('button', { name: 'Export PDF' })).toBeEnabled()
    await expect(page.getByRole('button', { name: /convert.*invoice/i })).toHaveCount(0)
  })
}
