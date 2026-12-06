import { useLayoutEffect, useRef, useState } from 'react'
import { Link, type To } from 'react-router-dom'
import { Activity, CircleDot, GitPullRequest, type LucideIcon } from 'lucide-react'
import { fmtDate } from '../utils'
import './review-graph.css'

type ReviewRun = { id: number; created_at: string; status: string; findings_count: number; dry_run?: boolean }
export type RelatedTask = { key: string; project: string; label: string; title: string | null }
export type PullRequest = {
  repo: string
  number: number
  title?: string | null
  url: string | null
  sources: string[]
  runs: ReviewRun[]
  related_tasks?: RelatedTask[]
}
export type Selection = { repo?: string; pr?: number; run?: number; finding?: number }

export const runLabels: Record<string, string> = {
  ok: 'Завершён', error: 'Ошибка', draft_skip: 'Черновик пропущен',
}

export function relatedTaskTarget(task: RelatedTask) {
  return '/tasks/' + encodeURIComponent(task.key) + '?' + new URLSearchParams({ project: task.project, tab: 'review' })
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
    if (vertical) {
      const rail = a.left - box.left + 9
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
    to={href}>
    <span className="rg-icon"><Icon size={16} aria-hidden="true"/></span>
    <span className="rg-node-text"><strong>{label}</strong>
      {description && <span className="rg-description">{description}</span>}
      {meta && <small>{meta}</small>}
      {note && <small className="rg-no-runs">{note}</small>}
    </span>
  </Link>
}

type GraphProps = {
  taskLabel: string; taskTitle: string; taskTarget: To; prs: PullRequest[]
  target: (selection: Selection) => To
}

export default function ReviewGraph({ taskLabel, taskTitle, taskTarget, prs, target }: GraphProps) {
  const canvas = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState<Edge[]>([])
  const [active, setActive] = useState<string>()
  useLayoutEffect(() => {
    const el = canvas.current
    if (!el) return
    const redraw = () => setEdges(connections(el))
    redraw()
    const observer = new ResizeObserver(redraw)
    observer.observe(el)
    el.querySelectorAll('[data-node]').forEach(node => observer.observe(node))
    return () => observer.disconnect()
  }, [prs, taskLabel, taskTitle])

  function highlight(target: EventTarget | null) {
    setActive(target instanceof Element ? target.closest<HTMLElement>('[data-node]')?.dataset.node : undefined)
  }

  return <div className="rg-frame" role="group" aria-label="Граф связей задачи">
    <div className="rg-legend" aria-label="Типы узлов">
      <span className="rg-key-task"><CircleDot/>Задача</span>
      <span className="rg-key-pr"><GitPullRequest/>PR</span>
      {prs.some(p => p.runs.length > 0) && <span className="rg-key-run"><Activity/>Прогон ревью</span>}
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
      <GraphNode id="task" kind="root" icon={CircleDot} href={taskTarget}
        label={taskLabel} description={taskTitle}/>
      <div className="rg-branches">
        {prs.map(pr => {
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
      </div>
    </div>
  </div>
}
