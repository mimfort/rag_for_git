import { Check, ChevronDown, FolderGit2, GitPullRequest } from 'lucide-react'
import { useResource } from '../workspace'

export type Repository = {
  repo: string; projects: string[]; clone_available: boolean; sources: string[]
  task_count: number | null; run_count: number | null; brief_only_count?: number
}

export function useRepositories() {
  return useResource<{ repositories: Repository[] }>('/api/tasks/repositories')
}

export function RepoSelect({ repos, value, choose }: { repos: Repository[]; value: string; choose: (repo: string) => void }) {
  return <label className="repo-select"><FolderGit2 size={15} aria-hidden="true"/>
    <select aria-label="Репозиторий" value={value} onChange={event => choose(event.target.value)}>
      <option value="">Все репозитории{repos.length > 0 && ' (' + repos.length + ')'}</option>
      {value && !repos.some(r => r.repo === value) && <option>{value}</option>}
      {repos.map(r => <option key={r.repo}>{r.repo}</option>)}
    </select><ChevronDown size={13} aria-hidden="true"/>
  </label>
}

export function RepositoryCards({ repos, value, choose }: { repos: Repository[]; value: string; choose: (repo: string) => void }) {
  const projects = repos.filter(r => (r.task_count ?? 0) > 0 || r.clone_available)
  const featured = (projects.length ? projects : repos).slice(0, 3)
  const selected = repos.find(r => r.repo === value)
  if (selected && !featured.includes(selected)) {
    if (featured.length >= 3) featured[2] = selected; else featured.push(selected)
  }
  return <section className="repository-section" aria-label="Выбор репозитория">
    <div className="repository-heading"><h2>Репозитории</h2><RepoSelect repos={repos} value={value} choose={choose}/></div>
    <div className="repository-cards">{featured.map(r => {
      const slash = r.repo.lastIndexOf('/')
      return <button key={r.repo} type="button" className={'repository-card' + (r.repo === value ? ' chosen' : '')}
        aria-label={r.repo} aria-pressed={r.repo === value} onClick={() => choose(r.repo === value ? '' : r.repo)}>
        <span className="repository-id"><span className="repo-glyph"><FolderGit2 size={20}/></span>
          <span className="repository-name"><small>{slash >= 0 ? r.repo.slice(0, slash) : 'Репозиторий'}</small><strong>{r.repo.slice(slash + 1)}</strong></span>
          {value === r.repo && <Check size={16} className="repo-check"/>}</span>
        <span className="repository-counts"><span>Задач <b>{r.task_count ?? '—'}</b></span><span><GitPullRequest size={12}/>Прогонов <b>{r.run_count ?? '—'}</b></span>
          {(r.brief_only_count ?? 0) > 0 && <span title="Сохранённые брифы без карточки в индексе">Из брифов <b>{r.brief_only_count}</b></span>}
          {r.clone_available && <span className="repo-connected">Код подключён</span>}</span>
      </button>
    })}</div>
  </section>
}
