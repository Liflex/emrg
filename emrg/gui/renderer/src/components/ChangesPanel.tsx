import {initial,useWindowPart} from '../lib/windowHandoff'
import {useEffect,useState} from 'react'
import {useI18n} from '../lib/i18n'
import type {Card,Reply,Data} from '../lib/forkProtocol'
import {initiativeTarget} from '../lib/forkProtocol'
import {states,actions,initiativeReady,initiativeRecordedStatuses,initiativeReopenStatuses} from '../lib/changes'

const sources:Record<string,string>={upstream:'Оригинал',order:'Поручение',feedback:'Самоулучшение',local:'Локальная правка'}
const checks:Record<string,string>={syntax:'Синтаксис',paths:'Файлы',supported:'Совместимость',
  policy:'Правила',renderer:'Сборка окна',modules:'Модули',startup:'Пробный запуск',behavior:'Проверка поведения'}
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
  generation?:number
  disabled?:boolean
  initiativeAllowed?:boolean
  rollback?:{current:string; previous:string; request:()=>void}
  refresh?:()=>Promise<boolean>
  decide:(id:string,rev:number,version:number,action:string,comment:string,scope?:Data)=>Promise<Reply>
}

type Draft = {comment:string; omit:string[]}

export function ChangesPanel({cards,selected,...reviewProps}:ChangesProps){
  const {t}=useI18n()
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
        <small>{x.source==='initiative'?t('initiative.titleSingular'):sources[x.source]??x.source} · {
          x.source==='initiative'?initiativeState(t,x.state):states[x.state]??x.state}</small>{x.summary}</button>)}</div>
    <Review key={key} c={c} {...reviewProps}
      draft={drafts[key]??{comment:'',omit:[]}}
      update={draft=>setDrafts(all=>({...all,[key]:draft}))}/>
  </section>
}

function initiativeState(t:ReturnType<typeof useI18n>['t'], state:string) {
  const key='initiative.card.state.'+state
  const label=t(key)
  return label===key?t('initiative.card.state.unknown'):label
}

type ReviewProps=Omit<ChangesProps,'cards'|'selected'>&{c:Card; draft:Draft; update:(draft:Draft)=>void}

function Review({c,decide,draft,update,background=true,generation,disabled,initiativeAllowed=true,
  rollback,refresh}:ReviewProps){
  const {t}=useI18n()
  const {comment,omit}=draft
  const [busy,setBusy]=useState(false)
  const [notice,report]=useState('')
  const [unconfirmed,setUnconfirmed]=useState(false)
  const [submitted,setSubmitted]=useState<number>()
  const isInitiative=c.source==='initiative'
  const rewrite=c.conflicts?.includes('history_changed')
  const integration=c.source==='upstream'&&!!(c.attention?.length||c.conflicts?.length||c.blocked_by?.length)
  const open=['review','deferred'].includes(c.state)
  const locked=busy||disabled||unconfirmed||submitted===c.version
  const visibleNotice=isInitiative&&!unconfirmed&&submitted!==undefined&&submitted!==c.version?'':notice
  const ready=initiativeReady(c,generation)&&initiativeAllowed
  const canRecheck=isInitiative?open&&!c.checks.ok&&!c.redacted&&initiativeAllowed:c.can_recheck
  const label=(key:string,params?:Data)=>t('initiative.card.'+key,params)
  const cardBlocker=(reason:string)=>{
    const key='initiative.card.blocker.'+reason
    const translated=t(key)
    return translated===key?(reasons[reason]??reason):translated
  }
  async function reopen(){
    if(busy||disabled||!refresh)return
    setBusy(true)
    try {
      if(await refresh()){
        report('')
        setUnconfirmed(false)
        // A confirmed decision stays locked until a different card version arrives.
      }else report('offline')
    }catch{report('offline')}
    finally{setBusy(false)}
  }
  async function submit(action:string){
    if(locked)return
    setBusy(true)
    if(isInitiative){
      setSubmitted(undefined)
      report('')
    }
    try{
      const scope=action==='condition'&&omit.length?{omit}:undefined
      const reply=await decide(c.id,c.rev,c.version,action,action==='recheck'?'':comment,scope)
      if(isInitiative){
        if(initiativeRecordedStatuses.has(reply.status)){
          if(action!=='recheck')update({comment:'',omit:[]})
          setSubmitted(c.version)
        }
        if(initiativeReopenStatuses.has(reply.status))setUnconfirmed(true)
        report(reply.status)
        return
      }
      if(['commented','accepted','editing','checking','deferred','cancelled','rejected'].includes(reply.status)){
        update({comment:'',omit:[]})
        report('')
        return
      }
      report(reply.status==='rechecking'?'':states[reply.status]??reply.status)
    }catch{
      if(isInitiative){setUnconfirmed(true);report('offline')}
      else report('Связь прервалась. Проверьте результат перед повтором.')
    }finally{setBusy(false)}
  }
  return <article>
    <small>{isInitiative?label('revision',{state:initiativeState(t,c.state),rev:c.rev,base:c.base}):
      `${states[c.state]??c.state} · Редакция ${c.rev} · База ${c.base.slice(0,10)}`}</small>
    <h2>{c.summary}</h2>
    {isInitiative&&<InitiativeEvidence card={c} generation={generation}/>}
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
    {Object.entries(c.checks).some(([key])=>key!=='ok')&&<p>{Object.entries(c.checks).filter(([k])=>k!=='ok')
      .map(([k,v])=><span className={v?'pass':'fail'} key={k}>{v?'✓':'×'} {
        isInitiative&&k==='independent'?label('independent'):checks[k]??k} </span>)}</p>}
    {c.blockers.length>0&&<p className="fail">{c.conflicts?.some(path=>!reasons[path])&&'Конфликт с оригиналом · '}{c.blockers.map(b=>isInitiative?cardBlocker(b):
      reasons[b]??(c.blocked_by?.includes(b)?'Пересечение с ранее исключёнными файлами · '+b.slice(0,8):b)).join(' · ')}</p>}
    {canRecheck&&<div className="line"><button type="button" className="primary" disabled={locked}
      onClick={()=>submit('recheck')}>{isInitiative?label('recheck'):'Проверить заново'}</button>
      <small>{isInitiative?label('newDecision'):'Без вызова модели. Решение о применении останется за вами.'}</small></div>}
    {isInitiative&&c.risks.length>0&&<section aria-label={label('risks')}>
      <h3>{label('risks')}</h3><ul>{c.risks.map(r=><li key={r}>{r}</li>)}</ul>
    </section>}
    {!isInitiative&&c.risks.map(r=><p key={r}>{r}</p>)}
    {!c.redacted&&<>
      <p>{isInitiative?label('access',{modules:c.modules.join(', ')||t('initiative.none'),
        permissions:c.permissions.join(', ')||t('initiative.none')}):
        `Модули · ${c.modules.join(', ')||'нет'}　 Права · ${c.permissions.join(', ')||'нет'}`}</p>
      <details open><summary>{isInitiative?label('diff',{count:c.paths.length}):'Сравнить файлы · '+c.paths.length}</summary>
        <pre tabIndex={0} aria-label={isInitiative?label('diffLabel'):undefined}>
          {c.diff||(isInitiative?label('noDiff'):'Нет сравнения')}</pre></details>
      {c.previous_diff&&<details><summary>{isInitiative?label('previous'):'Прошлая редакция'}</summary>
        <pre>{c.previous_diff}</pre></details>}
    </>}
    {isInitiative&&rollback&&c.state==='applied'&&rollback.current===initiativeTarget(c)&&rollback.previous===c.base&&<div className="line">
      <button type="button" disabled={disabled||busy} onClick={rollback.request}>{label('rollback')}</button>
    </div>}
    {c.comments.map((s,i)=><blockquote key={i}>{s}</blockquote>)}
    {(!isInitiative||(open&&!c.redacted))&&<label>{isInitiative?label('comment'):'Комментарий'}
      <textarea disabled={locked} value={comment} onChange={e=>update({...draft,comment:e.target.value})}/></label>}
    {open&&!integration&&!rewrite&&c.paths.length>1&&<fieldset disabled={locked}>
      <legend>{isInitiative?label('omit'):'Исключить файлы при принятии с условием'}</legend>
      {c.paths.map(p=><label key={p}><input type="checkbox" checked={omit.includes(p)}
        onChange={e=>update({...draft,omit:e.target.checked?[...omit,p]:omit.filter(x=>x!==p)})}/>{p}</label>)}
      <small>{isInitiative?label('omitHelp'):'При выборе файлов автоматически проверяется только их исключение. Для других условий оставьте список пустым и опишите задачу.'}</small></fieldset>}
    {open&&omit.length>0&&<p role="status">{isInitiative?label('newDecision'):
      'После проверки будут приняты только оставшиеся файлы. Комментарий сохранится как пояснение. Для других правок выберите «На доработку».'}</p>}
    {open&&!integration&&!rewrite&&!background&&!isInitiative&&<p>Для доработки по тексту нужна модель самоулучшения. Исключить файлы можно локально.</p>}
    {open&&isInitiative&&!initiativeAllowed&&<p>{label('disabled')}</p>}
    <div className="line">
    {open&&rewrite&&<button disabled={locked} onClick={()=>submit('skip_history')}>Пропустить и сравнивать от этой версии</button>}
    {Object.entries(actions).map(([id,title])=>{
      if(isInitiative&&id==='condition'&&c.paths.length<2)return null
      const modelRequired=id==='revise'||(id==='condition'&&!omit.length)
      const available=(id==='comment'&&!isInitiative)||(id==='defer'&&c.state==='waiting')||
        (id==='cancel'?['checking','waiting','editing','rechecking','blocked'].includes(c.state)||(isInitiative&&open):open)
      const required=['comment','revise','condition'].includes(id)
      const checked=['accept','condition'].includes(id)
      const denied=isInitiative
        ? (c.redacted&&id!=='cancel')||(id==='accept'&&!ready)||(['condition','revise'].includes(id)&&!initiativeAllowed)
        : (modelRequired&&!background)||(checked&&!c.checks.ok)
      if(!available||(integration&&['revise','condition'].includes(id))||(rewrite&&!['comment','defer'].includes(id)))return null
      return <button key={id} disabled={locked||denied||(required&&!comment.trim())
        ||(isInitiative&&id==='condition'&&!omit.length)
        ||(id==='condition'&&omit.length>0&&omit.length===c.paths.length)||(id==='accept'&&omit.length>0)}
        className={id==='accept'?'primary':''} onClick={()=>submit(id)}>{isInitiative?label('action.'+id):title}</button>
    })}</div>
    {visibleNotice&&<output>{isInitiative?initiativeState(t,visibleNotice):visibleNotice}</output>}
    {unconfirmed&&<button type="button" disabled={busy||disabled||!refresh} onClick={()=>void reopen()}>{label('reopen')}</button>}
  </article>
}

function InitiativeEvidence({card,generation}:{card:Card;generation?:number}) {
  const {t}=useI18n()
  const {proof,evidence,effects}=card
  const label=(key:string,params?:Data)=>t('initiative.card.'+key,params)
  const detail=(key:string,value:string)=>{
    const id='initiative.card.'+key+'.'+value
    const translated=t(id)
    return translated===id?value:translated
  }
  const target=initiativeTarget(card)
  return <section className="initiative-evidence" aria-label={label('evidence')}>
    {generation!==undefined&&<p>{label('generation',{value:generation})}</p>}
    {card.checked_generation!==undefined&&<p>{label('checkedGeneration',{value:card.checked_generation})}</p>}
    {target&&<p>{label('target',{value:target})}</p>}
    {card.redacted ? <p>{label('redacted')}</p> : <>
      {proof&&<p>{label('proof',{value:proof.revision})}</p>}
      <h3>{label('evidence')}</h3>
      {proof?.ready&&<p>{detail('proofReason',proof.reason)}</p>}
      {evidence?.checks?.length ? <ul>
        {evidence.checks.map(check=><li key={check}>{detail('check',check)}</li>)}
      </ul> : <p>{label('noChecks')}</p>}
      {evidence?.controls&&<dl>
        {Object.entries(evidence.controls).map(([key,value])=><div key={key}>
          <dt>{detail('control',key)}</dt><dd>{detail('result',value)}</dd>
        </div>)}
      </dl>}
      {evidence?.cost&&<p>{label('cost',{calls:evidence.cost.calls??'—',tokens:evidence.cost.tokens??'—'})}</p>}
      {evidence?.comparison&&<p>{label('comparison',{value:evidence.comparison})}</p>}
      {evidence?.choice&&<p>{label('choice',{value:detail('result',evidence.choice)})}</p>}
      {!!Object.keys(proof?.reviews??{}).length&&<details>
        <summary>{label('reviews')}</summary>
        {Object.entries(proof?.reviews??{}).map(([id,review])=>{
          const reviewer=proof?.participants?.[id]
          return <div key={id}>
            <strong>{reviewer?`${reviewer.provider} / ${reviewer.model}`:id} · {detail('result',review.status)}</strong>
            <p className="initiative-assessment">{review.assessment}</p>
          </div>
        })}
        {proof?.author_overlap&&<p>{label('authorOverlap')}</p>}
        {proof?.author_provider_overlap&&<p>{label('authorProviderOverlap')}</p>}
        {proof?.shared_provider&&<p>{label('sharedProvider')}</p>}
      </details>}
      {!!proof?.dissent?.length&&<section aria-label={label('dissent')}>
        <h3>{label('dissent')}</h3>
        <ul>{proof.dissent.map(({kind,reason},i)=><li key={i}>{reason||kind}</li>)}</ul>
      </section>}
      {effects?.startup&&<p>{label(effects.startup.ok?'startupOk':'startupFailed')}</p>}
      {effects?.operations&&<p>{label('operations',effects.operations)}</p>}
      {effects?.owner&&<p>{label('owner',{value:detail('result',effects.owner.verdict)})}</p>}
      {card.followup&&<p className="fail">{label('followup')}</p>}
    </>}
  </section>
}
