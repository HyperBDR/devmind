import { expect, test } from '@playwright/test'
import { readFile } from 'node:fs/promises'

const quote = {
  id: 'attachment-quote',
  quote_no: 'QA-PDF-001',
  source_type: 'manual',
  version_current: 1,
  product_line: 'BDR',
  project_name: 'Public attachment test',
  currency: 'USD',
  quote_date: '2026-12-18',
  expire_date: '2027-01-18',
  client_company: '验收客户',
  contact_person: 'QA Contact',
  email: 'customer@example.test',
  created_by_email: 'sales@example.test',
  status: 'generated',
  created_at: '2026-12-18T08:00:00Z',
  updated_at: '2026-12-18T08:00:00Z',
  items: [],
  versions: []
}

const attachments = [
  { id: 'a', file_name: '附件 A.pdf', scope: '项目说明', status: 'active' },
  { id: 'b', file_name: 'Appendix B.pdf', scope: 'Terms', status: 'active' },
  { id: 'archived', file_name: 'Archived.pdf', status: 'archived' }
]

async function setup(page, uiLanguage = 'en') {
  const state = { mode: 'normal', selection: [] }
  await page.addInitScript((language) => {
    localStorage.setItem('access_token', 'e2e-token')
    localStorage.setItem('userLanguage', language)
  }, uiLanguage)
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) => {
      const path = new URL(route.request().url()).pathname.replace(/\/$/, '')
      if (path === '/api/v1/auth/user')
        return route.fulfill({
          json: {
            id: 1,
            username: 'sales',
            email: 'sales@example.test',
            is_staff: true,
            profile: { nickname: 'QA Sales' },
            access_profile: {
              visible_features: ['quotation_management'],
              available_platforms: [
                { key: 'quotation_management', default_path: '/quotation/list' }
              ],
              landing_path: '/quotation/list'
            }
          }
        })
      const prefix = '/api/v1/quotation'
      if (path === `${prefix}/catalog`)
        return route.fulfill({
          json: {
            version: 'test',
            initialized: true,
            products: [],
            services: [],
            discounts: [],
            product_lines: [{ value: 'BDR', label: 'BDR' }],
            payment_terms: []
          }
        })
      if (path === `${prefix}/public-attachments`) {
        if (state.mode === 'failed')
          return route.fulfill({ status: 503, json: {} })
        return route.fulfill({
          json: state.mode === 'empty' ? [] : attachments
        })
      }
      if (path === `${prefix}/quotations`) {
        return route.fulfill({ json: { items: [quote], total: 1 } })
      }
      if (path === `${prefix}/quotations/${quote.id}`) {
        return route.fulfill({ json: quote })
      }
      if (path === `${prefix}/quotations/${quote.id}/exports`) {
        const payload = route.request().postDataJSON()
        state.selection = payload.attachment_selection
        state.formats = payload.formats
        if (state.mode === 'unavailable')
          return route.fulfill({
            status: 400,
            json: {
              detail: 'one or more selected attachments are unavailable'
            }
          })
        return route.fulfill({ json: { job_id: 'job', status: 'queued' } })
      }
      if (path === `${prefix}/exports/job`) {
        const format = state.selection.length ? 'merged_pdf' : 'pdf'
        return route.fulfill({
          json: {
            job_id: 'job',
            status: 'completed',
            assets: [{ id: format, format, file_name: `${format}.pdf` }]
          }
        })
      }
      if (
        path.startsWith(`${prefix}/documents/`) &&
        path.endsWith('/download')
      ) {
        return route.fulfill({
          contentType: 'application/pdf',
          body: `%PDF-1.4\n% ${state.selection.join(',')}\n%%EOF\n`
        })
      }
      return route.fulfill({ json: [] })
    }
  )
  return state
}

async function changeActiveLocale(page, locale) {
  await page.evaluate((language) => {
    const pinia =
      document.querySelector('#app').__vue_app__.config.globalProperties.$pinia
    // Use the same action as LanguageSwitcher without dismissing the modal.
    return pinia._s.get('preferences').setLanguage(language)
  }, locale)
}

async function openFromList(page) {
  await page
    .getByRole('row')
    .filter({ hasText: quote.quote_no })
    .getByTitle('Download', { exact: true })
    .click()
  await page.getByRole('button', { name: 'Download PDF', exact: true }).click()
}

async function expectPdfDownload(page, button, state, ids) {
  const downloadPromise = page.waitForEvent('download')
  await button.click()
  const download = await downloadPromise
  expect(state.formats).toEqual(['pdf'])
  expect(state.selection).toEqual(ids)
  expect(download.suggestedFilename()).toBe(
    ids.length ? 'merged_pdf.pdf' : 'pdf.pdf'
  )
  expect(await readFile(await download.path(), 'utf8')).toBe(
    `%PDF-1.4\n% ${ids.join(',')}\n%%EOF\n`
  )
}

test('list PDF picker follows live locale and preserves selected order', async ({
  page
}, testInfo) => {
  const state = await setup(page)
  await page.goto('/quotation/list')
  await openFromList(page)
  const picker = page.getByRole('dialog', { name: 'Download quote' })
  await expect(
    picker.getByText('Select public attachments to include with the download')
  ).toBeVisible()
  await expect(picker.getByText('项目说明')).toBeVisible()
  await expect(picker.getByText('Archived.pdf')).toHaveCount(0)

  await picker
    .getByRole('checkbox', { name: '附件 A.pdf Not selected' })
    .check()
  await picker
    .getByRole('checkbox', { name: 'Appendix B.pdf Not selected' })
    .check()
  const firstRow = picker.locator('[data-attachment-row="a"]')
  const secondRow = picker.locator('[data-attachment-row="b"]')
  await firstRow.getByTitle('Drag to reorder attachments').hover()
  await page.mouse.down()
  try {
    await secondRow.hover()
    await secondRow.hover()
  } finally {
    await page.mouse.up()
  }
  await expect(picker.locator('[data-attachment-row]').first()).toHaveAttribute(
    'data-attachment-row',
    'b'
  )

  const en = testInfo.outputPath('attachment-picker-en.png')
  await picker.screenshot({ path: en })
  await testInfo.attach('English attachment picker', { path: en })
  await changeActiveLocale(page, 'zh-CN')
  const zhPicker = page.getByRole('dialog', { name: '下载报价单' })
  await expect(
    zhPicker.getByRole('checkbox', { name: '附件 A.pdf 已选择' })
  ).toBeChecked()
  await expect(
    zhPicker.getByRole('button', { name: '合并并下载' })
  ).toBeVisible()
  await expect(
    zhPicker.locator('[data-attachment-row="a"]').getByTitle('拖动调整附件顺序')
  ).toBeVisible()
  const zh = testInfo.outputPath('attachment-picker-zh-CN.png')
  await zhPicker.screenshot({ path: zh })
  await testInfo.attach('Chinese attachment picker', { path: zh })
  await changeActiveLocale(page, 'en')
  await expectPdfDownload(
    page,
    picker.getByRole('button', { name: 'Merge and download' }),
    state,
    ['b', 'a']
  )
})

test('detail PDF picker supports zero and one attachment', async ({ page }) => {
  const state = await setup(page, 'zh-CN')
  await page.goto(`/quotation/details/${quote.id}`)
  const open = page.getByRole('button', { name: '导出 PDF', exact: true })
  state.mode = 'empty'
  await open.click()
  const picker = page.getByRole('dialog', { name: '下载报价单' })
  await expect(picker.getByRole('status')).toHaveText('暂无公共附件。')
  await expectPdfDownload(
    page,
    picker.getByRole('button', { name: '直接下载' }),
    state,
    []
  )

  state.mode = 'normal'
  await open.click()
  await picker.getByRole('checkbox', { name: '附件 A.pdf 未选择' }).check()
  await expectPdfDownload(
    page,
    picker.getByRole('button', { name: '合并并下载' }),
    state,
    ['a']
  )
})

test('attachment list failure is localized and still permits direct download', async ({
  page
}) => {
  const state = await setup(page)
  await page.goto('/quotation/list')
  await openFromList(page)
  const picker = page.getByRole('dialog', { name: 'Download quote' })
  await picker
    .getByRole('checkbox', { name: '附件 A.pdf Not selected' })
    .check()
  await picker.getByRole('button', { name: 'Cancel' }).click()

  state.mode = 'failed'
  await openFromList(page)
  await expect(picker.getByRole('alert')).toHaveText(
    'Could not load public attachments. You can still download the quotation PDF.'
  )
  await expectPdfDownload(
    page,
    picker.getByRole('button', { name: 'Download without attachments' }),
    state,
    []
  )
})

test('an attachment archived after selection shows a localized PDF export error', async ({
  page
}) => {
  const state = await setup(page, 'zh-CN')
  await page.goto(`/quotation/details/${quote.id}`)
  await page.getByRole('button', { name: '导出 PDF', exact: true }).click()
  const picker = page.getByRole('dialog', { name: '下载报价单' })
  await picker.getByRole('checkbox', { name: '附件 A.pdf 未选择' }).check()
  state.mode = 'unavailable'
  let message = ''
  page.once('dialog', async (alert) => {
    message = alert.message()
    await alert.dismiss()
  })
  await picker.getByRole('button', { name: '合并并下载' }).click()
  await expect
    .poll(() => message)
    .toBe('所选附件中有文件已不可用，请重新打开弹窗并选择。')
  expect(state.selection).toEqual(['a'])
})
