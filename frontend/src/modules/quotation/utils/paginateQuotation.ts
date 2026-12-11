/// <reference lib="es2022.intl" />

interface PageLayout {
  height: number
  continuationTop: number
  signatureTop: number
  adaptiveSpacing?: boolean
}

const sectionGap = 13

export function adaptiveQuotationGap(
  remaining: number,
  gaps: number,
  growable: number,
): number {
  if (remaining < 0 && gaps) {
    const compact = sectionGap + Math.floor(remaining / gaps)
    return Math.max(7, compact)
  } else if (remaining > 10 && growable) {
    return Math.min(24, sectionGap + Math.floor((remaining - 10) / growable))
  }
  return sectionGap
}

/** Keep intentional paragraph spacing without spending a page on blank lines. */
export function normalizeQuotationNoteSpacing(notes: string): string {
  const lines = notes.replace(/\r\n?/g, '\n').split('\n')
  const visible: string[] = []
  let paragraphGap = false
  for (const line of lines) {
    if (!line.trim()) {
      paragraphGap = visible.length > 0
      continue
    }
    if (paragraphGap) visible.push('')
    visible.push(line)
    paragraphGap = false
  }
  return visible.join('\n')
}

/** Paginate already-rendered quotation markup using browser layout. */
export function paginateQuotation(
  source: HTMLElement,
  staging: HTMLElement,
  layout: PageLayout,
): void {
  const sourceTable = source.querySelector('table')!
  const sourceBody = sourceTable.tBodies[0]
  let page: HTMLElement
  let table: HTMLTableElement
  let body!: HTMLTableSectionElement
  let nested: {
    template: HTMLTableElement
    body: HTMLTableSectionElement
    wrapper: HTMLTableRowElement
  } | null = null

  function newPage(signature = false): void {
    const first = staging.childElementCount === 0
    page = source.cloneNode(false) as HTMLElement
    page.style.height = `${layout.height}px`
    page.dataset.previewPage = String(staging.childElementCount + 1)
    if (!first) {
      page.style.paddingTop = `${
        signature ? layout.signatureTop : layout.continuationTop
      }px`
    } else {
      const logo = source.querySelector(':scope > img')
      if (logo) page.append(logo.cloneNode(true))
    }
    table = sourceTable.cloneNode(false) as HTMLTableElement
    table.append(sourceTable.querySelector('colgroup')!.cloneNode(true))
    body = sourceBody.cloneNode(false) as HTMLTableSectionElement
    table.append(body)
    page.append(table)
    staging.append(page)
    nested = null
  }

  function remainingSpace(): number {
    const style = getComputedStyle(page)
    const bottom = page.getBoundingClientRect().top + layout.height
      - parseFloat(style.paddingBottom) - parseFloat(style.borderBottomWidth)
    return bottom - table.getBoundingClientRect().bottom + 0.5
  }

  function fits(): boolean {
    return remainingSpace() >= 0
  }

  function append(
    rows: HTMLTableRowElement[],
    template?: HTMLTableElement,
  ): () => void {
    let destination = body
    if (template) {
      if (nested?.template !== template) {
        const wrapper = template.closest('td')!.parentElement!
          .cloneNode(false) as HTMLTableRowElement
        const cell = template.closest('td')!
          .cloneNode(false) as HTMLTableCellElement
        const section = template.cloneNode(false) as HTMLTableElement
        section.append(template.querySelector('colgroup')!.cloneNode(true))
        const sectionBody = template.tBodies[0]
          .cloneNode(false) as HTMLTableSectionElement
        for (const header of Array.from(template.rows).slice(0, 2)) {
          sectionBody.append(header.cloneNode(true))
        }
        section.append(sectionBody)
        cell.append(section)
        wrapper.append(cell)
        body.append(wrapper)
        nested = { template, body: sectionBody, wrapper }
      }
      destination = nested.body
    } else {
      nested = null
    }
    destination.append(...rows)
    return () => {
      rows.forEach((row) => row.remove())
      if (nested && nested.body.rows.length === 2) {
        nested.wrapper.remove()
        nested = null
      }
    }
  }

  function clone(row: HTMLTableRowElement): HTMLTableRowElement {
    return row.cloneNode(true) as HTMLTableRowElement
  }

  function tryFooter(rows: HTMLTableRowElement[]): boolean {
    const undo = append(rows.map(clone))
    const gaps = body.querySelectorAll('[data-preview-gap]').length
    const growable = staging.childElementCount === 1
      ? gaps - body.querySelectorAll('[data-preview-signing-gap]').length
      : 0
    const gap = adaptiveQuotationGap(remainingSpace(), gaps, growable)
    page.style.setProperty('--quotation-gap', `${gap}px`)
    if (fits()) return true
    page.style.setProperty('--quotation-gap', '4px')
    page.classList.add('quotation-tight-footer')
    if (fits()) return true
    page.classList.remove('quotation-tight-footer')
    page.style.removeProperty('--quotation-gap')
    undo()
    return false
  }

  function tryFooterOnNextPage(rows: HTMLTableRowElement[]): boolean {
    const previous = { page, table, body }
    newPage()
    if (tryFooter(rows)) return true
    page.remove()
    page = previous.page
    table = previous.table
    body = previous.body
    return false
  }

  function renderedLines(cell: HTMLTableCellElement, end?: number): number {
    const range = document.createRange()
    range.selectNodeContents(cell)
    if (end !== undefined) range.setEnd(cell.firstChild!, end)
    return new Set(
      Array.from(range.getClientRects())
        .filter((rect) => rect.width > 0)
        .map((rect) => Math.round(rect.top)),
    ).size
  }

  function softWrappedTail(cell: HTMLTableCellElement, text: string): number {
    const node = cell.firstChild
    const target = renderedLines(cell) - 3
    if (target < 3 || !(node instanceof Text) || node.length !== text.length) {
      return 0
    }
    const starts = Array.from(
      new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(text),
      (part) => part.index,
    )
    let low = 0
    let high = starts.length - 1
    while (low < high) {
      const middle = Math.ceil((low + high) / 2)
      if (renderedLines(cell, starts[middle]) <= target) low = middle
      else high = middle - 1
    }
    const split = starts[low]
    const word = text.lastIndexOf(' ', split - 1) + 1
    return word && split - word <= 40 ? word : split
  }

  function tryKeepNotesWithSignature(footer: HTMLTableRowElement[]): boolean {
    const note = body.querySelector<HTMLTableRowElement>(
      '[data-preview-notes]',
    )
    if (!note) return false
    const title = body.querySelector<HTMLTableRowElement>(
      '[data-preview-notes-title]',
    )
    const cell = note.cells[0]
    const text = cell.textContent || ''
    function moveTail(split: number, paragraphBreak = false): boolean {
      if (!split || !text.slice(0, split).trim()) return false
      const continuation = clone(note!)
      continuation.cells[0].textContent = text.slice(split)
      cell.textContent = text.slice(0, split)
      if ((!title || paragraphBreak || renderedLines(cell) >= 3)
        && tryFooterOnNextPage([continuation, ...footer])) {
        return true
      }
      cell.textContent = text
      return false
    }
    if (moveTail(text.trimEnd().lastIndexOf('\n') + 1, true)) return true
    if (moveTail(softWrappedTail(cell, text))) return true

    // Only relocate a whole note when it won't leave an empty sheet.
    const hasOtherContent = Array.from(body.rows).some((row) =>
      row !== note && row !== title && row.textContent?.trim(),
    )
    if (hasOtherContent) {
      const notes = title ? [title, note] : [note]
      if (tryFooterOnNextPage([...notes, ...footer])) {
        notes.forEach((row) => row.remove())
        return true
      }
    }
    return false
  }

  function place(
    originals: HTMLTableRowElement[],
    template?: HTMLTableElement,
    textColumn?: number,
    signature = false,
  ): void {
    const splitNotesHere = textColumn !== undefined
      && originals[0].hasAttribute('data-preview-notes-title')
    let rows = originals.map(clone)
    let remove = append(rows, template)
    if (fits()) return
    if (!splitNotesHere) {
      remove()
      if (body.rows.length) newPage(signature)
      rows = originals.map(clone)
      remove = append(rows, template)
      if (fits()) return
    }

    if (textColumn === undefined) {
      // shortcut: oversized metadata expands the sheet; split if required.
      page.style.height = 'auto'
      page.style.minHeight = `${layout.height}px`
      page.dataset.previewOversize = 'true'
      return
    }
    remove()
    const original = originals[originals.length - 1]
    const text = original.cells[textColumn].textContent || ''
    if (!text) {
      newPage()
      append(originals.map(clone), template)
      return
    }
    const characters = Array.from(
      new Intl.Segmenter(undefined, { granularity: 'grapheme' })
        .segment(text),
      (part) => part.segment,
    )
    let offset = 0
    while (offset < characters.length) {
      const row = clone(original)
      if (offset && template) {
        Array.from(row.cells).forEach((cell, index) => {
          if (index !== textColumn) cell.textContent = ''
        })
        row.dataset.previewContinuation = 'true'
      }
      const prefix = offset ? [] : originals.slice(0, -1).map(clone)
      const undo = append([...prefix, row], template)
      const cell = row.cells[textColumn]
      let low = 0
      let high = characters.length - offset
      while (low < high) {
        const middle = Math.ceil((low + high) / 2)
        cell.textContent = characters.slice(offset, offset + middle).join('')
        if (fits()) low = middle
        else high = middle - 1
      }
      if (!low) {
        undo()
        if (splitNotesHere && body.rows.length) {
          newPage()
          continue
        }
        throw new Error('Quotation page cannot fit a line of text')
      }
      // Prefer a word boundary without dropping whitespace or punctuation.
      let end = offset + low
      if (end < characters.length) {
        for (let i = end - 1; i > Math.max(offset, end - 40); i--) {
          if (/\s/u.test(characters[i])) {
            end = i + 1
            break
          }
        }
      }
      cell.textContent = characters.slice(offset, end).join('')
      if (splitNotesHere && offset === 0 && end < characters.length) {
        if (renderedLines(cell) < 3) {
          undo()
          if (!body.rows.length) {
            throw new Error('Quotation page cannot fit three note lines')
          }
          newPage()
          continue
        }
      }
      offset = end
      if (offset < characters.length) newPage()
    }
  }

  newPage()
  const rows = Array.from(sourceBody.rows)
  for (let index = 0; index < rows.length; index++) {
    const row = rows[index]
    const section = row.querySelector<HTMLTableElement>(
      'table.quotation-pdf-section',
    )
    if (section) {
      for (const item of Array.from(section.rows).slice(2)) {
        place([item], section, item.hasAttribute('data-preview-item') ? 1
          : undefined)
      }
    } else if (row.hasAttribute('data-preview-notes-title')) {
      if (layout.adaptiveSpacing) {
        const footer = rows.slice(index)
        if (tryFooter(footer)) break
      }
      place([row, rows[++index]], undefined, 0)
    } else if (layout.adaptiveSpacing
      && row.hasAttribute('data-preview-signing-gap')) {
      // Measure the gap with the signature rather than independently.
      continue
    } else if (row.hasAttribute('data-preview-signature')) {
      const hasSigningGap = layout.adaptiveSpacing
        && rows[index - 1]?.hasAttribute('data-preview-signing-gap')
      const footer = rows.slice(hasSigningGap ? index - 1 : index)
      if (layout.adaptiveSpacing) {
        if (tryFooter(footer) || tryKeepNotesWithSignature(footer)) break
      }
      place(footer, undefined, undefined, true)
      break
    } else {
      // Blank spacing rows must not create empty continuation pages.
      if (!row.textContent?.trim() && !row.querySelector('img')) {
        if (body.rows.length || staging.childElementCount === 1) {
          const undo = append([clone(row)])
          if (!fits()) undo()
        }
      } else {
        place([row])
      }
    }
  }
}
