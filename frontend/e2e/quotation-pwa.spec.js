import { expect, test } from '@playwright/test'

test('Quote Desk opens after standalone sign-in', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'standalone', { value: true })
    localStorage.setItem('userLanguage', 'en')
  })
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path !== '/api/v1/auth/login') return route.fulfill({ json: [] })
    return route.fulfill({
      json: {
        access: 'test-token',
        user: { id: 1, username: 'sales', is_staff: true, is_superuser: true }
      }
    })
  })

  await page.goto('/quotation/dashboard')
  const manifest = page.locator('link[rel="manifest"]')
  await expect(page).toHaveURL(/login\?app=quote-desk/)
  await expect(manifest).toHaveCount(0)
  await page.getByLabel('Username').fill('sales')
  await page.getByLabel('Password *').fill('test')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/quotation\/dashboard$/)
  await expect(page).toHaveTitle('Quote Desk')
  await expect(manifest).toHaveAttribute('href', '/quote-desk.webmanifest')
  await expect(page.getByRole('button', { name: 'S sales' })).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Operations Desk' })
  ).toHaveCount(0)
})

async function mockSales(page) {
  await page.addInitScript(() => {
    localStorage.setItem('userLanguage', 'en')
    localStorage.setItem('access_token', 'test-token')
  })
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    const user = {
      id: 1,
      username: 'sales',
      is_staff: true,
      is_superuser: true
    }
    return route.fulfill({
      json: path.startsWith('/api/v1/auth/user') ? user : []
    })
  })
}

test('browser keeps the switcher in fullscreen and on launch URLs', async ({
  page
}) => {
  await mockSales(page)
  await page.goto('/quotation/dashboard')
  const switcher = page.getByRole('button', { name: 'Operations Desk' })
  await expect(switcher).toBeVisible()
  // Headless Chrome on macOS denies native fullscreen requests.
  await page.evaluate(() => {
    if (!navigator.userAgent.includes('HeadlessChrome')) return
    const change = (element) => {
      Object.defineProperty(document, 'fullscreenElement', {
        configurable: true,
        value: element
      })
      document.dispatchEvent(new Event('fullscreenchange'))
    }
    document.documentElement.requestFullscreen = () =>
      change(document.documentElement)
    document.exitFullscreen = () => change(null)
  })
  await page.mouse.click(500, 30)
  await page.evaluate(() => document.documentElement.requestFullscreen())
  await expect(switcher).toBeVisible()
  await page.evaluate(() => document.exitFullscreen())
  await expect(switcher).toBeVisible()
  const manifest = await page.request.get('/quote-desk.webmanifest')
  await page.evaluate(() => sessionStorage.setItem('quoteDeskLaunch', '1'))
  await page.goto((await manifest.json()).start_url)
  await expect(switcher).toBeVisible()
  await expect(page).toHaveTitle('DevMind')
  await page.goto('/quotation/list')
  await expect(switcher).toBeVisible()
  await switcher.click()
  await expect(page.getByText('Workspace', { exact: true })).toBeVisible()
})

test('switcher tracks desktop app mode without reloading', async ({ page }) => {
  await mockSales(page)
  await page.addInitScript(() => {
    const match = window.matchMedia.bind(window)
    const queries = []
    window.matchMedia = (query) => {
      const result = match(query)
      if (query.includes('display-mode:')) queries.push(result)
      return result
    }
    window.setDisplay = (mode) => {
      for (const result of queries) {
        Object.defineProperty(result, 'matches', {
          configurable: true,
          value: result.media.includes('(display-mode: ' + mode + ')')
        })
      }
      for (const result of queries) {
        result.dispatchEvent(new Event('change'))
      }
    }
  })
  await page.goto('/quotation/dashboard')
  const switcher = page.getByRole('button', { name: 'Operations Desk' })
  await expect(switcher).toBeVisible()
  for (const mode of ['fullscreen', 'browser']) {
    await page.evaluate((value) => window.setDisplay(value), mode)
    await expect(switcher).toBeVisible()
  }
  for (const mode of ['standalone', 'window-controls-overlay', 'fullscreen']) {
    await page.evaluate((value) => window.setDisplay(value), mode)
    await expect(switcher).toHaveCount(0)
  }
  await page.evaluate(() => window.setDisplay('browser'))
  await expect(switcher).toBeVisible()
})

const launch = '/quotation/dashboard?source=pwa'
async function launchStandalone(page) {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'standalone', { value: true })
  })
  await page.goto(launch)
}

const releaseUrl = '/quote-desk-release.json'
const nextRelease = { entry: '/assets/js/index-next.js', version: '2.1.0' }

test('release check is scoped and the reminder waits 30 minutes', async ({
  page
}) => {
  await mockSales(page)
  await page.clock.install()
  const checks = []
  await page.route('**' + releaseUrl, async (route) => {
    checks.push(route.request().url())
    if (checks.length === 1) {
      const entry = await page
        .locator('script[type="module"][src]')
        .first()
        .getAttribute('src')
      return route.fulfill({ json: { entry, version: '1.0.0' } })
    }
    return route.fulfill({ json: nextRelease })
  })
  await page.goto('/quotation/list')
  await expect(
    page.getByRole('button', { name: 'Operations Desk' })
  ).toBeVisible()
  expect(checks).toHaveLength(0)
  await launchStandalone(page)
  await expect.poll(() => checks.length).toBe(1)
  const notice = page.getByText('Update available')
  await expect(notice).toHaveCount(0)
  await page.clock.fastForward(5 * 60_000)
  await expect(notice).toBeVisible()
  await page.getByText('Remind in 30 min').click()
  await page.clock.fastForward(29 * 60_000)
  await expect(notice).toHaveCount(0)
  await page.clock.fastForward(60_000)
  await expect(notice).toBeVisible()
  await page
    .locator('.update-card')
    .getByRole('button', { name: 'Close' })
    .click()
  await page.clock.fastForward(60 * 60_000)
  await page.evaluate(() =>
    document.dispatchEvent(new Event('visibilitychange'))
  )
  await expect(notice).toHaveCount(0)
  await page.goto('/quotation/list')
  await expect(page.getByRole('button', { name: 'S sales' })).toBeVisible()
  await expect(notice).toHaveCount(0)
})

test('resume, failed update, retry and reload', async ({ page }) => {
  await mockSales(page)
  let status = 503
  await page.route('**' + releaseUrl, (route) =>
    route.fulfill({ status, json: nextRelease })
  )
  const first = page.waitForResponse((r) => r.url().endsWith(releaseUrl))
  await launchStandalone(page)
  await first
  const now = page.getByText('Update now')
  await expect(now).toHaveCount(0)
  status = 200
  await page.evaluate(() =>
    document.dispatchEvent(new Event('visibilitychange'))
  )
  await expect(now).toBeVisible()
  status = 503
  await now.click()
  await expect(page.getByText(/Unable to check/)).toBeVisible()
  status = 200
  await Promise.all([
    page.waitForEvent('framenavigated', (f) => f === page.mainFrame()),
    now.click()
  ])
  await expect(page).toHaveURL(new RegExp('quotation/dashboard'))
})

test('an update cannot reload the quote editor', async ({ page }) => {
  await mockSales(page)
  await page.route('**' + releaseUrl, (route) =>
    route.fulfill({ json: nextRelease })
  )
  await launchStandalone(page)
  const now = page.getByText('Update now')
  await expect(now).toBeEnabled()
  await page.getByRole('link', { name: 'New Quote' }).click()
  await expect(now).toBeDisabled()
  await expect(page.getByText(/leave the editor/)).toBeVisible()
})
