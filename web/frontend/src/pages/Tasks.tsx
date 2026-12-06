import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowDown, ArrowRight, CornerDownLeft, FolderGit2, Inbox, ListFilter, Search, X } from 'lucide-react'
import { displayKey, taskPath, useResource, type WorkTask } from '../workspace'

export function StatusTag({ value }: { value: string | null }) {
  if (!value) return null
  const tone = /готов|done|closed|resolved/i.test(value) ? 'done' : /работ|progress/i.test(value) ? 'active' : 'neutral'
  return <span className={'task-status ' + tone}><i/>{value}</span>
}

export function Message({ title, text, retry }: { title: string; text?: string; retry?: () => void }) {
  return <div className="work-message" role="status"><Inbox size={22}/><div><strong>{title}</strong>{text && <p>{text}</p>}{retry && <button className="text-button" onClick={retry}>Повторить запрос</button>}</div></div>
}

function TaskRow({ task, repo }: { task: WorkTask; repo?: string }) {
  return <Link to={taskPath(task, repo)} className="work-row">
    <span className="key-chip">{displayKey(task)}</span>
    <span className="row-title">{task.title}</span>
    <StatusTag value={task.status}/><ArrowRight className="row-arrow" size={16}/>
  </Link>
}

export default function Tasks() {
  const [params, setParams] = useSearchParams()
  const query = params.get('q') ?? ''
  const [input, setInput] = useState(query)
  const [limit, setLimit] = useState(30)
  const [grouped, setGrouped] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => { setInput(query); setLimit(30) }, [query])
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
    const id = setTimeout(() => setParams(input.trim() ? { q: input.trim() } : {}, { replace: true }), 250)
    return () => clearTimeout(id)
  }, [input, query, setParams])
  const request = new URLSearchParams({ q: query, limit: String(limit) })
  const { data, error, retry } = useResource<{ tasks: WorkTask[]; limit: number }>('/api/tasks?' + request)
  const groups = new Map<string, WorkTask[]>()
  if (grouped && data) for (const task of data.tasks) {
    for (const repo of task.repos?.length ? task.repos : ['']) {
      const tasks = groups.get(repo) ?? []
      tasks.push(task); groups.set(repo, tasks)
    }
  }
  return <div className="task-home">
    <div className="work-heading"><h1>Задачи</h1></div>
    <form className="task-search" role="search" onSubmit={e => { e.preventDefault(); setParams(input.trim() ? { q: input.trim() } : {}, { replace: true }) }}>
      <Search size={22}/><input ref={field} aria-label="Найти задачу по ключу или названию" placeholder="Поиск по ключу или названию задачи" value={input} onChange={e => setInput(e.target.value)}/>
      {input ? <button type="button" className="icon-button" aria-label="Очистить поиск" onClick={() => { setInput(''); field.current?.focus() }}><X size={17}/></button> : <kbd>/</kbd>}
    </form>
    <section className="results">
      <header className="result-bar"><h2>{query ? 'Результаты поиска' : 'Последние в индексе'}</h2>
        <button className={'group-toggle' + (grouped ? ' on' : '')} aria-pressed={grouped} onClick={() => setGrouped(!grouped)}><ListFilter size={16}/>По репозиториям</button>
      </header>
      {error ? <Message title="Не удалось загрузить задачи" text={error} retry={retry}/> : !data ? <Message title="Загружаем задачи…"/> : !data.tasks.length ?
        <Message title={query ? 'Совпадений нет' : 'Индекс задач пока пуст'} text={query ? 'Попробуйте полный ключ или часть названия.' : 'Синхронизируйте доску через плагин и обновите список.'} retry={!query ? retry : undefined}/> :
        <div className="result-box"><div className="row-head"><span>Ключ</span><span>Задача</span><span>Статус</span></div>
          {grouped ? Array.from(groups.entries()).map(([repo, tasks]) =>
            <div key={repo}><h3 className="repo-name"><FolderGit2 size={15}/>{repo || 'Без привязки к репозиторию'}</h3>
              {tasks.map(t => <TaskRow key={t.project + t.key} task={t} repo={repo || undefined}/>)}</div>) :
            data.tasks.map(t => <TaskRow key={t.project + t.key} task={t}/>)}
        </div>}
      {data && data.tasks.length >= limit && limit < 200 && <button className="more-button" onClick={() => setLimit(Math.min(limit + 30, 200))}><ArrowDown size={16}/>Показать ещё</button>}
      {data && data.tasks.length > 0 && <div className="list-foot"><span>Показано задач: {data.tasks.length}</span><span><CornerDownLeft size={13}/> Открыть выбранную задачу</span></div>}
    </section>
  </div>
}
