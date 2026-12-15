import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'

const source = readFileSync(
  new URL('../src/modules/quotation/components/QuotationList.vue', import.meta.url),
  'utf8',
)
test('quote rows can download but cannot start an ad hoc Feishu upload', () => {
  assert.match(source, /handleDownloadClick\(quote, \$event\)/)
  assert.doesNotMatch(source, /UploadCloud|FeishuFolderPickerModal/)
})

test('quote retry uses the persisted automatic archive job', () => {
  const archive = readFileSync(
    new URL('../src/modules/quotation/components/QuotationArchiveStatus.vue', import.meta.url),
    'utf8',
  )
  assert.match(source, /:archive="quote\.feishuArchive"/)
  assert.match(archive, /retryQuotationUpload\(existing\.jobId,/)
  assert.match(archive, /archiveQuotationVersion\(quoteId, versionNo,/)
})
