import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { ArrowDown, ArrowRight, BookOpen, Check, FolderGit2, Inbox, ListFilter, Search, X } from 'lucide-react'
import { displayKey, taskPath, type WorkTask } from '../workspace'
import { RepositoryCards, useRepositories } from '../components/Repositories'
import { usePagedList } from '../usePagedList'

export function StatusTag({ value }: { value: string | null }) {
  if (!value) return null
  const tone = /готов|done|closed|resolved/i.test(value) ? 'done' : /работ|progress/i.test(value) ? 'active' : 'neutral'
  const labels: Record<string, string> = { done: 'Готово', closed: 'Закрыта', open: 'Открыта', backlog: 'Бэклог', in_progress: 'В работе' }
  return <span className={'task-status ' + tone}><i/>{labels[value.toLowerCase()] ?? value}</span>
}

export function Message({ title, text, retry }: { title: string; text?: string; retry?: () => void }) {
  return <div className="work-message" role="status"><Inbox size={22}/><div><strong>{title}</strong>{text && <p>{text}</p>}{retry && <button className="text-button" onClick={retry}>Повторить запрос</button>}</div></div>
}

function TaskRow({ task, repo }: { task: WorkTask; repo?: string }) {
  return <Link to={taskPath(task, repo)} className="work-row">
    <span className="key-chip">{displayKey(task)}</span>
    <span className="row-title">{task.title}{task.has_brief && <span className="brief-indicator"><BookOpen size={12}/>Бриф</span>}</span>
    {task.origin === 'brief' ? <span className="task-status">Из брифа</span> : <StatusTag value={task.status}/>}<ArrowRight className="row-arrow" size={16}/>
  </Link>
}

async function readTaskPage(response: Response) {
  const page = await response.json() as { tasks: WorkTask[]; total?: number; has_more?: boolean; limit: number }
  return { rows: page.tasks, total: page.total, hasMore: page.has_more ?? page.tasks.length === page.limit }
}

export default function Tasks() {
  const [params, setParams] = useSearchParams()
  const query = params.get('q') ?? ''
  const repo = params.get('repo') ?? ''
  const withBrief = params.get('with_brief') === 'true'
  const [input, setInput] = useState(query)
  const [grouped, setGrouped] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  const location = useLocation()
  useEffect(() => {
    if (location.state?.focusSearch) field.current?.focus()
  }, [location.state])
  const catalog = useRepositories()
  const repos = catalog.data?.repositories ?? []
  useEffect(() => { setInput(query) }, [query])
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (event.key === '/' && !event.ctrlKey && !event.metaKey && !(event.target instanceof HTMLInputElement)) {
        event.preventDefault(); field.current?.focus()
      }
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [])
  useEffect(() => {
    if (input.trim() === query) return
    const next = new URLSearchParams(params)
    if (input.trim()) next.set('q', input.trim()); else next.delete('q')
    const id = setTimeout(() => setParams(next, { replace: true, preventScrollReset: true }), 230)
    return () => clearTimeout(id)
  }, [input, query, params, setParams])
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value); else next.delete(name)
    setParams(next, { preventScrollReset: true })
  }
  const filters = new URLSearchParams({ q: query })
  if (repo) filters.set('repo', repo)
  if (withBrief) filters.set('with_brief', 'true')
  const list = usePagedList('/api/tasks?' + filters, 30, readTaskPage)
  const groups = new Map<string, WorkTask[]>()
  if (grouped && !repo) for (const task of list.rows) {
    for (const name of task.repos?.length ? task.repos : ['']) {
      const tasks = groups.get(name) ?? []
      tasks.push(task); groups.set(name, tasks)
    }
  }
  return <div className="task-home">
    <div className="work-heading"><h1>Задачи</h1></div>
    <form className="task-search" role="search" onSubmit={e => { e.preventDefault(); field.current?.focus() }}>
      <Search size={20}/><input ref={field} aria-label="Найти задачу по ключу или названию" placeholder="Найти задачу по ключу или названию" value={input} onChange={e => setInput(e.target.value)}/>
      {input ? <button type="button" className="icon-button" aria-label="Очистить поиск" onClick={() => { setInput(''); field.current?.focus() }}><X size={17}/></button> : <kbd>/</kbd>}
    </form>
    {repos.length > 0 && <RepositoryCards repos={repos} value={repo} choose={r => filter('repo', r)}/>}
    {catalog.error && <Message title="Не удалось загрузить репозитории" text={catalog.error} retry={catalog.retry}/>}
    <section className="results">
      <header className="result-bar"><div><h2>{query ? 'Результаты поиска' : repo ? 'Задачи репозитория' : 'Все задачи'}</h2>
        {list.total != null && <span className="result-total">{list.total}</span>}</div>
        <div className="list-actions"><button type="button" aria-pressed={withBrief}
          className={'group-toggle' + (withBrief ? ' on' : '')} onClick={() => filter('with_brief', withBrief ? '' : 'true')}>
          {withBrief ? <Check size={15}/> : <BookOpen size={15}/>}С брифом</button>
        {!repo && <button className={'group-toggle' + (grouped ? ' on' : '')} aria-pressed={grouped} onClick={() => setGrouped(!grouped)}><ListFilter size={15}/>По репозиториям</button>}</div>
      </header>
      {!list.rows.length && !list.error && (list.loading ? <Message title="Загружаем задачи…"/> :
        <Message title={query ? 'Совпадений нет' : withBrief ? 'Задач с доступным брифом нет' : repo ? 'Связанных задач пока нет' : 'Индекс задач пока пуст'}
          text={withBrief ? 'Снимите фильтр «С брифом», чтобы посмотреть остальные задачи.' : query ? 'Попробуйте полный ключ или часть названия.' : repo ? 'Можно посмотреть сохранённые прогоны этого репозитория.' : 'Синхронизируйте доску через плагин и обновите список.'}/>)}
      {!list.rows.length && repo && !list.loading && !list.error && <Link className="inline-action" to={'/runs?' + new URLSearchParams({ repo })}>Открыть прогоны <ArrowRight size={14}/></Link>}
      {list.rows.length > 0 && <div className="result-box"><div className="row-head"><span>Ключ</span><span>Задача</span><span>Статус</span></div>
        {grouped && !repo ? Array.from(groups.entries()).map(([name, tasks]) =>
          <div key={name}><h3 className="repo-name"><FolderGit2 size={15}/>{name || 'Без привязки к репозиторию'}</h3>
            {tasks.map(t => <TaskRow key={t.project + t.key} task={t} repo={name || undefined}/>)}</div>) :
          list.rows.map(t => <TaskRow key={t.project + t.key} task={t} repo={repo || undefined}/>)}
      </div>}
      {list.error && <Message title="Не удалось загрузить задачи" text={list.error} retry={list.retry}/>}
      {list.rows.length > 0 && <div className="list-footer"><span role="status">Показано {list.rows.length}{list.total != null && ' из ' + list.total}</span>
        {list.hasMore && <button type="button" className="more-button" disabled={list.loading} onClick={list.next}><ArrowDown size={15}/>{list.loading ? 'Загружаем…' : 'Показать ещё'}</button>}</div>}
    </section>
  </div>
}
