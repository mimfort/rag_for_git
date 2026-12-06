import { useEffect, useRef, useState } from 'react'

type Page<T> = { rows: T[]; hasMore: boolean; total?: number }
type Result<T> = Page<T> & { url: string; loading: boolean; error?: string }
const empty = { rows: [], hasMore: false, loading: true }

/** Keep the displayed page mounted during append. Abort outstanding reads on filter changes. */
export function usePagedList<T>(url: string, pageSize: number, read: (response: Response) => Promise<Page<T>>) {
  const [result, setResult] = useState<Result<T>>({ ...empty, url })
  const [request, setRequest] = useState({ url, offset: 0, attempt: 0 })
  const offset = request.url === url ? request.offset : 0
  const busy = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    busy.current = true
    setResult(previous => ({
      ...(offset && previous.url === url ? previous : empty), url, loading: true, error: undefined,
    }))
    async function load() {
      const endpoint = new URL(url, window.location.origin)
      endpoint.searchParams.set('offset', String(offset))
      endpoint.searchParams.set('limit', String(pageSize))
      const response = await fetch(endpoint, { signal: controller.signal })
      if (!response.ok) {
        const payload = await response.json().catch(() => null)
        throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'Ошибка сервера ' + response.status)
      }
      return read(response)
    }
    load().then(page => {
      if (controller.signal.aborted) return
      setResult(previous => ({
        ...page, url, loading: false, rows: offset ? [...previous.rows.slice(0, offset), ...page.rows] : page.rows,
      }))
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setResult(previous => ({ ...previous, loading: false, error: error.message }))
    }).finally(() => { if (!controller.signal.aborted) busy.current = false })
    return () => controller.abort()
  }, [url, offset, request.attempt, pageSize, read])

  // An old offset must never be restored by returning to a previous filter.
  useEffect(() => {
    setRequest(previous => previous.url === url ? previous : { ...previous, url, offset: 0 })
  }, [url])
  const current = result.url === url ? result : { ...empty, url, error: undefined, total: undefined }
  function next() {
    if (busy.current || current.loading || !current.hasMore) return
    busy.current = true
    setRequest(previous => ({ url, offset: current.rows.length, attempt: previous.attempt + 1 }))
  }
  function retry() {
    setRequest(previous => ({ url, offset, attempt: previous.attempt + 1 }))
  }
  return { ...current, next, retry }
}
