<script setup lang="ts">
import { nextTick, ref, shallowRef, watch } from 'vue'
import type { PDFPageProxy, RenderTask } from 'pdfjs-dist'

const props = defineProps<{ pdf: Blob }>()
const emit = defineEmits<{ ready: []; failed: [] }>()
const container = ref<HTMLDivElement>()
const pages = shallowRef<PDFPageProxy[]>([])
const pageText = ref<Record<number, string>>({})

watch(
  () => props.pdf,
  async (pdf, _previous, onCleanup) => {
    const controller = new AbortController()
    const renders = new Map<HTMLCanvasElement, RenderTask>()
    const rendered = new WeakSet<HTMLCanvasElement>()
    let releaseDocument: (() => Promise<void>) | undefined
    let observer: IntersectionObserver | undefined
    let ready = false
    pages.value = []
    pageText.value = {}

    onCleanup(() => {
      controller.abort()
      observer?.disconnect()
      for (const task of renders.values()) task.cancel()
      renders.clear()
      void releaseDocument?.().catch(() => {})
    })

    async function renderPage(canvas: HTMLCanvasElement) {
      if (renders.has(canvas) || rendered.has(canvas)) return
      const index = Number(canvas.dataset.quotationPdfPage) - 1
      const page = pages.value[index]
      if (!page) return
      const base = page.getViewport({ scale: 1 })
      const scale = Math.min(2.5, 1800 / Math.max(base.width, base.height))
      const viewport = page.getViewport({ scale })
      canvas.width = Math.ceil(viewport.width)
      canvas.height = Math.ceil(viewport.height)
      const task = page.render({ canvas, viewport })
      renders.set(canvas, task)
      try {
        await task.promise
        if (controller.signal.aborted || renders.get(canvas) !== task) return
        rendered.add(canvas)
        canvas.dataset.rendered = 'true'
        if (!ready) {
          ready = true
          emit('ready')
        }
      } catch {
        if (!controller.signal.aborted && renders.get(canvas) === task) {
          emit('failed')
        }
        return
      } finally {
        if (renders.get(canvas) === task) renders.delete(canvas)
      }

      if (pageText.value[index] !== undefined) return
      const content = await page.getTextContent().catch(() => undefined)
      if (!controller.signal.aborted && content) {
        pageText.value[index] = content.items
          .flatMap(item => 'str' in item ? [item.str] : [])
          .join(' ')
      }
    }

    try {
      const [pdfjs, worker, data] = await Promise.all([
        import('pdfjs-dist'),
        import('pdfjs-dist/build/pdf.worker.min.mjs?worker&url'),
        pdf.arrayBuffer(),
      ])
      if (controller.signal.aborted) return
      pdfjs.GlobalWorkerOptions.workerSrc = worker.default
      const loadingTask = pdfjs.getDocument({ data })
      releaseDocument = () => loadingTask.destroy()
      const document = await loadingTask.promise
      const pdfPages = await Promise.all(Array.from(
        { length: document.numPages }, (_, index) => document.getPage(index + 1),
      ))
      if (controller.signal.aborted) return
      pages.value = pdfPages
      await nextTick()
      if (controller.signal.aborted) return
      observer = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          const canvas = entry.target as HTMLCanvasElement
          if (entry.isIntersecting) {
            void renderPage(canvas).catch(() => {
              if (!controller.signal.aborted) emit('failed')
            })
          } else {
            renders.get(canvas)?.cancel()
            renders.delete(canvas)
            rendered.delete(canvas)
            delete canvas.dataset.rendered
            canvas.width = 0
            canvas.height = 0
          }
        }
      }, { rootMargin: '200px 0px' })
      container.value?.querySelectorAll('canvas').forEach(canvas => {
        observer?.observe(canvas)
      })
    } catch {
      if (!controller.signal.aborted) emit('failed')
    }
  },
  { immediate: true },
)
</script>

<template>
  <div
    ref="container"
    class="mx-auto w-full max-w-[721px] space-y-4"
    data-quotation-official-pdf
  >
    <div v-for="(page, index) in pages" :key="page.pageNumber" class="relative">
      <canvas
        class="block w-full border border-dm-border bg-white shadow-sm"
        :style="{
          aspectRatio: `${page.getViewport({ scale: 1 }).width} / ${page.getViewport({ scale: 1 }).height}`,
        }"
        :data-quotation-pdf-page="page.pageNumber"
        aria-hidden="true"
      />
      <p v-if="pageText[index]" class="sr-only">{{ pageText[index] }}</p>
    </div>
  </div>
</template>
