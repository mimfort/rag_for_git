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

test('Пунктир ведёт от задачи к смысловым соседям, а прогон и общая задача остаются на ветке PR', async ({ page }) => {
  await taskRoutes(page)
  const similar = [
    { ...neighbour, key: 'id-11', label: 'RON-67', rank: 1, score: 0.0328 },
    { ...neighbour, key: 'id-12', label: 'RON-68', rank: 2, score: 0.0251 },
    { ...neighbour, key: 'id-13', label: 'RON-69', rank: 3, score: 0.0229 },
  ]
  const withFindings = { ...first, number: 102, runs: [{ ...first.runs[0], id: 82, findings_count: 2 }] }
  await page.route('**/api/task-reviews?**', r => r.fulfill({ json: {
    graph_available: true, prs: [second, { ...first, number: 103 }, withFindings], similar_tasks: similar,
  } }))
  await page.goto(path)
  const graph = page.getByRole('group', {name:'Граф связей задачи', exact:true})
  const semantic = graph.getByRole('region', {name:'Похожие по смыслу · RRF'})
  await expect(semantic.getByRole('link')).toHaveCount(2)
  await expect(graph.locator('.rg-branch').first()).toHaveAttribute('aria-label', 'Связи ' + repo + '#102')
  await expect(graph.locator('.rg-branch').nth(1)).toHaveAttribute('aria-label', 'Связи ' + repo + '#103')
  await expect(graph.locator('.rg-branch')).toHaveCount(2)
  await graph.getByRole('button', {name:'Показать ещё 1 PR'}).click()
  await expect(graph.locator('.rg-branch')).toHaveCount(3)
  await expect(semantic.getByRole('link').first()).toHaveAttribute('data-parent','task')
  await expect(semantic.getByRole('link').first()).toContainText('Место 1 · RRF 0,0328')
  await expect(graph.locator('.rg-edges [data-kind=similar] path').first()).toHaveCSS('stroke-dasharray','4px, 4px')
  const shared = graph.getByRole('group',{name:'Связи ' + repo + '#103'})
  await expect(shared.getByRole('link',{name:/RON-55/})).toHaveAttribute('data-parent',repo + '#103')
  await expect(shared.getByRole('link',{name:/Прогон #8/})).toHaveAttribute('data-parent',repo + '#103')
  await semantic.getByRole('button', {name:'Ещё 1'}).focus()
  await page.keyboard.press('Enter')
  await expect(semantic.getByRole('link')).toHaveCount(3)
  await expect(semantic.getByRole('link').last()).toHaveAttribute('href','/tasks/id-13?project=RON&tab=review')
  await expect(graph.getByText('RRF объединяет порядок результатов поиска по словам и векторам.')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()!.width)
})

test('У задачи без PR смысловой сосед доступен и в графе, и в списке', async ({page}) => {
  await taskRoutes(page)
  await page.route('**/api/task-reviews?**', r => r.fulfill({ json: {
    graph_available:true, prs:[], similar_tasks:[{...neighbour, rank:1, score:0.02}],
  } }))
  await page.goto(path)
  await expect(page.getByText('Связанные PR не найдены.')).toBeVisible()
  await expect(page.getByRole('group',{name:'Граф связей задачи',exact:true}).getByRole('link',{name:/RON-55/})).toBeVisible()
  await page.getByRole('button',{name:'Список',exact:true}).click()
  const section = page.getByRole('region',{name:'Похожие по смыслу · RRF'})
  await expect(section.getByRole('heading', {name:'Похожие по смыслу · RRF'})).toBeVisible()
  await section.getByRole('link',{name:/RON-55/}).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/tasks\/id-2\?project=RON&tab=review$/)
})

test('Из выбранного PR можно пройти через общую каноническую задачу в другой репозиторий и вернуться', async ({page}) => {
  await taskRoutes(page)
  const shared = {key: task.key, project: task.project, label: task.aliases[0], title: task.title}
  const published = {repo:'example/other', number:103, title:'Контракты релиза', url:null}
  const another = {...published, number:104, title:'Исправить метаданные Alembic'}
  const origin = {...first, number:102}
  const seen: Array<[string | null, string | null, string | null]> = []
  await page.route('**/api/task-reviews?**', r => {
    const q = new URL(r.request().url()).searchParams
    const key = q.get('key')
    seen.push([key, q.get('peer_repo'), q.get('peer_pr')])
    const selected = q.get('peer_pr') === '102' && q.get('peer_repo') === repo
    const prs = key === neighbour.key
      ? [{ ...first, ...published, runs:[], related_tasks:[] }]
      : [{...origin, ...(selected && {peer_prs: [
        {...published, via_tasks:[neighbour]}, {...another, via_tasks:[neighbour, shared]},
      ], peer_prs_more:true})}, {...first,...another}]
    return r.fulfill({ json:{key, project: key === neighbour.key ? neighbour.project : task.project,
      graph_available:true, prs} })
  })
  await page.goto(path)
  await page.getByRole('group',{name:'Граф связей задачи',exact:true}).getByRole('link',{name:/PR #102/}).click()
  const peers = page.getByRole('region',{name:'Через общую задачу',exact:true})
  const neighbourPR = peers.getByRole('link',{name:/PR #103.*Контракты релиза/})
  await expect(neighbourPR).toBeVisible()
  expect(seen).toContainEqual([task.key, null, null])
  expect(seen).toContainEqual([task.key, repo, '102'])
  await expect(neighbourPR).toHaveAttribute('href','/tasks/id-2?project=RON&tab=review&reviewRepo=example%2Fother&reviewPr=103')
  await expect(peers.getByRole('link',{name:/PR #104/})).toHaveAttribute('href','/tasks/id-1?project=PRI&tab=review&reviewRepo=example%2Fother&reviewPr=104')
  await expect(peers.getByText('RON-55 / PRI-81', {exact:true})).toBeVisible()
  await expect(peers.getByText(/Показаны первые 8 PR/)).toBeVisible()
  const start = page.url()
  await page.reload()
  await neighbourPR.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', {name:'Прогоны PR #103'})).toBeVisible()
  expect(seen).toContainEqual([neighbour.key, published.repo, '103'])
  await page.reload()
  await expect(page.getByRole('heading', {name:'Прогоны PR #103'})).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(start)
  await expect(neighbourPR).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()!.width)
})
