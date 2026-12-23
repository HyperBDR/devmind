import assert from 'node:assert/strict'
import test from 'node:test'
import { buildDescriptionHistoryOptions, catalogPriceForCurrency } from '../src/modules/quotation/utils/descriptionCatalog.ts'

const product = { id: 'p', name: 'Plan', description: 'License', currency: 'USD', listPrice: 100, prices: { CNY: 700, EUR: 95 } }

test('catalog price takes precedence over personal price and missing stays missing', () => {
  const preferences = [{ category: 'Software', currency: 'USD', candidate_key: 'catalog:p', entered_price: '90' }, { category: 'Software', currency: 'MYR', candidate_key: 'catalog:p', entered_price: '450' }]
  for (const [currency, expected] of [['USD', 100], ['CNY', 700], ['EUR', 95], ['MYR', undefined]]) {
    const [option] = buildDescriptionHistoryOptions('Software', [product], [], [], currency, [], new Set(), preferences)
    assert.equal(option.meta.listPrice, expected)
    assert.equal(catalogPriceForCurrency(product, currency), expected)
  }
})
