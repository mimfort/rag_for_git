import { useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CalendarDays, CircleAlert, FolderOpen } from 'lucide-react'
import './analytics.css'

const periods = [['7', '7 дней'], ['30', '30 дней'], ['90', '90 дней'], ['365', 'Год'], ['all', 'Всё время']] as const

export function usePeriod() {
  const [params, setParams] = useSearchParams()
  const days = periods.find(([value]) => value === params.get('days'))?.[0] ?? 'all'
  function select(value: string) {
    const next = new URLSearchParams(params)
    next.set('days', value)
    setParams(next)
  }
  return { days, select }
}

export function Header({ title, summary, days, select }: {
  title: string; summary: string; days: string; select: (value: string) => void
}) {
  return <header className="an-header"><h1>{title}</h1><p>{summary}</p>
    <div className="an-period" role="group" aria-label="Период отчёта">
      <CalendarDays size={16} aria-hidden="true"/>
      {periods.map(([p, label]) => <button key={p} type="button" aria-pressed={p === days}
        onClick={() => select(p)}>{label}</button>)}
    </div>
  </header>
}

export function State({ title, children, retry, loading }: {
  title: string; children?: ReactNode; retry?: () => void; loading?: boolean
}) {
  const Icon = retry ? CircleAlert : FolderOpen
  return <div className="an-state" role={retry ? 'alert' : 'status'}>
    {loading ? <span className="an-spinner" aria-hidden="true"/> : <Icon size={24} aria-hidden="true"/>}
    <div><h2>{title}</h2>{children && <div className="an-state-body">{children}</div>}
      {retry && <button className="an-action" type="button" onClick={retry}>Повторить запрос</button>}
    </div>
  </div>
}

export function Metric({ title, value, note }: { title: string; value: string; note: string }) {
  return <div className="an-metric"><dt>{title}</dt><dd>{value}</dd><small>{note}</small></div>
}

export function Ranked({ title, items, note }: {
  title: string; items: { label: string; value: number; color?: string }[]; note?: string
}) {
  const [all, setAll] = useState(false)
  const max = Math.max(...items.map(item => item.value), 1)
  return <section className="an-card"><h2>{title}</h2>{note && <p className="an-note">{note}</p>}
    {items.length ? <ul className="an-ranks">{(all ? items : items.slice(0, 7)).map(item =>
      <li key={item.label}><span>{item.label}</span><b>{item.value.toLocaleString('ru-RU')}</b>
        <div aria-hidden="true"><i style={{width: `${100 * item.value / max}%`, background: item.color}}/></div>
      </li>)}</ul> : <p className="an-muted">В выбранном периоде записей нет.</p>}
    {items.length > 7 && <button className="an-action" onClick={() => setAll(!all)}>{all ? 'Свернуть' : `Показать все (${items.length})`}</button>}
  </section>
}

export function dateLabel(iso: string, year = false) {
  return new Date(iso).toLocaleDateString('ru-RU', { timeZone: 'UTC', day: 'numeric', month: 'short',
    ...(year ? { year: 'numeric' as const } : {}) })
}

export const tipStyle = { background: '#fff', border: '1px solid #d5e0dc', borderRadius: 8,
  color: '#193633', fontSize: 12, boxShadow: '0 4px 16px #173a3020' }
