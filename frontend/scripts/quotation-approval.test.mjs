import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

import {
  canUseFormalQuote,
  isApprovalInFlight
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
    'withdraw',
    'convert'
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
