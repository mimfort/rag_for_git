import { useEffect, useLayoutEffect, useRef } from 'react'
import Markdown from 'react-markdown'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight, BookOpen, CheckSquare2, Code2, FileCode2, FileText, GitCommitHorizontal, GitPullRequest, X } from 'lucide-react'
import TaskReviews from '../components/TaskReviews'
import { boardLink, displayKey, rememberTask, useResource, type Citation, type SourceExcerpt, type TaskDetail } from '../workspace'
import { Message, StatusTag } from './Tasks'

function DocumentText({ children }: { children: string }) {
  return <div className="document-text"><Markdown skipHtml components={{
    img: ({alt}) => <span>{alt}</span>,
    a: ({href, children}) => boardLink(href ?? null) ? <a href={href} target="_blank" rel="noreferrer">{children}</a> : <span>{children}</span>,
  }}>{children}</Markdown></div>
}

function CitationNote({ citation }: { citation: Citation }) {
  const parts = [citation.section === 'test_exemplars' ? 'Пример теста' : '', citation.reason,
    citation.available ? '' : 'Точная привязка недоступна'].filter(Boolean)
  if (!parts.length) return null
  return <small>{parts.join(' · ').split(/(`[^`]+`)/).map((part, i) =>
    part.startsWith('`') && part.endsWith('`') ? <code key={i}>{part.slice(1, -1)}</code> : part)}</small>
}

function SourcePanel({ url, close, snapshot }: { url: string; close: () => void; snapshot: boolean }) {
  const { data, error, retry } = useResource<SourceExcerpt>(url)
  const panel = useRef<HTMLElement>(null)
  useEffect(() => { panel.current?.focus({ preventScroll: true })
    if (window.matchMedia('(max-width: 1000px)').matches) panel.current?.scrollIntoView({ block: 'start' })
  }, [url])
  return <section ref={panel} onKeyDown={e => { if (e.key === 'Escape') close() }} tabIndex={-1} aria-label="Фрагмент исходного кода" className="source-panel">
    <header><span><Code2 size={17}/> Исходный код</span><button type="button" aria-label="Закрыть код" onClick={close}><X size={17}/></button></header>
    {error ? <Message title="Код недоступен" text={error} retry={retry}/> : !data ? <p>Загружаем фрагмент…</p> : <>
      <div className="source-path">{data.path}</div><div className="revision"><GitCommitHorizontal size={14}/>{snapshot ? 'Коммит брифа' : 'Ревизия индекса'} · {data.revision.slice(0, 10)} · строка {data.line}</div>
      <div className="code-scroll" tabIndex={0} aria-label="Строки исходного файла"><pre>{data.lines.map((line, index) => {
        const number = data.start_line + index
        return <span className={number === data.line ? 'line marked' : 'line'} key={number}><span className="line-no">{number}</span><code>{line || ' '}</code></span>
      })}</pre></div>
    </>}
  </section>
}

const tabs = [
  { id: 'brief', label: 'Бриф и код', Icon: BookOpen },
  { id: 'task', label: 'Постановка', Icon: CheckSquare2 },
  { id: 'review', label: 'PR и ревью', Icon: GitPullRequest },
]

export default function TaskPage() {
  const key = useParams().taskKey ?? ''
  const [params, setParams] = useSearchParams()
  const project = params.get('project') ?? ''
  const apiParams = new URLSearchParams({ project })
  const repo = params.get('repo')
  if (repo) apiParams.set('repo', repo)
  const apiPath = '/api/tasks/' + encodeURIComponent(key)
  const { data, error, retry } = useResource<TaskDetail>(apiPath + '?' + apiParams)
  const keyAndProject = key + '/' + project
  const heading = useRef<HTMLHeadingElement>(null)
  const previousTask = useRef(keyAndProject)
  useLayoutEffect(() => {
    if (data && previousTask.current !== keyAndProject) {
      previousTask.current = keyAndProject
      heading.current?.focus()
    }
  }, [keyAndProject, data])
  const citationButtons = useRef(new Map<number, HTMLButtonElement>())
  const restoreCitation = useRef<number | null>(null)
  useLayoutEffect(() => {
    if (!params.has('cite') && restoreCitation.current !== null) {
      citationButtons.current.get(restoreCitation.current)?.focus()
      restoreCitation.current = null
    }
  }, [params])
  useEffect(() => {
    if (data) { rememberTask(data.task); window.dispatchEvent(new Event('reviewer-task-opened')) }
  }, [data])
  function setValue(name: string, value: string | null) {
    const next = new URLSearchParams(params)
    if (value === null) next.delete(name); else next.set(name, value)
    if (name === 'repo' || (name === 'cite' && value === null)) {
      next.delete('cite'); next.delete('v')
    } else if (name === 'cite' && data?.brief.version && data.repo) {
      next.set('v', data.brief.version); next.set('repo', data.repo)
    }
    if (name === 'repo') {
      for (const field of ['reviewRepo', 'reviewPr', 'reviewRun', 'reviewFinding']) next.delete(field)
    }
    setParams(next, { preventScrollReset: true })
  }
  if (error) return <><Link className="back-task" to="/"><ArrowLeft size={15}/>К задачам</Link><Message title="Не удалось открыть задачу" text={error} retry={retry}/></>
  if (!data) return <Message title="Загружаем задачу…"/>
  const { task, brief } = data
  const activeTab = params.get('tab')
  const tab = tabs.some(t => t.id === activeTab) ? activeTab : (params.has('reviewRun') ? 'review' : 'brief')
  const board = boardLink(task.url)
  const hasCitation = params.has('cite')
  const selected = hasCitation && params.get('v') === brief.version
    ? brief.citations.find(c => String(c.id) === params.get('cite') && c.available) : undefined
  const sourceParams = new URLSearchParams({ project, repo: data.repo ?? '', version: brief.version ?? '' })
  const closeCode = () => {
    restoreCitation.current = selected?.id ?? null
    setValue('cite', null)
  }
  const taskSection = brief.text?.split(/(?=^## )/m).find(section => /^## (Task|Задача)\s*\n/.test(section))
  const summary = taskSection?.slice(taskSection.indexOf('\n') + 1).trim()
  const citationRow = (c: Citation) => <li key={c.id}>
    <button className={'cite-button' + (selected?.id === c.id ? ' current' : '')}
      ref={el => { if (el) citationButtons.current.set(c.id, el); else citationButtons.current.delete(c.id) }}
      disabled={!c.available} onClick={() => setValue('cite', String(c.id))}>
      <FileCode2 size={17}/><span><strong>{c.path}{c.line != null && ':' + c.line}</strong>
        <CitationNote citation={c}/></span>
      {c.available && <ArrowUpRight size={15}/>}</button></li>
  return <div key={keyAndProject} className="task-detail">
    <div className="detail-meta"><span className="key-chip">{displayKey(task)}</span><StatusTag value={task.status}/>{task.origin === 'brief' && <span className="brief-origin">Из сохранённого брифа</span>}
      {board && <a className="board-link" href={board} target="_blank" rel="noreferrer">На доске <ArrowUpRight size={14}/></a>}</div>
    <h1 ref={heading} tabIndex={-1}>{task.title}</h1>
    <nav className="task-tabs" aria-label="Разделы задачи">{tabs.map(({id,label,Icon}) =>
      <button key={id} type="button" className={tab === id ? 'chosen' : ''} aria-current={tab === id ? 'page' : undefined} onClick={() => setValue('tab',id)}><Icon size={16}/>{label}</button>)}</nav>
    {tab === 'review' ? <>
      {task.origin === 'brief' && data.repos.length > 1 && <label className="tr-repo-picker">Репозиторий брифа
        <select value={data.repo ?? ''} onChange={event => setValue('repo', event.target.value || null)}>
          <option value="">Выберите репозиторий</option>{data.repos.map(r => <option key={r}>{r}</option>)}
        </select>
      </label>}
      <TaskReviews project={project} taskKey={key} taskLabel={displayKey(task)} taskTitle={task.title}
        taskRepo={repo ?? (task.origin === 'brief' ? data.repo : null)}/>
    </> :
      tab === 'task' ? <section className="task-paper"><h2>Постановка задачи</h2>{task.description ? <DocumentText>{task.description}</DocumentText> : <Message title={task.origin === 'brief' ? 'Карточки нет в локальном индексе доски' : 'Описание отсутствует'} text={task.origin === 'brief' ? 'Сохранённый файл доступен на вкладке «Бриф и код».' : undefined}/>}</section> :
      <div className={'brief-layout' + (selected ? ' split' : '')}>
        <section className="task-paper">
          <div className="paper-heading"><h2><BookOpen size={19}/>Бриф задачи</h2>
            {data.repos.length > 1 ? <select aria-label="Репозиторий брифа" value={data.repo ?? ''} onChange={e => setValue('repo',e.target.value || null)}><option value="">Выберите репозиторий</option>{data.repos.map(r => <option key={r}>{r}</option>)}</select> : data.repo && <span className="repo-tag">{data.repo}</span>}
          </div>
          {brief.status === 'available' ? <>
            {hasCitation && !selected && <Message title="Ссылка на фрагмент устарела" text="Выберите файл в текущей версии брифа."/>}
            {brief.archived_at && <p className="archive-note"><GitCommitHorizontal size={15}/>Из истории Git · <code>{brief.archived_at.slice(0, 10)}</code></p>}
            {summary && <div className="brief-summary"><DocumentText>{summary}</DocumentText></div>}
            {brief.reason && <p className="brief-note">{brief.reason}</p>}
            {brief.citations.length > 0 && <div className="citation-list"><h3>Файлы в брифе <span>{brief.citations.length}</span></h3><ul>{brief.citations.map(citationRow)}</ul></div>}
            {brief.text && <details className="full-brief" open={!summary && !brief.citations.length}><summary>Полный текст брифа</summary>
              {brief.path && <div className="brief-filename">{brief.path}</div>}<DocumentText>{brief.text}</DocumentText></details>}
          </> : <><Message title={brief.status === 'select_repo' ? 'Выберите репозиторий' : brief.status === 'missing' ? 'Бриф пока не найден' : 'Бриф недоступен'} text={brief.reason ?? undefined}/>
            {task.description && <div className="task-excerpt"><h3><FileText size={16}/> Из постановки</h3><DocumentText>{task.description.split(/\n##\s+/).slice(0,1).join('').replace(/^##\s+[^\n]+\n+/, '') || task.title}</DocumentText></div>}</>}
        </section>
        {selected && <SourcePanel url={apiPath + '/citations/' + selected.id + '?' + sourceParams} close={closeCode} snapshot={brief.revision_kind === 'brief_snapshot'}/>}
      </div>}
  </div>
}
