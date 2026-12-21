import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  formatSalespersonName,
  quotationSaverName,
  salespersonOptionsForSelection,
} from '../src/modules/quotation/utils/salespersonName.ts'

test('English salesperson names use the same format as saved quote contacts', () => {
  for (const raw of ['natalie.chan', '  Natalie Chan ', 'NATALIE  CHAN']) {
    assert.equal(formatSalespersonName(raw), 'Natalie Chan')
  }
  assert.equal(quotationSaverName('zhanghang'), 'Zhanghang')
  assert.equal(quotationSaverName('张杭'), '张杭')
  assert.equal(quotationSaverName('natalie@example.com'), 'natalie@example.com')
})

test('a legacy filter is preserved without replacing either same-name account', () => {
  const options = [
    { value: 'account:12', label: 'Natalie Chan (natalie.chan)' },
    { value: 'account:48', label: 'Natalie Chan (natalie-two)' },
  ]
  assert.deepEqual(salespersonOptionsForSelection(options, 'natalie.chan', 'Saved'), [
    { value: 'natalie.chan', label: 'Natalie Chan' },
    ...options,
  ])
  assert.deepEqual(salespersonOptionsForSelection(options, 'account:12', 'Saved'), options)
  assert.equal(salespersonOptionsForSelection(options, 'account:99', 'Saved')[0].label, 'Saved')
})
