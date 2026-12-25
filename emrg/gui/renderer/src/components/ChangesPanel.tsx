import {useEffect,useState} from 'react'
import type {Card,Reply,Data} from '../lib/forkProtocol'
import {states,actions} from '../lib/changes'

const sources:Record<string,string>={upstream:'Оригинал',order:'Поручение',feedback:'Самоулучшение',local:'Локальная правка'}
const checks:Record<string,string>={syntax:'Синтаксис',paths:'Файлы',supported:'Совместимость',
  policy:'Правила',renderer:'Сборка окна',modules:'Модули',startup:'Пробный запуск'}
const reasons:Record<string,string>={startup_failed:'Новая версия не запустилась. Восстановлена предыдущая.',
  base_changed:'Исходная версия изменилась. Подготовьте правку заново.',
  condition_requires_review:'Проверьте новую редакцию перед принятием.',
  revision_required:'Нужна новая редакция.',modules_changed:'Состав модулей изменился. Повторите проверку.',
  recheck_required:'Результаты проверок устарели.',interrupted:'Проверка прервана.'}

export type ChangesProps={
  cards:Card[]
  selected:string|null
  decide:(id:string,rev:number,version:number,action:string,comment:string,scope?:Data)=>Promise<Reply>
}

export function ChangesPanel({cards,selected,decide}:ChangesProps){
  const [picked,pick]=useState(selected??cards[0]?.id??null)
  const c=cards.find(x=>x.id===picked)??cards[0]
  useEffect(()=>{if(c&&picked!==c.id)pick(c.id)},[c?.id,picked])
  if(!c) return <div className="empty"><h2>Пока нет предложений</h2>
    <p>Поручите правку выше или проверьте обновления оригинала.</p></div>
  return <section className="changes">
    <div className="queue">{cards.map(x=>
      <button key={x.id} aria-pressed={x.id===c.id} onClick={()=>pick(x.id)}>
        <small>{sources[x.source]??x.source} · {states[x.state]??x.state}</small>{x.summary}</button>)}</div>
    <Review key={c.id+'-'+c.version} c={c} decide={decide}/>
  </section>
}

function Review({c,decide}:{c:Card;decide:ChangesProps['decide']}){
  const [comment,write]=useState('')
  const [omit,exclude]=useState<string[]>([])
  const [busy,setBusy]=useState(false)
  const [notice,report]=useState('')
  const open=['review','deferred'].includes(c.state)
  async function submit(action:string){
    setBusy(true)
    try{
      const scope=action==='condition'&&omit.length?{omit}:undefined
      const reply=await decide(c.id,c.rev,c.version,action,comment,scope)
      report(states[reply.status]??reply.status)
    }finally{setBusy(false)}
  }
  return <article>
    <small>{states[c.state]??c.state} · Редакция {c.rev} · База {c.base.slice(0,10)}</small>
    <h2>{c.summary}</h2>
    <p>{Object.entries(c.checks).filter(([k])=>k!=='ok').map(([k,v])=><span className={v?'pass':'fail'} key={k}>{v?'✓':'×'} {checks[k]??k} </span>)}</p>
    {c.blockers.length>0&&<p className="fail">{c.blockers.map(b=>reasons[b]??b).join(' · ')}</p>}
    {c.risks.map(r=><p key={r}>{r}</p>)}
    <p>Модули · {c.modules.join(', ')||'нет'}　 Права · {c.permissions.join(', ')||'нет'}</p>
    <details open><summary>Сравнить файлы · {c.paths.length}</summary>
      <pre>{c.diff||'Нет сравнения'}</pre></details>
    {c.previous_diff&&<details><summary>Прошлая редакция</summary><pre>{c.previous_diff}</pre></details>}
    {c.comments.map((s,i)=><blockquote key={i}>{s}</blockquote>)}
    <label>Комментарий<textarea value={comment} onChange={e=>write(e.target.value)}/></label>
    {open&&c.paths.length>1&&<fieldset>
      <legend>Исключить файлы при принятии с условием</legend>
      {c.paths.map(p=><label key={p}><input type="checkbox" checked={omit.includes(p)}
        onChange={e=>exclude(e.target.checked?[...omit,p]:omit.filter(x=>x!==p))}/>{p}</label>)}
      <small>При выборе файлов автоматически проверяется только их исключение.
        Для других условий оставьте список пустым и опишите задачу.</small></fieldset>}
    {open&&omit.length>0&&<p role="status">После проверки будут приняты только оставшиеся файлы.
      Комментарий сохранится как пояснение. Для других правок выберите «На доработку».</p>}
    <div className="line">{Object.entries(actions).map(([id,title])=>{
      const available=id==='comment'||(id==='defer'&&c.state==='waiting')||(id==='cancel'?['checking','waiting','editing','blocked'].includes(c.state):open)
      const required=['comment','revise','condition'].includes(id)
      const checked=['accept','condition'].includes(id)
      if(!available)return null
      return <button key={id} disabled={busy||(required&&!comment.trim())||(checked&&!c.checks.ok)
        ||(id==='condition'&&omit.length===c.paths.length)||(id==='accept'&&omit.length>0)}
        className={id==='accept'?'primary':''} onClick={()=>submit(id)}>{title}</button>
    })}</div>
    <output>{notice}</output>
  </article>
}
