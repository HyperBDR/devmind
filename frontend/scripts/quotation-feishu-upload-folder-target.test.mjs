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
  assert.match(source, /quote\.feishuArchive\?\.status === 'upload_failed'/)
  assert.match(source, /retryQuotationUpload\(archive\.jobId\)/)
})
