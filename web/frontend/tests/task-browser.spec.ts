import { expect, test } from '@playwright/test'

const task = {
  key: 'ID-12', aliases: ['PRI-3'], title: 'Проверить происхождение ссылки',
  project: 'PRI', status: 'В работе', url: null, description: 'Проверить нужную строку.',
}
const repo = 'example/project'
const revision = 'a'.repeat(40)
const citation = {
  id: 0, path: 'example.py', line: 12, section: 'code', reason: 'Формирование запроса', available: true,
}

test('Поиск, координаты, возврат к файлу и смена версии брифа', async ({ page }) => {
  let version = 'b'.repeat(64)
  await page.route('**/api/tasks/repositories', route => route.fulfill({ json: { repositories: [] } }))
  await page.route('**/api/tasks?**', route => route.fulfill({ json: { tasks: [task], limit: 30 } }))
  await page.route('**/api/tasks/ID-12?**', route => route.fulfill({ json: {
    task, repo, repos: [repo], brief: {
      status: 'available', text: '## Task\nПроверить вызов.', revision, version, revision_kind: 'verified',
      citations: [citation], path: 'brief.md', reason: null,
    },
  } }))
  await page.route('**/api/tasks/ID-12/citations/0?**', route => route.fulfill({ json: {
    ...citation, revision, start_line: 11, lines: ['before()', 'build_query()', 'after()'],
  } }))
  await page.goto('/')
  await expect(page.locator('.work-row')).toBeVisible()
  await page.keyboard.press('/')
  await expect(page.getByRole('textbox', { name: 'Найти задачу по ключу или названию' })).toBeFocused()
  await page.keyboard.type('PRI-3')
  await expect(page).toHaveURL(/q=PRI-3/)
  await page.getByRole('link', { name: /PRI-3.*Проверить происхождение/ }).click()
  await expect(page).toHaveURL(/\/tasks\/ID-12\?project=PRI/)
  const file = page.getByRole('button', { name: /example.py:12/ })
  await file.click()
  await expect(page.locator('.line.marked')).toHaveText('12build_query()')
  await expect(page).toHaveURL(new RegExp('v=' + version))
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()!.width)
  await page.getByRole('button', { name: 'Закрыть код' }).click()
  await expect(file).toBeFocused()
  await page.goBack()
  await expect(page.locator('.line.marked')).toBeVisible()
  version = 'c'.repeat(64)
  await page.reload()
  await expect(page.getByText('Ссылка на фрагмент устарела')).toBeVisible()
  await expect(page.locator('.source-panel')).toHaveCount(0)
})

test('Старый прогон без записанного расхода открывается', async ({ page }) => {
  await page.route('**/api/runs/7', route => route.fulfill({ json: {
    id: 7, repo, pr_number: 1, status: 'ok', created_at: '2026-03-16T12:00:00Z', base_sha: revision,
    head_sha: revision, usage: null, total_cost: null, duration_ms: null, findings: [], model: 'reviewer',
  } }))
  await page.goto('/runs/7')
  await expect(page.getByText('Расход по этапам не записан.')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()!.width)
})
