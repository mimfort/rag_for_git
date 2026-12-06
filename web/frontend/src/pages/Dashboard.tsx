import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, ArrowUpRight } from 'lucide-react'
import { BarChart, Bar, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Stats } from '../api'
import { useResource } from '../workspace'
import { Header, Metric, Ranked, State, dateLabel, tipStyle, usePeriod } from '../components/AnalyticsPanel'

const categories: Record<string, string> = { correctness: 'Корректность', security: 'Безопасность',
  performance: 'Производительность', style: 'Стиль', maintainability: 'Сопровождаемость', other: 'Прочее' }
const severities: Record<string, string> = { critical: 'Критическая', high: 'Высокая', medium: 'Средняя', low: 'Низкая' }
const colors: Record<string, string> = { critical: '#a94b58', high: '#ad714a', medium: '#c4a26a', low: '#7fa69e' }
const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 })
const pct = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })

function activity(stats: Stats) {
  const costs = new Map(stats.cost_over_time.map(row => [row.date, row.cost]))
  const runs = stats.runs_over_time
  if (!runs.length) return { points: [], monthly: false }
  const first = new Date(runs[0].date)
  const last = new Date(runs[runs.length - 1].date)
  const monthly = last.getTime() - first.getTime() > 150 * 86400000
  const values = new Map<string, { date: string; count: number; cost: number | null }>()
  const cursor = new Date(first)
  if (monthly) cursor.setUTCDate(1)
  while (cursor <= last) {
    const date = cursor.toISOString().slice(0, 10)
    values.set(date, { date, count: 0, cost: null })
    if (monthly) cursor.setUTCMonth(cursor.getUTCMonth() + 1)
    else cursor.setUTCDate(cursor.getUTCDate() + 1)
  }
  for (const row of runs) {
    const point = values.get(monthly ? row.date.slice(0, 7) + '-01' : row.date)!
    point.count += row.count
    const cost = costs.get(row.date)
    if (cost != null) point.cost = (point.cost ?? 0) + cost
  }
  return { points: [...values.values()], monthly }
}

function Results({ stats }: { stats: Stats }) {
  const [metric, setMetric] = useState<'count' | 'cost'>('count')
  const { points, monthly } = activity(stats)
  const findings = stats.findings_by_category.reduce((sum, item) => sum + item.count, 0)
  const axisDate = (date: string) => monthly
    ? new Date(date).toLocaleDateString('ru-RU', { timeZone: 'UTC', month: 'short', year: '2-digit' })
    : dateLabel(date)
  return <>
    <dl className="an-metrics">
      <Metric title="Прогоны" value={decimal.format(stats.total_runs)} note={stats.last_run ? `Последний · ${dateLabel(stats.last_run, true)}` : 'Прогоны в истории'}/>
      <Metric title="Замечания после отбора" value={decimal.format(stats.total_findings)} note={`Рассмотрено кандидатов: ${stats.total_analyzed}`}/>
      <Metric title="Отклонено при проверке" value={stats.verify_reject_rate == null ? '—' : pct.format(stats.verify_reject_rate)}
        note={`${stats.total_rejected} из ${stats.total_analyzed} кандидатов`}/>
      <Metric title="Расход, усл. ед." value={stats.total_cost == null ? '—' : decimal.format(stats.total_cost)}
        note={`Учтено прогонов: ${stats.cost_known_runs} из ${stats.total_runs}`}/>
    </dl>
    <section className="an-card an-activity">
      <div className="an-card-head"><div><h2><Activity size={18}/>Динамика ревью</h2>
        <p className="an-note">{monthly ? 'По месяцам' : 'По дням'} · UTC
          {stats.first_run && stats.last_run && ` · ${dateLabel(stats.first_run, true)} — ${dateLabel(stats.last_run, true)}`}</p></div>
        <div className="an-switch" role="group" aria-label="Показатель графика">
          <button aria-pressed={metric === 'count'} onClick={() => setMetric('count')}>Прогоны</button>
          <button aria-pressed={metric === 'cost'} onClick={() => setMetric('cost')}>Расход</button>
        </div></div>
      {metric === 'cost' && !stats.cost_known_runs ? <p className="an-muted">В этих прогонах расход не записан.</p>
        : <div className="an-chart" role="group" aria-label={metric === 'count' ? 'График количества прогонов' : 'График записанного расхода'}>
          <ResponsiveContainer width="100%" height={225}>
            <BarChart data={points} margin={{ left: 0, right: 12, top: 9, bottom: 1 }} accessibilityLayer>
              <CartesianGrid vertical={false} stroke="#dbe4e0" strokeDasharray="3 4"/>
              <XAxis dataKey="date" tickFormatter={axisDate} minTickGap={30} tickLine={false} axisLine={false} tickMargin={9}/>
              <YAxis allowDecimals={metric === 'cost'} width={42} tickLine={false} axisLine={false}/>
              <Tooltip labelFormatter={label => axisDate(String(label))}
                formatter={(v: number) => [decimal.format(v), metric === 'count' ? 'Прогоны' : 'Расход, усл. ед.']}
                cursor={{fill:'#e5efeb'}} contentStyle={tipStyle}/>
              <Bar dataKey={metric} fill={metric === 'count' ? '#08776f' : '#526ca1'} maxBarSize={35} radius={[4,4,0,0]} isAnimationActive={false}/>
            </BarChart>
          </ResponsiveContainer>
        </div>}
      <div className="an-card-foot"><span>{metric === 'count' ? 'Источник · история прогонов' :
        `Средний записанный расход · ${stats.avg_cost_per_run == null ? '—' : decimal.format(stats.avg_cost_per_run)} усл. ед./прогон`}</span>
        <Link to="/runs">Журнал прогонов <ArrowUpRight size={14}/></Link></div>
    </section>
    <div className="an-two">
      <Ranked title="Категории замечаний" note={`Подробных записей в истории: ${findings}`}
        items={stats.findings_by_category.map(r => ({label: categories[r.category] ?? r.category, value: r.count}))}/>
      <Ranked title="Серьёзность замечаний" note="По сохранённым карточкам замечаний"
        items={stats.findings_by_severity.map(r => ({label: severities[r.severity] ?? r.severity, value: r.count, color: colors[r.severity]}))}/>
    </div>
  </>
}

export default function Dashboard() {
  const period = usePeriod()
  const {data, error, retry} = useResource<Stats>(`/api/stats?days=${period.days}`)
  return <div className="analytics"><Header title="Статистика ревью" summary="Активность проверок, отбор замечаний и записанный расход." {...period}/>
    {error ? <State title="Не удалось загрузить статистику" retry={retry}>{error}</State>
      : !data ? <State title="Загружаем статистику…" loading/>
      : data.total_runs ? <Results stats={data}/>
      : <State title={period.days === 'all' ? 'В истории пока нет прогонов' : 'За этот период прогонов нет'}>
          {period.days === 'all' ? 'Здесь появятся прогоны, сохранённые после ревью PR.' :
            <button className="an-action" onClick={() => period.select('all')}>Показать всю историю</button>}
        </State>}
  </div>
}
