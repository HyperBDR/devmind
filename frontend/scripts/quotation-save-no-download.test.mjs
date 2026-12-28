import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const app = readFileSync(
  new URL('../src/modules/quotation/App.vue', import.meta.url),
  'utf8',
)
const create = readFileSync(
  new URL(
    '../src/modules/quotation/components/QuotationCreate.vue',
    import.meta.url,
  ),
  'utf8',
)
const quotationList = readFileSync(
  new URL(
    '../src/modules/quotation/components/QuotationList.vue',
    import.meta.url,
  ),
  'utf8',
)
const quotationDetails = readFileSync(
  new URL(
    '../src/modules/quotation/components/QuotationDetails.vue',
    import.meta.url,
  ),
  'utf8',
)
const chinese = JSON.parse(
  readFileSync(
    new URL('../src/modules/quotation/locales/zh-CN.json', import.meta.url),
    'utf8',
  ),
)

test('saving and generating a quote does not download a file', () => {
  const saveStart = app.indexOf('async function handleSaveQuotation')
  const saveEnd = app.indexOf('async function handleFeishuUploadDone')
  const saveFlow = app.slice(saveStart, saveEnd)

  assert.ok(saveStart >= 0)
  assert.ok(saveEnd > saveStart)
  assert.match(saveFlow, /await createQuotationApi/)
  assert.match(saveFlow, /willGenerate,/);
  assert.doesNotMatch(saveFlow, /generateQuotationApi/)
  assert.doesNotMatch(saveFlow, /exportQuotationFile/)
  assert.doesNotMatch(saveFlow, /document\.download/)
  assert.equal(chinese.quotation.actions.saveAndGenerate, '保存报价单')
  assert.doesNotMatch(chinese.quotation.app.quoteGenerated, /下载/)
})

test('quote and invoice saves reject repeated submissions', () => {
  assert.match(app, /if \(savingQuotation\.value\) return/)
  assert.match(create, /if \(props\.saving\) return/)
  assert.match(create, /:disabled="saving"/)

  const invoice = readFileSync(
    new URL(
      '../src/modules/quotation/components/sales/InvoiceCreate.vue',
      import.meta.url,
    ),
    'utf8',
  )
  assert.match(invoice, /if \(submitting\.value\) return/)
})

test('precise discounts and signatures survive until saving succeeds', () => {
  const saveStart = app.indexOf('async function handleSaveQuotation')
  const saveEnd = app.indexOf('async function handleFeishuUploadDone')
  const saveFlow = app.slice(saveStart, saveEnd)
  const generateIndex = saveFlow.indexOf('await createQuotationApi')
  const clearSignatureIndex = saveFlow.indexOf(
    'clearCurrentUserSignature(auth.currentUser.email)',
  )

  assert.match(create, /step="0\.0001"/)
  assert.doesNotMatch(create, /clearCurrentUserSignature/)
  assert.ok(generateIndex >= 0)
  assert.ok(clearSignatureIndex > generateIndex)
})

test(
  'saving a quote refreshes the numbering context for the next quote',
  () => {
    const saveStart = app.indexOf('async function handleSaveQuotation')
    const saveEnd = app.indexOf('async function handleFeishuUploadDone')
    const saveFlow = app.slice(saveStart, saveEnd)

    assert.match(
      saveFlow,
      /await refreshQuotations\(quotationListQuery\.value\)/,
    )
  assert.match(saveFlow, /await loadQuotationFormContext\(\)/)

  assert.match(app, /:existing-quote-numbers="quotationFormContextQuoteNumbers"/)

    const tabStart = app.indexOf('function goTab')
    const tabEnd = app.indexOf('function handleCustomerQuote')
    const tabFlow = app.slice(tabStart, tabEnd)
    assert.match(
      tabFlow,
      /if \(tab === 'create'\) void loadQuotationFormContext\(\)/,
    )
  },
)

test('explicit download controls continue to use the export API', () => {
  assert.match(quotationList, /exportQuotationFile\(quote\.id, exportFormat/)
  assert.match(quotationDetails, /exportQuotationFile\(props\.quote\.id, 'xlsx'/)
  assert.match(quotationDetails, /exportQuotationFile\(props\.quote\.id, 'pdf'/)
})

test('imported quotations do not render the copy action', () => {
  const copyStart = quotationList.indexOf('t(\'quotation.pages.list.copyQuote\')')
  const copyBlock = quotationList.slice(copyStart - 300, copyStart + 300)

  assert.ok(copyStart >= 0)
  assert.match(copyBlock, /v-if="quote\.sourceType !== 'document_import'"/)
})

test('copy opens a create form without creating a quotation first', () => {
  const copyStart = app.indexOf('async function handleCopyQuote')
  const copyEnd = app.indexOf('function handleBackToList')
  const copyFlow = app.slice(copyStart, copyEnd)

  assert.ok(copyStart >= 0)
  assert.ok(copyEnd > copyStart)
  assert.match(copyFlow, /getQuotationApi\(id\)/)
  assert.match(copyFlow, /copySourceQuote\.value = sourceQuote/)
  assert.match(
    app,
    /createQuotationApi\(\s*ownedQuote,\s*copySourceQuote\.value\?\.id,\s*willGenerate/,
  )
  assert.match(copyFlow, /router\.push\('\/quotation\/create'\)/)
  assert.doesNotMatch(copyFlow, /copyQuotationApi/)
  assert.doesNotMatch(copyFlow, /refreshQuotations/)
})

test('copied quotation data is treated as create-form prefill', () => {
  assert.match(app, /:copy-quote="copySourceQuote"/)
  assert.match(create, /copyQuote\?: Quotation \| null/)
  assert.match(create, /function loadCopiedQuoteIntoForm\(/)
  assert.match(create, /quoteNoMode\.value = 'auto'/)
  assert.match(create, /quoteDate\.value = todayInput/)
  assert.match(create, /applyingCreateDraft\.value = false\n {4}if \(quoteNoMode\.value === 'auto'\) regenerateQuoteNo\(\)/)
  assert.match(create, /props\.editingQuote \|\| props\.copyQuote \|\| applyingCreateDraft\.value/)
})

test('editing under another account previews the pending seller', () => {
  assert.match(create, /editingQuote\?\.issuerContactName === issuerContactName\.value/)
  assert.match(create, /editingQuote\?\.issuerContactEmail === issuerContactEmail\.value/)
})

test('the new quote and its submission intent are sent in one request', () => {
  assert.match(app, /await createQuotationApi\(\s*ownedQuote,\s*copySourceQuote\.value\?\.id,\s*willGenerate/)
  assert.doesNotMatch(app, /generateQuotationApi/)
})
