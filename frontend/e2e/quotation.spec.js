import { test, expect } from '@playwright/test'

async function login(page) {
  await page.goto('/login')
  await page.getByLabel('Username').fill(process.env.TEST_USERNAME || 'admin')
  await page
    .getByLabel('Password *')
    .fill(process.env.TEST_PASSWORD || 'adminpassword')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10000 })
}

test.describe('Quotation desktop experience', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
  })

  const pages = [
    ['/quotation/dashboard', 'Quote Breakdown'],
    ['/quotation/list', 'Quotes'],
    ['/quotation/create', 'New Quote'],
    ['/quotation/catalog', 'Catalog']
  ]

  for (const [path, heading] of pages) {
    test(`${heading} renders without desktop overflow`, async ({ page }) => {
      await page.goto(path)
      await expect(page.getByText(heading, { exact: true }).first()).toBeVisible()

      const layout = await page.evaluate(() => {
        const root = document.documentElement
        const intentionallyClipped = (element) =>
          element.classList.contains('sr-only') ||
          element.classList.contains('truncate') ||
          [...element.classList].some((name) => name.startsWith('line-clamp-'))
        const clippedControls = [
          ...document.querySelectorAll('button, h1, h2, h3, h4, label, th')
        ]
          .filter((element) => {
            const rect = element.getBoundingClientRect()
            if (intentionallyClipped(element)) return false
            return (
              rect.width > 0 &&
              rect.height > 0 &&
              (element.scrollWidth > element.clientWidth + 1 ||
                element.scrollHeight > element.clientHeight + 1)
            )
          })
          .map((element) => (element.textContent || '').trim())
          .filter(Boolean)

        return {
          pageOverflow: root.scrollWidth > root.clientWidth + 1,
          clippedControls
        }
      })

      expect(layout.pageOverflow).toBe(false)
      expect(layout.clippedControls).toEqual([])
    })
  }

  test('sidebar links expose the managed quote workflow', async ({ page }) => {
    await page.route('**/api/v1/quotation/documents?source=feishu', async (route) => {
      await route.fulfill({ json: [] })
    })

    await page.goto('/quotation/dashboard')

    await expect(
      page.getByRole('link', { name: 'Overview', exact: true })
        .and(page.locator('a[href="/quotation/dashboard"]')),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Quotes' })).toBeVisible()
    await expect(page.getByRole('link', { name: 'New Quote' })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Catalog' })).toBeVisible()

    await page.getByRole('link', { name: 'Quotes' }).click()
    await expect(page.getByLabel('Quote filters')).toBeVisible()
    await expect(
      page.getByRole('button', { name: 'Sync from Feishu' }),
    ).toHaveCount(0)
  })

  test('enters Operations Desk without a sign-in error', async ({ page }) => {
    const signInError = 'Couldn’t sign in automatically'
    await page.goto('/dashboard')
    await page.evaluate((error) => {
      window.__quotationSignInErrorSeen = false
      const observer = new MutationObserver(() => {
        if (document.body.innerText.includes(error)) {
          window.__quotationSignInErrorSeen = true
        }
      })
      observer.observe(document.body, { childList: true, subtree: true })
    }, signInError)
    await page.getByRole('button', { name: 'Workspace', exact: true }).click()
    await page
      .getByRole('link', { name: 'Operations Desk', exact: true })
      .click()

    await expect(page).toHaveURL(/\/quotation\/dashboard/)
    await expect(page).toHaveTitle('DevMind')
    await expect(
      page.getByRole('link', { name: 'Operations Desk', exact: true })
    ).toBeVisible()
    await expect(page.getByText('Quote Breakdown', { exact: true })).toBeVisible()
    await expect(page.getByText(signInError, { exact: true })).toHaveCount(0)
    expect(await page.evaluate(() => window.__quotationSignInErrorSeen)).toBe(
      false
    )

    await page
      .getByRole('button', { name: 'Operations Desk', exact: true })
      .click()
    await page.getByRole('link', { name: 'Workspace', exact: true }).click()
    await expect(page).toHaveURL(/\/dashboard$/)
    await expect(page).toHaveTitle('DevMind')
  })

  test('404 pages keep the DevMind title', async ({ page }) => {
    await page.goto('/quotation-not-a-route')

    await expect(page.getByRole('heading', { name: '404' })).toBeVisible()
    await expect(page).toHaveTitle('DevMind')
  })
})
