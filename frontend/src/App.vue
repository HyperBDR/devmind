<template>
  <div id="app" class="min-h-screen bg-gray-50">
    <ErrorBoundary>
      <router-view />
    </ErrorBoundary>
    <AssistantHost />
    <Toast />
    <QuoteUpdateNotice v-if="quoteWindow" />
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useHead } from '@vueuse/head'
import { useUserStore } from '@/store/user'
import AssistantHost from '@/components/assistant/AssistantHost.vue'
import ErrorBoundary from '@/components/ui/ErrorBoundary.vue'
import QuoteUpdateNotice from '@/components/layout/QuoteUpdateNotice.vue'
import { isQuoteDeskWindow } from '@/utils/quoteDeskApp'
import Toast from '@/components/ui/Toast.vue'

const userStore = useUserStore()
const route = useRoute()
const quoteWindow = computed(() => isQuoteDeskWindow(route.path))

useHead(
  computed(() => {
    const icon = (href) => ({ rel: 'apple-touch-icon', sizes: '180x180', href })
    if (!route.path.startsWith('/quotation/')) {
      return { title: 'DevMind', link: [icon('/apple-touch-icon.png')] }
    }
    return {
      title: quoteWindow.value ? 'Quote Desk' : 'DevMind',
      link: [
        icon('/quote-desk-180.png?v=5'),
        { rel: 'manifest', href: '/quote-desk.webmanifest' }
      ],
      meta: [{ name: 'apple-mobile-web-app-title', content: 'Quote Desk' }]
    }
  })
)

// Initialize app
onMounted(() => {
  // Check if user is logged in, but only if we have a token and user is not loaded
  // This avoids duplicate calls with router guard
  const hasToken = !!localStorage.getItem('access_token')
  if (hasToken && !userStore.user) {
    userStore.checkAuth().catch(() => {
      // Error handling is centralized in checkAuth.
    })
  }
})
</script>
