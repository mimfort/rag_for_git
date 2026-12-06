import { expect, test } from '@playwright/test'

const repositories = [
  { repo: 'team/core', projects: ['APP'], clone_available: true, sources: ['reviews'], task_count: 70, run_count: 22 },
  { repo: 'team/mobile', projects: ['MOB'], clone_available: true, sources: ['reviews'], task_count: 1, run_count: 3 },
]
const items = Array.from({ length: 70 }, (_, i) => ({
  key: 'APP-' + (i + 1), aliases: [], project: 'APP', repos: ['team/core'], title: 'Проверить сборку ' + (i + 1),
  status: 'done', url: null,
}))
test('При добавлении страницы список и позиция чтения сохраняются до и после ответа', async ({ page }) => {
  let resume = () => {}
  const delayed = new Promise<void>(resolve => { resume = resolve })
  await page.route('**/api/tasks/repositories', route => route.fulfill({ json: { repositories } }))
  await page.route('**/api/tasks?**', async route => {
    const params = new URL(route.request().url()).searchParams
    const limit = Number(params.get('limit') ?? 30)
    const offset = Number(params.get('offset') ?? 0)
    if (offset > 0 || limit > 30) await delayed
    await route.fulfill({ json: { tasks: items.slice(offset, offset + limit), offset, limit, total: items.length, has_more: offset + limit < items.length } })
  })
  await page.goto('/')
  const more = page.getByRole('button', { name: /Показать ещё/ })
  await more.scrollIntoViewIfNeeded()
  const y = await page.evaluate(() => window.scrollY)
  expect(y).toBeGreaterThan(300)
  await more.click()
  await expect(page.locator('.work-row')).toHaveCount(30)
  expect(await page.evaluate(() => window.scrollY)).toBeCloseTo(y, -1)
  resume()
  await expect(page.locator('.work-row')).toHaveCount(60)
  expect(await page.evaluate(() => window.scrollY)).toBeCloseTo(y, -1)
})

test('Выбор второго репозитория запрашивает его задачи и сохраняется в ссылке', async ({ page }) => {
  await page.route('**/api/tasks/repositories', route => route.fulfill({ json: { repositories } }))
  await page.route('**/api/tasks?**', route => {
    const repo = new URL(route.request().url()).searchParams.get('repo')
    const tasks = repo === 'team/mobile' ? [{ ...items[0], key: 'MOB-1', project: 'MOB', repos: [repo], title: 'Мобильный поиск' }] : items.slice(0, 30)
    return route.fulfill({ json: { tasks, offset: 0, limit: 30, total: tasks.length, has_more: false } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /team\/mobile/ }).click()
  await expect(page).toHaveURL(/repo=team%2Fmobile/)
  await expect(page.locator('.work-row')).toHaveCount(1)
  await expect(page.locator('.work-row')).toHaveAttribute('href', /repo=team%2Fmobile/)
  await page.reload()
  await expect(page.locator('.work-row')).toContainText('Мобильный поиск')
})

test('Фильтр брифов находит файл без карточки и ведёт в его репозиторий', async ({ page }) => {
  const orphan = { ...items[0], key: 'MOB-17', project: 'MOB', repos: ['team/mobile'], origin: 'brief',
    title: 'Бриф MOB-17', status: null, has_brief: true }
  await page.route('**/api/tasks/repositories', route => route.fulfill({ json: { repositories } }))
  await page.route('**/api/tasks?**', route => {
    const filtered = new URL(route.request().url()).searchParams.get('with_brief') === 'true'
    const tasks = filtered ? [orphan] : items
    return route.fulfill({ json: { tasks, offset: 0, limit: 30, total: tasks.length, has_more: false } })
  })
  await page.route('**/api/tasks/MOB-17?**', route => route.fulfill({ json: {
    task: { ...orphan, description: '' }, repos: orphan.repos, repo: 'team/mobile', brief: {
      status: 'available', archived_at: 'e'.repeat(40), text: '# MOB-17\n\n## Task\nПроверить публикацию.',
      revision: null, version: 'v1', path: 'docs/superpowers/briefs/MOB-17.md', citations: [], reason: null,
    },
  } }))
  await page.goto('/')
  const toggle = page.getByRole('button', { name: 'С брифом' })
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.work-row')).toHaveCount(1)
  await page.locator('.work-row').click()
  await expect(page).toHaveURL(/MOB-17.*repo=team%2Fmobile/)
  await expect(page.getByText('Из сохранённого брифа')).toBeVisible()
  await expect(page.getByText('Проверить публикацию.', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Постановка' }).click()
  await expect(page.getByText('Карточки нет в локальном индексе доски')).toBeVisible()
})
