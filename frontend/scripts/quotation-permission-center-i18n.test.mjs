import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const catalog = (language) =>
  JSON.parse(read('../src/modules/quotation/locales/' + language + '.json'))
    .quotation.permissionCenter
const source = read('../src/modules/quotation/components/DeskMembers.vue')
const english = catalog('en')
const chinese = catalog('zh-CN')

test('permission center catalogs contain equivalent keys and parameters', () => {
  assert.deepEqual(Object.keys(english).sort(), Object.keys(chinese).sort())
  const placeholders = (text) =>
    [
      ...new Set([...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]))
    ].sort()
  for (const key of Object.keys(english)) {
    assert.ok(english[key].trim(), key)
    assert.ok(chinese[key].trim(), key)
    assert.deepEqual(
      placeholders(english[key]),
      placeholders(chinese[key]),
      key
    )
    assert.doesNotMatch(english[key], /\p{Script=Han}/u, key)
  }
})

test('all literal permission-center translations resolve in both languages', () => {
  const keys = [
    ...new Set(
      [...source.matchAll(/\bt\(\s*'([A-Za-z]\w+)'/g)].map((match) => match[1])
    )
  ]
  assert.ok(keys.length > 70)
  for (const key of keys) {
    assert.ok(Object.hasOwn(english, key), key)
    assert.ok(Object.hasOwn(chinese, key), key)
  }
})
