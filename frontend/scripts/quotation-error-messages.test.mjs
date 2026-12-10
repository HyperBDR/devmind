import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'

globalThis.localStorage = { getItem: () => 'en' }

const {
  extractQuoteDeskErrorDetail,
  quoteDeskErrorMessage,
} = await import('../src/utils/quoteDeskErrors.js')
const quotationClient = fs.readFileSync(
  new URL('../src/modules/quotation/api/client.ts', import.meta.url),
  'utf8',
)

test('formats serializer field errors for duplicate numbers', () => {
  const detail = extractQuoteDeskErrorDetail({
    invoice_no: ['Invoice number already exists.'],
  })

  assert.match(detail, /invoice_no/)
  assert.equal(
    quoteDeskErrorMessage(400, '/api/v1/quotation/invoices', detail),
    'This number is already in use. Please enter a unique number.',
  )
})

test('apiRequest formats serializer field errors before fallback text', () => {
  const detail = extractQuoteDeskErrorDetail({
    quote_no: ['Quote number already exists.'],
  })

  assert.match(
    quotationClient,
    /extractQuoteDeskErrorDetail\(unwrapped \?\? payload\)/,
  )
  assert.equal(
    quoteDeskErrorMessage(400, '/api/v1/quotation/quotations', detail),
    'This number is already in use. Please enter a unique number.',
  )
})

test('English permission errors use the Operations Desk name', () => {
  for (const path of [
    '/api/v1/quotation/memberships',
    '/api/v1/quotation/quotations',
    '/api/v1/invoice/invoices'
  ]) {
    assert.match(quoteDeskErrorMessage(403, path), /Operations Desk/, path)
  }
})

test('Chinese permission errors use the new English platform name', (t) => {
  t.mock.method(localStorage, 'getItem', () => 'zh-CN')

  assert.equal(
    quoteDeskErrorMessage(403, '/api/v1/quotation/memberships'),
    '只有 Operations Desk 管理员可以管理权限，请联系管理员处理。'
  )
  assert.equal(
    quoteDeskErrorMessage(403, '/api/v1/quotation/quotations'),
    '当前账号没有访问该 Operations Desk 内容的权限，请联系管理员申请访问权限。'
  )
})
