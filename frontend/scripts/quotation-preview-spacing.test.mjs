import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import {
  adaptiveQuotationGap,
  normalizeQuotationNoteSpacing,
} from '../src/modules/quotation/utils/paginateQuotation.ts'

const source = fs.readFileSync(
  new URL('../src/modules/quotation/components/QuotationPreview.vue', import.meta.url),
  'utf8',
)
const modelSource = fs.readFileSync(
  new URL('../src/modules/quotation/utils/quotationPreviewModel.ts', import.meta.url),
  'utf8',
)
const notesBlock = source.split('Additional Notes & Disclaimers:')[1]
const spacing = notesBlock.split('QuotationAcceptanceRows')[0]

assert.equal((spacing.match(/class="h-\[10px\]"/g) || []).length, 2)
assert.doesNotMatch(source, /wrapQuotationDisclaimer/)
assert.match(source, /\{\{ previewNotes \}\}/)

const quotationStart = source.indexOf('Quotation\n')
const dateStart = source.indexOf('Date:')
const quotationSpacing = source.slice(quotationStart, dateStart)
assert.equal((quotationSpacing.match(/class="h-\[13px\]"/g) || []).length, 2)

const billingEnd = source.indexOf('Bill to:')
const contactStart = source.indexOf('Contact Person')
const contactSpacing = source.slice(billingEnd, contactStart)
assert.equal((contactSpacing.match(/class="h-\[10px\]"/g) || []).length, 2)

const additionalStart = source.indexOf('Additional Notes & Disclaimers:')
const totalsStart = source.lastIndexOf('Grand Total:', additionalStart)
const additionalSpacing = source.slice(totalsStart, additionalStart)
assert.equal((additionalSpacing.match(/class="h-\[8px\]"/g) || []).length, 2)

assert.match(source, /props\.scale === 'compact' \? '986px' : '1020px'/)
assert.match(source, /'pl-\[63px\] pr-\[70px\] py-\[84px\]'/)
assert.match(source, /paginateQuotation\(source\.value, staging/)
assert.match(source, /signatureTop: props\.scale === 'compact' \? 79 : 81/)
assert.match(source, /continuationTop: props\.scale === 'compact' \? 84 : 87/)
assert.match(source, /minHeight: previewFrameMinHeight/)
assert.match(source, /<QuotationPdfPages\s+v-if="officialPdf"\s+:pdf="officialPdf"/)
assert.doesNotMatch(source, /<(?:iframe|object|embed)\b/)

test('saved PDFs render on the page without a browser PDF viewer', () => {
  const pages = fs.readFileSync(
    new URL('../src/modules/quotation/components/QuotationPdfPages.vue', import.meta.url),
    'utf8',
  )
  assert.match(pages, /pdfjs\.getDocument\(\{ data \}\)/)
  assert.match(pages, /<canvas\b/)
  assert.doesNotMatch(pages, /<(?:iframe|object|embed)\b/)
})

assert.match(modelSource, /softwareRows: fitTemplateRows\(softwareItems, 1, 'Software'\)/)
assert.match(modelSource, /othersRows: fitTemplateRows\(othersItems, 1, 'Other'\)/)

test('closes a small page deficit without squeezing content rows', () => {
  assert.equal(adaptiveQuotationGap(-23, 8, 7), 10)
  assert.equal(adaptiveQuotationGap(-56, 8, 7), 7)
})

test('distributes room on a short sheet without enlarging the signing gap', () => {
  assert.equal(adaptiveQuotationGap(66, 8, 7), 21)
  assert.equal(adaptiveQuotationGap(500, 8, 7), 24)
  assert.equal(adaptiveQuotationGap(84, 8, 0), 13)
})

test('current quote details use adaptive spacing for manual and imported quotes', () => {
  const details = fs.readFileSync(
    new URL('../src/modules/quotation/components/QuotationDetails.vue', import.meta.url),
    'utf8',
  )
  assert.match(details, /<QuotationPreview\s+:quote="quote"\s+:current-user="currentUser"\s+adaptive-spacing\s+:official-version=/)
  assert.match(source, /\.quotation-adaptive \[data-preview-notes\] > td\s*\{\s*font-size: 8px;/)
  assert.match(source, /\.quotation-adaptive \[data-preview-notes-title\] > td\s*\{\s*font-size: 9px;/)
})

test('formal edits share the saved PDF until document content changes', () => {
  const form = fs.readFileSync(
    new URL('../src/modules/quotation/components/QuotationCreate.vue', import.meta.url),
    'utf8',
  )
  assert.match(form, /savedPreview\.value === previewContent\.value/)
  assert.match(form, /adaptive-spacing\s+:official-version="officialPreviewVersion"/)
  assert.match(source, /fetchQuotationPdfPreview\(id, version, controller\.signal\)/)
})

test('the preview renders a notes title and box even without text', () => {
  assert.match(source, /<tr data-preview-notes-title>/)
  assert.match(source, /<tr data-preview-notes>/)
})

test('extra blank lines use one paragraph break in the preview', () => {
  assert.equal(
    normalizeQuotationNoteSpacing('  \r\n  First\r\n\r\n \r\nSecond\r\n '),
    '  First\n\nSecond',
  )
  assert.equal(normalizeQuotationNoteSpacing(' \n  '), '')
})
