import { expect, test } from '@playwright/test'

for (const language of ['en', 'zh-CN']) {
  test(`approval note and progress are separate in ${language}`, async ({ page }) => {
    const en = language === 'en'
    const note = 'QA: Regional rollout requires special pricing.'
    const quote = {
      id: 'approval-note-fixture', quote_no: 'QA-APPROVAL-001',
      project_name: 'QA Project With A Long Complete Name',
      source_type: 'manual', version_current: 1, status: 'generated',
      approval_status: 'approved', approval_note: note,
      currency: 'USD', grand_total: '97010.00', product_line: 'BDR',
      quote_date: '2026-12-29', expire_date: '2027-01-28',
      client_company: 'QA Customer', items: [], versions: []
    }
    let progressRequests = 0
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.addInitScript(lang => {
      localStorage.setItem('access_token', 'qa-test-token')
      localStorage.setItem('userLanguage', lang)
    }, language)
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
      if (path === '/api/v1/auth/user') return route.fulfill({json: {
        id: 1, username: 'qa-admin', is_staff: true,
        access_profile: {
          quotation_role: 'quotation_admin',
          visible_features: ['quotation_management'],
          available_platforms: [{key: 'quotation_management', default_path: '/quotation/list'}]
        }
      }})
      if (path.endsWith('/quotations/' + quote.id + '/approval')) {
        progressRequests++
        await new Promise(resolve => setTimeout(resolve, 750))
        return route.fulfill({json: {
          status: 'approved', version: 1, round: 1, submitter: 'Alex Tan',
          approval_note: note, submitted_at: '2026-12-29T08:00:00Z',
          instance_url: 'https://example.test/approval',
          authorization: {reasons: [], authorization: {plans: []}},
          progress: {tasks: [{node_name: '审批', approver_name: 'Jamie Lee', status: 'APPROVED', end_time: '2026-12-29T08:05:00Z'}]}
        }})
      }
      if (path.endsWith('/quotations')) return route.fulfill({json:{items:[quote], total:1,page:1,page_size:10,total_pages:1}})
      if (path.endsWith('/catalog')) return route.fulfill({json:{initialized:true,products:[],services:[],discounts:[],product_lines:[],payment_terms:[]}})
      return route.fulfill({json:[]})
    })
    await page.goto('/quotation/list')
    await expect(page.getByText(quote.quote_no, { exact: true })).toBeVisible()
    await page.getByTestId('approval-note-trigger').click()
    const notePanel = page.getByRole('dialog', {name: en ? 'Approval note' : '审批备注'})
    await expect(notePanel.getByText(note)).toBeVisible()
    expect(progressRequests).toBe(0)
    await page.keyboard.press('Escape')
    await expect(notePanel).not.toBeVisible()
    await page.locator('[data-approval-trigger]').hover()
    const progress = page.getByRole('dialog', {name: en ? 'Approval progress' : '审批进度'})
    await expect(progress.getByRole('status')).toBeVisible()
    await expect(progress.getByText('Jamie Lee')).toBeVisible()
    await expect(progress.getByText(en ? 'Approval' : '审批', {exact:true})).toBeVisible()
    await expect(progress.getByText(note)).toHaveCount(0)
    if (en) await expect(progress.getByText('审批', {exact:true})).toHaveCount(0)
    expect(progressRequests).toBe(1)
  })
}


for (const [language, outcome, message, badge] of [
  ['en', 'approved', 'This quote has already been approved and cannot be withdrawn.', 'Approved'],
  ['zh-CN', 'rejected', '该报价已被拒绝，无需撤回。', '已拒绝'],
  ['en', 'pending', 'Withdrawal not confirmed. Refresh before trying again.', 'Pending approval'],
  ['zh-CN', 'canceled', '审批已撤回。', '已撤回']
]) {
  test(`withdrawal ${outcome} shows toast and refreshes row ${language}`, async ({ page }) => {
    const en = language === 'en'
    const quote = {id:'withdraw-feedback',quote_no:'QA-WITHDRAW-FEEDBACK',project_name:'QA Project',source_type:'manual',version_current:1,status:'generated',approval_status:'pending',can_withdraw:true,currency:'USD',grand_total:'100.00',client_company:'QA',items:[],versions:[]}
    await page.setViewportSize({width:1440,height:900})
    await page.addInitScript(lang => { localStorage.setItem('access_token','qa-test-token');localStorage.setItem('userLanguage',lang) },language)
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname.replace(/\/$/,'')
      if (path === '/api/v1/auth/user') return route.fulfill({json:{id:1,username:'qa-admin',is_staff:true,access_profile:{quotation_role:'quotation_admin',visible_features:['quotation_management'],available_platforms:[{key:'quotation_management',default_path:'/quotation/list'}]}}})
      if (path.endsWith('/quotations/' + quote.id + '/approval')) {
        if (route.request().method() === 'POST') {
          quote.approval_status = outcome
          quote.can_withdraw = outcome === 'pending'
        }
        return route.fulfill({json:{status:quote.approval_status,version:1,round:1,submitter:'QA',can_withdraw:quote.can_withdraw,authorization:{reasons:[],authorization:{plans:[]}},progress:{tasks:[]}}})
      }
      if (path.endsWith('/quotations')) return route.fulfill({json:{items:[quote],total:1,page:1,page_size:10,total_pages:1}})
      if (path.endsWith('/catalog')) return route.fulfill({json:{initialized:true,products:[],services:[],discounts:[],product_lines:[],payment_terms:[]}})
      return route.fulfill({json:[]})
    })
    await page.goto('/quotation/list')
    const row=page.locator('[data-quotation-row]').first()
    const initialHeight = await row.evaluate(el => el.getBoundingClientRect().height)
    const button = row.getByRole('button',{name:en?'Withdraw':'撤回',exact:true})
    await button.click()
    await page.getByRole('alertdialog').getByRole('button',{name:en?'Withdraw':'撤回',exact:true}).click()
    await expect(page.locator('#toast-notification')).toHaveText(message)
    await expect(row.locator('[data-approval-trigger]')).toHaveText(badge)
    await expect(button).toHaveCount(outcome === 'pending' ? 1 : 0)
    await expect(row.getByText(message,{exact:true})).toHaveCount(0)
    expect(await row.evaluate(el => el.getBoundingClientRect().height)).toBe(initialHeight)
  })
}

const createPrefix = '/api/v1/quotation'
const createPath = createPrefix + '/quotations'
const createEmail = 'approval-create@example.test'
const originalQuote = {
  id: 'original-approval-quote',
  quote_no: 'QA-ORIGINAL-001',
  project_name: 'Original project',
  source_type: 'manual',
  product_line: 'BDR',
  status: 'generated',
  approval_status: 'approved',
  version_current: 1,
  client_company: 'QA Customer',
  contact_person: 'QA Contact',
  email: 'buyer@example.test',
  created_by_email: createEmail,
  currency: 'USD',
  grand_total: '100.00',
  quote_date: '2026-12-29',
  expire_date: '2027-01-28',
  payment_terms: '100% upon invoice',
  issuer_contact_email: createEmail,
  issuer_contact_name: 'QA Sales',
  items: [
    {
      id: 'line-a',
      type: 'Software',
      description: 'QA license',
      qty: 1,
      list_price: '100',
      net_unit_price: '100',
      extended_price: '100'
    }
  ],
  versions: []
}

async function setupCreation(page, language, options = {}) {
  const state = {
    quotes: new Map([[originalQuote.id, { ...originalQuote }]]),
    quoteWrites: [],
    approvalWrites: [],
    approvalReads: 0,
    failOnce: !!options.failOnce
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.addInitScript((lang) => {
    localStorage.setItem('access_token', 'qa-test-token')
    if (!localStorage.getItem('userLanguage'))
      localStorage.setItem('userLanguage', lang)
  }, language)
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace(/\/$/, '')
    if (path === '/api/v1/auth/user')
      return route.fulfill({
        json: {
          id: 1,
          username: 'approval-create',
          email: createEmail,
          is_staff: true,
          profile: { nickname: 'QA Sales' },
          access_profile: {
            quotation_role: 'quotation_admin',
            visible_features: ['quotation_management'],
            available_platforms: [
              { key: 'quotation_management', default_path: '/quotation/list' }
            ],
            landing_path: '/quotation/list'
          }
        }
      })
    if (path === createPrefix + '/catalog')
      return route.fulfill({
        json: {
          initialized: true,
          products: [],
          services: [],
          discounts: [],
          product_lines: [{ value: 'BDR', label: 'HyperBDR' }],
          payment_terms: []
        }
      })
    if (path === createPath + '/form-context')
      return route.fulfill({
        json: {
          items: [],
          quote_numbers: [],
          line_item_history: [],
          page: 1,
          has_more: false
        }
      })
    if (path === createPath && request.method() === 'GET')
      return route.fulfill({
        json: {
          items: [...state.quotes.values()],
          total: state.quotes.size,
          page: 1,
          page_size: 10,
          total_pages: 1
        }
      })
    if (
      (path === createPath && request.method() === 'POST') ||
      (path === createPath + '/' + originalQuote.id &&
        request.method() === 'PUT')
    ) {
      const payload = request.postDataJSON()
      state.quoteWrites.push({ method: request.method(), payload })
      if (options.failCreate)
        return route.fulfill({
          status: 400,
          json: { detail: 'QA create failure' }
        })
      const edit = request.method() === 'PUT'
      const formal = edit
        ? payload.status === 'generated'
        : payload.will_generate === true
      const id = edit ? originalQuote.id : 'created-approval-quote'
      const quote = {
        ...originalQuote,
        ...payload,
        id,
        quote_no: edit ? originalQuote.quote_no : 'QA-CREATED-002',
        status: formal ? 'generated' : 'draft',
        approval_status: formal ? options.status || 'unsubmitted' : 'draft',
        version_current: formal ? (edit ? 2 : 1) : 0,
        approval_note: '',
        can_submit: formal && options.canSubmit !== false
      }
      state.quotes.set(id, quote)
      return route.fulfill({ status: edit ? 200 : 201, json: quote })
    }
    if (
      path.startsWith(createPath + '/') &&
      path.endsWith('/generate') &&
      request.method() === 'POST'
    ) {
      const id = path.split('/').at(-2)
      const quote = state.quotes.get(id)
      const payload = request.postDataJSON()
      state.quoteWrites.push({ method: 'generate', payload })
      Object.assign(quote, {
        status: 'generated',
        approval_status: 'unsubmitted',
        version_current: 1,
        can_submit: true
      })
      return route.fulfill({ json: quote })
    }
    if (path.startsWith(createPath + '/') && path.endsWith('/approval')) {
      const id = path.split('/').at(-2)
      const quote = state.quotes.get(id)
      if (!quote) return route.fulfill({ status: 404, json: {} })
      if (request.method() === 'POST') {
        const payload = request.postDataJSON()
        state.approvalWrites.push({ id, ...payload })
        if (state.failOnce) {
          state.failOnce = false
          return route.fulfill({ status: 500, json: { detail: 'QA retry' } })
        }
        quote.approval_note = payload.approval_note
        if (payload.action === 'submit') {
          quote.approval_status = 'pending'
          quote.can_submit = false
        }
      } else state.approvalReads++
      return route.fulfill({
        json: {
          status: quote.approval_status,
          version: quote.version_current,
          round: 1,
          submitter: 'QA Sales',
          approval_note: quote.approval_note,
          can_submit:
            quote.can_submit === true &&
            quote.approval_status === 'unsubmitted',
          authorization: { reasons: [], authorization: { plans: [] } },
          progress: { tasks: [] }
        }
      })
    }
    if (path.startsWith(createPath + '/')) {
      const quote = state.quotes.get(path.substring(createPath.length + 1))
      if (quote) return route.fulfill({ json: quote })
    }
    return route.fulfill({ json: [] })
  })
  return state
}

async function fillCreation(page) {
  await page.getByTestId('customer-company-input').fill('QA Customer')
  await page.getByTestId('customer-contact-input').fill('QA Contact')
  await page.getByTestId('customer-email-input').fill('buyer@example.test')
  await page
    .getByPlaceholder(
      /^(Full project name for this quote|请输入本次报价对应的项目全称)$/
    )
    .fill('QA project')
  await page
    .getByTestId('line-item-description-input')
    .first()
    .fill('QA License')
  await page.getByTestId('quote-item-list-price-input').first().fill('100')
}

for (const language of ['en', 'zh-CN']) {
  test(`formal create opens note and submits only after confirmation ${language}`, async ({
    page
  }) => {
    const state = await setupCreation(page, language)
    await page.goto('/quotation/create')
    await fillCreation(page)
    await page
      .getByRole('button', { name: /^(Save Quote|保存报价单)$/ })
      .click()
    const modal = page.getByRole('dialog', {
      name: language === 'en' ? 'Submit for approval' : '提交审批'
    })
    await expect(modal.locator('#approval-note')).toBeVisible()
    expect(state.quoteWrites).toHaveLength(1)
    expect(state.quoteWrites[0].payload).toMatchObject({
      will_generate: true,
      defer_approval: true
    })
    expect(state.approvalWrites).toHaveLength(0)
    await expect(modal.getByText('QA-CREATED-002 · QA project')).toBeVisible()
    const note = 'Context for approval\nSecond line'
    await modal.locator('#approval-note').fill(note)
    await page.evaluate(
      (lang) =>
        document
          .querySelector('#app')
          .__vue_app__.config.globalProperties.$pinia._s.get('preferences')
          .setLanguage(lang, false),
      language === 'en' ? 'zh-CN' : 'en'
    )
    await expect(page.locator('#approval-note')).toHaveValue(note)
    await page
      .getByRole('dialog')
      .getByRole('button', {
        name: language === 'en' ? '提交审批' : 'Submit',
        exact: true
      })
      .click()
    await expect.poll(() => state.approvalWrites.length).toBe(1)
    expect(state.approvalWrites[0]).toEqual({
      id: 'created-approval-quote',
      revision: 1,
      action: 'submit',
      approval_note: note
    })
    await expect(page.locator('#approval-note')).toHaveCount(0)
    await page.reload()
    await expect(page.locator('[data-quote-approval]')).toBeVisible()
    await expect(page.locator('#approval-note')).toHaveCount(0)
    expect(state.approvalWrites).toHaveLength(1)
  })
}

test('submit later persists the note and does not reopen on reload', async ({
  page
}) => {
  const state = await setupCreation(page, 'en')
  await page.goto('/quotation/create')
  await fillCreation(page)
  await page.getByRole('button', { name: 'Save Quote', exact: true }).click()
  const note = page.locator('#approval-note')
  await expect(note).toBeVisible()
  await note.fill('Saved but not submitted')
  await page.getByRole('button', { name: 'Submit later', exact: true }).click()
  await expect(note).toHaveCount(0)
  expect(state.approvalWrites).toEqual([
    {
      id: 'created-approval-quote',
      revision: 1,
      action: 'save_note',
      approval_note: 'Saved but not submitted'
    }
  ])
  await page.reload()
  await expect(page.getByTestId('approval-submit-button')).toBeVisible()
  await expect(note).toHaveCount(0)
  await page.getByTestId('approval-submit-button').click()
  await expect(note).toHaveValue('Saved but not submitted')
  expect(state.approvalWrites).toHaveLength(1)
})

test('approval action failure keeps note and explicit retry does not create a second quote', async ({
  page
}) => {
  const state = await setupCreation(page, 'en', { failOnce: true })
  await page.goto('/quotation/create')
  await fillCreation(page)
  await page.getByRole('button', { name: 'Save Quote', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Submit for approval' })
  await expect(modal.locator('#approval-note')).toBeVisible()
  await modal.locator('#approval-note').fill('Retry note')
  await modal.getByRole('button', { name: 'Submit', exact: true }).click()
  await expect(modal.getByRole('alert')).toBeVisible()
  await expect(modal.locator('#approval-note')).toHaveValue('Retry note')
  await modal.getByRole('button', { name: 'Submit', exact: true }).click()
  await expect(modal).toHaveCount(0)
  expect(state.quoteWrites).toHaveLength(1)
  expect(state.approvalWrites).toHaveLength(2)
  expect(state.approvalWrites[0]).toEqual(state.approvalWrites[1])
})

for (const [label, options, button] of [
  ['draft', {}, 'Save as Draft'],
  ['no submit permission', { canSubmit: false }, 'Save Quote'],
  ['already released', { status: 'exempt' }, 'Save Quote'],
  ['failed create', { failCreate: true }, 'Save Quote']
]) {
  test(`does not open an approval note for ${label}`, async ({ page }) => {
    const state = await setupCreation(page, 'en', options)
    await page.goto('/quotation/create')
    await fillCreation(page)
    await page.getByRole('button', { name: button, exact: true }).click()
    await expect.poll(() => state.quoteWrites.length).toBe(1)
    if (label === 'draft') await expect(page).toHaveURL(/\/quotation\/list/)
    else if (label === 'failed create')
      await expect(page.locator('#toast-notification')).toBeVisible()
    else {
      await expect(page).toHaveURL(/\/quotation\/details/)
      await expect.poll(() => state.approvalReads).toBeGreaterThan(0)
    }
    await expect(page.locator('#approval-note')).toHaveCount(0)
    expect(state.approvalWrites).toHaveLength(0)
  })
}

for (const action of ['Edit quote', 'Copy quote']) {
  test(`${action} opens only the new unsubmitted revision's note`, async ({
    page
  }) => {
    const state = await setupCreation(page, 'en')
    await page.goto('/quotation/list')
    await page
      .locator('[data-quotation-row]')
      .filter({ hasText: originalQuote.quote_no })
      .getByTitle(action, { exact: true })
      .click()
    await expect(page).toHaveURL(/\/quotation\/create/)
    await fillCreation(page)
    await page.getByRole('button', { name: 'Save Quote', exact: true }).click()
    const modal = page.getByRole('dialog', { name: 'Submit for approval' })
    await expect(modal.locator('#approval-note')).toBeVisible()
    expect(state.approvalWrites).toHaveLength(0)
    await modal.locator('#approval-note').fill('New revision note')
    await modal
      .getByRole('button', { name: 'Submit later', exact: true })
      .click()
    await expect(modal).toHaveCount(0)
    const edit = action === 'Edit quote'
    expect(state.approvalWrites).toEqual([
      {
        id: edit ? originalQuote.id : 'created-approval-quote',
        revision: edit ? 2 : 1,
        action: 'save_note',
        approval_note: 'New revision note'
      }
    ])
  })
}

test('formal generation from draft detail also opens approval note', async ({
  page
}) => {
  const state = await setupCreation(page, 'en')
  await page.goto('/quotation/create')
  await fillCreation(page)
  await page.getByRole('button', { name: 'Save as Draft', exact: true }).click()
  await expect(page).toHaveURL(/\/quotation\/list/)
  await expect(page.locator('#approval-note')).toHaveCount(0)
  await page.goto('/quotation/details/created-approval-quote')
  await page.getByRole('button', { name: 'Submit quote', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Submit for approval' })
  await expect(modal.locator('#approval-note')).toBeVisible()
  expect(state.quoteWrites[1]).toMatchObject({
    method: 'generate',
    payload: { defer_approval: true }
  })
  expect(state.approvalWrites).toHaveLength(0)
  await modal.locator('#approval-note').fill('Draft converted')
  await modal.getByRole('button', { name: 'Submit later', exact: true }).click()
  await expect(modal).toHaveCount(0)
  expect(state.approvalWrites).toEqual([
    {
      id: 'created-approval-quote',
      revision: 1,
      action: 'save_note',
      approval_note: 'Draft converted'
    }
  ])
})
