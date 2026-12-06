import { expect, test, type Page } from '@playwright/test'

const repo = 'example/workspace'
const task = {
  key: 'id-1', aliases: ['PRI-81'], project: 'PRI', title: 'Проверить публикацию ревью',
  description: '', status: 'В работе', url: null, origin: 'brief',
}
const neighbour = { key: 'id-2', project: 'RON', label: 'RON-55', title: 'Сохранять отчёт ревью' }
const first = {
  repo, number: 42, title: 'Публикация отчёта', url: null, sources: ['graph', 'pr_title', 'pr_branch'],
  runs: [{ id: 8, status: 'ok', dry_run: true, findings_count: 0, created_at: '2026-03-16T12:00:00Z' }],
  related_tasks: [neighbour],
}
const second = { ...first, number: 7, title: null, runs: [], related_tasks: [] }
const path = '/tasks/id-1?project=PRI&tab=review'

async function taskRoutes(page: Page) {
  await page.route('**/api/tasks/*?**', route => {
    const isNeighbour = new URL(route.request().url()).pathname.endsWith('/id-2')
    const record = isNeighbour ? { ...task, ...neighbour, aliases: [neighbour.label], origin: 'index' } : task
    return route.fulfill({ json: {
      task: record, repos: [repo], repo, brief: { status: 'missing', citations: [], text: null },
    } })
  })
}

test('Граф архивной задачи ведёт к PR, локальному прогону и канонической карточке соседа', async ({ page }) => {
  await taskRoutes(page)
  let archiveRepo: string | null = null
  await page.route('**/api/task-reviews?**', route => {
    const params = new URL(route.request().url()).searchParams
    const own = params.get('key') === task.key && params.get('project') === task.project
    if (own) archiveRepo = params.get('repo')
    return route.fulfill({ json: { graph_available: true, prs: own ? [first, second] : [] } })
  })
  await page.route('**/api/runs/8', route => route.fulfill({ json: { id: 8, repo, pr_number: 42, findings: [] } }))
  await page.goto(path)
  const graph = page.getByRole('group', { name: 'Граф связей задачи', exact: true })
  const run = graph.getByRole('link', { name: /Прогон #8.*Без публикации/ })
  await expect(run).toBeVisible()
  expect(archiveRepo).toBe(repo)
  await expect(graph.locator('svg.rg-edges path')).toHaveCount(4)
  const pr = graph.getByRole('link', { name: /PR #42/ })
  await pr.focus()
  await page.keyboard.press('Tab')
  await expect(run).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Замечания прогона #8' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Связанные PR и ревью' })).toBeFocused()
  await page.goBack()
  await expect(graph.getByRole('link', { name: /PR #7.*Прогонов ревью пока нет/ })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()!.width)
  await page.getByRole('button', { name: 'Список' }).click()
  await page.getByRole('link', { name: /PR #42/ }).click()
  await expect(page.getByRole('heading', { name: 'Другие задачи этого PR' })).toBeVisible()
  await expect(page.getByText('Источники связи · граф задач, заголовок PR, ветка PR')).toBeVisible()
  await page.getByRole('link', { name: 'Все PR' }).click()
  await page.getByRole('button', { name: 'Граф' }).click()
  const next = graph.getByRole('link', { name: /RON-55.*Сохранять отчёт ревью/ })
  await next.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/tasks\/id-2\?project=RON&tab=review$/)
  await expect(page.getByRole('heading', { level: 1, name: neighbour.title })).toBeFocused()
  await expect(page.getByText('Связанные PR не найдены.')).toBeVisible()
})

test('Сбой API, частичный ответ Neo4j и PR без прогонов различимы', async ({ page }) => {
  await taskRoutes(page)
  let available = false
  await page.route('**/api/task-reviews?**', route => {
    if (!available) {
      return route.fulfill({ status: 503, json: { detail: 'История ревью недоступна' } })
    }
    return route.fulfill({ json: { graph_available: false, prs: [second] } })
  })
  await page.goto(path)
  await expect(page.getByRole('alert')).toContainText('История ревью недоступна')
  available = true
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page.getByRole('status')).toContainText('Neo4j недоступен')
  const pr = page.getByRole('link', { name: /PR #7.*Прогонов ревью пока нет/ })
  await pr.click()
  await expect(page.getByText('Для этого PR прогонов ревью пока нет.')).toBeVisible()
})
