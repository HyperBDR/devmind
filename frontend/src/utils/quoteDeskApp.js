import { ref } from 'vue'
import { useMediaQuery } from '@vueuse/core'

export const quoteDeskStart = '/quotation/dashboard'

// Chrome can move an existing tab into an app window without reloading.
const appWindow = useMediaQuery(
  '(display-mode: standalone), (display-mode: minimal-ui), ' +
    '(display-mode: fullscreen), (display-mode: window-controls-overlay)'
)

const fullscreen = ref(Boolean(document.fullscreenElement))
document.addEventListener('fullscreenchange', () => {
  fullscreen.value = Boolean(document.fullscreenElement)
})

const launch = new URL(window.location.href)
if (
  launch.pathname === quoteDeskStart &&
  launch.searchParams.get('source') === 'pwa'
) {
  sessionStorage.setItem('quoteDeskLaunch', '1')
}

export function isQuoteDeskWindow(path) {
  if (!path.startsWith('/quotation/')) return false
  return (
    appWindow.value ||
    fullscreen.value ||
    navigator.standalone === true ||
    sessionStorage.getItem('quoteDeskLaunch') === '1'
  )
}
