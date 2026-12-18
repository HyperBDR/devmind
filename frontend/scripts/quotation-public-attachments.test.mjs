import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'

const picker = fs.readFileSync(
  new URL(
    '../src/modules/quotation/components/PublicAttachmentPicker.vue',
    import.meta.url,
  ),
  'utf8',
)
const exportsSource = fs.readFileSync(
  new URL(
    '../src/modules/quotation/api/exports.ts',
    import.meta.url,
  ),
  'utf8',
)
const quotationList = fs.readFileSync(
  new URL(
    '../src/modules/quotation/components/QuotationList.vue',
    import.meta.url,
  ),
  'utf8',
)
const manager = fs.readFileSync(
  new URL('../src/modules/quotation/components/PublicAttachmentManager.vue', import.meta.url),
  'utf8',
)
const quotationDetails = fs.readFileSync(
  new URL('../src/modules/quotation/components/QuotationDetails.vue', import.meta.url),
  'utf8',
)

assert.doesNotMatch(picker, />必选</)
assert.match(picker, /accent-blue-600/)
assert.match(picker, /@dragend="stopDragging"/)
assert.match(picker, /data-attachment-row/)
assert.match(picker, /setDragImage\(row/)
assert.doesNotMatch(picker, /draggable="true"/)
assert.match(picker, /selected\.value = \[\]/)
assert.match(
  picker,
  /filter\(\s*\(item\) => item\.status === 'active',?\s*\)/,
)
assert.doesNotMatch(
  picker,
  /selected\.value = items\.value\.map/,
)
assert.match(picker, /overflow-hidden rounded-xl/)
assert.match(manager, /accept="\.pdf,\.doc,\.docx,\.xls,\.xlsx"/)
assert.doesNotMatch(manager, /accept="[^"]*\.png/)
assert.match(quotationList, /attachmentSelection: ids/)
assert.match(quotationList, /<PublicAttachmentPicker[\s\S]*?@confirm="handleAttachmentDownload"/)
assert.match(quotationDetails, /@click="openPdfAttachmentPicker"/)
assert.match(quotationDetails, /<PublicAttachmentPicker[\s\S]*?@confirm="handleExportPdf"/)
assert.match(quotationDetails, /exportQuotationFile\(props\.quote\.id, 'pdf', \{[\s\S]*?attachmentSelection: ids/)
assert.match(exportsSource, /attachment_selection: options\.attachmentSelection \|\| \[\]/)

const catalog = fs.readFileSync(
  new URL('../src/modules/quotation/components/ProductServiceManager.vue', import.meta.url),
  'utf8',
)
const auth = fs.readFileSync(
  new URL('../src/modules/quotation/stores/auth.ts', import.meta.url),
  'utf8',
)

assert.match(auth, /canManagePublicAttachments:\s*user\?\.access_profile\?\.can_manage_public_attachments === true/)
assert.match(catalog, /v-if="canManagePublicAttachments" data-catalog-parent="attachment-library"/)
assert.match(catalog, /:is-admin="canManagePublicAttachments"/)

test('the shared picker renders system copy through the active locale', () => {
  const template = picker.slice(picker.indexOf('<template>'))
  assert.doesNotMatch(template, /\p{Script=Han}/u)
  for (const key of [
    'description', 'quotationPdf', 'selected', 'notSelected', 'reorder',
    'downloadDirect', 'downloadMerged', 'loadFailed',
  ]) {
    assert.ok(picker.includes(`quotation.publicAttachmentPicker.${key}`), key)
  }
  assert.match(template, /role="dialog"/)
  assert.match(template, /:title="t\('quotation.publicAttachmentPicker.reorder'\)"/)
  assert.match(template, /role="alert"/)
  assert.match(template, /item.file_name/)
  assert.match(template, /item.scope/)
})

test('a failed list request does not carry over a previous attachment selection', () => {
  assert.match(
    picker,
    /catch\s*\{[^}]*items\.value = \[\][^}]*selected\.value = \[\][^}]*loadFailed\.value = true/,
  )
})
