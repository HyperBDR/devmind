import { expect, test } from '@playwright/test'

const quoteId = 'preview-fixture'
const quotePath = '/api/v1/quotation/quotations'
const quote = {
  id: quoteId,
  quote_no: 'PDF-PREVIEW-001',
  source_type: 'manual',
  version_current: 1,
  status: 'generated',
  currency: 'USD',
  product_line: 'BDR',
  quote_date: '2026-12-21',
  expire_date: '2027-01-21',
  client_company: 'Preview fixture',
  items: [],
}

function fixturePdf() {
  const stream = 'BT /F1 18 Tf 40 790 Td (Official quotation) Tj ET\n'
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + stream.length + ' >>\nstream\n' + stream + 'endstream',
  ]
  let pdf = '%PDF-1.4\n'
  const offsets = objects.map((object, index) => {
    const offset = pdf.length
    pdf += (index + 1) + ' 0 obj\n' + object + '\nendobj\n'
    return offset
  })
  const start = pdf.length
  pdf += 'xref\n0 6\n0000000000 65535 f \n'
  pdf += offsets.map((offset) => String(offset).padStart(10, '0') + ' 00000 n \n').join('')
  pdf += 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n'
  return Buffer.from(pdf, 'ascii')
}

async function setup(page, mode = 'official') {
  const detail = mode === 'draft'
    ? { ...quote, status: 'draft', version_current: 0 }
    : quote
  let version = 1
  let downloads = 0
  let releasePdf
  let exportRequests = 0
  const pendingPdf = new Promise((resolve) => { releasePdf = resolve })
  await page.addInitScript(() => {
    localStorage.setItem('access_token', 'preview-fixture-token')
    localStorage.setItem('userLanguage', 'en')
  })
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user') {
      return route.fulfill({ json: {
        id: 1,
        username: 'preview-fixture',
        email: 'preview@example.test',
        is_staff: true,
        access_profile: {
          quotation_role: 'quotation_admin',
          visible_features: ['quotation_management'],
          available_platforms: [
            { key: 'quotation_management', default_path: '/quotation/list' },
          ],
          landing_path: '/quotation/list',
        },
      } })
    }
    if (path === quotePath) {
      return route.fulfill({ json: { items: [detail], total: 1 } })
    }
    if (path === quotePath + '/' + quoteId) {
      const url = new URL(route.request().url())
      if (mode === 'saved' || mode === 'missing') {
        expect(url.searchParams.get('preview')).toBe('pdf')
        return route.fulfill({ json: {
          ...detail, version_current: version,
          preview_pdf_id: mode === 'missing' ? 'missing' : 'preview-pdf',
        } })
      }
      return route.fulfill({ json: detail })
    }
    if (path.endsWith('/documents/missing/download')) {
      return route.fulfill({ status: 404, json: {} })
    }
    if (path === quotePath + '/' + quoteId + '/exports') {
      exportRequests += 1
      expect(route.request().postDataJSON()).toMatchObject({
        preview: true, archive_to_feishu: false, quotation_version: 1,
      })
      if (mode === 'failed') return route.fulfill({ status: 502, json: {} })
      return route.fulfill({ json: { job_id: 'preview-job', status: 'queued' } })
    }
    if (path.endsWith('/exports/preview-job')) {
      return route.fulfill({ json: { status: 'completed', assets: [
        { id: 'preview-pdf', format: 'pdf' },
      ] } })
    }
    if (path.endsWith('/documents/preview-pdf/download')) {
      downloads += 1
      await pendingPdf
      return route.fulfill({ contentType: 'application/pdf', body: fixturePdf() })
    }
    return route.fulfill({ json: [] })
  })
  await page.goto('/quotation/list')
  await page.locator('[data-quotation-row]').filter({ hasText: quote.quote_no }).click()
  return {
    releasePdf, exportRequests: () => exportRequests,
    downloads: () => downloads,
    revise: () => { version += 1 },
  }
}

test('formal quotation drawer shows only the official PDF after its first page renders', async ({ page }) => {
  const { releasePdf } = await setup(page)
  const fallback = page.locator('[data-quotation-pages]')
  const loading = page.getByText('Loading quotation PDF…', { exact: true })
  await expect(loading).toBeVisible()
  await expect(fallback).toBeHidden()
  const delivered = performance.now()
  releasePdf()
  const firstPage = page.locator('[data-quotation-pdf-page="1"][data-rendered="true"]')
  await expect(firstPage).toBeVisible()
  console.log('Controlled sample: release to first visible PDF page (ms):', Math.round(performance.now() - delivered))
  await expect(loading).toBeHidden()
  await expect(fallback).toBeHidden()
  const drawer = page.locator('[data-quotation-drawer-scroll]')
  await expect.poll(() => drawer.evaluate((el) => el.scrollTop)).toBe(0)
})

test('formal quotation uses HTML only after the official preview fails', async ({ page }) => {
  await setup(page, 'failed')
  await expect(page.getByText(/PDF export service is temporarily unavailable/)).toBeVisible()
  await expect(page.locator('[data-quotation-pages]')).toBeVisible()
  await expect(page.locator('[data-quotation-official-pdf]')).toHaveCount(0)
})

test('draft quotation shows HTML without requesting a formal PDF', async ({ page }) => {
  const state = await setup(page, 'draft')
  await expect(page.locator('[data-quotation-pages]')).toBeVisible()
  expect(state.exportRequests()).toBe(0)
  await expect(page.locator('[data-quotation-official-pdf]')).toHaveCount(0)
})

test('saved PDF skips exports and refreshes on revision', async ({ page }) => {
  const state = await setup(page, 'saved')
  state.releasePdf()
  const first = page.locator('[data-quotation-pdf-page="1"][data-rendered]')
  await expect(first).toBeVisible()
  for (const count of [1, 2]) {
    await page.getByRole('button', { name: 'Close quote details' }).click()
    await expect(first).toHaveCount(0)
    if (count === 2) state.revise()
    await page.locator('[data-quotation-row]').first().click()
    await expect(first).toBeVisible()
    expect(state.downloads()).toBe(count)
    expect(state.exportRequests()).toBe(0)
  }
})

test('missing saved PDF uses the existing export flow', async ({ page }) => {
  const state = await setup(page, 'missing')
  state.releasePdf()
  await expect(page.locator('[data-quotation-pdf-page="1"]')).toBeVisible()
  expect(state.exportRequests()).toBe(1)
})

test('reopening checks access before reusing a PDF', async ({ page }) => {
  const state = await setup(page, 'saved')
  state.releasePdf()
  const first = page.locator('[data-quotation-pdf-page="1"][data-rendered]')
  await expect(first).toBeVisible()
  await page.getByRole('button', { name: 'Close quote details' }).click()
  await expect(first).toHaveCount(0)

  await page.route('**/quotations/preview-fixture?preview=pdf', route =>
    route.fulfill({ status: 403, json: { detail: 'Access revoked' } }),
  )
  await page.locator('[data-quotation-row]').first().click()
  await expect(page.locator('[data-quotation-detail-drawer] [role=alert]'))
    .toBeVisible()
  await expect(first).toHaveCount(0)
  expect(state.downloads()).toBe(1)
  expect(state.exportRequests()).toBe(0)
})
