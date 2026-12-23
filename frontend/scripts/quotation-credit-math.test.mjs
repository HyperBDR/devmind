import assert from 'node:assert/strict'
import test from 'node:test'
import {
  creditAmounts,
  creditRequestKey,
  money
} from '../src/modules/quotation/utils/creditMath.ts'

test('credit totals use exact decimal arithmetic and never exceed balance', () => {
  assert.deepEqual(creditAmounts('2000', '6.0000', '10600.00', false), {
    base: '2000.00',
    tax: '120.00',
    total: '2120.00',
    net: '8480.00',
    valid: true
  })
  assert.equal(creditAmounts('10000.01', '6', '10600', false).valid, false)
  assert.deepEqual(creditAmounts('0', '6', '8480.00', true), {
    base: '8000.00',
    tax: '480.00',
    total: '8480.00',
    net: '0.00',
    valid: true
  })
  assert.equal(creditAmounts('1.234', '6', '10600', false), null)
  assert.equal(money('2120.00', 'MYR'), 'RM 2,120.00')
  assert.equal(
    money('1234567890123456.78', 'USD'),
    'US$ 1,234,567,890,123,456.78'
  )
})

test('credit request key is a valid independent UUID v4', () => {
  const first = creditRequestKey()
  assert.match(
    first,
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
  )
  assert.notEqual(first, creditRequestKey())
})
