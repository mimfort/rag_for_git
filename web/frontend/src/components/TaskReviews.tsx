import { useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronRight, GitBranch, List, Network } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import type { Finding, RunDetail } from '../api'
import { fmtDatetime } from '../utils'
import { useResource } from '../workspace'
import ReviewGraph, { relatedTaskTarget, runLabels, similarityMeta, similarityNote, similarityTitle, type PullRequest, type Selection, type SimilarTask } from './ReviewGraph'
import './task-reviews.css'

type ReviewIndex = { key: string; project: string; graph_available: boolean; prs: PullRequest[]; similar_tasks?: SimilarTask[] }
const noSimilar: SimilarTask[] = []

function SimilarTaskList({ tasks }: { tasks: SimilarTask[] }) {
  return <section className="tr-related tr-similar" aria-label={similarityTitle}>
    <h3>{similarityTitle}</h3><p>{similarityNote}</p>
    {tasks.map(task => <Link className="tr-row" key={JSON.stringify([task.project, task.key])} to={relatedTaskTarget(task)}>
      <span><strong>{task.label || task.key}</strong>{task.title && <small>{task.title}</small>}</span>
      <span className="tr-row-meta">{similarityMeta(task)} <span aria-hidden="true">›</span></span>
    </Link>)}
  </section>
}

function PeerPRs({ pr, taskKey, project }: { pr: PullRequest; taskKey: string; project: string }) {
  if (!pr.peer_prs?.length) return null
  return <section className="tr-peers" aria-label="Через общую задачу">
    <h3><GitBranch size={16} aria-hidden="true"/>Через общую задачу</h3>
    <ul>{pr.peer_prs.map(peer => {
      const via = peer.via_tasks.find(t => t.key === taskKey && t.project === project) ?? peer.via_tasks[0]
      if (!via) return null
      return <li key={JSON.stringify([peer.repo, peer.number])}>
        <Link className="tr-peer-link" to={relatedTaskTarget(via, peer)}>
          <span className="tr-peer-path">
            <span>PR #{pr.number}</span><ArrowRight aria-hidden="true"/>
            <span className="tr-shared">{peer.via_tasks.map(t => t.label || t.key).join(' / ')}</span>
            <ArrowRight aria-hidden="true"/><strong>PR #{peer.number}</strong>
          </span>
          {peer.title && <span className="tr-peer-title">{peer.title}</span>}
          <small>{peer.repo}</small><ChevronRight className="tr-peer-open" size={16} aria-hidden="true"/>
        </Link>
      </li>
    })}</ul>
    {pr.peer_prs_more && <p>Показаны первые 8 PR. Остальные можно найти в карточке общей задачи.</p>}
  </section>
}

type StoredFinding = Finding & { outcome?: string | null; reject_reason?: string | null }
type StoredRun = Omit<RunDetail, 'findings'> & { findings: StoredFinding[] }
const outcomeLabels: Record<string, string> = {
  published_inline: 'Опубликовано в коде',
  published_summary: 'Опубликовано в сводке',
  verify_rejected: 'Отклонено при проверке',
  gate_dropped: 'Отклонено политикой ревью',
  deduped: 'Дубликат',
  already_posted: 'Уже публиковалось',
}
const sourceLabels: Record<string, string> = {
  description: 'описание задачи', graph: 'граф задач', brief_quality: 'запись качества брифа',
  pr_title: 'заголовок PR', pr_body: 'описание PR', pr_branch: 'ветка PR', review_task_key: 'ключ при ревью',
}

function outcomeText(finding: StoredFinding, run: StoredRun) {
  const outcome = finding.outcome
  if (!outcome) return 'Не записан'
  // При ошибке публикации история хранит предполагаемый outcome и published=false.
  if ((outcome === 'published_inline' || outcome === 'published_summary') &&
      (run.dry_run || (run.status === 'error' && !finding.published))) {
    const placement = outcome === 'published_inline' ? 'в строке кода' : 'в сводке'
    return `Запланировано ${placement} · ${run.dry_run ? 'пробный прогон' : 'ошибка публикации'}`
  }
  return outcomeLabels[outcome] ?? outcome
}

function FindingDetail({ finding, run }: { finding: StoredFinding; run: StoredRun }) {
  return <article className="tr-finding">
    <h4>Замечание #{finding.id}</h4>
    <p>{finding.message || 'Текст замечания не записан'}</p>
    <dl>
      <dt>Файл</dt><dd><code>{finding.file || 'Не записан'}</code></dd>
      <dt>Строка</dt><dd>{finding.line ?? 'Не записана'}</dd>
      <dt>Исход</dt><dd>{outcomeText(finding, run)}</dd>
      <dt>Причина отклонения</dt><dd>{finding.reject_reason || 'Не записана'}</dd>
    </dl>
  </article>
}

function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="tr-notice" role="alert">
    {message} <button type="button" onClick={retry}>Повторить</button>
  </div>
}

type ReviewProps = { project: string; taskKey: string; taskLabel: string; taskTitle: string; taskRepo?: string | null }

export default function TaskReviews({ project, taskKey, taskLabel, taskTitle, taskRepo }: ReviewProps) {
  const [params] = useSearchParams()
  const [presentation, setPresentation] = useState<'graph' | 'list'>('graph')
  const repo = params.get('reviewRepo')
  const prNumber = params.get('reviewPr')
  const query = new URLSearchParams({ key: taskKey, project })
  if (taskRepo) query.set('repo', taskRepo)
  if (repo && prNumber && /^[1-9]\d*$/.test(prNumber)) {
    query.set('peer_repo', repo)
    query.set('peer_pr', prNumber)
  }
  const index = useResource<ReviewIndex>('/api/task-reviews?' + query)
  const similarTasks = index.data?.similar_tasks ?? noSimilar
  const runId = params.get('reviewRun')
  const findingId = params.get('reviewFinding')
  const pr = index.data?.prs.find(p => p.repo === repo && String(p.number) === prNumber)
  const run = pr?.runs.find(r => String(r.id) === runId)
  const detail = useResource<StoredRun>(run ? `/api/runs/${run.id}` : null)
  const loadedRun = detail.data
  const matchingRun = loadedRun && loadedRun.id === run?.id && loadedRun.repo === pr?.repo
    && loadedRun.pr_number === pr?.number ? loadedRun : undefined
  const finding = matchingRun?.findings.find(f => String(f.id) === findingId)
  const invalid = (repo !== null || prNumber !== null || runId !== null || findingId !== null) && !pr
    || (runId !== null || findingId !== null) && !run || !!loadedRun && !matchingRun
    || !!matchingRun && findingId !== null && !finding

  const panel = useRef<HTMLElement>(null)
  const locationKey = JSON.stringify([taskKey, project, repo, prNumber, runId, findingId])
  const previous = useRef(locationKey)
  useLayoutEffect(() => {
    if (locationKey !== previous.current) panel.current?.focus()
    previous.current = locationKey
  }, [locationKey])

  function target(selection: Selection = {}) {
    const next = new URLSearchParams(params)
    for (const [name, value] of Object.entries({
      reviewRepo: selection.repo, reviewPr: selection.pr, reviewRun: selection.run,
      reviewFinding: selection.finding,
    })) {
      if (value == null) next.delete(name)
      else next.set(name, String(value))
    }
    return { search: next.toString() }
  }

  const taskParams = new URLSearchParams(target().search)
  taskParams.delete('tab')
  const taskTarget = { search: taskParams.toString() }

  function records() {
    if (index.error) return <LoadError message={index.error} retry={index.retry} />
    if (!index.data) return <p role="status">Загружаем историю ревью…</p>
    if (invalid) {
      return <p className="tr-notice">Выбранная запись не найдена в истории этой задачи. <Link to={target()}>Все PR</Link></p>
    }
    if (!pr) {
      const noPRs = !index.data.prs.length && <p className="tr-empty">
        {index.data.graph_available ? 'Связанные PR не найдены.' : 'В доступных источниках нет связанных PR.'}
      </p>
      if (noPRs && !similarTasks.length) return noPRs
      if (presentation === 'graph') return <><ReviewGraph key={JSON.stringify([project, taskKey])}
        taskLabel={taskLabel} taskTitle={taskTitle} taskTarget={taskTarget} prs={index.data.prs}
        similarTasks={similarTasks} target={target}/>{noPRs}</>
      return <>{noPRs}{index.data.prs.map(p => <Link className="tr-row" key={p.repo + '#' + p.number} to={target({ repo: p.repo, pr: p.number })}>
        <span><strong>PR #{p.number}{p.title && ' · ' + p.title}</strong><small>{p.repo}</small></span>
        <span className="tr-row-meta">Прогоны · {p.runs.length} <span aria-hidden="true">›</span></span>
      </Link>)}{similarTasks.length > 0 && <SimilarTaskList tasks={similarTasks}/>}</>
    }
    const selectedPR = { repo: pr.repo, pr: pr.number }
    if (!run) return <>
      <div className="tr-subhead">
        <h4>Прогоны PR #{pr.number}</h4>
        {pr.url && <a href={pr.url} target="_blank" rel="noopener noreferrer">Открыть PR ↗</a>}
      </div>
      {pr.title && <p className="tr-pr-title">{pr.title}</p>}
      <p className="tr-sources">Источники связи · {pr.sources.map(s => sourceLabels[s] ?? s).join(', ')}</p>
      {!pr.runs.length && <p className="tr-empty">Для этого PR прогонов ревью пока нет.</p>}
      {pr.runs.map(r => <Link className="tr-row" key={r.id} to={target({ ...selectedPR, run: r.id })}>
        <span><strong>Прогон #{r.id}</strong><small>{fmtDatetime(r.created_at)} · {runLabels[r.status] ?? r.status}{r.dry_run && ' · Без публикации'}</small></span>
        <span className="tr-row-meta">Замечания · {r.findings_count} <span aria-hidden="true">›</span></span>
      </Link>)}
      <PeerPRs pr={pr} taskKey={index.data.key} project={index.data.project}/>
      {!!pr.related_tasks?.length && <section className="tr-related">
        <h4>Другие задачи этого PR</h4>
        {pr.related_tasks.map(task => <Link className="tr-row" key={JSON.stringify([task.project, task.key])} to={relatedTaskTarget(task)}>
          <span><strong>{task.label || task.key}</strong>{task.title && <small>{task.title}</small>}</span>
          <span className="tr-arrow" aria-hidden="true">›</span>
        </Link>)}
      </section>}
    </>
    if (detail.error) return <LoadError message={detail.error} retry={detail.retry} />
    if (!matchingRun) return <p role="status">Загружаем замечания…</p>
    if (finding) return <FindingDetail finding={finding} run={matchingRun} />
    return <>
      <h4>Замечания прогона #{run.id}</h4>
      {!matchingRun.findings.length && <p className="tr-empty">В прогоне нет сохранённых замечаний.</p>}
      {matchingRun.findings.map(f => <Link className="tr-row" key={f.id}
        to={target({ ...selectedPR, run: run.id, finding: f.id })}>
        <span>
          <strong>{f.file || `Замечание #${f.id}`}{f.line != null && `:${f.line}`}</strong>
          <small>{f.outcome ? outcomeText(f, matchingRun) : 'Исход не записан'}</small>
        </span>
        <span className="tr-arrow" aria-hidden="true">›</span>
      </Link>)}
    </>
  }

  return <section ref={panel} tabIndex={-1} className="task-paper task-reviews" aria-label="Связанные PR и ревью">
    <div className="tr-header">
      <h2><GitBranch aria-hidden="true" size={19}/>Связанные PR и ревью</h2>
      {index.data && <span className="tr-count" aria-label={`Количество PR: ${index.data.prs.length}`}>{index.data.prs.length}</span>}
      {(!!index.data?.prs.length || !!similarTasks.length) && !pr && !invalid && <div className="tr-views" role="group" aria-label="Представление связей">
        <button type="button" aria-pressed={presentation === 'graph'} onClick={() => setPresentation('graph')}><Network size={14}/>Граф</button>
        <button type="button" aria-pressed={presentation === 'list'} onClick={() => setPresentation('list')}><List size={14}/>Список</button>
      </div>}
    </div>
    {index.data && !index.data.graph_available && <p className="tr-notice tr-graph-notice" role="status">Граф задач Neo4j недоступен. Часть связей с PR и другими задачами может отсутствовать.</p>}
    {pr && <nav className="tr-crumbs" aria-label="Навигация по ревью">
      <Link to={taskTarget}>К задаче</Link><span aria-hidden="true">/</span>
      <Link to={target()}>Все PR</Link><span aria-hidden="true">/</span>
      <Link to={target({ repo: pr.repo, pr: pr.number })} aria-current={!run ? 'page' : undefined}>
        {pr.repo} #{pr.number}
      </Link>
      {run && <>
        <span aria-hidden="true">/</span>
        <Link to={target({ repo: pr.repo, pr: pr.number, run: run.id })} aria-current={!finding ? 'page' : undefined}>
          Прогон #{run.id}
        </Link>
      </>}
      {finding && <><span aria-hidden="true">/</span><span>Замечание #{finding.id}</span></>}
    </nav>}
    {records()}
  </section>
}
