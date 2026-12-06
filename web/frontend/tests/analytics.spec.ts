import { expect, test } from '@playwright/test'

const stats = {
  total_runs: 3, total_findings: 2, total_analyzed: 4, total_rejected: 1, total_cost: 0.75,
  avg_cost_per_run: 0.375, cost_known_runs: 2, verify_reject_rate: 0.25,
  first_run: '2024-01-03T08:00:00Z', last_run: '2024-01-04T08:00:00Z',
  runs_over_time: [{date: '2024-01-03', count: 2}, {date: '2024-01-04', count: 1}],
  cost_over_time: [{date: '2024-01-03', cost: 0.75}, {date: '2024-01-04', cost: null}],
  findings_by_category: [{category: 'correctness', count: 2}],
  findings_by_severity: [{severity: 'high', count: 2}],
}

test('Вся история ревью доступна из пустого окна и по прямой ссылке', async ({page}) => {
  await page.route('**/api/stats?*', route => route.fulfill({ json: new URL(route.request().url()).searchParams.get('days') === 'all'
    ? stats : {...stats, total_runs: 0} }))
  await page.goto('/overview?days=7')
  await expect(page.getByRole('heading', {name:'За этот период прогонов нет'})).toBeVisible()
  await page.getByRole('button', {name:'Показать всю историю'}).click()
  await expect(page).toHaveURL(/days=all/)
  await expect(page.getByText('Учтено прогонов: 2 из 3')).toBeVisible()
  await page.getByRole('button', {name:'Расход', exact:true}).click()
  await expect(page.getByRole('group', {name:'График записанного расхода'})).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', {name:'Категории замечаний'})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})

test('Ошибка качества отличается от отсутствия измерений и допускает повтор', async ({page}) => {
  let failed = true
  await page.route('**/api/quality?*', route => route.fulfill(failed ? { status: 503, json:{ detail:'Хранилище недоступно' } } :
    { json: {measurement_rows:0, trend:[], aggregate:{n_measured:0,no_measurement:0}, misses:[]} }))
  await page.goto('/quality')
  await expect(page.getByRole('alert')).toContainText('Хранилище недоступно')
  failed = false
  await page.getByRole('button', {name:'Повторить запрос'}).click()
  await expect(page.getByRole('heading', {name:'Измерений брифов пока нет'})).toBeVisible()
  await expect(page.getByText('reviewer measure-briefs .', {exact:true})).toBeVisible()
  await expect(page.getByText('Медианная полнота', {exact:true})).toHaveCount(0)
})

test('Длинный ряд измерений разбит по задачам с отдельной выборкой крупных', async ({page}) => {
  const trend = Array.from({length: 17}, (_, i) => ({
    repo: 'sample/reviewer', task_key: 'TASK-' + (i + 1), date: '2024-01-03T08:00:00Z',
    expected_core: i < 2 ? 10 : 2, precision: 0.5, core_recall: 0.5,
  }))
  await page.route('**/api/quality?*', route => route.fulfill({ json: {
    trend, measurement_rows: 17, aggregate: {n_measured: 17, no_measurement: 0, core_recall_median: 0.5},
    bulk: {n_measured: 2, core_recall_median: 0.5}, bulk_threshold: 10, misses: [], no_measurement_by_status: {},
  } }))
  await page.goto('/quality')
  await expect(page.getByText('Задачи 10–17 из 17')).toBeVisible()
  await page.getByRole('button', {name:'Более ранние измерения'}).click()
  await expect(page.getByText('Задачи 2–9 из 17')).toBeVisible()
  await page.getByText('Значения на графике').click()
  await expect(page.getByRole('cell', {name:/TASK-9/})).toBeVisible()
  await page.getByRole('button', {name:'Крупные', exact:true}).click()
  await expect(page.getByRole('row')).toHaveCount(3)
  await expect(page.getByRole('cell', {name:/TASK-1/})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})
