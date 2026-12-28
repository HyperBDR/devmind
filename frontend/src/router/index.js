import { isQuoteDeskWindow } from '@/utils/quoteDeskApp'
import { createRouter, createWebHistory } from 'vue-router'
import { useUserStore } from '@/store/user'
import { adminRoutes } from '@/admin/routes'
import { redirectLegacyLlmOps } from '@/utils/agioneRoutes'
import {
  getLandingPath,
  hasFeature,
  hasInvoiceCapability
} from '@/utils/platformAccess'

const routes = [
  {
    path: '/',
    redirect: '/dashboard'
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/pages/Auth.vue'),
    meta: { requiresGuest: true }
  },
  {
    path: '/oauth/mcp/authorize',
    name: 'McpOAuthAuthorize',
    component: () => import('@/pages/McpOAuthAuthorize.vue')
  },
  {
    path: '/auth-unavailable',
    name: 'AuthUnavailable',
    component: () => import('@/pages/AuthUnavailable.vue')
  },
  {
    path: '/dashboard',
    name: 'Dashboard',
    component: () => import('@/pages/Dashboard.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings',
    redirect: (to) => ({
      path: '/settings/profile',
      query: to.query
    })
  },
  {
    path: '/settings/profile',
    name: 'SettingsProfile',
    component: () => import('@/pages/settings/Profile.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings/jira',
    name: 'SettingsJira',
    component: () => import('@/pages/settings/Jira.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings/gitlab',
    name: 'SettingsGitLab',
    component: () => import('@/pages/settings/GitLab.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings/llm',
    name: 'SettingsLLM',
    component: () => import('@/pages/settings/LLM.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings/feishu',
    name: 'SettingsFeishu',
    component: () => import('@/pages/settings/Feishu.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/settings/notifications',
    name: 'SettingsNotifications',
    component: () => import('@/pages/settings/Notifications.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/operations',
    redirect: '/operations/dashboard'
  },
  {
    path: '/operations/dashboard',
    name: 'OperationsDashboard',
    component: () => import('@/pages/Operations/Dashboard.vue'),
    meta: { requiresAuth: true, requiredFeature: 'operations_console' }
  },
  {
    path: '/sals',
    redirect: '/sals/dashboard'
  },
  {
    path: '/sals/dashboard',
    name: 'SalesDashboard',
    component: () => import('@/pages/Sales/SalesDashboard.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_work_orders',
      appKey: 'sals'
    }
  },
  {
    path: '/quotation',
    redirect: '/quotation/dashboard'
  },
  {
    path: '/quotation/dashboard',
    name: 'QuotationDashboard',
    component: () => import('@/pages/Quotation.vue'),
    meta: { requiresAuth: true, requiredFeature: 'quotation_management' }
  },
  {
    path: '/quotation/list',
    name: 'QuotationList',
    component: () => import('@/pages/Quotation.vue'),
    meta: { requiresAuth: true, requiredFeature: 'quotation_management' }
  },
  {
    path: '/quotation/create',
    name: 'QuotationCreate',
    component: () => import('@/pages/Quotation.vue'),
    meta: { requiresAuth: true, requiredFeature: 'quotation_management' }
  },
  {
    path: '/quotation/imports',
    redirect: {
      path: '/quotation/list'
    }
  },
  {
    path: '/quotation/catalog',
    name: 'QuotationCatalog',
    component: () => import('@/pages/Quotation.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'quotation_management',
      requiredQuotationAdmin: true
    }
  },
  {
    path: '/quotation/customers',
    name: 'QuotationCustomers',
    component: () => import('@/pages/Quotation.vue'),
    meta: {
      requiresAuth: true,
      requiredAnyFeatures: ['quotation_management', 'sales_management']
    }
  },
  {
    path: '/quotation/audit',
    name: 'QuotationAudit',
    component: () => import('@/pages/Quotation.vue'),
    meta: {
      requiresAuth: true,
      requiredAnyFeatures: ['quotation_management', 'sales_management']
    }
  },
  {
    path: '/quotation/permissions',
    name: 'QuotationPermissions',
    component: () => import('@/pages/Quotation.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'quotation_management',
      requiredQuotationAdmin: true
    }
  },
  {
    path: '/quotation/feishu-approval',
    name: 'QuotationFeishuApproval',
    component: () => import('@/pages/Quotation.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'quotation_management',
      requiredQuotationAdmin: true
    }
  },
  {
    path: '/quotation/details/:id',
    name: 'QuotationDetails',
    component: () => import('@/pages/Quotation.vue'),
    meta: { requiresAuth: true, requiredFeature: 'quotation_management' }
  },
  {
    path: '/quotation/sales',
    redirect: '/quotation/sales/dashboard'
  },
  {
    path: '/quotation/sales/dashboard',
    name: 'QuoteDeskSalesDashboard',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'view'
    }
  },
  {
    path: '/quotation/sales/invoices',
    name: 'QuoteDeskInvoiceList',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'view'
    }
  },
  {
    path: '/quotation/sales/invoices/:invoiceId/edit',
    name: 'QuoteDeskInvoiceEdit',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'edit'
    }
  },
  {
    path: '/quotation/sales/invoices/:invoiceId',
    name: 'QuoteDeskInvoiceDetail',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'view'
    }
  },
  {
    path: '/quotation/sales/credits',
    name: 'QuoteDeskCredits',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'edit'
    }
  },
  {
    path: '/quotation/sales/credits/create',
    name: 'QuoteDeskCreditCreate',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'edit'
    }
  },
  {
    path: '/quotation/sales/credits/:creditId',
    name: 'QuoteDeskCreditDetail',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'edit'
    }
  },
  {
    path: '/quotation/sales/create',
    name: 'QuoteDeskInvoiceCreate',
    component: () => import('@/pages/QuotationSales.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'sales_management',
      requiredInvoiceCapability: 'edit'
    }
  },
  {
    path: '/hyperbdr-dashboard',
    name: 'HyperBRDDashboard',
    component: () => import('@/pages/HyperBDRDashboard.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'hyperbdr_dashboard',
      appKey: 'hyperbdr_dashboard'
    }
  },
  {
    path: '/cloud-billing',
    redirect: '/cloud-billing/billing'
  },
  {
    path: '/cloud-billing/billing',
    name: 'CloudBillingBilling',
    component: () => import('@/pages/CloudBilling/Billing.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'cloud_billing'
    }
  },
  {
    path: '/agione',
    name: 'Agione',
    component: () => import('@/pages/AgioneOps.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'agione_ops'
    }
  },
  {
    path: '/llm-ops',
    redirect: redirectLegacyLlmOps
  },
  {
    path: '/llm-ops/archive',
    redirect: redirectLegacyLlmOps
  },
  {
    path: '/data-ops',
    name: 'DataOps',
    component: () => import('@/pages/DataOps.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'data_ops',
      appKey: 'data_ops'
    }
  },
  {
    path: '/data-ops/:section(pipeline|contracts|sales|observations|sync|config)',
    name: 'DataOpsSection',
    component: () => import('@/pages/DataOps.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'data_ops',
      appKey: 'data_ops'
    }
  },
  {
    path: '/cloud-billing/tasks',
    name: 'CloudBillingTasks',
    component: () => import('@/pages/CloudBilling/Tasks.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'cloud_billing'
    }
  },
  {
    path: '/cloud-billing/alerts',
    name: 'CloudBillingAlerts',
    component: () => import('@/pages/CloudBilling/Alerts/Records.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'cloud_billing'
    }
  },
  {
    path: '/cloud-billing/settings',
    name: 'CloudBillingSettings',
    component: () => import('@/pages/CloudBilling/Settings.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'cloud_billing'
    }
  },
  {
    path: '/data-collector',
    redirect: '/data-collector/stats'
  },
  {
    path: '/data-collector/stats',
    name: 'DataCollectorStats',
    component: () => import('@/pages/DataCollector/Stats.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'data_collector'
    }
  },
  {
    path: '/data-collector/records',
    name: 'DataCollectorRecords',
    component: () => import('@/pages/DataCollector/Records.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'data_collector'
    }
  },
  {
    path: '/data-collector/records/:uuid',
    name: 'DataCollectorRecordDetail',
    component: () => import('@/pages/DataCollector/RecordDetail.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'data_collector'
    }
  },
  {
    path: '/data-collector/tasks',
    name: 'DataCollectorTasks',
    component: () => import('@/pages/DataCollector/Tasks.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'data_collector'
    }
  },
  {
    path: '/data-collector/settings',
    name: 'DataCollectorSettings',
    component: () => import('@/pages/DataCollector/Settings.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'operations_console',
      appKey: 'data_collector'
    }
  },
  {
    path: '/hyperbdr-monitor/:pathMatch(.*)*',
    redirect: (to) => ({
      path: '/hyperbdr-dashboard',
      query: to.query
    })
  },
  {
    path: '/llm',
    redirect: '/management/llm/stats'
  },
  {
    path: '/llm/stats',
    redirect: '/management/llm/stats'
  },
  {
    path: '/llm/usage',
    redirect: '/management/llm/usage'
  },
  {
    path: '/llm/config',
    redirect: '/management/llm/config'
  },
  {
    path: '/llm/:pathMatch(.*)*',
    redirect: '/management/llm/stats'
  },
  {
    path: '/task-management',
    redirect: '/management/task-management/list'
  },
  {
    path: '/task-management/list',
    redirect: '/management/task-management/list'
  },
  {
    path: '/task-management/stats',
    redirect: '/management/task-management/stats'
  },
  {
    path: '/task-management/settings',
    redirect: '/management/task-management/settings'
  },
  {
    path: '/task-management/:pathMatch(.*)*',
    redirect: '/management/task-management/list'
  },
  {
    path: '/notifier',
    redirect: '/management/notifier/stats'
  },
  {
    path: '/notifier/stats',
    redirect: '/management/notifier/stats'
  },
  {
    path: '/notifier/records',
    redirect: '/management/notifier/records'
  },
  {
    path: '/notifier/channels',
    redirect: '/management/notifier/channels'
  },
  {
    path: '/notifier/settings',
    redirect: '/management/notifier/settings'
  },
  {
    path: '/notifier/config',
    redirect: '/management/notifier/settings'
  },
  {
    path: '/notifier/:pathMatch(.*)*',
    redirect: '/management/notifier/stats'
  },
  ...adminRoutes,
  {
    path: '/404',
    name: 'NotFound',
    component: () => import('@/pages/NotFound.vue')
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'CatchAll',
    component: () => import('@/pages/NotFound.vue')
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    // Always scroll to top on route change for better UX
    return { top: 0 }
  }
})

// Navigation guards
router.beforeEach(async (to, from, next) => {
  const userStore = useUserStore()

  if (to.meta.requiresAuth) {
    const login = isQuoteDeskWindow(to.path)
      ? { path: '/login', query: { app: 'quote-desk' } }
      : '/login'
    const hasToken = !!localStorage.getItem('access_token')

    if (!hasToken) {
      next(login)
      return
    }

    if (!userStore.user) {
      try {
        const authSuccess = await userStore.checkAuth()
        if (!authSuccess) {
          if (userStore.authCheckUnavailable) {
            next({
              name: 'AuthUnavailable',
              query: { redirect: to.fullPath }
            })
            return
          }
          next(login)
          return
        }
      } catch {
        next(login)
        return
      }
    }

    if (
      to.meta.requiredFeature &&
      userStore.userInfo &&
      !hasFeature(userStore.userInfo, to.meta.requiredFeature)
    ) {
      next(getLandingPath(userStore.userInfo))
      return
    }

    if (
      Array.isArray(to.meta.requiredAnyFeatures) &&
      userStore.userInfo &&
      !to.meta.requiredAnyFeatures.some((feature) =>
        hasFeature(userStore.userInfo, feature)
      )
    ) {
      next(getLandingPath(userStore.userInfo))
      return
    }

    if (to.path === '/quotation/create' && !userStore.userHasQuotationWriteAccess()) {
      next('/quotation/list')
      return
    }
    if (to.path.startsWith('/quotation/sales/credits') && !userStore.userInfo?.access_profile?.invoice_credit) {
      next('/quotation/sales/invoices')
      return
    }
    if (
      to.meta.requiredQuotationAdmin &&
      userStore.userInfo &&
      !userStore.userHasQuotationAdminAccess()
    ) {
      next('/quotation/dashboard')
      return
    }

    if (
      to.meta.requiredInvoiceCapability &&
      userStore.userInfo &&
      !hasInvoiceCapability(
        userStore.userInfo,
        to.meta.requiredInvoiceCapability
      )
    ) {
      next(getLandingPath(userStore.userInfo))
      return
    }

    next()
  } else if (to.meta.requiresGuest && userStore.isAuthenticated) {
    next(getLandingPath(userStore.userInfo))
  } else {
    next()
  }
})

export default router
