<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type {
  DiscountOption,
  Product,
  ProductLineOption,
  Service,
} from '../types'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import { catalogDescriptionInput, catalogPriceForCurrency } from '../utils/descriptionCatalog'
import { formatCatalogPrice } from '../utils/templateCatalogs'
import FormSelect from './FormSelect.vue'
import PublicAttachmentManager from './PublicAttachmentManager.vue'
import RemarksTemplateManager from './RemarksTemplateManager.vue'
import {
  ChevronDown,
  FolderOpen,
  Pencil,
  FileText,
  Percent,
  Plus,
  Search,
  Trash2,
  X,
} from 'lucide-vue-next'

type CatalogCurrency = 'CNY' | 'USD' | 'EUR' | 'MYR' | 'HKD'
const catalogCurrencies: CatalogCurrency[] = [
  'CNY',
  'USD',
  'EUR',
  'MYR',
  'HKD',
]

function toCatalogCurrency(value?: string): CatalogCurrency {
  return catalogCurrencies.includes(value as CatalogCurrency)
    ? value as CatalogCurrency
    : 'USD'
}

function buildAutoCode(prefix: string): string {
  return `${prefix}-${Date.now().toString(36).toUpperCase().slice(-7)}`
}

const props = withDefaults(
  defineProps<{
    products: Product[]
    services: Service[]
    discounts: DiscountOption[]
    productLineOptions?: ProductLineOption[]
    currentUser?: { canManagePublicAttachments: boolean } | null
  }>(),
  {
    productLineOptions: () => [],
  },
)

const emit = defineEmits<{
  addProduct: [prod: Product]
  updateProduct: [prod: Product]
  deleteProduct: [id: string]
  addService: [serv: Service]
  updateService: [serv: Service]
  deleteService: [id: string]
  addDiscount: [disc: DiscountOption]
  deleteDiscount: [id: string]
}>()

const { t } = useQuotationI18n()

const subTab = ref<'products' | 'services' | 'discounts' | 'attachments' | 'remarks'>('products')
const searchQuery = ref('')
const remarksTemplateCount = ref<number | null>(null)
const isFormOpen = ref(false)
const editingProduct = ref<Product | null>(null)
const editingService = ref<Service | null>(null)
const formTitle = computed(() => {
  if (subTab.value === 'products' && editingProduct.value) {
    return t('quotation.pages.catalog.productsEdit')
  }
  if (subTab.value === 'services' && editingService.value) {
    return t('quotation.pages.catalog.servicesEdit')
  }
  return t(`quotation.pages.catalog.${subTab.value}Add`)
})
const quoteDescriptionsExpanded = ref(true)
const discountSettingsExpanded = ref(true)

function setSubTab(next: 'products' | 'services' | 'discounts' | 'attachments' | 'remarks') {
  subTab.value = next
  pendingDelete.value = null
  searchQuery.value = ''
  closeForm()
}

function openProductEditor(product: Product) {
  editingProduct.value = product
  editingService.value = null
  pName.value = product.name
  pCurrency.value = toCatalogCurrency(product.currency)
  pPrice.value = catalogPriceForCurrency(product, pCurrency.value) ?? product.listPrice
  pPrices.value = extraPrices(product)
  pCategory.value = product.category || ''
  pDesc.value = product.description || ''
  isFormOpen.value = true
}

function openServiceEditor(service: Service) {
  editingService.value = service
  editingProduct.value = null
  sName.value = service.name
  sCurrency.value = toCatalogCurrency(service.currency)
  sPrice.value = catalogPriceForCurrency(service, sCurrency.value) ?? service.listPrice
  sPrices.value = extraPrices(service)
  sDesc.value = service.description || ''
  isFormOpen.value = true
}

function closeForm() {
  isFormOpen.value = false
  editingProduct.value = null
  editingService.value = null
  pName.value = ''
  pCurrency.value = 'USD'
  pPrice.value = 0
  pPrices.value = {}
  pDesc.value = ''
  sName.value = ''
  sCurrency.value = 'USD'
  sPrice.value = 0
  sPrices.value = {}
  sDesc.value = ''
}

const normalizedSearch = computed(() => searchQuery.value.trim().toLowerCase())
const canManagePublicAttachments = computed(
  () => props.currentUser?.canManagePublicAttachments === true,
)
const filteredProducts = computed(() => props.products.filter((item) =>
  !normalizedSearch.value || [item.name, item.description, item.category]
    .some((value) => String(value || '').toLowerCase().includes(normalizedSearch.value)),
))
const filteredServices = computed(() => props.services.filter((item) =>
  !normalizedSearch.value || [item.name, item.description]
    .some((value) => String(value || '').toLowerCase().includes(normalizedSearch.value)),
))
const filteredDiscounts = computed(() => props.discounts.filter((item) =>
  !normalizedSearch.value || item.name.toLowerCase().includes(normalizedSearch.value),
))

const pName = ref('')
const pPrice = ref(0)
const pCurrency = ref<CatalogCurrency>('USD')
const pCategory = ref('')
const pDesc = ref('')
const pPrices = ref<Partial<Record<CatalogCurrency, number>>>({})

const sName = ref('')
const sPrice = ref(0)
const sCurrency = ref<CatalogCurrency>('USD')
const sDesc = ref('')
const sPrices = ref<Partial<Record<CatalogCurrency, number>>>({})

const dName = ref('')
const dPercent = ref(0)

type PendingDelete =
  | { kind: 'product'; id: string; name: string }
  | { kind: 'service'; id: string; name: string }
  | { kind: 'discount'; id: string; name: string }

const pendingDelete = ref<PendingDelete | null>(null)

function requestDeleteProduct(product: Product) {
  pendingDelete.value = {
    kind: 'product',
    id: product.id,
    name: product.name,
  }
}

function requestDeleteService(service: Service) {
  pendingDelete.value = {
    kind: 'service',
    id: service.id,
    name: service.name,
  }
}

function requestDeleteDiscount(discount: DiscountOption) {
  pendingDelete.value = {
    kind: 'discount',
    id: discount.id,
    name: discount.name,
  }
}

function cancelPendingDelete() {
  pendingDelete.value = null
}

function confirmPendingDelete() {
  const pending = pendingDelete.value
  if (!pending) return
  if (pending.kind === 'product') {
    emit('deleteProduct', pending.id)
  } else if (pending.kind === 'service') {
    emit('deleteService', pending.id)
  } else {
    emit('deleteDiscount', pending.id)
  }
  pendingDelete.value = null
}

function handleCreateProduct(e: Event) {
  e.preventDefault()
  if (!pName.value.trim() || pPrice.value <= 0) {
    alert(t('quotation.pages.catalog.validationProductIncomplete'))
    return
  }
  const product: Product = {
    ...(editingProduct.value || {}),
    id: editingProduct.value?.id || `prod-${Date.now()}`,
    name: pName.value,
    code: editingProduct.value?.code || buildAutoCode('SW'),
    listPrice: pPrice.value,
    currency: pCurrency.value,
    category: pCategory.value,
    description: catalogDescriptionInput(pDesc.value),
    prices: Object.fromEntries(
      catalogCurrencies
        .filter((code) => code !== pCurrency.value && Number(pPrices.value[code]) > 0)
        .map((code) => [code, Number(pPrices.value[code])]),
    ),
  }
  if (editingProduct.value) emit('updateProduct', product)
  else emit('addProduct', product)
  pName.value = ''
  pPrice.value = 0
  pCurrency.value = 'USD'
  pPrices.value = {}
  pDesc.value = ''
  closeForm()
}

function handleCreateService(e: Event) {
  e.preventDefault()
  if (!sName.value.trim() || sPrice.value <= 0) {
    alert(t('quotation.pages.catalog.validationServiceIncomplete'))
    return
  }
  const service: Service = {
    ...(editingService.value || {}),
    id: editingService.value?.id || `serv-${Date.now()}`,
    name: sName.value,
    code: editingService.value?.code || buildAutoCode('OT'),
    listPrice: sPrice.value,
    currency: sCurrency.value,
    unit: 'item',
    description: catalogDescriptionInput(sDesc.value),
    prices: Object.fromEntries(
      catalogCurrencies
        .filter((code) => code !== sCurrency.value && Number(sPrices.value[code]) > 0)
        .map((code) => [code, Number(sPrices.value[code])]),
    ),
  }
  if (editingService.value) emit('updateService', service)
  else emit('addService', service)
  sName.value = ''
  sPrice.value = 0
  sCurrency.value = 'USD'
  sPrices.value = {}
  sDesc.value = ''
  closeForm()
}

function handleCreateDiscount(e: Event) {
  e.preventDefault()
  if (!dName.value.trim() || dPercent.value < 0 || dPercent.value > 100) {
    alert(t('quotation.pages.catalog.validationDiscountInvalid'))
    return
  }
  emit('addDiscount', {
    id: `disc-${Date.now()}`,
    name: dName.value,
    percent: dPercent.value,
  })
  dName.value = ''
  dPercent.value = 0
  isFormOpen.value = false
}

/**
 * Catalog Category must match New Quote Product Line options 1:1.
 */
const categoryOptions = computed(() => {
  const seen = new Set<string>()
  const options: { value: string; label: string }[] = []

  props.productLineOptions.forEach((option) => {
    const label = (option.label || option.value || '').trim()
    if (!label) return
    const key = label.toLowerCase()
    if (seen.has(key)) return
    seen.add(key)
    options.push({ value: label, label })
  })

  return options
})

function extraPrices(item: Product | Service) {
  const primary = toCatalogCurrency(item.currency)
  return Object.fromEntries(catalogCurrencies.flatMap(code => {
    const value = catalogPriceForCurrency(item, code)
    return code !== primary && value !== undefined ? [[code, value]] : []
  })) as Partial<Record<CatalogCurrency, number>>
}

function conflictingPrice(item: Product | Service) {
  const primary = toCatalogCurrency(item.currency)
  const effective = catalogPriceForCurrency(item, primary)
  return effective !== undefined && effective !== Number(item.listPrice)
}

function availableCurrencies(primary: CatalogCurrency, prices: Partial<Record<CatalogCurrency, number>>, current?: CatalogCurrency) {
  return currencyOptions.filter(option => option.value !== primary &&
    (option.value === current || !(option.value in prices)))
}

function addCurrency(primary: CatalogCurrency, prices: Partial<Record<CatalogCurrency, number>>) {
  const next = availableCurrencies(primary, prices)[0]?.value as CatalogCurrency | undefined
  if (next) prices[next] = 0
}

function changeExtraCurrency(prices: Partial<Record<CatalogCurrency, number>>, from: CatalogCurrency, to: CatalogCurrency) {
  if (from === to || to in prices) return
  prices[to] = prices[from]
  delete prices[from]
}

const currencyOptions = [
  { value: 'USD', label: 'USD' },
  { value: 'CNY', label: 'CNY' },
  { value: 'EUR', label: 'EUR' },
  { value: 'MYR', label: 'MYR' },
  { value: 'HKD', label: 'HKD' },
]

function formatCatalogItemPrice(
  listPrice: number,
  pricingNote?: string,
  currency: string = 'USD',
) {
  if (pricingNote && listPrice <= 0) {
    return formatCatalogPrice(listPrice, pricingNote)
  }
  return `${currency} ${Number(listPrice || 0).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`
}

watch(canManagePublicAttachments, (allowed) => {
  if (!allowed && subTab.value === 'attachments') setSubTab('products')
})

watch(
  categoryOptions,
  (options) => {
    if (!options.length) return
    if (!options.some((option) => option.value === pCategory.value)) {
      pCategory.value = options[0].value
    }
  },
  { immediate: true },
)
</script>


<template>
  <div id="catalog-manager-root" class="space-y-5">
    <header>
      <h2 class="text-xl font-bold text-dm-text">{{ t('quotation.pages.catalog.catalogTitle') }}</h2>
      <p class="mt-1 text-sm text-dm-text-tertiary">{{ t('quotation.pages.catalog.catalogSubtitle') }}</p>
    </header>

    <div data-catalog-layout class="grid min-h-[520px] min-w-0 grid-cols-1 overflow-hidden rounded-lg border border-dm-border-light bg-white lg:grid-cols-[260px_minmax(0,1fr)]">
      <aside data-catalog-tree class="border-b border-dm-border-light p-3 lg:border-b-0 lg:border-r" :aria-label="t('quotation.pages.catalog.configuration')">
        <p class="px-1 pb-2 text-sm font-semibold text-dm-text">{{ t('quotation.pages.catalog.configuration') }}</p>

        <div data-catalog-parent="quote-descriptions" class="space-y-1">
          <button type="button" class="flex h-8 w-full items-center gap-2 rounded-md px-1 text-left text-sm font-semibold text-dm-text hover:bg-slate-50" :aria-expanded="quoteDescriptionsExpanded" @click="quoteDescriptionsExpanded = !quoteDescriptionsExpanded">
            <ChevronDown class="h-3.5 w-3.5 text-dm-text-tertiary transition-transform" :class="quoteDescriptionsExpanded ? '' : '-rotate-90'" />
            <FolderOpen class="h-4 w-4 text-dm-text-tertiary" />
            <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.quoteDescriptions') }}</span>
            <span class="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-dm-text-tertiary">{{ products.length + services.length }}</span>
          </button>
          <div v-show="quoteDescriptionsExpanded" class="ml-4 space-y-1 border-l border-dm-border-light pl-2">
            <button data-catalog-child="products" type="button" class="catalog-tree-item" :class="subTab === 'products' ? 'catalog-tree-item-active' : ''" :aria-current="subTab === 'products' ? 'page' : undefined" @click="setSubTab('products')">
              <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.software') }}</span><span>{{ products.length }}</span>
            </button>
            <button data-catalog-child="services" type="button" class="catalog-tree-item" :class="subTab === 'services' ? 'catalog-tree-item-active' : ''" :aria-current="subTab === 'services' ? 'page' : undefined" @click="setSubTab('services')">
              <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.others') }}</span><span>{{ services.length }}</span>
            </button>
          </div>
        </div>

        <div data-catalog-parent="discount-settings" class="mt-2 space-y-1">
          <button type="button" class="flex h-8 w-full items-center gap-2 rounded-md px-1 text-left text-sm font-semibold text-dm-text hover:bg-slate-50" :aria-expanded="discountSettingsExpanded" @click="discountSettingsExpanded = !discountSettingsExpanded">
            <ChevronDown class="h-3.5 w-3.5 text-dm-text-tertiary transition-transform" :class="discountSettingsExpanded ? '' : '-rotate-90'" /><Percent class="h-4 w-4 text-dm-text-tertiary" />
            <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.discountSettings') }}</span>
            <span class="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-dm-text-tertiary">{{ discounts.length }}</span>
          </button>
          <div v-show="discountSettingsExpanded" class="ml-4 border-l border-dm-border-light pl-2">
            <button type="button" class="catalog-tree-item" :class="subTab === 'discounts' ? 'catalog-tree-item-active' : ''" :aria-current="subTab === 'discounts' ? 'page' : undefined" @click="setSubTab('discounts')">
              <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.volumeDiscounts') }}</span><span>{{ discounts.length }}</span>
            </button>
          </div>
        </div>

        <div v-if="canManagePublicAttachments" data-catalog-parent="attachment-library" class="mt-2 space-y-1">
          <button type="button" class="flex h-8 w-full items-center gap-2 rounded-md px-1 text-left text-sm font-semibold text-dm-text hover:bg-slate-50" @click="setSubTab('attachments')">
            <FileText class="h-4 w-4 text-dm-text-tertiary" />
            <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.attachmentLibrary') }}</span>
          </button>
          <div class="ml-4 border-l border-dm-border-light pl-2">
            <button type="button" class="catalog-tree-item" :class="subTab === 'attachments' ? 'catalog-tree-item-active' : ''" @click="setSubTab('attachments')">
              <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.catalog.publicAttachments') }}</span>
            </button>
          </div>
        </div>

        <div class="mt-2 space-y-1">
          <button
            type="button"
            class="flex h-8 w-full items-center gap-2 rounded-md px-1 text-left text-sm font-semibold text-dm-text hover:bg-slate-50"
            @click="setSubTab('remarks')"
          >
            <FileText class="h-4 w-4 text-dm-text-tertiary" />
            <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.remarksTemplates.group') }}</span>
          </button>
          <div class="ml-4 border-l border-dm-border-light pl-2">
            <button
              type="button"
              data-testid="remarks-template-catalog"
              class="catalog-tree-item"
              :class="subTab === 'remarks' ? 'catalog-tree-item-active' : ''"
              @click="setSubTab('remarks')"
            >
              <span class="min-w-0 flex-1 truncate">{{ t('quotation.pages.remarksTemplates.menu') }}</span>
              <span v-if="remarksTemplateCount !== null">{{ remarksTemplateCount }}</span>
            </button>
          </div>
        </div>

      </aside>

      <section data-catalog-content class="min-w-0">
        <RemarksTemplateManager
          v-if="subTab === 'remarks'"
          @count="remarksTemplateCount = $event"
        />
        <PublicAttachmentManager v-if="subTab === 'attachments'" :is-admin="canManagePublicAttachments" />
        <div v-if="subTab !== 'attachments' && subTab !== 'remarks'" class="flex flex-col gap-3 border-b border-dm-border-light px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div class="min-w-0">
            <h3 class="text-base font-bold text-dm-text">{{ t(`quotation.pages.catalog.${subTab}Title`) }}</h3>
            <p class="mt-0.5 text-sm text-dm-text-tertiary">{{ t(`quotation.pages.catalog.${subTab}Subtitle`) }}</p>
          </div>
          <div class="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
            <label class="relative block min-w-0 sm:w-48">
              <Search class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-dm-text-tertiary" />
              <input data-catalog-search v-model="searchQuery" type="search" :aria-label="t('quotation.pages.catalog.search')" :placeholder="t(`quotation.pages.catalog.${subTab}Search`)" class="h-9 w-full rounded-lg border border-dm-border bg-white pl-9 pr-3 text-sm text-dm-text outline-none focus:border-dm-primary" />
            </label>
            <button data-catalog-add type="button" class="dm-btn-primary h-9 shrink-0 cursor-pointer px-4 text-sm font-semibold" @click="isFormOpen = true">
              <Plus class="h-4 w-4" />{{ t(`quotation.pages.catalog.${subTab}Add`) }}
            </button>
          </div>
        </div>

        <div
          v-if="pendingDelete"
          class="flex flex-wrap items-center justify-between gap-3 border-b border-rose-100 bg-rose-50 px-4 py-3 text-sm"
        >
          <p class="font-medium text-rose-700">
            <template v-if="pendingDelete.kind === 'product'">
              {{
                t('quotation.pages.catalog.confirmDeleteProduct', {
                  name: pendingDelete.name,
                })
              }}
            </template>
            <template v-else-if="pendingDelete.kind === 'service'">
              {{
                t('quotation.pages.catalog.confirmDeleteService', {
                  name: pendingDelete.name,
                })
              }}
            </template>
            <template v-else>
              {{
                t('quotation.pages.catalog.confirmDeleteDiscount', {
                  name: pendingDelete.name,
                })
              }}
            </template>
          </p>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="cursor-pointer rounded-md border border-dm-border bg-white px-3 py-1.5 font-semibold text-dm-text hover:bg-slate-50"
              @click="cancelPendingDelete"
            >
              {{ t('quotation.common.cancel') }}
            </button>
            <button
              type="button"
              class="cursor-pointer rounded-md bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-700"
              @click="confirmPendingDelete"
            >
              {{ t('quotation.pages.catalog.confirmDeleteAction') }}
            </button>
          </div>
        </div>
        <div v-if="subTab !== 'attachments' && subTab !== 'remarks'" class="overflow-x-auto text-sm">
          <table v-if="subTab === 'products'" class="w-full text-left">
            <thead>
              <tr class="border-b border-dm-border-light bg-[#fafafa] text-xs font-bold uppercase text-dm-text-tertiary">
                <th class="px-4 py-2.5">{{ t('quotation.pages.catalog.tableProductName') }}</th>
                <th class="px-4 py-2.5">{{ t('quotation.pages.catalog.tableCategory') }}</th>
                <th class="px-4 py-2.5 text-right">{{ t('quotation.pages.catalog.tableListPrice') }}</th>
                <th class="px-4 py-2.5 text-center">{{ t('quotation.pages.catalog.tableActions') }}</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-50">
              <tr
                v-for="p in filteredProducts"
                :key="p.id"
                class="hover:bg-[#fafafa]/40"
                :class="
                  pendingDelete?.kind === 'product' && pendingDelete.id === p.id
                    ? 'bg-rose-50/70'
                    : ''
                "
              >
                <td class="px-4 py-3">
                  <div>
                    <p class="font-semibold text-dm-text">{{ p.name }}</p>
                    <p class="mt-0.5 max-w-xs truncate text-xs text-dm-text-tertiary">{{ p.description?.trim() ? p.description : t('quotation.pages.catalog.noDescription') }}</p>
                  </div>
                </td>
                <td class="px-4 py-3 text-dm-text-tertiary">{{ p.category }}</td>
                <td class="px-4 py-3 text-right font-mono font-bold text-dm-text">{{ formatCatalogItemPrice(catalogPriceForCurrency(p, toCatalogCurrency(p.currency)) ?? p.listPrice, p.pricingNote, p.currency || 'USD') }}
                  <div v-for="(price, code) in extraPrices(p)" :key="code" class="text-xs font-normal text-dm-text-tertiary">{{ formatCatalogItemPrice(price ?? 0, undefined, code) }}</div>
                  <div v-if="conflictingPrice(p)" class="text-xs font-normal text-amber-600">{{ t('quotation.pages.catalog.legacyPriceConflict') }}</div>
                </td>
                <td class="px-4 py-3 text-center">
                  <button
                    type="button"
                    class="cursor-pointer rounded-sm p-1 text-dm-text-tertiary hover:bg-red-50 hover:text-red-500"
                    :aria-label="t('quotation.pages.catalog.editProduct', { name: p.name })"
                    :title="t('quotation.pages.catalog.editProduct', { name: p.name })"
                    @click.stop="openProductEditor(p)"
                  >
                    <Pencil class="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    class="cursor-pointer rounded-sm p-1 text-dm-text-tertiary hover:bg-red-50 hover:text-red-500"
                    :aria-label="t('quotation.pages.catalog.deleteProduct', { name: p.name })"
                    :title="t('quotation.pages.catalog.deleteProduct', { name: p.name })"
                    @click.stop="requestDeleteProduct(p)"
                  >
                    <Trash2 class="h-4 w-4" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>

          <table v-else-if="subTab === 'services'" class="w-full text-left">
            <thead>
              <tr class="border-b border-dm-border-light bg-[#fafafa] text-xs font-bold uppercase text-dm-text-tertiary">
                <th class="px-4 py-2.5">{{ t('quotation.pages.catalog.tableServiceName') }}</th>
                <th class="px-4 py-2.5 text-right">{{ t('quotation.pages.catalog.tableRefPrice') }}</th>
                <th class="px-4 py-2.5 text-center">{{ t('quotation.pages.catalog.tableActions') }}</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-50">
              <tr
                v-for="s in filteredServices"
                :key="s.id"
                class="hover:bg-[#fafafa]/40"
                :class="
                  pendingDelete?.kind === 'service' && pendingDelete.id === s.id
                    ? 'bg-rose-50/70'
                    : ''
                "
              >
                <td class="px-4 py-3">
                  <div>
                    <p class="font-semibold text-dm-text">{{ s.name }}</p>
                    <p class="mt-0.5 max-w-xs truncate text-xs text-dm-text-tertiary">{{ s.description?.trim() ? s.description : t('quotation.pages.catalog.noServiceDetails') }}</p>
                  </div>
                </td>
                <td class="px-4 py-3 text-right font-mono font-bold text-dm-text">{{ formatCatalogItemPrice(catalogPriceForCurrency(s, toCatalogCurrency(s.currency)) ?? s.listPrice, s.pricingNote, s.currency || 'USD') }}
                  <div v-for="(price, code) in extraPrices(s)" :key="code" class="text-xs font-normal text-dm-text-tertiary">{{ formatCatalogItemPrice(price ?? 0, undefined, code) }}</div>
                  <div v-if="conflictingPrice(s)" class="text-xs font-normal text-amber-600">{{ t('quotation.pages.catalog.legacyPriceConflict') }}</div>
                </td>
                <td class="px-4 py-3 text-center">
                  <button
                    type="button"
                    class="cursor-pointer rounded-sm p-1 text-dm-text-tertiary hover:bg-red-50 hover:text-red-500"
                    :aria-label="t('quotation.pages.catalog.editService', { name: s.name })"
                    :title="t('quotation.pages.catalog.editService', { name: s.name })"
                    @click.stop="openServiceEditor(s)"
                  >
                    <Pencil class="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    class="cursor-pointer rounded-sm p-1 text-dm-text-tertiary hover:bg-red-50 hover:text-red-500"
                    :aria-label="t('quotation.pages.catalog.deleteService', { name: s.name })"
                    :title="t('quotation.pages.catalog.deleteService', { name: s.name })"
                    @click.stop="requestDeleteService(s)"
                  >
                    <Trash2 class="h-4 w-4" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>

          <table v-else class="w-full text-left">
            <thead>
              <tr class="border-b border-dm-border-light bg-[#fafafa] text-xs font-bold uppercase text-dm-text-tertiary">
                <th class="px-4 py-2.5">{{ t('quotation.pages.catalog.tableDiscountId') }}</th>
                <th class="px-4 py-2.5">{{ t('quotation.pages.catalog.tableDiscountLabel') }}</th>
                <th class="px-4 py-2.5 text-right">{{ t('quotation.pages.catalog.tableDiscountPercent') }}</th>
                <th class="px-4 py-2.5 text-center">{{ t('quotation.pages.catalog.tableActions') }}</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-50">
              <tr
                v-for="d in filteredDiscounts"
                :key="d.id"
                class="hover:bg-[#fafafa]/40"
                :class="
                  pendingDelete?.kind === 'discount' && pendingDelete.id === d.id
                    ? 'bg-rose-50/70'
                    : ''
                "
              >
                <td class="px-4 py-3 font-mono text-dm-text-tertiary">{{ d.id }}</td>
                <td class="px-4 py-3 font-semibold text-dm-text">{{ d.name }}</td>
                <td class="px-4 py-3 text-right font-mono font-bold text-emerald-600">{{ d.percent }}%</td>
                <td class="px-4 py-3 text-center">
                  <span v-if="d.percent === 0" class="select-none text-xs font-bold text-slate-300">{{ t('quotation.pages.catalog.systemLocked') }}</span>
                  <button
                    v-else
                    type="button"
                    class="cursor-pointer rounded-sm p-1 text-dm-text-tertiary hover:bg-red-50 hover:text-red-500"
                    :aria-label="t('quotation.pages.catalog.deleteDiscount', { name: d.name })"
                    :title="t('quotation.pages.catalog.deleteDiscount', { name: d.name })"
                    @click.stop="requestDeleteDiscount(d)"
                  >
                    <Trash2 class="h-4 w-4" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="(subTab === 'products' && !filteredProducts.length) || (subTab === 'services' && !filteredServices.length) || (subTab === 'discounts' && !filteredDiscounts.length)" class="flex h-52 items-center justify-center text-sm text-dm-text-tertiary">
            {{ searchQuery ? t('quotation.pages.catalog.noSearchResults') : t(`quotation.pages.catalog.${subTab}Empty`) }}
          </div>
        </div>
      </section>
    </div>

    <div v-if="isFormOpen" data-catalog-form-modal class="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 p-4" @click.self="closeForm">
      <div class="w-full max-w-md max-h-[90vh] overflow-y-auto rounded-lg bg-white shadow-xl">
        <div class="flex items-center justify-between border-b border-dm-border-light px-5 py-4">
          <h3 class="text-sm font-bold text-dm-text">{{ formTitle }}</h3>
          <button type="button" class="rounded-md p-1 text-dm-text-tertiary hover:bg-slate-100 hover:text-dm-text" :aria-label="t('quotation.common.close')" @click="closeForm"><X class="h-4 w-4" /></button>
        </div>
        <form v-if="subTab === 'products'" class="space-y-4 p-5 text-sm" @submit="handleCreateProduct">
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.productName') }} *</span><input v-model="pName" required :placeholder="t('quotation.pages.catalog.productNamePlaceholder')" class="catalog-input" /></label>
          <div class="grid grid-cols-[120px_1fr] gap-3">
            <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.priceCurrency') }} *</span><FormSelect v-model="pCurrency" :options="currencyOptions.filter(option => !(option.value in pPrices))" /></label>
            <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.productPrice') }} *</span><input v-model.number="pPrice" type="number" min="0.01" step="0.01" required class="catalog-input font-mono" /></label>
          </div>
          <div class="space-y-2">
            <p v-if="editingProduct && conflictingPrice(editingProduct)" class="text-xs text-amber-600" role="status">{{ t('quotation.pages.catalog.legacyPriceConflict') }}</p>
            <div class="flex items-center justify-between">
              <span class="font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.otherCurrencyPrices') }}</span>
              <button type="button" :disabled="!availableCurrencies(pCurrency, pPrices).length" class="text-dm-primary disabled:opacity-50" @click="addCurrency(pCurrency, pPrices)">{{ t('quotation.pages.catalog.addCurrency') }}</button>
            </div>
            <div v-for="code in catalogCurrencies.filter(code => code in pPrices)" :key="code" class="grid grid-cols-[110px_1fr_auto] items-center gap-2">
              <FormSelect :model-value="code" :options="availableCurrencies(pCurrency, pPrices, code)" @update:model-value="changeExtraCurrency(pPrices, code, $event as CatalogCurrency)" />
              <input v-model.number="pPrices[code]" type="number" min="0.01" step="0.01" required class="catalog-input font-mono" :aria-label="code" />
              <button type="button" class="text-dm-text-tertiary" :aria-label="t('quotation.pages.catalog.removeCurrency', { currency: code })" @click="delete pPrices[code]"><Trash2 class="h-4 w-4" /></button>
            </div>
          </div>
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.productCategory') }}</span><FormSelect v-model="pCategory" :options="categoryOptions" /></label>
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.productDesc') }}</span><textarea v-model="pDesc" rows="3" :placeholder="t('quotation.pages.catalog.productDescPlaceholder')" class="catalog-input h-auto resize-y" /></label>
          <button type="submit" class="catalog-save-button">{{ t('quotation.actions.saveSoftware') }}</button>
        </form>
        <form v-else-if="subTab === 'services'" class="space-y-4 p-5 text-sm" @submit="handleCreateService">
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.serviceName') }} *</span><input v-model="sName" required :placeholder="t('quotation.pages.catalog.serviceNamePlaceholder')" class="catalog-input" /></label>
          <div class="grid grid-cols-[120px_1fr] gap-3">
            <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.priceCurrency') }} *</span><FormSelect v-model="sCurrency" :options="currencyOptions.filter(option => !(option.value in sPrices))" /></label>
            <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.servicePrice') }} *</span><input v-model.number="sPrice" type="number" min="0.01" step="0.01" required class="catalog-input font-mono" /></label>
          </div>
          <div class="space-y-2">
            <p v-if="editingService && conflictingPrice(editingService)" class="text-xs text-amber-600" role="status">{{ t('quotation.pages.catalog.legacyPriceConflict') }}</p>
            <div class="flex items-center justify-between">
              <span class="font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.otherCurrencyPrices') }}</span>
              <button type="button" :disabled="!availableCurrencies(sCurrency, sPrices).length" class="text-dm-primary disabled:opacity-50" @click="addCurrency(sCurrency, sPrices)">{{ t('quotation.pages.catalog.addCurrency') }}</button>
            </div>
            <div v-for="code in catalogCurrencies.filter(code => code in sPrices)" :key="code" class="grid grid-cols-[110px_1fr_auto] items-center gap-2">
              <FormSelect :model-value="code" :options="availableCurrencies(sCurrency, sPrices, code)" @update:model-value="changeExtraCurrency(sPrices, code, $event as CatalogCurrency)" />
              <input v-model.number="sPrices[code]" type="number" min="0.01" step="0.01" required class="catalog-input font-mono" :aria-label="code" />
              <button type="button" class="text-dm-text-tertiary" :aria-label="t('quotation.pages.catalog.removeCurrency', { currency: code })" @click="delete sPrices[code]"><Trash2 class="h-4 w-4" /></button>
            </div>
          </div>
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.serviceDesc') }}</span><textarea v-model="sDesc" rows="3" :placeholder="t('quotation.pages.catalog.serviceDescPlaceholder')" class="catalog-input h-auto resize-y" /></label>
          <button type="submit" class="catalog-save-button">{{ t('quotation.actions.saveService') }}</button>
        </form>
        <form v-else class="space-y-4 p-5 text-sm" @submit="handleCreateDiscount">
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.discountName') }} *</span><input v-model="dName" required :placeholder="t('quotation.pages.catalog.discountNamePlaceholder')" class="catalog-input" /></label>
          <label class="block"><span class="mb-1 block font-semibold text-dm-text-tertiary">{{ t('quotation.pages.catalog.discountPercent') }} *</span><input v-model.number="dPercent" type="number" min="0" max="100" required class="catalog-input font-mono" /><span class="mt-1 block text-xs text-dm-text-tertiary">{{ t('quotation.pages.catalog.discountHint') }}</span></label>
          <button type="submit" class="catalog-save-button">{{ t('quotation.actions.saveDiscount') }}</button>
        </form>
      </div>
    </div>
  </div>
</template>

<style scoped>
.catalog-tree-item { @apply flex h-8 w-full cursor-pointer items-center gap-2 rounded-md px-3 text-left text-sm text-dm-text-secondary transition-colors hover:bg-slate-50 hover:text-dm-text focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500; }
.catalog-tree-item-active { @apply bg-blue-50 font-medium text-dm-primary hover:bg-blue-50 hover:text-dm-primary; box-shadow: inset 2px 0 0 #1677ff; }
.catalog-input { @apply h-9 w-full rounded-lg border border-dm-border bg-white px-3 text-sm text-dm-text outline-none focus:border-dm-primary; }
.catalog-save-button {
  @apply h-9 w-full cursor-pointer rounded-lg font-semibold text-white;
  background-color: var(--dm-primary);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.12);
}
.catalog-save-button:hover { background-color: var(--dm-primary-hover); }
</style>
