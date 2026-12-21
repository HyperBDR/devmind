import { ref } from 'vue'

export const quoteDeskStart = '/quotation/dashboard'

const installed = window.matchMedia(
  '(display-mode: standalone), (display-mode: minimal-ui), ' +
    '(display-mode: window-controls-overlay)'
)
const fullscreen = window.matchMedia('(display-mode: fullscreen)')
const modeKey = 'quoteDesk.standalone'
const appWindow = ref(false)

// Fullscreen hides the underlying display mode, even across a reload.
// Only a confirmed app window may set this tab's fallback.
function syncWindowMode() {
  if (fullscreen.matches) return
  appWindow.value = installed.matches
  if (appWindow.value) {
    sessionStorage.setItem(modeKey, '1')
  } else {
    sessionStorage.removeItem(modeKey)
  }
}

if (fullscreen.matches) {
  appWindow.value = sessionStorage.getItem(modeKey) === '1'
} else {
  syncWindowMode()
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
