import { useLayoutEffect, useRef, useState } from 'react'
import { Link, type To } from 'react-router-dom'
import { Activity, ChevronRight, CircleDot, GitPullRequest, Waypoints, type LucideIcon } from 'lucide-react'
import { fmtDate } from '../utils'
import './review-graph.css'

type ReviewRun = { id: number; created_at: string; status: string; findings_count: number; dry_run?: boolean }
export type RelatedTask = { key: string; project: string; label: string; title: string | null }
export type SimilarTask = RelatedTask & { score: number; rank: number }
const similarityScore = new Intl.NumberFormat('ru-RU', { maximumSignificantDigits: 3 })
export const similarityTitle = 'Похожие по смыслу · RRF'
export const similarityNote = 'RRF объединяет порядок результатов поиска по словам и векторам.'
export function similarityMeta(task: SimilarTask) {
  return `Место ${task.rank} · RRF ${similarityScore.format(task.score)}`
}

type PeerPR = { repo: string; number: number; title: string | null; url: string | null; via_tasks: RelatedTask[] }
export type PullRequest = {
  repo: string
  number: number
  title?: string | null
  url: string | null
  sources: string[]
  runs: ReviewRun[]
  related_tasks?: RelatedTask[]
  peer_prs?: PeerPR[]
  peer_prs_more?: boolean
}
export type Selection = { repo?: string; pr?: number; run?: number; finding?: number }

export const runLabels: Record<string, string> = {
  ok: 'Завершён', error: 'Ошибка', draft_skip: 'Черновик пропущен',
}

export function relatedTaskTarget(task: RelatedTask, pr?: { repo: string; number: number }) {
  const params = new URLSearchParams({ project: task.project, tab: 'review' })
  if (pr) {
    params.set('reviewRepo', pr.repo)
    params.set('reviewPr', String(pr.number))
  }
  return '/tasks/' + encodeURIComponent(task.key) + '?' + params
}

type Edge = { from: string; to: string; path: string; x: number; y: number; kind: string }

/** Измеряем HTML-узлы после переноса строк, изменения ширины или загрузки шрифта. */
function connections(canvas: HTMLElement): Edge[] {
  const box = canvas.getBoundingClientRect()
  const vertical = getComputedStyle(canvas).getPropertyValue('--graph-vertical').trim() === '1'
  const nodes = Array.from(canvas.querySelectorAll<HTMLElement>('[data-node]'))
  const rects = new Map(nodes.map(node => [node.dataset.node, node.getBoundingClientRect()]))
  const edges: Edge[] = []
  for (const node of nodes) {
    const { node: to, parent: from, kind } = node.dataset
    if (!from || !to || !kind) continue
    const a = rects.get(from), b = rects.get(to)
    if (!a || !b) continue
    const x = b.left - box.left, y = b.top + b.height / 2 - box.top
    let path: string
    if (vertical || kind === 'similar') {
      const rail = a.left - box.left + (kind === 'similar' ? 16 : 7)
      path = `M ${rail} ${a.bottom - box.top} V ${y - 6} Q ${rail} ${y} ${rail + 6} ${y} H ${x}`
    } else {
      const start = a.right - box.left, top = a.top + a.height / 2 - box.top
      const mid = (start + x) / 2
      path = `M ${start} ${top} C ${mid} ${top}, ${mid} ${y}, ${x} ${y}`
    }
    edges.push({ from, to, path, x, y, kind })
  }
  return edges
}

type NodeProps = {
  id: string; parent?: string; kind: string; icon: LucideIcon; href: To
  label: string; description?: string | null; meta?: string; note?: string
}
function GraphNode({ id, parent, kind, icon: Icon, href, label, description, meta, note }: NodeProps) {
  return <Link className={'rg-node rg-' + kind} data-node={id} data-parent={parent} data-kind={kind}
    to={href} title={kind === 'pr' ? 'Открыть прогоны и связи PR' : undefined}>
    <span className="rg-icon"><Icon size={16} aria-hidden="true"/></span>
    <span className="rg-node-text"><strong>{label}</strong>
      {description && <span className="rg-description">{description}</span>}
      {meta && <small>{meta}</small>}
      {note && <small className="rg-no-runs">{note}</small>}
    </span>
    {kind === 'pr' && <ChevronRight className="rg-open" size={14} aria-hidden="true"/>}
  </Link>
}

type GraphProps = {
  taskLabel: string; taskTitle: string; taskTarget: To; prs: PullRequest[]; similarTasks: SimilarTask[]
  target: (selection: Selection) => To
}

// При равенстве сохраняется исходный порядок API внутри каждой группы.
function compareBranches(a: PullRequest, b: PullRequest) {
  return Number(!!b.runs.length) - Number(!!a.runs.length)
    || Number(!!b.related_tasks?.length) - Number(!!a.related_tasks?.length)
    || Number(b.runs.some(run => run.findings_count > 0)) - Number(a.runs.some(run => run.findings_count > 0))
}

export default function ReviewGraph({ taskLabel, taskTitle, taskTarget, prs, similarTasks, target }: GraphProps) {
  const canvas = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState<Edge[]>([])
  const [active, setActive] = useState<string>()
  const [allSimilar, setAllSimilar] = useState(false)
  const [allBranches, setAllBranches] = useState(false)
  const visibleSimilar = allSimilar ? similarTasks : similarTasks.slice(0, 2)
  const orderedBranches = [...prs].sort(compareBranches)
  const branches = allBranches ? orderedBranches : orderedBranches.slice(0, 2)
  useLayoutEffect(() => {
    const el = canvas.current
    if (!el) return
    const redraw = () => setEdges(connections(el))
    redraw()
    const observer = new ResizeObserver(redraw)
    observer.observe(el)
    el.querySelectorAll('[data-node]').forEach(node => observer.observe(node))
    return () => observer.disconnect()
  }, [prs, similarTasks, allSimilar, allBranches, taskLabel, taskTitle])

  function highlight(target: EventTarget | null) {
    setActive(target instanceof Element ? target.closest<HTMLElement>('[data-node]')?.dataset.node : undefined)
  }

  return <div className={'rg-frame' + (prs.length ? '' : ' rg-no-prs')} role="group" aria-label="Граф связей задачи">
    <div className="rg-legend" aria-label="Типы узлов">
      <span className="rg-key-task"><CircleDot/>Задача</span>
      {prs.length > 0 && <span className="rg-key-pr"><GitPullRequest/>PR</span>}
      {prs.some(p => p.runs.length > 0) && <span className="rg-key-run"><Activity/>Прогон ревью</span>}
      {similarTasks.length > 0 && <span className="rg-key-similar"><i aria-hidden="true"/>Смысловая близость</span>}
    </div>
    <div ref={canvas} className="rg-canvas"
      onFocus={e => highlight(e.target)} onBlur={e => highlight(e.relatedTarget)}
      onPointerOver={e => highlight(e.target)} onPointerLeave={() => highlight(document.activeElement)}>
      <svg className="rg-edges" aria-hidden="true" focusable="false">
        {edges.map(edge => <g key={edge.to} data-kind={edge.kind}
          className={edge.from === active || edge.to === active ? 'rg-lit' : undefined}>
          <path d={edge.path}/><circle cx={edge.x} cy={edge.y} r={2.2}/>
        </g>)}
      </svg>
      <div className="rg-task-context">
        <GraphNode id="task" kind="root" icon={CircleDot} href={taskTarget} label={taskLabel} description={taskTitle}/>
        {similarTasks.length > 0 && <section className="rg-similarities" aria-label={similarityTitle}>
          <h3>{similarityTitle}</h3>
          {visibleSimilar.map(task => <GraphNode key={JSON.stringify([task.project, task.key])}
            id={JSON.stringify(['similar', task.project, task.key])} parent="task" kind="similar" icon={Waypoints}
            href={relatedTaskTarget(task)} label={task.label || task.key} description={task.title} meta={similarityMeta(task)}/>)}
          {similarTasks.length > 2 && <button className="rg-more" type="button" aria-expanded={allSimilar}
            onClick={() => setAllSimilar(!allSimilar)}>{allSimilar ? 'Свернуть' : `Ещё ${similarTasks.length - 2}`}</button>}
        </section>}
      </div>
      <div className="rg-branches">
        {branches.map(pr => {
          const id = pr.repo + '#' + pr.number
          const selection = { repo: pr.repo, pr: pr.number }
          return <div className="rg-branch" key={id} role="group" aria-label={'Связи ' + id}>
            <GraphNode id={id} parent="task" kind="pr" icon={GitPullRequest} href={target(selection)}
              label={'PR #' + pr.number} description={pr.title} meta={pr.repo}
              note={pr.runs.length ? undefined : 'Прогонов ревью пока нет'}/>
            <div className="rg-leaves">
              {pr.runs.map(run => <GraphNode key={run.id} id={id + ':run:' + run.id} parent={id} kind="run"
                icon={Activity} href={target({ ...selection, run: run.id })} label={'Прогон #' + run.id}
                description={(runLabels[run.status] ?? run.status) + (run.dry_run ? ' · Без публикации' : '')}
                meta={fmtDate(run.created_at) + ' · замечаний ' + run.findings_count}/>)}
              {(pr.related_tasks ?? []).map(task => <GraphNode key={JSON.stringify([task.project, task.key])}
                id={JSON.stringify([id, task.project, task.key])} parent={id} kind="task" icon={CircleDot}
                href={relatedTaskTarget(task)} label={task.label || task.key} description={task.title}/>)}
            </div>
          </div>
        })}
        {prs.length > 2 && <button className="rg-more rg-more-prs" type="button" aria-expanded={allBranches}
          onClick={() => setAllBranches(!allBranches)}>{allBranches ? 'Свернуть список PR' : `Показать ещё ${prs.length - 2} PR`}</button>}
      </div>
    </div>
    {similarTasks.length > 0 && <p className="rg-footnote">{similarityNote}</p>}
  </div>
}
