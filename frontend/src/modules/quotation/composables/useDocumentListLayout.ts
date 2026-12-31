import { ref, watch, type Ref } from 'vue'

/** Reserve space for the actual unwrapped content of the current page. */
export function useDocumentListLayout(table: Ref<HTMLTableElement | null>) {
  const amountWidth = ref(168)
  const actionsWidth = ref(156)
  const availableWidth = ref(0)

  watch(table, (element, _, onCleanup) => {
    if (!element?.parentElement) return
    const scroller = element.parentElement
    let amounts: HTMLElement[] = []
    let actions: HTMLElement[] = []
    function measure() {
      const required = (contents: HTMLElement[], minimum: number) =>
        contents.reduce((width, content) => {
          const cell = content.closest('td')
          if (!cell) return width
          // Measure buttons without the flexible space after Credit.
          const children = Array.from(content.children)
            .filter(child => child.getClientRects().length)
          const intrinsic = content.querySelector('.dm-credit-action')
            ? children.reduce((sum, child) =>
                sum + child.getBoundingClientRect().width, 0)
              + (children.length - 1) * parseFloat(getComputedStyle(content).gap)
            : content.getBoundingClientRect().width
          const padding = cell.offsetWidth - cell.clientWidth
          const style = getComputedStyle(cell)
          return Math.max(width, Math.ceil(intrinsic
            + parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
            + padding + 1))
        }, minimum)
      availableWidth.value = scroller.clientWidth
      amountWidth.value = required(amounts, 168)
      // Removing Withdraw must not move the badge out from under the pointer.
      const reviewing = element?.querySelector('[data-approval-trigger="true"]')
      const minimum = reviewing ? actionsWidth.value : 156
      actionsWidth.value = required(actions, minimum)
    }
    const sizes = new ResizeObserver(measure)
    function observeContent() {
      sizes.disconnect()
      sizes.observe(scroller)
      amounts = [...element!.querySelectorAll<HTMLElement>('.dm-document-amount')]
      actions = [...element!.querySelectorAll<HTMLElement>('.dm-document-actions')]
      for (const content of [...amounts, ...actions]) sizes.observe(content)
      measure()
    }
    const rows = new MutationObserver(observeContent)
    rows.observe(element, { childList: true, characterData: true, subtree: true })
    observeContent()
    onCleanup(() => {
      sizes.disconnect()
      rows.disconnect()
    })
  }, { flush: 'post' })

  return { amountWidth, actionsWidth, availableWidth }
}
