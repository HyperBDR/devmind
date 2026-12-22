import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import * as descriptionCatalog from '../src/modules/quotation/utils/descriptionCatalog.ts'
import {
  buildDescriptionHistoryOptions,
  stripDescriptionVmSuffix,
} from '../src/modules/quotation/utils/descriptionCatalog.ts'
import {
  loadCreateQuoteDraft,
  saveCreateQuoteDraft,
} from '../src/modules/quotation/utils/createDraftStorage.ts'

const manager = readFileSync(
  new URL('../src/modules/quotation/components/ProductServiceManager.vue', import.meta.url),
  'utf8',
)
const create = readFileSync(
  new URL('../src/modules/quotation/components/QuotationCreate.vue', import.meta.url),
  'utf8',
)

test('catalog create and edit persist input separately from translated empty states', () => {
  assert.match(manager, /description: catalogDescriptionInput\(pDesc\.value\)/)
  assert.match(manager, /description: catalogDescriptionInput\(sDesc\.value\)/)
  assert.match(manager, /p\.description[^\n]*t\('quotation\.pages\.catalog\.noDescription'\)/)
  assert.match(manager, /s\.description[^\n]*t\('quotation\.pages\.catalog\.noServiceDetails'\)/)
})

test('catalog description treats whitespace as blank and does not interpret real copy', () => {
  for (const blank of ['', '    ', '\n\t']) {
    assert.equal(descriptionCatalog.catalogDescriptionInput(blank), '')
  }
  for (const input of ['No description', '无详细描述内容', 'No details', '无详细说明', ' 中英文 description ']) {
    assert.equal(descriptionCatalog.catalogDescriptionInput(input), input)
  }
})

test('empty catalog descriptions offer the product or service name, not UI text', () => {
  const products = [
    { id: 'empty-sw', name: '中文产品 A', listPrice: 100, currency: 'USD', description: '' },
    { id: 'space-sw', name: 'Product B', listPrice: 120, currency: 'USD', description: '  ' },
  ]
  const services = [
    { id: 'empty-ot', name: 'Consulting', listPrice: 200, currency: 'USD', description: '' },
    { id: 'space-ot', name: '中文服务 B', listPrice: 250, currency: 'USD', description: '\t' },
  ]
  const software = buildDescriptionHistoryOptions('Software', products, services, [])
  const others = buildDescriptionHistoryOptions('Other', products, services, [])
  assert.deepEqual(software.map(({ value, meta }) => [value, meta.itemId, meta.listPrice]), [
    ['中文产品 A', 'empty-sw', 100],
    ['Product B', 'space-sw', 120],
  ])
  assert.deepEqual(others.map(({ value, meta }) => [value, meta.itemId, meta.listPrice]), [
    ['Consulting', 'empty-ot', 200],
    ['中文服务 B', 'space-ot', 250],
  ])
})

test('ambiguous legacy descriptions and real Chinese remain unchanged', () => {
  const software = [
    { id: 'prod-1234567890123', name: 'Software', listPrice: 50, description: 'No description' },
    { id: 'prod-1234567890124', name: '客户产品', listPrice: 60, description: '保留保障方案' },
  ]
  const services = [
    { id: 'serv-1234567890123', name: '服务', listPrice: 50, description: '无详细说明' },
  ]
  const quotes = [
    { currency: 'USD', items: [{ type: 'Software', description: '无详细描述内容', listPrice: 20 }] },
  ]
  const history = [{ currency: 'USD', type: 'Other', description: 'No details', listPrice: 25 }]
  assert.deepEqual(
    buildDescriptionHistoryOptions('Software', software, services, quotes).map(({ value }) => value),
    ['No description', '保留保障方案', '无详细描述内容'],
  )
  assert.deepEqual(
    buildDescriptionHistoryOptions('Other', software, services, quotes, 'USD', history)
      .map(({ value }) => value),
    ['无详细说明', 'No details'],
  )
  assert.equal(
    stripDescriptionVmSuffix('真实描述。 VM Quantity: 1 - 25. Cost: 2,300.50.'),
    '真实描述。',
  )
  assert.match(create, /description: stripDescriptionVmSuffix\(option\.value\)/)
  assert.match(create, /JSON\.stringify\(editingQuote\.items\)[\s\S]*?description: item\.description \|\| item\.name \|\| ''/)
  assert.match(create, /JSON\.stringify\(sourceQuote\.items\)[\s\S]*?description: item\.description \|\| item\.name \|\| ''/)
})

test('a local v1 draft round trips descriptions and customer names without reinterpretation', () => {
  const memory = new Map()
  const keys = ['window', 'localStorage']
  const globals = keys.map((key) => Object.getOwnPropertyDescriptor(globalThis, key))
  Object.defineProperty(globalThis, 'window', { configurable: true, value: {} })
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (key) => memory.get(key) ?? null,
      setItem: (key, value) => memory.set(key, value),
      removeItem: (key) => memory.delete(key),
    },
  })
  try {
    const email = 'synthetic@example.test'
    const draft = {
      clientCompany: '真实样式公司',
      items: [
        { id: 'line-1', description: 'No description' },
        { id: 'line-2', description: '迁移后继续支持' },
        { id: 'line-3', description: '' },
      ],
    }
    saveCreateQuoteDraft(email, draft)
    const restored = loadCreateQuoteDraft(email)
    assert.equal(restored.version, 1)
    assert.equal(restored.clientCompany, draft.clientCompany)
    assert.deepEqual(restored.items, draft.items)
    assert.equal(memory.size, 1)
  } finally {
    keys.forEach((key, index) => {
      if (globals[index]) Object.defineProperty(globalThis, key, globals[index])
      else delete globalThis[key]
    })
  }
})

test('hidden descriptions are filtered across sources without changing remaining options', () => {
  const products = [
    { id: 'hide', name: 'Hidden', description: 'Description: QA temporary', listPrice: 10 },
    { id: 'keep', name: 'Keep', description: 'Keep VM Quantity: 1 - 25. Cost: 25.', listPrice: 25 },
  ]
  const services = [
    { id: 'service', name: 'qa temporary', listPrice: 30 },
  ]
  const quotes = [
    { currency: 'USD', items: [{ type: 'Software', description: 'QA Temporary', listPrice: 32 }] },
  ]
  const history = [
    { type: 'Software', currency: 'USD', description: '  QA temporary  ', listPrice: 35 },
  ]
  const hidden = new Set([descriptionCatalog.descriptionHistoryKey(' QA Temporary ')])
  const before = buildDescriptionHistoryOptions('Software', products, services, quotes, 'USD', history)
  const after = buildDescriptionHistoryOptions('Software', products, services, quotes, 'USD', history, hidden)
  assert.deepEqual(after, before.filter(({ meta }) => meta.itemId === 'keep'))
  assert.equal(after[0].meta.listPrice, 25)
  assert.equal(stripDescriptionVmSuffix(after[0].value), 'Keep')
  assert.equal(buildDescriptionHistoryOptions('Other', products, services, quotes)[0].value, 'qa temporary')
  assert.equal(quotes[0].items[0].description, 'QA Temporary')
})

test('personal candidate price matches exact currency, category, identity, and scale', () => {
  const products = [
    { id: 'tier-a', name: 'Plan', description: 'Annual Plan', listPrice: 40, currency: 'USD' },
    { id: 'tier-b', name: 'Plan', description: 'Annual Plan', listPrice: 60, currency: 'USD' },
  ]
  const prices = [
    { category: 'Software', currency: 'USD', candidate_key: 'catalog:tier-a', entered_price: '55.1234' },
    { category: 'Software', currency: 'EUR', candidate_key: 'catalog:tier-a', entered_price: '77.2300' },
    { category: 'Others', currency: 'USD', candidate_key: 'catalog:tier-a', entered_price: '88' },
  ]
  const options = buildDescriptionHistoryOptions('Software', products, [], [], 'USD', [], new Set(), prices)
  assert.equal(options[0].label, 'USD 55.1234')
  assert.equal(options[0].meta.listPriceRaw, '55.1234')
  assert.equal(options[1].label, 'USD 60')
  assert.equal(buildDescriptionHistoryOptions('Software', products, [], [], 'EUR', [], new Set(), prices)[0].label, 'EUR 77.2300')
  assert.equal(buildDescriptionHistoryOptions('Software', products, [], [], 'USD', [], new Set(['annual plan']), prices).length, 0)
})

test('private history fallback does not duplicate an already visible tier', () => {
  const full = 'Annual. VM Quantity: 1 - 25. Cost: 20.'
  const key = descriptionCatalog.descriptionPriceKey(full)
  const options = buildDescriptionHistoryOptions('Software', [], [], [], 'USD', [
    { type: 'Software', description: full, listPrice: 20, currency: 'USD' },
  ], new Set(), [
    { category: 'Software', currency: 'USD', candidate_key: key, candidate_label: 'Annual.', entered_price: '55.1234' },
  ])
  assert.equal(options.length, 1)
  assert.equal(options[0].label, 'USD 55.1234')
})
