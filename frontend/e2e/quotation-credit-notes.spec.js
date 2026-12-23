import { expect, test } from '@playwright/test'

const source = {
  id: 'credit-source',
  invoice_no: 'QA-INV-001',
  revision_no: 0,
  invoice_date: '2026-12-23',
  currency: 'MYR',
  tax_rate: '6.0000',
  total: '10600.00',
  tax_label: 'SST',
  seller_name: 'OnePro Cloud Limited',
  seller_address:
    'UNIT 701A, 7/F, RAILWAY PLAZA, 39 CHATHAM ROAD SOUTH, TSIM SHA TSUI, HONG KONG',
  customer_name: 'QA Customer',
  customer_address: 'Kuala Lumpur'
}
const otherSources = Array.from({ length: 20 }, (_, index) => ({
  ...source,
  id: `invoice-${index}`,
  invoice_no: `OLDER-${String(index).padStart(2, '0')}`,
  invoice_date: '2026-12-01',
  currency: 'USD',
  customer_name: `Older Customer ${index}`
}))
const sourceLabel = `${source.currency} · ${source.invoice_no} · ${source.customer_name}`

function fixturePdf() {
  const stream = 'BT /F1 18 Tf 40 790 Td (Official quotation) Tj ET\n'
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + stream.length + ' >>\nstream\n' + stream + 'endstream'
  ]
  let pdf = '%PDF-1.4\n'
  const offsets = objects.map((object, index) => {
    const offset = pdf.length
    pdf += index + 1 + ' 0 obj\n' + object + '\nendobj\n'
    return offset
  })
  const start = pdf.length
  pdf += 'xref\n0 6\n0000000000 65535 f \n'
  pdf += offsets
    .map((offset) => String(offset).padStart(10, '0') + ' 00000 n \n')
    .join('')
  pdf += 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n'
  return Buffer.from(pdf, 'ascii')
}

const root = '/api/v1/invoice'
const path = root + '/invoices/' + source.id + '/credits'
const user = {
  id: 1,
  username: 'credit-qa',
  email: 'credit@example.test',
  is_staff: false,
  is_superuser: false,
  access_profile: {
    visible_features: ['quotation_management'],
    available_platforms: [
      { key: 'quotation_management', default_path: '/quotation/dashboard' }
    ],
    landing_path: '/quotation/dashboard',
    quotation_role: 'quotation_user',
    invoice_credit: true,
    invoice_access: {
      enabled: true,
      role: 'invoice_user',
      capabilities: ['view', 'edit', 'issue']
    }
  }
}

async function setup(page, locale, authUser = user) {
  let note
  const submissions = []
  await page.addInitScript((lang) => {
    localStorage.setItem('access_token', 'credit-fixture-token')
    localStorage.setItem('userLanguage', lang)
  }, locale)
  await page.route('**/api/**', (route) => {
    const request = route.request(),
      url = new URL(request.url())
    const p = url.pathname.replace(/\/$/, '')
    const summary = () => {
      const effective = note?.state === 'issued'
      return {
        invoice: source,
        total: '10600.00',
        credited: effective ? '2120.00' : '0.00',
        remaining: effective ? '8480.00' : '10600.00',
        currency: 'MYR',
        notes: note ? [note] : []
      }
    }
    if (p === '/api/v1/auth/user') return route.fulfill({ json: authUser })
    if (p === root + '/credits' && url.searchParams.get('sources')) {
      return route.fulfill({ json: [source, ...otherSources] })
    }
    if (p === root + '/credits') {
      return route.fulfill({
        json: {
          items: note ? [note] : [],
          count: note ? 1 : 0,
          page: 1,
          pages: 1
        }
      })
    }
    if (p === root + '/credits/test-note') return route.fulfill({ json: note })
    if (p === root + '/credits/test-note/pdf') {
      return route.fulfill({
        contentType: 'application/pdf',
        body: fixturePdf()
      })
    }
    if (p === path && request.method() === 'GET')
      return route.fulfill({ json: summary() })
    const alternate = otherSources.find(
      (item) => p === root + '/invoices/' + item.id + '/credits'
    )
    if (alternate && request.method() === 'GET') {
      return route.fulfill({
        json: {
          invoice: alternate,
          total: alternate.total,
          credited: '0.00',
          remaining: alternate.total,
          currency: alternate.currency,
          notes: []
        }
      })
    }
    if (p === path && request.method() === 'POST') {
      const body = request.postDataJSON()
      submissions.push(body)
      if (body.action === 'delete') {
        note = undefined
        return route.fulfill({ json: { ...summary(), note: null } })
      }
      // The ledger issues the stored draft using its confirmed total.
      if (body.expected_total && body.action === 'issue') {
        note = {
          ...note,
          state: 'issued',
          number: 'CN_231226',
          pdf_available: true
        }
        return route.fulfill({ json: { ...summary(), note } })
      }
      note = {
        id: 'test-note',
        number: body.action === 'draft' ? '' : 'CN_231226',
        date: body.issue_date,
        signatory_name: body.signatory_name,
        signatory_title: body.signatory_title,
        issuer_signature: body.issuer_signature,
        has_signature: !!body.issuer_signature,
        invoice: source,
        currency: 'MYR',
        amount: '2120.00',
        base: '2000.00',
        tax: '120.00',
        reason: body.reason,
        description: body.description,
        terms: body.terms,
        state: body.action === 'draft' ? 'draft' : 'issued',
        language: body.language,
        full: body.full,
        voided: null,
        void_reason: '',
        pdf_available: body.action === 'issue'
      }
      return route.fulfill({ json: { ...summary(), note } })
    }
    if (p === path + '/test-note/void') {
      note = {
        ...note,
        state: 'void',
        voided: '2026-12-23',
        void_reason: request.postDataJSON().reason
      }
      return route.fulfill({ json: { ...summary(), note } })
    }
    return route.fulfill({ json: [] })
  })
  return submissions
}

async function signCredit(page) {
  const issue = page.getByRole('button', {
    name: /^(Issue credit note|正式开具)$/
  })
  await expect(issue).toBeDisabled()
  await page.locator('[name=signatory_name]').fill('Test Signer')
  await page.locator('[name=signatory_title]').fill('Manager')
  await expect(issue).toBeDisabled()
  const pad = page.getByTestId('signature-pad-canvas')
  await pad.scrollIntoViewIfNeeded()
  const { x, y } = await pad.boundingBox()
  await page.mouse.move(x + 30, y + 50)
  await page.mouse.down()
  await page.mouse.move(x + 90, y + 70, { steps: 5 })
  await page.mouse.up()
  await expect(issue).toBeEnabled()
}

async function expectLedger(page) {
  await expect(page).toHaveURL(/\/quotation\/sales\/credits$/)
  await expect(page.getByTestId('credit-ledger')).toBeVisible()
  await expect(page.getByTestId('credit-editor')).toHaveCount(0)
  await expect(page.getByTestId('credit-ledger')).toContainText('QA Customer')
}

async function reopenDraft(page) {
  await page.getByRole('link', { name: /^(Edit draft|编辑草稿)$/ }).click()
  await expect(page).toHaveURL(/credits\/test-note$/)
}

for (const language of ['en', 'zh-CN']) {
  test(
    'credit note workflow from independent menu (' + language + ')',
    async ({ page }, testInfo) => {
      await page.setViewportSize({ width: 1512, height: 982 })
      const submissions = await setup(page, language)
      await page.goto('/quotation/sales/credits')
      await expect(page.getByTestId('credit-ledger')).toBeVisible()
      const sidebar = page.locator('.quotation-sidebar')
      if (language === 'en') {
        await expect(page.getByPlaceholder('MM / DD / YYYY')).toBeVisible()
      }
      await expect(
        sidebar.getByText(/^(All Credit Notes|贷项通知单列表)$/)
      ).toBeVisible()
      await sidebar.getByText(/^(New Credit Note|新建贷项通知单)$/).click()
      const invoicePicker = page.getByTestId('credit-source')
      await invoicePicker.fill('qa-inv-001')
      await page.getByRole('option', { name: /QA-INV-001/ }).click()
      await expect(invoicePicker).toHaveValue(sourceLabel)
      await page.getByTestId('credit-reason').click()
      await page
        .getByTestId('credit-reason-menu')
        .getByRole('button', { name: /Billing error|开票错误/ })
        .click()
      await expect(page.getByTestId('credit-reason')).toHaveText(
        /Billing error|开票错误/
      )
      await expect(page.getByTestId('credit-remaining')).toContainText(
        'RM 10,600.00'
      )
      await page.getByTestId('credit-base-input').fill('2000')
      await expect(page.getByTestId('credit-tax')).toHaveText('RM 120.00')
      await expect(page.getByTestId('credit-total')).toHaveText('RM 2,120.00')
      await expect(page.getByTestId('credit-preview')).toContainText(
        'RM 2,120.00'
      )
      const fixedPreview = page.getByTestId('credit-preview')
      await expect(fixedPreview).toContainText('Credit Note')
      await expect(fixedPreview).toContainText('Billing error')
      await expect(fixedPreview).not.toContainText(/贷项通知单|开票错误|冲减总额/)
      if (language === 'en') {
        const editor = page.getByTestId('credit-editor')
        const preview = page.getByTestId('credit-preview')
        for (const label of [
          'Credit note details',
          'Original invoice amount',
          'Total credited',
          'Amount available for credit',
          'Credit amount before tax',
          'Credit remaining balance',
          'Invoice total after credits'
        ]) {
          await expect(editor).toContainText(label)
        }
        for (const label of [
          'Credit Note',
          'Date',
          'Original Invoice No.',
          'Reason for Credit Note / Additional Notes:',
          'Subtotal',
          'Total Credit Amount',
          'Draft · Not for accounting purposes'
        ]) {
          await expect(preview).toContainText(label)
        }
        await expect(editor).not.toContainText(/[\u4e00-\u9fff]/)
      }
      await page.screenshot({
        path: testInfo.outputPath('create-' + language + '.png')
      })
      await page
        .getByRole('button', { name: /^(Save draft|保存草稿)$/ })
        .click()
      await expectLedger(page)
      await reopenDraft(page)
      await expect(page.getByTestId('credit-base-input')).toHaveValue('2000.00')
      await expect(page.getByTestId('credit-remaining')).toContainText(
        'RM 10,600.00'
      )
      const issueButton = page.getByRole('button', {
        name: /^(Issue credit note|正式开具)$/
      })
      await signCredit(page)
      await issueButton.click()
      const issueDialog = page.getByRole('alertdialog', {
        name: /^(Issue credit note|开具贷项通知单)$/
      })
      await expect(issueDialog).toBeVisible()
      await expect(issueDialog).toContainText('QA-INV-001')
      await expect(issueDialog).toContainText('RM 2,120.00')
      await issueDialog.getByRole('button', { name: /^(Cancel|取消)$/ }).click()
      await expect(issueDialog).toBeHidden()
      expect(submissions).toHaveLength(1)
      await issueButton.click()
      await page.screenshot({
        path: testInfo.outputPath('issue-dialog-' + language + '.png')
      })
      await issueDialog
        .getByRole('button', { name: /^(Confirm issue|确认开具)$/ })
        .click()
      await expectLedger(page)
      await expect(page.getByTestId('credit-ledger')).toContainText('CN_231226')
      // Verify the existing deep link independently of the save redirect.
      await page.goto('/quotation/sales/credits/test-note')
      await expect(
        page.getByRole('heading', { name: 'CN_231226' })
      ).toBeVisible()
      await expect(
        page.locator('[data-quotation-pdf-page="1"][data-rendered="true"]')
      ).toBeVisible()
      expect(submissions[0]).toMatchObject({
        action: 'draft',
        amount: '2000',
        reason: 'Billing error',
        language: 'en'
      })
      expect(submissions[1]).toMatchObject({
        action: 'issue',
        draft_id: 'test-note',
        amount: '2000.00'
      })
      await expect(page.getByTestId('credit-remaining')).toContainText(
        'RM 8,480.00'
      )
      await expect(page.getByTestId('credit-base-input')).toBeDisabled()
      const download = page.waitForEvent('download')
      await page
        .getByRole('button', { name: /^(Download PDF|下载 PDF)$/ })
        .click()
      expect((await download).suggestedFilename()).toBe('CN_231226.pdf')
      await sidebar.getByText(/^(All Credit Notes|贷项通知单列表)$/).click()
      await page.getByTestId('credit-ledger').getByRole('row').filter({
        hasText: 'CN_231226'
      }).getByText('QA Customer').click()
      const issuedDrawer = page.getByTestId('credit-detail-drawer')
      await expect(issuedDrawer.getByText(/^(View details|查看完整详情)$/)).toHaveCount(0)
      const drawerDownload = page.waitForEvent('download')
      await issuedDrawer.getByRole('button', { name: /^(Download PDF|下载 PDF)$/ }).click()
      expect((await drawerDownload).suggestedFilename()).toBe('CN_231226.pdf')
      await issuedDrawer.getByRole('button', { name: /^(Void credit note|作废贷项通知单)$/ }).click()
      const voidDialog = page.getByRole('alertdialog', {
        name: /^(Void credit note|作废贷项通知单)$/
      })
      await expect(voidDialog).toBeVisible()
      const voidConfirm = voidDialog.getByRole('button', {
        name: /^(Confirm void|确认作废)$/
      })
      await expect(voidConfirm).toBeDisabled()
      await voidDialog.getByTestId('drawer-void-reason').fill('Correction')
      await expect(voidConfirm).toBeEnabled()
      await voidConfirm.click()
      await expect(issuedDrawer.getByText(/^(Voided|已作废)$/)).toBeVisible()
      await expect(issuedDrawer.getByRole('button', { name: /^(Void credit note|作废贷项通知单)$/ })).toHaveCount(0)
      await issuedDrawer.getByRole('button', { name: /^(Close credit note|关闭贷项通知单)$/ }).click()
      await expect(page.getByTestId('credit-ledger')).toContainText(/Voided|已作废/)
      await expect(page.getByTestId('credit-ledger')).toContainText(
        'CN_231226'
      )
      await page.screenshot({
        path: testInfo.outputPath('list-' + language + '.png')
      })
      await page.getByTestId('credit-ledger').getByRole('row').filter({
        hasText: 'CN_231226'
      }).getByText('QA Customer').click()
      const drawer = page.getByTestId('credit-detail-drawer')
      await expect(drawer).toBeVisible()
      await expect(drawer.locator('canvas[data-rendered="true"]')).toBeVisible()
      await expect(page).toHaveURL(/credits$/)
      await drawer.getByRole('button', {
        name: /^(Close credit note|关闭贷项通知单)$/
      }).click()
      await expect(drawer).toHaveCount(0)

    }
  )
}

test('invoice list and detail lead to the same credit editor', async ({
  page
}) => {
  await setup(page, 'en')
  const invoice = {
    ...source,
    status: 'issued',
    document_kind: 'invoice',
    source_type: 'manual',
    total_amount: source.total,
    subtotal_amount: '10000.00',
    tax_amount: '600.00',
    items: [],
    pdf_available: false
  }
  await page.route(
    (url) => url.pathname === root + '/invoices',
    (route) =>
      route.fulfill({
        json: {
          items: [invoice],
          page: 1,
          page_size: 10,
          total: 1,
          total_pages: 1
        }
      })
  )
  await page.route(
    (url) => url.pathname === root + '/invoices/' + source.id,
    (route) => route.fulfill({ json: invoice })
  )
  await page.goto('/quotation/sales/invoices')
  await page.getByRole('button', { name: /delete invoice/i }).click()
  const originalDialog = page.getByRole('alertdialog', {
    name: /delete invoice/i
  })
  await expect(originalDialog).toBeVisible()
  await expect(originalDialog).toContainText('QA-INV-001')
  await expect(
    originalDialog.getByRole('button', { name: 'Delete', exact: true })
  ).toBeVisible()
  await originalDialog
    .getByRole('button', { name: 'Cancel', exact: true })
    .click()
  await expect(originalDialog).toBeHidden()
  await page
    .getByRole('link', { name: 'Create credit note', exact: true })
    .click()
  await expect(page).toHaveURL(/credits\/create\?invoice=credit-source/)
  await expect(page.getByTestId('credit-source')).toHaveValue(sourceLabel)
  await expect(page.getByTestId('credit-remaining')).toContainText(
    'RM 10,600.00'
  )
  await page.goto('/quotation/sales/invoices/' + source.id)
  await expect(
    page.getByText('Amount available for credit', { exact: true })
  ).toBeVisible()
  await page
    .getByRole('link', { name: 'Create credit note', exact: true })
    .click()
  await expect(page.getByTestId('credit-source')).toHaveValue(sourceLabel)
})

test('original invoice search is bounded, keyboard accessible and selection only', async ({
  page
}) => {
  await setup(page, 'zh-CN')
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.goto('/quotation/sales/credits/create')
  const input = page.getByTestId('credit-source')
  await expect(page.getByRole('combobox', { name: '原发票' })).toBeVisible()
  await input.click()
  await input.press('ArrowDown')
  const list = page.getByRole('listbox')
  await expect(list).toBeVisible()
  await expect(list.getByRole('option')).toHaveCount(21)
  expect(
    await list.evaluate(
      (el) => el.clientHeight < el.scrollHeight && el.clientHeight <= 256
    )
  ).toBe(true)
  await input.fill('older customer 19')
  await expect(list.getByRole('option')).toHaveCount(1)
  await expect(list).toContainText('OLDER-19')
  await input.fill('mYr')
  await expect(list.getByRole('option')).toHaveCount(1)
  await input.fill('missing invoice')
  await expect(list.getByText('没有匹配的发票')).toBeVisible()
  await expect(list.getByRole('option')).toHaveCount(0)
  await input.fill('QA-INV-001')
  await expect(list.getByRole('option', { name: /QA-INV-001/ })).toBeVisible()
  await input.press('ArrowDown')
  await expect(input).toHaveAttribute(
    'aria-activedescendant',
    /headlessui-combobox-option/
  )
  await input.press('Enter')
  await expect(input).toHaveValue(sourceLabel)
  await expect(page.getByTestId('credit-remaining')).toContainText(
    'RM 10,600.00'
  )
  await page.getByTestId('credit-base-input').fill('2000')
  await input.fill('older customer')
  await input.press('Escape')
  await expect(input).toHaveValue(sourceLabel)
  await expect(page.getByTestId('credit-base-input')).toHaveValue('2000')
  await input.fill('qa customer')
  await list.getByRole('option', { name: /QA-INV-001/ }).click()
  await expect(page.getByTestId('credit-base-input')).toHaveValue('2000')
  await input.fill('OLDER-19')
  await list.getByRole('option', { name: /OLDER-19/ }).click()
  await expect(input).toHaveValue(/OLDER-19/)
  await expect(page.getByTestId('credit-remaining')).toContainText(
    'US$ 10,600.00'
  )
  await expect(page.getByTestId('credit-base-input')).toHaveValue('')
})

test('credit ledger uses project dropdowns and sends selected filters', async ({
  page
}) => {
  await setup(page, 'zh-CN')
  await page.goto('/quotation/sales/credits')
  await expect(page.getByTestId('credit-ledger').locator('select')).toHaveCount(
    0
  )
  const status = page.getByTestId('credit-status-filter')
  const currency = page.getByTestId('credit-currency-filter')
  await status.click()
  const stateRequest = page.waitForRequest(
    (request) =>
      new URL(request.url()).pathname === root + '/credits' &&
      new URL(request.url()).searchParams.get('state') === 'issued'
  )
  await page
    .getByTestId('credit-status-filter-menu')
    .getByRole('button', { name: '已开具', exact: true })
    .click()
  await stateRequest
  await expect(status).toHaveText('已开具')
  await currency.click()
  const currencyRequest = page.waitForRequest(
    (request) =>
      new URL(request.url()).pathname === root + '/credits' &&
      new URL(request.url()).searchParams.get('currency') === 'MYR'
  )
  await page
    .getByTestId('credit-currency-filter-menu')
    .getByRole('button', { name: 'MYR', exact: true })
    .click()
  await currencyRequest
  await expect(currency).toHaveText('MYR')
  await page.getByRole('button', { name: '重置筛选' }).click()
  await expect(status).toHaveText('全部状态')
  await expect(currency).toHaveText('全部币种')
})

test('quote-only user cannot see or navigate to credit notes', async ({
  page
}) => {
  await setup(page, 'en', {
    ...user,
    access_profile: {
      ...user.access_profile,
      invoice_credit: false,
      invoice_access: { enabled: false, role: null, capabilities: [] }
    }
  })
  await page.goto('/quotation/sales/credits')
  await expect(page).toHaveURL(/\/dashboard$/)
  await page.goto('/quotation/list')
  await expect(page.getByText('Credit Notes', { exact: true })).toHaveCount(0)
  await expect(page.getByTestId('credit-ledger')).toHaveCount(0)
})

test('English issue-date picker sends an ISO date filter', async ({ page }) => {
  await setup(page, 'en')
  await page.goto('/quotation/sales/credits')
  const picker = page.getByPlaceholder('MM / DD / YYYY')
  await expect(picker).toBeVisible()
  await picker.click()
  const date = page.locator('.dp__cell_inner:not(.dp__cell_offset)').first()
  await expect(date).toBeVisible()
  const request = page.waitForRequest((req) => {
    const url = new URL(req.url())
    return (
      url.pathname === root + '/credits' &&
      /^\d{4}-\d{2}-\d{2}$/.test(url.searchParams.get('date') || '')
    )
  })
  await date.click()
  await request
  await expect(picker).toHaveValue(/^\d{2}\/\d{2}\/\d{4}$/)
})

for (const locale of ['en', 'zh-CN']) {
  test(
    'Other supports a custom credit reason (' + locale + ')',
    async ({ page }) => {
      const submissions = await setup(page, locale)
      await page.goto('/quotation/sales/credits/create')
      const picker = page.getByTestId('credit-source')
      await picker.fill('QA-INV-001')
      await page.getByRole('option', { name: /QA-INV-001/ }).click()
      await page.getByTestId('credit-base-input').fill('2000')
      await page.getByTestId('credit-reason').click()
      await page
        .getByTestId('credit-reason-menu')
        .getByRole('button', { name: /^(Other|其他)$/ })
        .click()
      const custom = page.getByTestId('credit-custom-reason')
      const save = page.getByRole('button', { name: /^(Save draft|保存草稿)$/ })
      await expect(custom).toBeVisible()
      await expect(save).toBeDisabled()
      await custom.fill('   ')
      await expect(save).toBeDisabled()
      const reason = 'Credit for overlapping renewal periods'
      await custom.fill(reason)
      await expect(page.getByTestId('credit-preview')).toContainText(reason)
      await expect(save).toBeEnabled()
      await save.click()
      await expectLedger(page)
      await reopenDraft(page)
      await expect(custom).toHaveValue(reason)
      expect(submissions[0].reason).toBe(reason)
      await page.getByTestId('credit-reason').click()
      await page
        .getByTestId('credit-reason-menu')
        .getByRole('button', { name: /^(Billing error|开票错误)$/ })
        .click()
      await expect(custom).toHaveCount(0)
      await expect(save).toBeEnabled()
    }
  )
}

test('long seller address wraps without splitting the credit note date or number', async ({
  page
}) => {
  await setup(page, 'en')
  await page.goto('/quotation/sales/credits/create')
  const picker = page.getByTestId('credit-source')
  await picker.fill('QA-INV-001')
  await page.getByRole('option', { name: /QA-INV-001/ }).click()
  for (const width of [1280, 1512, 1920]) {
    await page.setViewportSize({ width, height: 982 })
    const details = await page.getByTestId('credit-preview').evaluate((el) => {
      const lines = (selector) => {
        const node = el.querySelector(selector)
        const range = document.createRange()
        range.selectNodeContents(node.querySelector('span') || node)
        return new Set(
          [...range.getClientRects()].map((r) => Math.round(r.top))
        ).size
      }
      const date = el.querySelector('[data-testid="credit-note-date"]')
      const number = el.querySelector('[data-testid="credit-note-number"]')
      return {
        address: lines('[data-testid="credit-seller-address"]'),
        date: lines('[data-testid="credit-note-date"]'),
        number: lines('[data-testid="credit-note-number"]'),
        dateFits: date.scrollWidth <= date.clientWidth + 1,
        numberFits: number.scrollWidth <= number.clientWidth + 1
      }
    })
    expect(details.address).toBeGreaterThan(1)
    expect(details).toMatchObject({
      date: 1,
      number: 1,
      dateFits: true,
      numberFits: true
    })
  }
  await page.getByTestId('credit-base-input').fill('2000')
  await page.getByRole('button', { name: 'Save draft', exact: true }).click()
  await expectLedger(page)
})

test('draft delete uses the same confirmation dialog and cancel is safe', async ({
  page
}) => {
  const submissions = await setup(page, 'en')
  await page.goto('/quotation/sales/credits/create')
  const picker = page.getByTestId('credit-source')
  await picker.fill('QA-INV-001')
  await page.getByRole('option', { name: /QA-INV-001/ }).click()
  await page.getByTestId('credit-base-input').fill('2000')
  await page.getByRole('button', { name: 'Save draft', exact: true }).click()
  await expectLedger(page)
  await reopenDraft(page)
  const deleteButton = page.getByRole('button', {
    name: 'Delete draft',
    exact: true
  })
  await deleteButton.click()
  const dialog = page.getByRole('alertdialog', {
    name: 'Delete draft credit note'
  })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toBeHidden()
  expect(submissions).toHaveLength(1)
  await deleteButton.click()
  await dialog
    .getByRole('button', { name: 'Confirm delete', exact: true })
    .click()
  await expect(page).toHaveURL(/credits$/)
  expect(submissions[1]).toMatchObject({
    action: 'delete',
    draft_id: 'test-note'
  })
})

test('invoice credit button fits the existing action strip at desktop widths', async ({
  page
}) => {
  await setup(page, 'en')
  const invoice = {
    ...source,
    status: 'issued',
    document_kind: 'invoice',
    source_type: 'manual',
    total_amount: '12000240.00',
    subtotal_amount: '12000240.00',
    tax_amount: '0.00',
    items: [],
    pdf_available: true,
    feishu_url: 'https://example.test/invoice.pdf'
  }
  await page.route(
    (url) => url.pathname === root + '/invoices',
    (route) =>
      route.fulfill({
        json: {
          items: [
            invoice,
            { ...invoice, id: 'import', invoice_no: 'QA-IMPORT', source_type: 'feishu' }
          ],
          page: 1,
          page_size: 10,
          total: 2,
          total_pages: 1
        }
      })
  )
  await page.goto('/quotation/sales/invoices')
  const actions = page.getByTestId('invoice-credit-action')
  await expect(actions).toHaveCount(2)
  const action = actions.first()
  await expect(action).toBeVisible()
  await expect(action).toHaveAttribute('aria-label', 'Create credit note')
  await expect(action).toHaveAttribute('title', 'Create credit note')
  await expect(action.locator('svg')).toBeVisible()
  for (const width of [1280, 1512, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    // ResizeObserver measures the entire set of actual icon actions.
    await expect
      .poll(async () =>
        action.evaluate((el) => {
          const strip = el.closest('.dm-document-actions')
          const cell = el.closest('td')
          const bounds = cell.getBoundingClientRect()
          const items = [...strip.children]
            .map((item) => item.getBoundingClientRect())
            .filter((rect) => rect.width > 0)
          return (
            items.length >= 5 &&
            items.every(
              (item, i) =>
                item.left >= bounds.left - 1 &&
                item.right <= bounds.right + 1 &&
                (i === 0 || items[i - 1].right <= item.left + 1)
            )
          )
        })
      )
      .toBe(true)
    await expect(action).toHaveText('Credit')
    await expect.poll(() => actions.evaluateAll(([first, second]) =>
      Math.abs(first.getBoundingClientRect().left -
        second.getBoundingClientRect().left)
    )).toBeLessThan(1)
    expect(await action.evaluate(el =>
      el.closest('.dm-document-actions').children.length
    )).toBeGreaterThan(await actions.last().evaluate(el =>
      el.closest('.dm-document-actions').children.length
    ))
  }
})

for (const language of ['en', 'zh-CN']) {
  test(
    'invoice list marks partial and fully credited invoices (' + language + ')',
    async ({ page }, testInfo) => {
      await setup(page, language)
      const fixture = {
        ...source,
        status: 'issued',
        document_kind: 'invoice',
        source_type: 'manual',
        total_amount: '1000.00',
        subtotal_amount: '1000.00',
        tax_amount: '0.00',
        items: [],
        pdf_available: false
      }
      const rows = [
        {
          ...fixture,
          id: 'partial',
          invoice_no: 'QA-PARTIAL',
          credit_summary: { credited: '750.00', remaining: '250.00' }
        },
        {
          ...fixture,
          id: 'full',
          invoice_no: 'QA-FULL',
          credit_summary: { credited: '1000.00', remaining: '0.00' }
        },
        {
          ...fixture,
          id: 'new',
          invoice_no: 'QA-NEW',
          credit_summary: { credited: '0.00', remaining: '1000.00' }
        }
      ]
      const extraRequests = []
      page.on('request', (req) => {
        if (new URL(req.url()).pathname.includes('/credits'))
          extraRequests.push(req.url())
      })
      await page.route(
        (url) => url.pathname === root + '/invoices',
        (route) =>
          route.fulfill({
            json: {
              items: rows,
              page: 1,
              page_size: 10,
              total: rows.length,
              total_pages: 1
            }
          })
      )
      await page.goto('/quotation/sales/invoices')
      const partial = page.getByRole('row', { name: /QA-PARTIAL/ })
      const full = page.getByRole('row', { name: /QA-FULL/ })
      const untouched = page.getByRole('row', { name: /QA-NEW/ })
      await expect(partial.locator('.dm-document-amount')).toContainText(
        '1,000.00'
      )
      await expect(partial.getByTestId('invoice-credited-amount')).toHaveText(
        language === 'en' ? 'Credited - RM 750.00' : '已冲减 - RM 750.00'
      )
      await expect(partial.getByTestId('invoice-credit-action')).toHaveText(
        language === 'en' ? 'Credit' : '冲减'
      )
      await expect(partial.getByTestId('invoice-credit-action')).toBeEnabled()
      await expect(full.getByTestId('invoice-credited-amount')).toHaveText(
        language === 'en' ? 'Fully credited' : '全额冲减'
      )
      await expect(full.getByTestId('invoice-credit-action')).toBeDisabled()
      await expect(
        untouched.getByTestId('invoice-credited-amount')
      ).toHaveCount(0)
      await expect(untouched.getByTestId('invoice-credit-action')).toBeEnabled()
      expect(extraRequests).toHaveLength(0)
      await page.screenshot({ path: testInfo.outputPath('invoice-credit-status-' + language + '.png') })
    }
  )
}

test('invoice details populate editable credit fields and line totals', async ({ page }, testInfo) => {
  const submissions = await setup(page, 'zh-CN')
  await page.setViewportSize({width:1512,height:982})
  await page.route('**/invoices/credit-source/credits', async route => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({json:{
      invoice:{...source,bank_name:'Example Bank',signatory_name:'Test Seller'},
      items:[{product_name:'Migration service',description:'Stripe receipt',quantity:'1000',unit_price:'10.00'}],
      credited:'0.00',remaining:'10600.00',total:'10600.00',notes:[]
    }})
  })
  await page.goto('/quotation/sales/credits/create?invoice=credit-source')
  const customer=page.locator('[name=customer_name]')
  await expect(customer).toHaveValue('QA Customer')
  await expect(page.locator('[name=bank_name]')).toHaveValue('Example Bank')
  const preview=page.getByTestId('credit-preview')
  await page.locator('[name=contract_number]').fill('C-2026')
  await page.locator('[name=purchase_order_no]').fill('PO-456')
  await expect(preview.locator('.contact-table')).toContainText('C-2026')
  await expect(preview.locator('.contact-table')).not.toContainText('PO-456')
  await expect(preview).toContainText('PO No.: PO-456')
  await expect(preview).toContainText('Migration service')
  await expect(preview).toContainText('Test Seller')
  await page.screenshot({path:testInfo.outputPath('autofill.png')})
  const meta = preview.locator('.paper-document-meta span')
  await expect(meta).toHaveCount(4)
  for (const field of await meta.all()) {
    await expect(field).toHaveCSS('border-bottom-style', 'solid')
  }
  const date = await meta.first().innerText()
  await expect(meta.nth(2)).toHaveText('CN_' + date.replaceAll('.', ''))
  await page.locator('[name=remarks]').fill('Customer reference')
  await expect(preview.locator('.paper-remarks > p').first()).toHaveText(
    'Remarks: Customer reference'
  )
  await expect(preview.locator('.paper-bank')).not.toContainText('Customer reference')
  await customer.fill('Corrected customer')
  await page.locator('[name=customer_contact_phone]').fill('12345678')
  await page.getByLabel('数量',{exact:true}).fill('100')
  await expect(preview).toContainText('Corrected customer')
  await expect(preview).toContainText('12345678')
  await expect(page.getByTestId('credit-total')).toContainText('RM 1,060.00')
  await page.getByRole('button',{name:'保存草稿'}).click()
  await expectLedger(page)
  expect(submissions[0]).toMatchObject({
    amount:'1000.00',
    fields_override:{customer_name:'Corrected customer',customer_contact_phone:'12345678'},
    lines:[{quantity:'100',unit_price:'10.00',extended:'1000.00'}]
  })
})

test('ledger issues, downloads, voids, copies and deletes', async ({ page }) => {
  const posts = await setup(page, 'en')
  const root = '/quotation/sales/credits'
  const button = name => page.getByRole('button', { name, exact: true })
  await page.goto(root + '/create?invoice=credit-source')
  await page.getByTestId('credit-base-input').fill('2000')
  await signCredit(page)
  await button('Save draft').click()
  await expectLedger(page)
  await page.getByRole('link', { name: 'Edit draft' }).click()
  await expect(page.getByTestId('credit-base-input')).toHaveValue('2000.00')
  await page.goto(root)
  await button('Issue credit note').click()
  await button('Cancel').click()
  expect(posts).toHaveLength(1)
  await button('Issue credit note').click()
  await button('Confirm issue').click()
  await expect(button('Download PDF')).toBeVisible()
  expect(posts[1]).toMatchObject({
    action: 'issue', draft_id: 'test-note', expected_total: '2120.00'
  })
  const saved = page.waitForEvent('download')
  await button('Download PDF').click()
  expect((await saved).suggestedFilename()).toBe('CN_231226.pdf')
  await button('Void credit note').click()
  await expect(button('Confirm void')).toBeDisabled()
  await page.getByRole('alertdialog').locator('textarea').fill('Correction')
  await button('Confirm void').click()
  await expect(page.getByText('Voided', { exact: true })).toBeVisible()
  await expect(button('Download PDF')).toHaveCount(0)
  await page.getByRole('link', { name: 'Copy to draft' }).click()
  await expect(page.getByTestId('credit-base-input')).toHaveValue('2000.00')
  await button('Save draft').click()
  await expectLedger(page)
  expect(posts[2].draft_id).toBeUndefined()
  expect(posts[2].issuer_signature).toBe('')
  await button('Issue credit note').click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText('Signature details required')
  await dialog.getByRole('button', { name: 'Edit draft' }).click()
  await expect(page.getByTestId('credit-missing-signature')).toBeInViewport()
  await expect(button('Issue credit note')).toBeDisabled()
  expect(posts).toHaveLength(3)
  await page.goto(root)
  expect(posts[2].request_key).not.toBe(posts[0].request_key)
  await button('Delete draft').click()
  await button('Confirm delete').click()
  await expect(page.getByText('No credit notes found.')).toBeVisible()
})

test('direct issue requires confirmation without saving a draft', async ({ page }) => {
  const posts = await setup(page, 'en')
  await page.goto('/quotation/sales/credits/create?invoice=credit-source')
  await page.getByTestId('credit-base-input').fill('2000')
  await signCredit(page)
  await page.getByRole('button', { name: 'Issue credit note' }).click()
  expect(posts).toHaveLength(0)
  await page.getByRole('button', { name: 'Confirm issue' }).click()
  await expectLedger(page)
  await expect(page.getByRole('button', { name: 'CN_231226' })).toBeVisible()
  expect(posts).toHaveLength(1)
  expect(posts[0].action).toBe('issue')
  expect(posts[0].draft_id).toBeUndefined()
})

test('failed save keeps the editor open and retry returns to ledger', async ({ page }) => {
  await setup(page, 'en')
  await page.goto('/quotation/sales/credits/create?invoice=credit-source')
  const amount = page.getByTestId('credit-base-input')
  await amount.fill('2000')
  await page.route('**/invoices/credit-source/credits', route =>
    route.fulfill({ status: 400, json: { detail: 'Balance changed' } }),
    { times: 1 }
  )
  const save = page.getByRole('button', { name: 'Save draft', exact: true })
  await save.click()
  await expect(page.getByTestId('credit-editor').getByRole('alert')).toBeVisible()
  await expect(amount).toHaveValue('2000')
  await save.click()
  await expectLedger(page)
  await reopenDraft(page)
  await save.click()
  await expectLedger(page)
})
