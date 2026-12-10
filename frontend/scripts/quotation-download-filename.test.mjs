import assert from 'node:assert/strict'
import { resolveObjectURL } from 'node:buffer'
import { after, before, test } from 'node:test'
import { AxiosHeaders } from 'axios'
import { createServer } from 'vite'

let vite
let invoiceApi
let quotationApi
let fileNames
let apiClient
let download

before(async () => {
  globalThis.window = { location: { origin: 'http://devmind.test' } }
  vite = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    logLevel: 'error'
  })
  invoiceApi = await vite.ssrLoadModule(
    '/src/modules/quotation/api/invoices.ts'
  )
  quotationApi = await vite.ssrLoadModule(
    '/src/modules/quotation/api/exports.ts'
  )
  fileNames = await vite.ssrLoadModule(
    '/src/modules/quotation/utils/quotationFileName.ts'
  )
  apiClient = (await vite.ssrLoadModule('/src/api/index.js')).default
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { getItem: () => null }
  })
  globalThis.document = {
    body: { appendChild() {} },
    createElement() {
      return {
        click() {
          download = {
            name: this.download,
            blob: resolveObjectURL(this.href)
          }
        },
        remove() {}
      }
    }
  }
})

after(async () => {
  await vite?.close()
})

test('generated invoice PDF keeps the invoice number', async (t) => {
  t.mock.method(apiClient, 'get', async (path, options) => {
    assert.equal(path, '/v1/invoice/invoices/invoice-1/pdf')
    assert.deepEqual(options, { responseType: 'blob' })
    return {
      data: new Blob(['invoice bytes']),
      headers: new AxiosHeaders({
        'Content-Disposition': 'attachment; filename="Stored Invoice.pdf"'
      })
    }
  })
  await invoiceApi.downloadInvoicePdf(
    'invoice-1',
    'INV/001_R2',
    '星云/科技 公司',
    'manual'
  )
  assert.equal(download.name, 'INV-001_R2_星云_科技 公司.pdf')
  assert.equal(await download.blob.text(), 'invoice bytes')
})

for (const [description, source, disposition, customer, expected] of [
  [
    'keeps the uploaded filename',
    'pdf_upload',
    'attachment; filename="Original Invoice R2.pdf"',
    'Acme',
    'Original Invoice R2_Acme.pdf'
  ],
  [
    'decodes the UTF-8 Feishu filename',
    'feishu',
    "attachment; filename*=utf-8''%E5%8E%9F%E4%BB%B6%20R2.PDF",
    '星云/科技',
    '原件 R2_星云_科技.PDF'
  ],
  [
    'keeps the exact filename when the customer is blank',
    'pdf_upload',
    'attachment; filename="Original 50%; R2.pdf"',
    '',
    'Original 50%; R2.pdf'
  ],
  [
    'falls back when the filename header is missing',
    'feishu',
    undefined,
    'Acme',
    'INV-001_R2_Acme.pdf'
  ],
  [
    'falls back when the UTF-8 filename is malformed',
    'pdf_upload',
    "attachment; filename*=utf-8''%ZZ.pdf",
    'Acme',
    'INV-001_R2_Acme.pdf'
  ],
  [
    'falls back when the decoded filename contains a path',
    'feishu',
    "attachment; filename*=utf-8''folder%2FOriginal.pdf",
    'Acme',
    'INV-001_R2_Acme.pdf'
  ]
]) {
  test(`imported invoice PDF ${description}`, async (t) => {
    t.mock.method(apiClient, 'get', async () => ({
      data: new Blob(['imported invoice bytes']),
      headers: new AxiosHeaders(
        disposition ? { 'Content-Disposition': disposition } : {}
      )
    }))
    await invoiceApi.downloadInvoicePdf(
      'invoice-1',
      'INV-001_R2',
      customer,
      source
    )
    assert.equal(download.name, expected)
    assert.equal(await download.blob.text(), 'imported invoice bytes')
  })
}

for (const [format, assetFormat, original, expected] of [
  ['pdf', 'pdf', 'QT-001-v3.pdf', 'QT-001-v3_客户 公司.pdf'],
  [
    'pdf',
    'merged_pdf',
    'QT-001-v3-with-attachments.pdf',
    'QT-001-v3-with-attachments_客户 公司.pdf'
  ],
  ['xlsx', 'xlsx', 'QT-001-v3.xlsx', 'QT-001-v3_客户 公司.xlsx']
]) {
  test(`quotation ${assetFormat} uses the exported customer`, async (t) => {
    const asset = {
      id: 'asset-1',
      format: assetFormat,
      file_name: original
    }
    const attachmentSelection =
      assetFormat === 'merged_pdf' ? ['attachment-1'] : []
    t.mock.method(globalThis, 'fetch', async (url, request) => {
      switch (new URL(url).pathname) {
        case '/api/v1/quotation/quotations/quote-1/exports':
          assert.deepEqual(JSON.parse(request.body), {
            formats: [format],
            quotation_version: 3,
            archive_to_feishu: false,
            attachment_selection: attachmentSelection
          })
          return Response.json({ job_id: 'job-1', status: 'queued' })
        case '/api/v1/quotation/exports/job-1':
          return Response.json({
            job_id: 'job-1',
            status: 'completed',
            quotation_version: 3,
            client_company: '客户 公司',
            assets: [asset]
          })
        case '/api/v1/quotation/documents/asset-1/download':
          return new Response('quotation bytes')
        default:
          assert.fail(`Unexpected request: ${url}`)
      }
    })
    const job = await quotationApi.exportQuotationFile('quote-1', format, {
      quotationVersion: 3,
      attachmentSelection
    })
    assert.equal(download.name, expected)
    assert.equal(await download.blob.text(), 'quotation bytes')
    assert.equal(job.assets[0].file_name, original)
  })
}

test('empty customer names keep the original filename verbatim', () => {
  const { appendCustomerToDownloadName } = fileNames
  const original = '报价单.2026-v1.XLSX'
  for (const customer of [undefined, '', ' \t\n ', '/:*?']) {
    assert.equal(appendCustomerToDownloadName(original, customer), original)
  }
  assert.equal(
    appendCustomerToDownloadName(original, '客户 公司'),
    '报价单.2026-v1_客户 公司.XLSX'
  )
})

test('only the customer suffix is shortened for a long filename', () => {
  const { appendCustomerToDownloadName } = fileNames
  const stem = 'A'.repeat(246)
  const original = `${stem}.pdf`
  assert.equal(
    appendCustomerToDownloadName(original, '𠮷野 科技'),
    `${stem}_𠮷.pdf`
  )
  const fullName = `${stem}12345.pdf`
  assert.equal(appendCustomerToDownloadName(fullName, '客户'), fullName)
})
