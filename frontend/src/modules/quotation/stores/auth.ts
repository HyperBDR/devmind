import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useUserStore } from '@/store/user'
import { triggerFeishuLoginSync } from '../api/feishu'

export interface AppUser {
  name: string
  title: string
  email: string
  role: string
  canManagePublicAttachments: boolean
}

function roleLabelFromDevMind(user: any): string {
  if (user?.is_staff) return 'Admin'
  const roles = user?.roles || user?.platform_roles || []
  const firstRole =
    Array.isArray(roles) && roles.length > 0
      ? roles[0]?.name || roles[0]
      : user?.role
  return String(firstRole || 'Sales')
}

function mapDevMindUser(user: any): AppUser | null {
  if (!user) return null
  const profile = user.profile || {}
  const firstName = user.first_name || ''
  const lastName = user.last_name || ''
  const fullName = `${firstName} ${lastName}`.trim()
  return {
    name:
      user.display_name?.trim() ||
      profile.display_name?.trim() ||
      profile.nickname?.trim() ||
      fullName ||
      user.username ||
      user.email ||
      'DevMind User',
    title: profile.bio || '',
    email: user.email?.trim() || '',
    role: roleLabelFromDevMind(user),
    canManagePublicAttachments:
      user?.access_profile?.can_manage_public_attachments === true,
  }
}

function triggerScopedFeishuLoginSync(user: AppUser) {
  const scope = encodeURIComponent(user.email || user.name)
  const storageKey = `quotation-feishu-login-sync:${scope}`
  try {
    if (window.sessionStorage.getItem(storageKey)) return
    window.sessionStorage.setItem(storageKey, 'started')
  } catch {
    // Authentication must remain available when browser storage is disabled.
  }
  void triggerFeishuLoginSync().catch(() => {
    try {
      window.sessionStorage.removeItem(storageKey)
    } catch {
      // A later manual or periodic synchronization can recover.
    }
  })
}

export const useAuthStore = defineStore('quotation-auth', () => {
  const userStore = useUserStore()
  const authReady = ref(false)
  const authErrorKey = ref<'quotation.app.authSessionUnavailable' | null>(null)
  const loading = ref(false)

  const embeddedAuth = true
  const currentUser = computed(() => mapDevMindUser(userStore.user))
  const isAuthenticated = computed(() => !!currentUser.value)
  const displayName = computed(() => currentUser.value?.name || '')
  const roleLabel = computed(() => currentUser.value?.role || '')
  const ready = computed(() => authReady.value)
  const user = computed(() => currentUser.value)

  async function bootstrap() {
    authReady.value = false
    authErrorKey.value = null
    try {
      if (!userStore.user) {
        await userStore.checkAuth()
      }
      if (!userStore.user) {
        authErrorKey.value = 'quotation.app.authSessionUnavailable'
      } else if (currentUser.value) {
        triggerScopedFeishuLoginSync(currentUser.value)
      }
    } catch {
      authErrorKey.value = 'quotation.app.authSessionUnavailable'
    } finally {
      authReady.value = true
    }
    return currentUser.value
  }

  async function login() {
    await bootstrap()
    if (!currentUser.value) {
      throw new Error('DevMind session unavailable')
    }
    return currentUser.value
  }

  async function logout() {
    await userStore.logout()
  }

  async function fetchCurrentUser() {
    await bootstrap()
    if (!currentUser.value) {
      throw new Error('DevMind session unavailable')
    }
    return currentUser.value
  }

  return {
    embeddedAuth,
    authReady,
    ready,
    isAuthenticated,
    authErrorKey,
    currentUser,
    user,
    loading,
    displayName,
    roleLabel,
    bootstrap,
    login,
    logout,
    fetchCurrentUser,
    ensureEmbeddedSession: fetchCurrentUser,
  }
})
