import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'

const read = (path) => fs.readFileSync(
  new URL(`../src/modules/quotation/${path}`, import.meta.url), 'utf8',
)
const en = JSON.parse(read('locales/en.json'))
const zh = JSON.parse(read('locales/zh-CN.json'))

function leafKeys(value, prefix = '') {
  return Object.entries(value).flatMap(([key, item]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof item === 'object' && !Array.isArray(item)
      ? leafKeys(item, path)
      : [path]
  })
}

test('quotation language packs have the same keys', () => {
  assert.deepEqual(leafKeys(en).sort(), leafKeys(zh).sort())
})

for (const [file, pattern] of [
  ['App.vue', /销售协同工具集|报价模板与本地生成引擎就绪|退出登录/],
  ['components/CustomerCenter.vue', /联系方式已复制|联系人已添加到当前页面|aria-label="关闭"/],
  ['components/FormSelect.vue', /placeholder: '请选择'/],
  ['components/DocumentPreviewPanel.vue', /PDF 预览加载失败|选择左侧文件|正在加载 PDF/],
  ['components/LoginPage.vue', /登录失败|报价管理平台|请输入密码/],
  ['utils/customerHistory.ts', /位历史联系人/],
  ['utils/quotationNumbering.ts', /默认产品线不能删除/],
  ['stores/auth.ts', /DevMind 登录状态不可用/],
  ['components/QuotationList.vue', /aria-label="Quote filters"/],
  ['components/ImportedDocumentsPage.vue', /aria-label="Imported file filters"/],
]) {
  test(`${file} does not hard-code system display copy`, () => {
    assert.doesNotMatch(read(file), pattern)
  })
}

test('literal quotation translation keys resolve in both languages', () => {
  const source = new URL('../src/modules/quotation/', import.meta.url)
  const commonEn = JSON.parse(fs.readFileSync(
    new URL('../src/locales/en.json', import.meta.url), 'utf8',
  ))
  const commonZh = JSON.parse(fs.readFileSync(
    new URL('../src/locales/zh-CN.json', import.meta.url), 'utf8',
  ))
  const valueAt = (object, key) => key.split('.').reduce(
    (value, segment) => value?.[segment], object,
  )
  for (const file of fs.readdirSync(source, { recursive: true })) {
    if (!['.vue', '.ts'].includes(path.extname(file))) continue
    const calls = read(file).matchAll(/\bt\(\s*['"](quotation\.[\w.]+)['"]/g)
    for (const [, key] of calls) {
      for (const [locale, module, common] of [
        ['en', en, commonEn],
        ['zh-CN', zh, commonZh],
      ]) {
        assert.equal(
          typeof (valueAt(module, key) ?? valueAt(common, key)),
          'string', `${file}: ${key} (${locale})`,
        )
      }
    }
  }
})
