import type {
  ItemType,
  LineItemCurrency,
  Product,
  Quotation,
  QuotationLineItem,
  Service,
} from '../types'

export interface DescriptionHistoryOption {
  value: string
  label?: string
  key: string
  meta?: {
    itemId?: string
    itemName?: string
    listPrice?: number
    listPriceRaw?: string
    priceKey?: string
    personalPrice?: boolean
    prices?: Partial<Record<LineItemCurrency, number>>
    currency?: Quotation['currency']
    source: 'catalog' | 'quote'
  }
}

export function catalogPriceForCurrency(
  item: Pick<Product | Service, 'listPrice' | 'currency' | 'prices'>,
  currency: LineItemCurrency,
): number | undefined {
  const prices = item.prices as Record<string, number> | undefined
  const value = prices?.[currency] ?? prices?.[currency.toLowerCase()]
  if (value !== undefined) return Number(value)
  if ((item.currency || 'USD') === currency) return Number(item.listPrice)
  return undefined
}

export interface LineItemDescriptionHistory {
  type: ItemType
  description: string
  listPrice: number
  listPriceRaw?: string
  currency: Quotation['currency']
}

export interface DescriptionPricePreference {
  category: 'Software' | 'Others'
  currency: Quotation['currency']
  candidate_key: string
  candidate_label?: string
  entered_price: string
}

export function descriptionPriceKey(text: string, itemId?: string): string {
  if (itemId) return `catalog:${itemId}`
  const normalized = normalize(stripDescriptionLabel(text))
  return normalized ? `history:${normalized}` : ''
}

export function formatEnteredPrice(raw: string): string {
  const [whole, fraction] = raw.split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return fraction === undefined ? grouped : `${grouped}.${fraction}`
}

export function personalDescriptionPrice(
  entries: DescriptionPricePreference[], type: ItemType,
  currency: Quotation['currency'], key: string,
): string | undefined {
  return entries.find(entry => entry.category === (type === 'Software' ? 'Software' : 'Others')
    && entry.currency === currency && entry.candidate_key === key)?.entered_price
}


const DESCRIPTION_LABEL_PATTERN = /^\s*(?:license\s+type|description)\s*[:：]\s*/i

const VM_PRICING_SUFFIX =
  /\s+VM Quantity:\s*(?:[<>]=?\s*)?\d+(?:\s*[-–]\s*\d+)?\.\s*Cost:\s*(?:[\d,]+(?:\.\d+)?|Contact Sales)\.?\s*$/i

/**
 * Remove a trailing VM quantity and cost suffix from a selected description.
 * Dropdown labels keep that suffix so tiers stay distinguishable.
 */
export function stripDescriptionVmSuffix(value: string): string {
  return value.replace(VM_PRICING_SUFFIX, '')
}

/**
 * Drop a leading price-list label such as "License Type:".
 * The rest of the text is kept exactly as written.
 */
export function stripDescriptionLabel(value: string): string {
  const stripped = value.replace(DESCRIPTION_LABEL_PATTERN, '')
  return stripped.trim() ? stripped : value
}

export { normalize as descriptionHistoryKey }

function normalize(value: string): string {
  return value.trim().toLowerCase()
}

// Empty input stays empty in storage. Never infer intent from translated copy.
export function catalogDescriptionInput(value: string): string {
  return value.trim() ? value : ''
}

function descriptionText(item: {
  description?: string
  name?: string
}): string {
  return stripDescriptionLabel(item.description?.trim() || item.name?.trim() || '')
}

function isSoftwareType(type: ItemType): boolean {
  return type === 'Software'
}

/**
 * Build selectable description history for a line-item category.
 * Prefers Catalog entries, then past quotation line descriptions.
 */
export function buildDescriptionHistoryOptions(
  itemType: ItemType,
  products: Product[],
  services: Service[],
  quotations: Array<Pick<Quotation, 'items' | 'createdAt' | 'currency'>>,
  currency: Quotation['currency'] = 'USD',
  lineItemHistory: LineItemDescriptionHistory[] = [],
  hidden: ReadonlySet<string> = new Set(),
  preferences: DescriptionPricePreference[] = [],
): DescriptionHistoryOption[] {
  const options: DescriptionHistoryOption[] = []
  const seen = new Set<string>()
  const seenIdentities = new Set<string>()

  const pushOption = (
    text: string,
    meta: DescriptionHistoryOption['meta'],
    label?: string,
  ) => {
    const trimmed = stripDescriptionLabel(text.trim())
    const key = normalize(trimmed)
    if (!key || hidden.has(key)) return
    const identity = meta?.priceKey || descriptionPriceKey(trimmed, meta?.itemId)
    if (seenIdentities.has(identity)) return
    if (!(meta?.source === 'catalog' && meta.itemId) && seen.has(key)) return
    seenIdentities.add(identity)
    seen.add(key)
    const priceKey = meta?.priceKey || descriptionPriceKey(trimmed, meta?.itemId)
    const personal = personalDescriptionPrice(preferences, itemType, currency, priceKey)
    const raw = personal ?? meta?.listPriceRaw ?? (
      meta?.listPrice !== undefined ? String(meta.listPrice) : undefined
    )
    options.push({
      value: trimmed,
      label: raw !== undefined && Number(raw) > 0
        ? `${currency} ${formatEnteredPrice(raw)}` : label,
      key: `${meta?.source || 'catalog'}:${priceKey}`,
      meta: meta ? {
        ...meta, priceKey, listPriceRaw: raw,
        listPrice: raw !== undefined ? Number(raw) : meta.listPrice,
        personalPrice: personal !== undefined,
      } : undefined,
    })
  }

  if (isSoftwareType(itemType)) {
    products.forEach((product) => {
      const text = descriptionText(product)
      if (!text) return
      const itemCurrency = (currency || product.currency || 'USD') as LineItemCurrency
      const listPrice = catalogPriceForCurrency(product, itemCurrency)
      pushOption(text, {
        itemId: product.id,
        itemName: product.name,
        listPrice,
        prices: product.prices,
        currency: itemCurrency,
        source: 'catalog',
      }, listPrice
        ? `${itemCurrency} ${listPrice.toLocaleString('en-US')}`
        : product.pricingNote)
    })
  } else {
    services.forEach((service) => {
      const text = descriptionText(service)
      if (!text) return
      const itemCurrency = (currency || service.currency || 'USD') as LineItemCurrency
      const listPrice = catalogPriceForCurrency(service, itemCurrency)
      pushOption(text, {
        itemId: service.id,
        itemName: service.name,
        listPrice,
        prices: service.prices,
        currency: itemCurrency,
        source: 'catalog',
      }, listPrice
        ? `${itemCurrency} ${listPrice.toLocaleString('en-US')}`
        : service.pricingNote)
    })
  }

  lineItemHistory
    .filter((item) =>
      item.currency === currency
      && (isSoftwareType(itemType)
        ? item.type === 'Software'
        : item.type !== 'Software'),
    )
    .forEach((item) => {
      pushOption(
        item.description,
        {
          listPrice: item.listPrice,
          listPriceRaw: item.listPriceRaw,
          currency: item.currency,
          source: 'quote',
        },
        item.listPrice
          ? `${item.currency} ${item.listPrice.toLocaleString('en-US')}`
          : undefined,
      )
    })

  const quoteItems = quotations
    .slice()
    .sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || ''))
    .flatMap((quote) =>
      (quote.items || []).map((item) => ({
        item,
        currency: quote.currency,
      })),
    )
    .filter(({ item, currency: quoteCurrency }) =>
      quoteCurrency === currency && (
      isSoftwareType(itemType)
        ? item.type === 'Software'
        : item.type !== 'Software'
      ),
    )

  quoteItems.forEach(({ item, currency: quoteCurrency }) => {
    let text = descriptionText(item)
    if (!text) return
    const full = item.priceCandidateKey?.startsWith('history:')
      ? item.priceCandidateKey.slice(8) : ''
    const base = stripDescriptionVmSuffix(full)
    if (full && base !== full && normalize(text) === base) {
      text += full.slice(base.length)
    }
    pushOption(
      text,
      {
        listPrice: item.listPrice,
        listPriceRaw: item.inputDecimals?.list_price,
        priceKey: item.priceCandidateKey,
        itemId: item.itemId || undefined,
        currency: quoteCurrency,
        source: 'quote',
      },
      item.listPrice
        ? `${quoteCurrency} ${item.listPrice.toLocaleString('en-US')}`
        : undefined,
    )
  })

  // A private history candidate can outlive the paginated imported history.
  preferences.forEach((entry) => {
    if (entry.category !== (isSoftwareType(itemType) ? 'Software' : 'Others')
        || entry.currency !== currency || !entry.candidate_key.startsWith('history:')) return
    pushOption(entry.candidate_label || entry.candidate_key.slice(8), {
      listPrice: Number(entry.entered_price),
      listPriceRaw: entry.entered_price,
      priceKey: entry.candidate_key,
      currency,
      source: 'quote',
    })
  })
  return options
}

function buildAutoCode(prefix: string): string {
  return `${prefix}-${Date.now().toString(36).toUpperCase().slice(-7)}`
}

/**
 * Persist new line-item descriptions into Catalog by category.
 * Software -> products, Others -> services. Existing texts are skipped.
 */
export function upsertDescriptionsToCatalog(
  items: QuotationLineItem[],
  products: Product[],
  services: Service[],
  productLineLabel = 'HyperBDR',
  currency: Quotation['currency'] = 'USD',
): { products: Product[]; services: Service[]; added: number } {
  const nextProducts = [...products]
  const nextServices = [...services]
  let added = 0
  const category = productLineLabel.trim() || 'HyperBDR'

  const productKeys = new Set(
    nextProducts
      .map((item) => normalize(descriptionText(item)))
      .filter(Boolean),
  )
  const serviceKeys = new Set(
    nextServices
      .map((item) => normalize(descriptionText(item)))
      .filter(Boolean),
  )

  items.forEach((item, index) => {
    const text = descriptionText(item)
    if (!text) return
    const key = normalize(text)

    if (item.type === 'Software') {
      if (productKeys.has(key)) return
      productKeys.add(key)
      nextProducts.push({
        id: `prod-auto-${Date.now()}-${index}`,
        name: text.slice(0, 120),
        code: buildAutoCode('SW'),
        listPrice: Number(item.listPrice) || 0,
        currency,
        prices: { [currency as LineItemCurrency]: Number(item.listPrice) || 0 },
        category,
        description: text,
      })
      added += 1
      return
    }

    if (serviceKeys.has(key)) return
    serviceKeys.add(key)
    nextServices.push({
      id: `serv-auto-${Date.now()}-${index}`,
      name: text.slice(0, 120),
      code: buildAutoCode('OT'),
      listPrice: Number(item.listPrice) || 0,
      currency,
      prices: { [currency as LineItemCurrency]: Number(item.listPrice) || 0 },
      unit: 'item',
      description: text,
    })
    added += 1
  })

  return {
    products: nextProducts,
    services: nextServices,
    added,
  }
}
