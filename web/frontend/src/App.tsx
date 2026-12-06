import { lazy, Suspense, useEffect, useState } from 'react'
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { Activity, ChartNoAxesCombined, ChevronRight, ClipboardList, GitPullRequest, History, Layers3, Menu, Monitor, Search, X } from 'lucide-react'
import Runs from './pages/Runs'
import RunDetail from './pages/RunDetail'
import Tasks from './pages/Tasks'
import TaskPage from './pages/TaskPage'
import { displayKey, recentTasks, taskPath } from './workspace'
import './workspace.css'

const Dashboard = lazy(() => import('./pages/Dashboard'))
const Quality = lazy(() => import('./pages/Quality'))

const destinations = [
  { to: '/', label: 'Задачи', Icon: ClipboardList },
  { to: '/runs', label: 'Прогоны ревью', Icon: GitPullRequest },
  { to: '/quality', label: 'Качество брифов', Icon: ChartNoAxesCombined },
  { to: '/overview', label: 'Статистика ревью', Icon: Activity },
]

function Workspace() {
  const location = useLocation()
  const navigate = useNavigate()
  const [menu, setMenu] = useState(false)
  const [recent, setRecent] = useState(recentTasks)
  const detail = location.pathname.startsWith('/tasks/')
  const current = detail ? destinations[0] : destinations.find(d => d.to === location.pathname ||
    (d.to !== '/' && location.pathname.startsWith(d.to + '/'))) ?? destinations[0]
  useEffect(() => { setMenu(false); setRecent(recentTasks()) }, [location.pathname, location.search])
  useEffect(() => {
    const refresh = () => setRecent(recentTasks())
    window.addEventListener('reviewer-task-opened', refresh)
    return () => window.removeEventListener('reviewer-task-opened', refresh)
  }, [])
  useEffect(() => {
    if (!menu) return
    const close = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [menu])
  return (
    <div className="work-shell">
      <a className="skip-link" href="#work-main">К содержанию</a>
      <aside className={'work-rail' + (menu ? ' open' : '')}>
        <div className="brand-line"><Link to="/" className="work-brand" aria-label="Reviewer — задачи"><span className="logo-tile"><Layers3 size={22} strokeWidth={2.2} /></span>reviewer</Link>
          <button type="button" className="menu-toggle" aria-label={menu ? 'Закрыть меню' : 'Открыть меню'} aria-controls="rail-content" aria-expanded={menu} onClick={() => setMenu(!menu)}>{menu ? <X/> : <Menu/>}</button></div>
        <div id="rail-content" className="rail-content">
          <nav aria-label="Основная навигация">{[
            { label: 'Рабочая область', links: destinations.slice(0, 2) },
            { label: 'Аналитика', links: destinations.slice(2) },
          ].map(group => <div className="rail-section" key={group.label}>
            <div className="rail-caption">{group.label}</div>{group.links.map(({ to, label, Icon }) =>
              <NavLink key={to} to={to} end={to === '/'} className={'rail-link' + (current.to === to ? ' selected' : '')}
                aria-current={current.to === to ? 'page' : undefined}>
                <Icon size={18}/>{label}
              </NavLink>)}</div>)}</nav>
          {recent.length > 0 && <div className="recent-block"><div className="rail-caption"><History size={13}/> Недавно открытые</div>
            {recent.map(t => <Link className="recent-link" key={t.project + t.key} to={taskPath(t)} title={t.title}><span>{displayKey(t)}</span><span>{t.title}</span></Link>)}
          </div>}
        </div>
        <div className="rail-host"><Monitor size={15}/><span>Локальная панель</span></div>
      </aside>
      <div className={'workspace-pane' + (detail || location.pathname === '/' || location.pathname === '/tasks' ? '' : ' legacy-page')}>
        <header className="work-top"><Layers3 size={16}/> <span>Рабочая область</span><ChevronRight size={13}/>
          {detail ? <><Link to="/">Задачи</Link><ChevronRight size={13}/><strong>Карточка задачи</strong></> : <strong>{current.label}</strong>}
          {location.pathname !== '/' && location.pathname !== '/tasks' && <button className="header-search" aria-label="Поиск задач" onClick={() => navigate('/tasks', { state: { focusSearch: true } })}><Search size={14}/><span>Поиск задач</span></button>}
        </header>
        <main className="work-main" id="work-main" tabIndex={-1}>
          <Suspense fallback={<p role="status">Загрузка…</p>}><Routes>
            <Route path="/" element={<Tasks/>}/>
            <Route path="/tasks" element={<Tasks/>}/>
            <Route path="/tasks/:taskKey" element={<TaskPage/>}/>
            <Route path="/runs" element={<Runs/>}/>
            <Route path="/runs/:id" element={<RunDetail/>}/>
            <Route path="/quality" element={<Quality/>}/>
            <Route path="/overview" element={<Dashboard/>}/>
            <Route path="*" element={<Navigate to="/" replace/>}/>
          </Routes></Suspense>
        </main>
      </div>
    </div>
  )
}

export default function App() { return <BrowserRouter><Workspace/></BrowserRouter> }
