import { ref } from 'vue'

export const quoteDeskStart = '/quotation/dashboard'

const installed = window.matchMedia(
  '(display-mode: standalone), (display-mode: minimal-ui), ' +
    '(display-mode: window-controls-overlay)'
)
const fullscreen = window.matchMedia('(display-mode: fullscreen)')
const appWindow = ref(installed.matches)

// Fullscreen can mask either window type. Keep the last known mode.
function syncWindowMode() {
  if (!fullscreen.matches) appWindow.value = installed.matches
}

// Chrome can move a tab into an app window without reloading.
installed.addEventListener('change', syncWindowMode)
fullscreen.addEventListener('change', syncWindowMode)

export function isQuoteDeskWindow(path) {
  return (
    path.startsWith('/quotation/') &&
    (appWindow.value || navigator.standalone === true)
  )
}
