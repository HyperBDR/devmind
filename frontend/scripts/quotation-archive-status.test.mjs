import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'

const path = new URL('../src/modules/quotation/components/QuotationArchiveStatus.vue', import.meta.url)
const descriptor = parse(readFileSync(path, 'utf8'), { filename: path.pathname }).descriptor
const compiled = compileScript(descriptor, { id: 'archive-test', inlineTemplate: true })
const script = ts.transpileModule(compiled.content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText
const inMemoryRenderer = vue.createRenderer({
  createElement: (tag) => ({ tag, children: [], text: '' }),
  createText: (text) => ({ text }),
  createComment: () => ({ text: '' }),
  setText: (node, text) => { node.text = text },
  setElementText: (node, text) => { node.children = []; node.text = text },
  insert(node, parent, anchor = null) {
    node.parent = parent
    const pos = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(pos < 0 ? parent.children.length : pos, 0, node)
  },
  remove(node) {
    if (node.parent) {
      node.parent.children.splice(node.parent.children.indexOf(node), 1)
      node.parent = null
    }
  },
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1],
  patchProp: (node, key, _old, value) => { node[key] = value },
})

function words(node) {
  return [node.text, ...(node.children ?? []).map(words)].join(' ')
}
async function flush() {
  await new Promise((resolve) => setImmediate(resolve))
  await vue.nextTick()
}
function mount(t, overrides = {}) {
  const requests = []
  const checks = []
  const settled = []
  const fileChecks = []
  const feishuUrl = 'https://test.feishu.cn/file/manual-r1'
  const modules = {
    vue,
    '../api/exports': {
      waitForQuotationExport: (jobId, options) => new Promise((resolve) => {
        requests.push({ jobId, ...options, resolve })
      }),
    },
    '../api/quotations': {
      checkQuotationArchive: async (quoteId, _signal, versionNo) => {
        checks.push({ quoteId, versionNo })
        return { job_id: 'job-' + versionNo, version_no: versionNo, remote_status: 'present' }
      },
    },
    '../api/feishu': {
      checkFeishuFileAccess: async (documentId) => {
        fileChecks.push(documentId)
        return { exists: true, direct_access_allowed: true, url: feishuUrl }
      },
    },
    '../composables/useQuotationI18n': {
      useQuotationI18n: () => ({ t: (key) => key }),
    },
  }
  const component = {}
  new Function('exports', 'require', script)(component, (name) => {
    assert.ok(modules[name], name)
    return modules[name]
  })
  const props = vue.reactive({
    quoteId: 'quote-1',
    versionNo: 2,
    archive: { jobId: 'job-2', versionNo: 2, status: 'queued' },
    ...overrides,
  })
  const app = inMemoryRenderer.createApp({
    render: () => vue.h(component.default, { ...props, onSettled: (id) => settled.push(id) }),
  })
  const root = { children: [] }
  app.mount(root)
  t.after(() => app.unmount())
  return { props, root, requests, checks, settled, fileChecks, feishuUrl }
}
function job(version, status) {
  return { job_id: 'job-' + version, quotation_id: 'quote-1',
    quotation_version: version, status, assets: [] }
}

test('a queued automatic archive updates without reloading the quotation', async (t) => {
  const { root, requests, checks, settled } = mount(t)
  assert.match(words(root), /exportStatuses.queued/)
  assert.equal(requests.length, 1)
  requests[0].onProgress(job(2, 'uploading'))
  await flush()
  assert.match(words(root), /exportStatuses.uploading/)
  const done = job(2, 'completed')
  requests[0].onProgress(done)
  requests[0].resolve(done)
  await flush()
  assert.match(words(root), /feishuArchiveRemote.present/)
  assert.deepEqual(settled, ['quote-1'])
  assert.deepEqual(checks, [{ quoteId: 'quote-1', versionNo: 2 }])
  assert.equal(requests.length, 1)
})

test('switching revision cancels polling and ignores a late result for the previous version', async (t) => {
  const { root, props, requests, checks, settled } = mount(t, { verifyCurrent: true })
  props.versionNo = 3
  props.archive = { jobId: 'job-3', versionNo: 3, status: 'queued' }
  await flush()
  assert.equal(requests[0].signal.aborted, true)
  assert.equal(requests[1].jobId, 'job-3')
  const stale = job(2, 'completed')
  requests[0].onProgress(stale)
  requests[0].resolve(stale)
  await flush()
  assert.match(words(root), /exportStatuses.queued/)
  assert.deepEqual(checks, [])
  assert.deepEqual(settled, [])

  const failed = job(3, 'upload_failed')
  requests[1].onProgress(failed)
  requests[1].resolve(failed)
  await flush()
  assert.match(words(root), /exportStatuses.upload_failed/)
  assert.equal(requests.length, 2)
})

test('a completed historical version verifies its own Feishu receipt', async (t) => {
  const { root, requests, checks } = mount(t, {
    versionNo: 1,
    archive: { jobId: 'job-1', versionNo: 1, status: 'completed' },
    verifyCurrent: true,
  })
  await flush()
  assert.deepEqual(requests, [])
  assert.deepEqual(checks, [{ quoteId: 'quote-1', versionNo: 1 }])
  assert.match(words(root), /feishuArchiveRemote.present/)
})


test('a history link opens the manually uploaded PDF for that revision', async (t) => {
  const { root, fileChecks, feishuUrl } = mount(t, {
    versionNo: 1, archive: undefined, manualPdfId: 'manual-r1-document',
  })
  const originalWindow = globalThis.window
  const opened = []
  const popup = { location: { replace: (url) => opened.push(url) }, close() {} }
  globalThis.window = { open: () => popup }
  t.after(() => { globalThis.window = originalWindow })
  const button = root.children[0].children.find((node) => node.tag === 'button')
  assert.ok(button)
  button.onClick({ stopPropagation() {} })
  await flush()
  assert.deepEqual(fileChecks, ['manual-r1-document'])
  assert.deepEqual(opened, [feishuUrl])
})
