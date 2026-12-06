import { useEffect, useState } from 'react'

export interface WorkTask {
  key: string
  aliases: string[]
  title: string
  status: string | null
  project: string
  url: string | null
  repos?: string[]
  has_brief?: boolean | null
  origin?: 'brief' | 'index'
}
export interface Citation {
  id: number
  section: 'code' | 'test_exemplars'
  path: string
  line: number | null
  reason?: string | null
  available: boolean
}
export interface TaskDetail {
  task: WorkTask & { description: string }
  repos: string[]
  repo: string | null
  brief: {
    status: 'available' | 'missing' | 'unavailable' | 'select_repo'
    path: string | null
    text: string | null
    archived_at?: string | null
    revision_kind?: string | null
    revision: string | null
    version: string | null
    citations: Citation[]
    reason: string | null
  }
}
export interface SourceExcerpt {
  path: string
  line: number
  revision: string
  start_line: number
  lines: string[]
}

export function displayKey(task: WorkTask) {
  return task.aliases.find(alias => task.project && alias.startsWith(task.project + '-')) ?? task.key
}

export function taskPath(task: WorkTask, repo?: string) {
  // Query parameters also preserve project-less tasks from older indexes.
  const params = new URLSearchParams({ project: task.project })
  const source = repo ?? (task.origin === 'brief' && task.repos?.length === 1 ? task.repos[0] : undefined)
  if (source) params.set('repo', source)
  return '/tasks/' + encodeURIComponent(task.key) + '?' + params
}

type Result<T> = { url: string; data?: T; error?: string }
export function useResource<T>(url: string | null) {
  const [result, setResult] = useState<Result<T>>()
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!url) return
    const controller = new AbortController()
    setResult({ url })
    async function read() {
      const response = await fetch(url!, { signal: controller.signal })
      if (!response.ok) {
        const payload = await response.json().catch(() => null)
        const detail = payload?.detail
        throw new Error(typeof detail === 'string' ? detail : 'Сервер вернул ошибку ' + response.status)
      }
      return response.json() as Promise<T>
    }
    read().then(data => {
      if (!controller.signal.aborted) setResult({ url, data })
    }).catch((err: Error) => {
      if (!controller.signal.aborted) setResult({ url, error: err.message })
    })
    return () => controller.abort()
  }, [url, attempt])
  return {
    data: result?.url === url ? result?.data : undefined,
    error: result?.url === url ? result?.error : undefined,
    retry: () => setAttempt(n => n + 1),
  }
}

export function boardLink(value: string | null) {
  if (!value) return undefined
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined
  } catch { return undefined }
}

const recentKey = 'reviewer.opened-tasks.v1'
export function recentTasks(): WorkTask[] {
  try {
    const items: unknown = JSON.parse(localStorage.getItem(recentKey) ?? '[]')
    return Array.isArray(items) ? items.filter(t => t && typeof t.key === 'string' &&
      typeof t.project === 'string' && typeof t.title === 'string' && Array.isArray(t.aliases)).slice(0, 4) : []
  } catch { return [] }
}

export function rememberTask(task: WorkTask) {
  const { key, aliases, title, status, project, url, origin, repos } = task
  const rest = recentTasks().filter(t => t.key !== key || t.project !== project)
  try {
    localStorage.setItem(recentKey, JSON.stringify([{ key, aliases, title, status, project, url, origin, repos }, ...rest].slice(0, 4)))
  } catch { /* История просмотров необязательна в приватном режиме. */ }
}
