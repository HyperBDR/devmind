import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

import {
  approvalTimelineTasks,
  configuredBinding,
  canUseFormalQuote,
  isApprovalInFlight,
  withdrawalFeedback
} from '../src/modules/quotation/utils/approval.ts'

test('a formal number never releases a pending quotation revision', () => {
  for (const approvalStatus of [
    'unsubmitted',
    'queued',
    'sending',
    'pending',
    'rejected',
    'canceled',
    'config_error',
    'failed',
    'review',
    'unknown'
  ]) {
    assert.equal(
      canUseFormalQuote({ status: 'Generated', approvalStatus }),
      false
    )
  }
  for (const approvalStatus of ['approved', 'exempt', 'legacy']) {
    assert.equal(
      canUseFormalQuote({ status: 'Generated', approvalStatus }),
      true
    )
    assert.equal(canUseFormalQuote({ status: 'Draft', approvalStatus }), false)
    assert.equal(
      canUseFormalQuote({ status: 'Cancelled', approvalStatus }),
      false
    )
  }
  assert.equal(isApprovalInFlight('review'), true)
  assert.equal(isApprovalInFlight('rejected'), false)
})

test('approval setup and failure states are available in both locales', async () => {
  const messages = await Promise.all(
    ['en', 'zh-CN'].map(
      async (lang) =>
        JSON.parse(
          await readFile(
            new URL(
              `../src/modules/quotation/locales/${lang}.json`,
              import.meta.url
            ),
            'utf8'
          )
        ).quotation.approval
    )
  )
  for (const key of [
    'settings',
    'fieldMapping',
    'preview',
    'activate',
    'internalOnly',
    'withdraw'
  ]) {
    assert.notEqual(messages[0][key], messages[1][key])
    assert.ok(messages.every((locale) => locale[key]?.length))
  }
  assert.deepEqual(
    Object.keys(messages[0].states),
    Object.keys(messages[1].states)
  )
  assert.deepEqual(
    Object.keys(messages[0].issues),
    Object.keys(messages[1].issues)
  )
})

test('inspection uses the active workflow even with a pending draft', () => {
  const active = { approval_code: 'active', connection_id: 'a' }
  const draft_binding = { approval_code: 'draft', connection_id: 'b' }
  const settings = { active, draft_binding, inspection_only: true }
  assert.equal(configuredBinding(settings), active)
  assert.equal(configuredBinding({ ...settings, active: null }), draft_binding)
  assert.equal(
    configuredBinding({ ...settings, inspection_only: false }),
    draft_binding
  )
})

test('withdrawal closes undecided tasks without changing past decisions', () => {
  const tasks = ['APPROVED', 'DONE', 'PENDING'].map(status => ({ status }))
  const detail = {
    status: 'canceled',
    progress: { tasks },
    finished_at: '2026-12-28T06:51:16Z'
  }
  const rows = approvalTimelineTasks(detail)
  assert.deepEqual(rows.map(row => row.status), [
    'APPROVED', 'CANCELED', 'CANCELED'
  ])
  assert.equal(rows[1].end_time, detail.finished_at)
  assert.equal(tasks[1].status, 'DONE')
  assert.equal(approvalTimelineTasks({ ...detail, status: 'approved' }), tasks)
  assert.equal(
    approvalTimelineTasks({ ...detail, progress: {} })[0].status,
    'CANCELED'
  )
})


test('quotation approval does not expose invoice conversion', async () => {
  const [details, api] = await Promise.all([
    readFile(new URL('../src/modules/quotation/components/QuotationDetails.vue', import.meta.url), 'utf8'),
    readFile(new URL('../src/modules/quotation/api/invoices.ts', import.meta.url), 'utf8')
  ])
  assert.doesNotMatch(details, /convertQuoteToInvoice|approval\.convert/)
  assert.doesNotMatch(api, /invoices\/from-quotation/)
})


test('withdraw feedback distinguishes confirmed terminal states from uncertainty', async () => {
  assert.deepEqual(withdrawalFeedback('canceled'), { key: 'withdrawn', type: 'success' })
  for (const status of ['approved', 'rejected', 'deleted']) {
    assert.deepEqual(withdrawalFeedback(status), { key: status, type: 'info' })
  }
  for (const status of ['pending', 'review', undefined]) {
    assert.deepEqual(withdrawalFeedback(status), { key: 'unconfirmed', type: 'info' })
  }
  for (const lang of ['en', 'zh-CN']) {
    const data = JSON.parse(await readFile(new URL(`../src/modules/quotation/locales/${lang}.json`, import.meta.url), 'utf8'))
    for (const key of ['withdrawn', 'approved', 'rejected', 'deleted', 'unconfirmed']) {
      assert.ok(data.quotation.approval.withdrawFeedback[key].length)
    }
  }
})
