import { useState, useEffect } from 'react'
import { useParams, Link } from 'react-router-dom'
import { fetchRun, type RunDetail as RunDetailType, type Finding } from '../api'
import { fmtDatetime, fmtDuration, fmtUnits, shortSha } from '../utils'
import TraceView from './TraceView'

// ─── Badges & mini-components ────────────────────────────────────────────────

function StatusBadge({ status }: { status: RunDetailType['status'] }) {
  if (status === 'ok')         return <span className="badge badge-ok">ok</span>
  if (status === 'error')      return <span className="badge badge-error">error</span>
  if (status === 'draft_skip') return <span className="badge badge-draft">draft_skip</span>
  return <span className="badge">{status}</span>
}

function SeverityBadge({ sev }: { sev: string }) {
  const cls =
    sev === 'critical' ? 'badge-critical' :
    sev === 'high'     ? 'badge-high'     :
    sev === 'medium'   ? 'badge-medium'   : 'badge-low'
  return <span className={`badge ${cls}`}>{sev}</span>
}

function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round(value * 100)
  const color =
    pct >= 80 ? 'var(--ok)' :
    pct >= 50 ? 'var(--amber)' :
    'var(--text-muted)'
  return (
    <div className="confidence-bar-wrap">
      <div className="confidence-bar">
        <div className="confidence-bar-fill" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="confidence-val">{pct}%</span>
    </div>
  )
}

// ─── Usage Table ─────────────────────────────────────────────────────────────

const STAGE_LABELS: Record<string, string> = {
  analyze:    'Анализ',
  verify:     'Верификация',
  synthesize: 'Синтез',
}

const legacyColumns = [
  ['calls', 'Вызовов'], ['input_tokens', 'Вход'], ['output_tokens', 'Выход'],
  ['cache_read_tokens', 'Чтение кэша'], ['cost', 'Расход, усл. ед.'],
]
const tokenColumns = [
  ['fresh_in', 'Вход'], ['output', 'Выход'], ['cache_read', 'Чтение кэша'], ['cache_write', 'Запись кэша'],
]

function isBucket(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function UsageTable({ usage, totalCost }: Pick<RunDetailType, 'usage'> & { totalCost: number | null }) {
  const nested = isBucket(usage?.by_stage)
  const columns = nested ? tokenColumns : legacyColumns
  const buckets = nested ? usage?.by_stage : usage
  const rows = Object.entries(isBucket(buckets) ? buckets : {}).flatMap(([stage, bucket]) => {
    if (!isBucket(bucket) || !columns.some(([key]) => typeof bucket[key] === 'number')) return []
    return [{ stage, cells: columns.map(([key]) => typeof bucket[key] === 'number' ? bucket[key] : null) }]
  })
  if (!rows.length) return <p className="usage-empty">Расход по этапам не записан.</p>
  return <div style={{ overflowX: 'auto' }}><table>
    <thead><tr><th>Этап</th>{columns.map(([key, title]) => <th key={key}>{title}</th>)}</tr></thead>
    <tbody>{rows.map(({ stage, cells }) => <tr key={stage}><td>{STAGE_LABELS[stage] ?? stage}</td>
      {cells.map((v, i) => <td className="td-mono" key={columns[i][0]}>{v?.toLocaleString('ru-RU') ?? '—'}</td>)}</tr>)}
      <tr className="usage-row-total"><td>Итого</td>{columns.map(([key], i) => {
        const values = rows.map(r => r.cells[i])
        const total = key === 'cost' ? totalCost : values.every(v => v !== null) ? values.reduce((a,b) => a+b, 0) : null
        return <td className="td-mono" key={key}>{total?.toLocaleString('ru-RU') ?? '—'}</td>
      })}</tr>
    </tbody>
  </table></div>
}

// ─── Findings Table ──────────────────────────────────────────────────────────

function FindingsTable({ findings }: { findings: Finding[] }) {
  if (findings.length === 0) {
    return (
      <div className="state-center" style={{ padding: '32px 24px' }}>
        <div className="state-icon" style={{ fontSize: 22 }}>○</div>
        <div className="state-msg">Нет находок</div>
      </div>
    )
  }

  return (
    <div style={{ overflowX: 'auto' }}>
      <table>
        <thead>
          <tr>
            <th>Файл : Строка</th>
            <th>Категория</th>
            <th>Серьёзность</th>
            <th>Уверенность</th>
            <th>Вердикт</th>
            <th>Размещение</th>
            <th>Сообщение</th>
          </tr>
        </thead>
        <tbody>
          {findings.map(f => (
            <tr key={f.id}>
              <td className="td-mono" style={{ color: 'var(--indigo)', fontSize: 11 }}>
                {f.file}
                {f.line != null && <span style={{ color: 'var(--text-muted)' }}>:{f.line}</span>}
              </td>
              <td>
                <span className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  {f.category}
                </span>
              </td>
              <td><SeverityBadge sev={f.severity} /></td>
              <td><ConfidenceBar value={f.confidence} /></td>
              <td>
                {f.is_real
                  ? <span style={{ color: 'var(--ok)', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>реальная</span>
                  : <span style={{ color: 'var(--text-muted)', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>отклонена</span>
                }
              </td>
              <td>
                {f.inline
                  ? <span style={{ color: 'var(--amber)', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>inline</span>
                  : <span style={{ color: 'var(--text-muted)', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>сводка</span>
                }
              </td>
              <td style={{ maxWidth: 320, fontSize: 12, color: 'var(--text-secondary)' }}>
                <span className="truncate" style={{ display: 'block' }}>{f.message}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ─── Overview Tab ────────────────────────────────────────────────────────────

function OverviewTab({ run }: { run: RunDetailType }) {
  return (
    <>
      {run.error_text && (
        <div className="error-block">
          <div className="error-block-title">Текст ошибки</div>
          {run.error_text}
        </div>
      )}

      <div className="section-card anim-1">
        <div className="section-card-header">
          <div className="section-title" style={{ margin: 0, border: 0, padding: 0 }}>
            Использование токенов по этапам
          </div>
        </div>
        <UsageTable usage={run.usage} totalCost={run.total_cost} />
      </div>

      <div className="section-card anim-2">
        <div className="section-card-header">
          <div className="section-title" style={{ margin: 0, border: 0, padding: 0 }}>
            Находки ({run.findings.length})
          </div>
        </div>
        <FindingsTable findings={run.findings} />
      </div>
    </>
  )
}

// ─── Main RunDetail ──────────────────────────────────────────────────────────

type TabId = 'overview' | 'trace'

export default function RunDetail() {
  const { id }    = useParams<{ id: string }>()
  const [run,     setRun]     = useState<RunDetailType | null>(null)
  const [loading, setLoading] = useState(true)
  const [error,   setError]   = useState<string | null>(null)
  const [tab,     setTab]     = useState<TabId>('overview')

  useEffect(() => {
    if (!id) return
    setLoading(true)
    setError(null)
    fetchRun(Number(id))
      .then(setRun)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false))
  }, [id])

  if (loading) {
    return (
      <div className="state-center">
        <div className="spinner" />
        <div className="state-msg">Загрузка прогона…</div>
      </div>
    )
  }

  if (error) {
    return (
      <div>
        <Link to="/runs" className="back-link">← Прогоны</Link>
        <div className="state-center">
          <div className="state-icon">⚠</div>
          <div className="state-msg">Ошибка</div>
          <div className="state-detail">{error}</div>
        </div>
      </div>
    )
  }

  if (!run) return null

  const ghUrl = `https://github.com/${run.repo}/pull/${run.pr_number}`

  return (
    <div>
      <Link to="/runs" className="back-link">← Прогоны</Link>

      {/* Header */}
      <div className="detail-header">
        <div className="detail-title-row">
          <a href={ghUrl} target="_blank" rel="noopener noreferrer" className="detail-pr-link">
            {run.repo}<span style={{ color: 'var(--text-muted)' }}>#{run.pr_number}</span>
          </a>
          <StatusBadge status={run.status} />
          {run.dry_run && <span className="badge badge-dry">dry-run</span>}
        </div>

        <div className="detail-meta-grid">
          <div className="detail-meta-item">
            <span className="meta-label">Создан</span>
            <span className="meta-value">{fmtDatetime(run.created_at)}</span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Base SHA</span>
            <span className="meta-value" style={{ color: 'var(--indigo)' }}>{shortSha(run.base_sha)}</span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Head SHA</span>
            <span className="meta-value" style={{ color: 'var(--teal)' }}>{shortSha(run.head_sha)}</span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Модель (анализ)</span>
            <span className="meta-value">{run.model}</span>
          </div>
          {run.model_verify && (
            <div className="detail-meta-item">
              <span className="meta-label">Модель (verify)</span>
              <span className="meta-value">{run.model_verify}</span>
            </div>
          )}
          <div className="detail-meta-item">
            <span className="meta-label">Длительность</span>
            <span className="meta-value">{fmtDuration(run.duration_ms)}</span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Файлы</span>
            <span className="meta-value">
              {run.files_reviewed} обработано
              {run.files_skipped > 0 && `, ${run.files_skipped} пропущено`}
              {run.files_failed  > 0 && `, ${run.files_failed} с ошибкой`}
            </span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Находки</span>
            <span className="meta-value">
              {run.findings_kept} из {run.findings_analyzed}
              <span style={{ color: 'var(--text-muted)' }}> (отсев: {run.verify_rejected})</span>
            </span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Комментарии</span>
            <span className="meta-value">{run.comments_inline} inline, {run.comments_summary} в сводке</span>
          </div>
          <div className="detail-meta-item">
            <span className="meta-label">Итого, усл. ед.</span>
            <span className="meta-value" style={{ color: 'var(--amber)' }}>
              {fmtUnits(run.total_cost)}
            </span>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="tabs-container">
        <div className="tabs-header">
          <button
            className={`tab-btn${tab === 'overview' ? ' active' : ''}`}
            onClick={() => setTab('overview')}
          >
            Обзор
          </button>
          <button
            className={`tab-btn${tab === 'trace' ? ' active' : ''}`}
            onClick={() => setTab('trace')}
          >
            Трейс
          </button>
        </div>

        {tab === 'overview' && <OverviewTab run={run} />}
        {tab === 'trace'    && <TraceView runId={run.id} />}
      </div>
    </div>
  )
}
