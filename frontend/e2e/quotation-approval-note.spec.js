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
