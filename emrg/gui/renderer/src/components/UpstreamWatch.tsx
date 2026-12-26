import {useContext,useId,useState} from 'react'
import {ForkContext} from '../lib/forkContext'
import type {Data,UpstreamStatus} from '../lib/forkProtocol'

const intervals=[3,6,12,24]
const statusLabels:Record<UpstreamStatus,string>={
  '':'',checking:'Сравниваем версии…',new:'Сравнение готово',unchanged:'Новых предложений нет',
  failed:'Проверка не удалась. Повторите вручную.',stale:'Данные изменились. Сверьте текущую карточку.',
  reviewing:'Агент разбирает обновления…',review_failed:'Агенту не удалось разобрать обновления.',
  needs_model:'Для разбора обновлений нужна фоновая модель.',reviewed:'Разбор обновлений готов'
}

export function UpstreamWatch(){
  const {data,call}=useContext(ForkContext)
  const [saving,setSaving]=useState(false)
  const scheduleHelp=useId()
  const reviewHelp=useId()
  const hours=data.upstream_daily?(intervals.find(value=>value===data.upstream_hours)??24):0
  const background=data.choices.find(choice=>choice.scope==='background')
  const ai=!!data.upstream_ai
  const running=data.jobs.includes('upstream')
  const disabled=saving||data.draining
  const due=hours&&data.upstream_due!=null?new Date(data.upstream_due*1000):null
  const status=statusLabels[data.upstream_status??'']||(running?'Проверяем оригинал…':'')

  async function save(payload:Data){
    setSaving(true)
    try{await call('upstream_daily',payload)}
    finally{setSaving(false)}
  }

  return <div className="line">
    <button disabled={disabled||running} onClick={()=>call('upstream')}>Проверить оригинал</button>
    <select aria-label="Интервал проверки оригинала" aria-describedby={scheduleHelp} value={hours} disabled={disabled}
      onChange={e=>{
        const next=Number(e.currentTarget.value)
        if(next!==hours)void save({enabled:next!==0,hours:next||24})
      }}>
      <option value={0}>Автопроверка выключена</option>
      {intervals.map(value=><option key={value} value={value}>Каждые {value} ч</option>)}
    </select>
    {hours!==0&&<label>
      <input type="checkbox" aria-label="Разбор обновлений агентом" aria-describedby={reviewHelp}
        checked={ai} disabled={disabled||(!ai&&!background)}
        onChange={e=>{
          const checked=e.currentTarget.checked
          if(checked!==ai&&(!checked||background))void save({enabled:true,ai:checked})
        }}/> Разбор обновлений агентом
    </label>}
    <small role="status">{status}</small>
    {due&&Number.isFinite(due.getTime())&&<small>Следующая проверка · <time dateTime={due.toISOString()}>
      {due.toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'})}</time></small>}
    <small id={scheduleHelp}>Первая проверка пройдёт при первом простое после включения. Расписание действует, пока EMRG работает.</small>
    {hours!==0&&<small id={reviewHelp}>
      {background?'Фоновая модель · '+background.model+'. ':'Для разбора выберите фоновую модель в «Провайдерах». '}
      При включённом разборе модель получает публичные изменения и результаты проверок в изолированном запуске.
      Решение о применении остаётся за вами.
    </small>}
  </div>
}
