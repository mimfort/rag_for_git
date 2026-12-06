import { Link, useSearchParams } from 'react-router-dom'
import { ArrowDown, ArrowRight, GitPullRequest } from 'lucide-react'
import type { Run, RunsResponse } from '../api'
import { fmtDatetime, fmtDuration, fmtUnits } from '../utils'
import { RepoSelect, useRepositories } from '../components/Repositories'
import { usePagedList } from '../usePagedList'
import { Message } from './Tasks'

const statuses = { ok: 'Завершён', error: 'Ошибка', draft_skip: 'Черновик пропущен' }
async function readRuns(response: Response) {
  const page: RunsResponse = await response.json()
  return { rows: page.runs, hasMore: page.runs.length === page.limit }
}

function RunRow({ run }: { run: Run }) {
  return <Link className="run-row" to={'/runs/' + run.id} aria-label={'Прогон #' + run.id + ' · ' + run.repo + ' PR #' + run.pr_number}>
    <span className="run-identity"><span className="run-symbol"><GitPullRequest size={16}/></span><span>
      <strong>{run.repo} <em>#{run.pr_number}</em></strong>
      <small>Прогон #{run.id} · {fmtDatetime(run.created_at)}</small>
    </span></span>
    <span className={'run-state ' + run.status}><i/>{statuses[run.status] ?? run.status}</span>
    <span className="run-measure" title="Оставлено / рассмотрено замечаний">{run.findings_kept} / {run.findings_analyzed}</span>
    <span className="run-measure run-duration">{fmtDuration(run.duration_ms)}</span>
    <span className="run-measure run-cost" title="Условные единицы">{fmtUnits(run.total_cost)}</span>
    <ArrowRight size={15} className="run-arrow"/>
  </Link>
}

export default function Runs() {
  const [params, setParams] = useSearchParams()
  const repo = params.get('repo') ?? ''
  const status = params.get('status') ?? ''
  const catalog = useRepositories()
  const filters = new URLSearchParams()
  if (repo) filters.set('repo', repo)
  if (status) filters.set('status', status)
  const list = usePagedList('/api/runs?' + filters, 50, readRuns)
  function change(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value); else next.delete(name)
    setParams(next, { preventScrollReset: true })
  }
  return <div className="runs-page">
    <div className="work-heading"><h1>Прогоны ревью</h1></div>
    <div className="run-controls"><RepoSelect repos={catalog.data?.repositories ?? []} value={repo} choose={r => change('repo', r)}/>
      <select aria-label="Статус прогона" value={status} onChange={e => change('status', e.target.value)}>
        <option value="">Все статусы</option>
        {Object.entries(statuses).map(([v, label]) => <option value={v} key={v}>{label}</option>)}
      </select>
    </div>
    {catalog.error && <Message title="Не удалось загрузить список репозиториев" text={catalog.error} retry={catalog.retry}/>}
    {list.rows.length > 0 && <div className="run-table result-box">
      <div className="run-head"><span>Репозиторий / PR</span><span>Статус</span><span>Замечания</span><span>Время</span><span>Усл. ед.</span></div>
      {list.rows.map(run => <RunRow run={run} key={run.id}/>)}
    </div>}
    {!list.rows.length && !list.error && <Message title={list.loading ? 'Загружаем прогоны…' : 'Сохранённых прогонов нет'}
      text={!list.loading && (status || repo) ? 'Измените репозиторий или статус, чтобы посмотреть другие прогоны.' : undefined}/>}
    {list.error && <Message title="Не удалось загрузить прогоны" text={list.error} retry={list.retry}/>}
    {list.rows.length > 0 && <div className="list-footer"><span role="status">Показано прогонов: {list.rows.length}</span>
      {list.hasMore && <button className="more-button" disabled={list.loading} onClick={list.next}><ArrowDown size={15}/>{list.loading ? 'Загружаем…' : 'Показать ещё'}</button>}</div>}
  </div>
}
