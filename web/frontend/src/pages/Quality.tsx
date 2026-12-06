import { useState } from 'react'
import { LineChart, Line, ReferenceLine, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { BookOpenCheck, ChevronLeft, ChevronRight } from 'lucide-react'
import type { Quality } from '../api'
import { useResource } from '../workspace'
import { Header, Metric, Ranked, State, dateLabel, tipStyle, usePeriod } from '../components/AnalyticsPanel'

const percentage = (n: number | null) => n == null ? '—' :
  n.toLocaleString('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const reasons: Record<string, string> = {
  no_task_key: 'Не определён ключ задачи', no_brief: 'Бриф не найден', brief_unreadable: 'Бриф недоступен для чтения',
  brief_revision_unavailable: 'Недоступна ревизия брифа', empty_core_denominator: 'В diff нет файлов ядра',
  unconfigured_core_denominator: 'Не настроены пути ядра', historical_paths_unavailable: 'В старой записи нет наборов путей',
  unknown: 'Причина не записана',
}

function Method({ empty = false }: { empty?: boolean }) {
  return <section className="an-card an-method"><h2><BookOpenCheck size={18}/>{empty ? 'Как получить первое измерение' : 'Как читать показатели'}</h2>
    <p>Панель сравнивает файлы из брифа с файлами ядра, затронутыми в PR. Полнота показывает долю найденных файлов ядра.
      Точность показывает, какая доля предложенных файлов попала в изменённое ядро. Несколько PR одной задачи в репозитории объединяются.</p>
    {empty && <p>Измерения сохраняются при ревью и завершении задачи. Для существующих брифов и слитых PR пересчёт из локального клона запускается командой <code>reviewer measure-briefs .</code>.</p>}
  </section>
}

function Measurements({quality}: {quality: Quality}) {
  const {aggregate, bulk, trend, misses, bulk_threshold, no_measurement_by_status} = quality
  const [largeOnly, setLargeOnly] = useState(false)
  const [offset, setOffset] = useState(0)
  const filtered = trend.filter(p => !largeOnly || p.expected_core >= bulk_threshold)
  const end = Math.max(0, filtered.length - offset)
  const start = Math.max(0, end - 8)
  const chart = filtered.slice(start, end)
  function selectLarge(value: boolean) { setLargeOnly(value); setOffset(0) }
  return <>
    <dl className="an-metrics">
      <Metric title="Измерено задач" value={String(aggregate.n_measured)} note={`Записей измерений: ${quality.measurement_rows}`}/>
      <Metric title="Медианная полнота" value={percentage(aggregate.core_recall_median)} note="Доля найденных файлов ядра"/>
      <Metric title="Полнота на крупных задачах" value={percentage(bulk.core_recall_median)}
        note={`Ядро ≥ ${bulk_threshold} файлов · задач: ${bulk.n_measured}`}/>
      <Metric title="Без измерения" value={String(aggregate.no_measurement)} note="Записи PR без оценки"/>
    </dl>
    {trend.length > 0 && <section className="an-card">
      <div className="an-card-head"><div><h2>Качество по задачам</h2><p className="an-note">По дате последнего измерения задачи</p></div>
        {bulk.n_measured > 0 && <div className="an-switch" role="group" aria-label="Размер задач">
          <button aria-pressed={!largeOnly} onClick={() => selectLarge(false)}>Все задачи</button>
          <button aria-pressed={largeOnly} onClick={() => selectLarge(true)}>Крупные</button>
        </div>}</div>
      <div className="an-chart" role="group" aria-label="График полноты и точности">
        <ResponsiveContainer width="100%" height={235}>
          <LineChart data={chart} margin={{ left: 0, right: 16, top: 10, bottom: 3 }} accessibilityLayer>
            <CartesianGrid vertical={false} strokeDasharray="3 4" stroke="#dbe4e0"/>
            <XAxis dataKey="task_key" minTickGap={30} tickLine={false} axisLine={false}/>
            <YAxis domain={[0,1]} tickFormatter={(n: number) => percentage(n)} width={44} axisLine={false} tickLine={false}/>
            <Tooltip formatter={(n:number, name:string) => [percentage(n), name]} contentStyle={tipStyle}
              labelFormatter={(label, payload) => {
                const p = payload?.[0]?.payload
                return p ? `${label} · ${p.repo} · ${dateLabel(p.date, true)}` : String(label)
              }}/>
            {largeOnly && <ReferenceLine y={0.373} stroke="#b18757" strokeDasharray="4 4"/>}
            <Line dataKey="core_recall" name="Полнота" stroke="#08776f" strokeWidth={2} dot={{r: 3}} isAnimationActive={false}/>
            <Line dataKey="precision" name="Точность по ядру" stroke="#6676aa" strokeDasharray="5 3" strokeWidth={2} dot={{r: 3}} isAnimationActive={false}/>
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="an-chart-below">
        <div className="an-legend"><span>Полнота</span><span>Точность по ядру</span></div>
        {filtered.length > 8 && <div className="an-pager">
          <button type="button" aria-label="Более ранние измерения" disabled={start === 0} onClick={() => setOffset(offset + 8)}><ChevronLeft size={16}/></button>
          <span aria-live="polite">Задачи {start + 1}–{end} из {filtered.length}</span>
          <button type="button" aria-label="Более новые измерения" disabled={offset === 0} onClick={() => setOffset(offset - 8)}><ChevronRight size={16}/></button>
        </div>}
      </div>
      <details className="an-details"><summary>Значения на графике</summary>
        <table><thead><tr><th>Задача</th><th>Полнота</th><th>Точность</th></tr></thead><tbody>
          {chart.map(p => <tr key={p.repo + '/' + p.task_key}><td><strong>{p.task_key}</strong><small>{p.repo} · {dateLabel(p.date, true)}</small></td>
            <td>{percentage(p.core_recall)}</td><td>{percentage(p.precision)}</td></tr>)}
        </tbody></table>
      </details>
      {bulk.n_measured > 0 && <p className="an-note">Исторический ориентир для крупных задач · 37,3 % медианной полноты в офлайн-выборке из 4 задач.</p>}
    </section>}
    {!trend.length && <State title="В записях нет рассчитанной оценки">Причины приведены ниже. Эти записи исключены из медианы полноты.</State>}
    <div className="an-two">
      {misses.length > 0 && <Ranked title="Пропущенные файлы" note="Число промахов по записям PR"
        items={misses.map(m => ({label: m.category, value: m.count}))}/>}
      {aggregate.no_measurement > 0 && <Ranked title="Почему нет оценки" items={Object.entries(no_measurement_by_status)
        .sort((a,b) => b[1] - a[1]).map(([status, value]) => ({label: reasons[status] ?? status, value, color: '#b18757'}))}/>}
    </div>
    <Method/>
  </>
}

export default function QualityPage() {
  const period = usePeriod()
  const {data, error, retry} = useResource<Quality>(`/api/quality?days=${period.days}`)
  return <div className="analytics"><Header title="Качество брифов" summary="Насколько точно бриф указал файлы, которые изменились при решении задачи." {...period}/>
    {error ? <State title="Не удалось загрузить измерения" retry={retry}>{error}</State>
      : !data ? <State title="Загружаем измерения…" loading/>
      : data.measurement_rows > 0 ? <Measurements quality={data}/>
      : <><State title={period.days === 'all' ? 'Измерений брифов пока нет' : 'За этот период измерений нет'}>
          {period.days === 'all' ? 'В истории качества пока нет ни одного результата сравнения брифа с изменениями в PR.' :
            <button className="an-action" onClick={() => period.select('all')}>Показать всю историю</button>}
        </State>
        {period.days === 'all' && <Method empty/>}</>}
  </div>
}
