import {initial,useWindowPart} from '../lib/windowHandoff'
import {useEffect,useState} from 'react'
import type {Card,Reply,Data} from '../lib/forkProtocol'
import {states,actions} from '../lib/changes'

const sources:Record<string,string>={upstream:'Оригинал',order:'Поручение',feedback:'Самоулучшение',local:'Локальная правка'}
const checks:Record<string,string>={syntax:'Синтаксис',paths:'Файлы',supported:'Совместимость',
  policy:'Правила',renderer:'Сборка окна',modules:'Модули',startup:'Пробный запуск'}
const attention:Record<string,string>={
  instructions:'инструкции и правила форка',dependencies:'зависимости и версии',network:'новые сетевые адреса',
  startup:'запуск и интерфейс',runtime:'поведение агента и фоновые задачи',modules:'личные модули'
}
const reasons:Record<string,string>={startup_failed:'Новая версия не запустилась. Восстановлена предыдущая.',
  integration_review:'Нужна отдельная проверка совместимости перед применением.',
  decisions_changed:'Изменилось решение по другой карточке. Проверьте оригинал заново.',
  history_changed:'История оригинала изменилась. Проверьте различия. Пропуск не меняет код. Следующая проверка начнётся с этой версии. Ранее исключённые файлы останутся под проверкой.',
  manual:'Требуется ручная проверка конфликта.',
  base_changed:'Исходная версия изменилась. Подготовьте правку заново.',
  condition_requires_review:'Проверьте новую редакцию перед принятием.',
  revision_required:'Нужна новая редакция.',modules_changed:'Состав модулей изменился. Повторите проверку.',
  recheck_required:'Результаты проверок устарели.',interrupted:'Проверка прервана.'}

export type ChangesProps={
  cards:Card[]
  selected:string|null
  background?:boolean
  decide:(id:string,rev:number,version:number,action:string,comment:string,scope?:Data)=>Promise<Reply>
}

type Draft = {comment:string; omit:string[]}

export function ChangesPanel({cards,selected,decide,background=true}:ChangesProps){
  const saved=initial('changes',{drafts:{},picked:null as string|null})
  const [drafts,setDrafts]=useState<Record<string,Draft>>(saved.drafts)
  const [picked,pick]=useState(saved.picked??selected??cards[0]?.id??null)
  useWindowPart('changes',()=>({drafts,picked}))
  const c=cards.find(x=>x.id===picked)??cards[0]
  useEffect(()=>{if(c&&picked!==c.id)pick(c.id)},[c?.id,picked])
  if(!c) return <div className="empty"><h2>Пока нет предложений</h2>
    <p>Поручите правку выше или проверьте обновления оригинала.</p></div>
  const key=c.id+'-'+c.rev
  return <section className="changes">
    <div className="queue">{cards.map(x=>
      <button key={x.id} aria-pressed={x.id===c.id} onClick={()=>pick(x.id)}>
        <small>{sources[x.source]??x.source} · {states[x.state]??x.state}</small>{x.summary}</button>)}</div>
    <Review key={key} c={c} decide={decide} background={background}
      draft={drafts[key]??{comment:'',omit:[]}}
      update={draft=>setDrafts(all=>({...all,[key]:draft}))}/>
  </section>
}

function Review({c,decide,draft,update,background}:{
  c:Card;decide:ChangesProps['decide'];draft:Draft;update:(d:Draft)=>void;background:boolean
}){
  const {comment,omit}=draft
  const [busy,setBusy]=useState(false)
  const [notice,report]=useState('')
  const rewrite=c.conflicts?.includes('history_changed')
  const integration=c.source==='upstream'&&!!(c.attention?.length||c.conflicts?.length||c.blocked_by?.length)
  const open=['review','deferred'].includes(c.state)
  async function submit(action:string){
    setBusy(true)
    try{
      const scope=action==='condition'&&omit.length?{omit}:undefined
      const reply=await decide(c.id,c.rev,c.version,action,action==='recheck'?'':comment,scope)
      if(['commented','accepted','editing','checking','deferred','cancelled','rejected'].includes(reply.status)){
        update({comment:'',omit:[]})
        report('')
        return
      }
      report(reply.status==='rechecking'?'':states[reply.status]??reply.status)
    }finally{setBusy(false)}
  }
  return <article>
    <small>{states[c.state]??c.state} · Редакция {c.rev} · База {c.base.slice(0,10)}</small>
    <h2>{c.summary}</h2>
    {c.source==='upstream'&&c.agent_review&&<section aria-label="Разбор обновлений агентом">
      <h3>Разбор обновлений агентом</h3>
      {c.review_model&&<small>Модель · {c.review_model}</small>}
      {c.review_partial&&<p><strong>Частичный разбор</strong></p>}
      <p style={{whiteSpace:'pre-wrap'}}>{c.agent_review}</p>
      <small>Рекомендации агента. Решение о применении остаётся за вами.</small>
    </section>}
    {!!c.commits?.length&&<details>
      <summary>Коммиты оригинала · {c.commit_count}{(c.commit_count??0)>c.commits.length?' (последние 30)':''}</summary>
      <pre>{c.commits.join('\n')}</pre>
    </details>}
    {!!c.attention?.length&&<p>Проверить вручную · {c.attention.map(k=>attention[k]??k).join(' · ')}</p>}
    {Object.entries(c.dependencies??{}).map(([id,paths])=>
      <p className="fail" key={id}>Используется ранее исключённый код · {paths.join(', ')}</p>)}
    {c.resolution&&<p>Адаптация агента · {c.resolution}</p>}
    {!!c.excluded?.length&&<p>Сохранены местные версии · {c.excluded.join(', ')}</p>}
    {open&&integration&&!rewrite&&!!c.conflicts?.length&&!c.blocked_by?.length&&
      <p>Попросите в чате «Адаптируй обновление оригинала». Агент подготовит отдельную редакцию. Рабочий код останется без изменений.</p>}
    <p>{Object.entries(c.checks).filter(([k])=>k!=='ok').map(([k,v])=><span className={v?'pass':'fail'} key={k}>{v?'✓':'×'} {checks[k]??k} </span>)}</p>
    {c.blockers.length>0&&<p className="fail">{c.conflicts?.some(path=>!reasons[path])&&'Конфликт с оригиналом · '}{c.blockers.map(b=>reasons[b]??(c.blocked_by?.includes(b)?'Пересечение с ранее исключёнными файлами · '+b.slice(0,8):b)).join(' · ')}</p>}
    {c.can_recheck&&<div className="line"><button className="primary" disabled={busy}
      onClick={()=>submit('recheck')}>Проверить заново</button>
      <small>Без вызова модели. Решение о применении останется за вами.</small></div>}
    {c.risks.map(r=><p key={r}>{r}</p>)}
    <p>Модули · {c.modules.join(', ')||'нет'}　 Права · {c.permissions.join(', ')||'нет'}</p>
    <details open><summary>Сравнить файлы · {c.paths.length}</summary>
      <pre>{c.diff||'Нет сравнения'}</pre></details>
    {c.previous_diff&&<details><summary>Прошлая редакция</summary><pre>{c.previous_diff}</pre></details>}
    {c.comments.map((s,i)=><blockquote key={i}>{s}</blockquote>)}
    <label>Комментарий<textarea disabled={busy} value={comment} onChange={e=>update({...draft,comment:e.target.value})}/></label>
    {open&&!integration&&!rewrite&&c.paths.length>1&&<fieldset disabled={busy}>
      <legend>Исключить файлы при принятии с условием</legend>
      {c.paths.map(p=><label key={p}><input type="checkbox" checked={omit.includes(p)}
        onChange={e=>update({...draft,omit:e.target.checked?[...omit,p]:omit.filter(x=>x!==p)})}/>{p}</label>)}
      <small>При выборе файлов автоматически проверяется только их исключение.
        Для других условий оставьте список пустым и опишите задачу.</small></fieldset>}
    {open&&omit.length>0&&<p role="status">После проверки будут приняты только оставшиеся файлы.
      Комментарий сохранится как пояснение. Для других правок выберите «На доработку».</p>}
    {open&&!integration&&!rewrite&&!background&&<p>Для доработки по тексту нужна модель самоулучшения. Исключить файлы можно локально.</p>}
    <div className="line">
    {open&&rewrite&&<button disabled={busy} onClick={()=>submit('skip_history')}>Пропустить и сравнивать от этой версии</button>}
    {Object.entries(actions).map(([id,title])=>{
      const modelRequired=id==='revise'||(id==='condition'&&!omit.length)
      const available=id==='comment'||(id==='defer'&&c.state==='waiting')||(id==='cancel'?['checking','waiting','editing','rechecking','blocked'].includes(c.state):open)
      const required=['comment','revise','condition'].includes(id)
      const checked=['accept','condition'].includes(id)
      if(!available||(integration&&['revise','condition'].includes(id))||(rewrite&&!['comment','defer'].includes(id)))return null
      return <button key={id} disabled={busy||(modelRequired&&!background)||(required&&!comment.trim())||(checked&&!c.checks.ok)
        ||(id==='condition'&&omit.length===c.paths.length)||(id==='accept'&&omit.length>0)}
        className={id==='accept'?'primary':''} onClick={()=>submit(id)}>{title}</button>
    })}</div>
    <output>{notice}</output>
  </article>
}
