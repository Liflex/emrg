import {useCallback, useEffect, useRef, useState, type ReactNode} from 'react'
import {useI18n} from '../lib/i18n'
import {
  personaRequest, type Data, type KnowledgeRecord, type KnowledgeSettings,
  type PersonaDocument, type PersonaDocumentName, type PersonaReply, type PersonaStatus,
} from '../lib/forkProtocol'
import './PersonaPanel.css'

type Props = {section:'persona'|'knowledge'; sid:string|null; disabled:boolean}
type Write = (payload:Data)=>Promise<boolean>
type Viewed<T> = {snapshot:string; data:T}

const documents:PersonaDocumentName[] = ['SOUL','USER','MEMORY','TOOLS','PROJECT']
const localLabels = {
  ru:{installationPersona:'Получателю разрешены общие документы установки. Доступ к данным проекта подтверждается отдельно.',
    revokeInstallationSelfEdit:'Отозвать самоправку в общих документах',
    installationKnowledge:'Модель может искать только в знаниях установки.',
    eraseCurrent:'Текущая редакция будет удалена', keepCurrent:'Текущая редакция сохраняется'},
  en:{installationPersona:'The recipient can see installation-wide documents. Project access requires separate approval.',
    revokeInstallationSelfEdit:'Revoke editing of installation-wide documents',
    installationKnowledge:'The model can search installation-wide knowledge only.',
    eraseCurrent:'The current revision will be erased', keepCurrent:'The current revision will be kept'},
  zh:{installationPersona:'接收方可以查看安装实例的通用文档。访问项目数据需要单独授权。',
    revokeInstallationSelfEdit:'撤销编辑安装实例通用文档的权限',
    installationKnowledge:'模型只能搜索安装实例的通用知识。',
    eraseCurrent:'当前修订将被清除', keepCurrent:'当前修订将保留'},
}
const labelsFor = (lang:string)=>localLabels[lang==='ru' || lang==='zh' ? lang : 'en']

// Keep private views and drafts in the mounted pane. No window handoff participant.
export function PersonaPanel({section, sid, disabled}:Props) {
  const {t} = useI18n()
  return <section className="liflex-persona" aria-label={t('persona.'+section)}>
    <h2>{t('persona.'+section)}</h2>
    {disabled ? <p role="status">{t('persona.unavailable')}</p>
      : <PrivatePane key={JSON.stringify([section,sid])} section={section} sid={sid}/>}
  </section>
}

function PrivatePane({section,sid}:Omit<Props,'disabled'>) {
  const {t,lang} = useI18n()
  const [settings,setSettings] = useState<PersonaStatus>()
  const [view,setView] = useState<PersonaReply>()
  const [readError,setReadError] = useState('')
  const [notice,setNotice] = useState('')
  const [busy,setBusy] = useState(false)
  const [checking,setChecking] = useState(true)
  const outstanding = useRef(0)
  const writing = useRef(false)
  const reading = useRef(false)
  const checkingRef = useRef(true)
  const active = useRef(false)
  const topic = section==='knowledge' ? {topic:'knowledge'} : {}

  const refresh = useCallback(async (verify = false) => {
    if(reading.current && !verify) return
    const seq = ++outstanding.current
    reading.current = true
    if(verify){
      checkingRef.current = true
      setChecking(true)
    }
    const [status, response] = await Promise.all([
      personaRequest({action:'status', sid}),
      personaRequest({action:'list', sid, ...(section==='knowledge' ? {topic:'knowledge'} : {})}),
    ]).catch(()=>[{status:'offline'}, {status:'offline'}] as [PersonaReply,PersonaReply])
    if(seq!==outstanding.current) return
    reading.current = false
    const valid = status.status==='ok' && status.settings && status.knowledge
    setSettings(valid ? status as PersonaStatus : undefined)
    setView(response.status==='ok' && response.snapshot ? response : undefined)
    setReadError(!valid ? status.status==='ok' ? 'unavailable' : status.status
      : response.status!=='ok' ? response.status : '')
    checkingRef.current = false
    setChecking(false)
  },[section,sid])

  useEffect(()=>{
    active.current = true
    const updateRoute = ()=>void refresh(true)
    void refresh(true)
    window.addEventListener('liflex-models-changed',updateRoute)
    const timer = setInterval(()=>{if(!writing.current && !checkingRef.current) void refresh()},2500)
    return ()=>{
      active.current = false
      ++outstanding.current
      clearInterval(timer)
      window.removeEventListener('liflex-models-changed',updateRoute)
    }
  },[refresh])

  async function write(payload:Data, revoke=false) {
    if(writing.current || checkingRef.current && !revoke) return false
    writing.current = true
    setBusy(true)
    setNotice('')
    try {
      const {status} = await personaRequest({...topic,...payload,sid}).catch(()=>({status:'offline'}))
      if(active.current){
        await refresh(true)
        if(active.current) setNotice(status)
      }
      return status==='ok'
    } finally {
      writing.current = false
      if(active.current) setBusy(false)
    }
  }

  const recipient = settings?.recipient
  const projectGrant = settings?.project && settings.authorized && settings.authorization_scope!=='project'
  const inheritedSelfEdit = projectGrant && settings.authorization_scope==='installation' && settings.settings.self_edit
  const projectMessage = settings?.authorization_scope==='installation'
    ? labelsFor(lang).installationPersona : t('persona.scopeUnknown')
  const consentMessage = settings?.authorized?'persona.on'
    : settings?.settings.enabled?'persona.otherRecipient':'persona.off'
  const broker = settings?.knowledge
  const brokerReady = !!broker && (!broker.status || broker.status==='ok')
    && Array.isArray(broker.stores) && Array.isArray(broker.retrievers)
    && typeof broker.generation==='string'
  const disabled = busy || checking || !!readError
  return <>
    {!settings && checking && <p role="status">{t('persona.loading')}</p>}
    {readError && <p role="alert">{statusMessage(t,readError)}</p>}
    {notice && <p role={notice==='ok'||notice==='cancelled'?'status':'alert'}>{statusMessage(t,notice)}</p>}
    <div className="persona-toolbar">
      {settings && <span>{t(settings.project?'persona.scopeProject':'persona.scopeLocal')}</span>}
      <button type="button" disabled={busy || checking} onClick={()=>void refresh(true)}>{t('persona.refresh')}</button>
    </div>
    {section==='persona' && <>
      <article className="persona-consent">
        <h3>{t('persona.context')}</h3>
        <p><strong>{t('persona.recipient')}</strong>{' '}
          {recipient ? <bdi>{recipient.provider} / {recipient.model}</bdi> : t('persona.noRecipient')}</p>
        <p>{projectGrant?projectMessage:t(consentMessage)}</p>
        <p className="persona-chat-guide">{t(sid?'persona.chatGuide':'persona.openChatGuide')}</p>
        <p>{t('persona.disclosure')}</p>
        <p>{t(settings && !brokerReady?'persona.knowledgeUnavailable'
          : broker?.enabled?'persona.recallOn':'persona.recallOff')}</p>
        <p>{t('persona.privateTurn')}</p>
        <label><input type="checkbox" checked={!!(settings?.authorized && settings.settings.self_edit)}
          disabled={disabled || !settings?.authorized || !recipient || projectGrant}
          onChange={event=>{
            if(settings?.authorized && !projectGrant && recipient) void write({action:'configure', enabled:true,
              expected_generation:settings.settings.generation, recipient, self_edit:event.target.checked})
          }}/>{t('persona.selfEdit')}</label>
        {inheritedSelfEdit && <button type="button" disabled={disabled || !recipient}
          onClick={()=>void write({action:'configure', enabled:false, self_edit_only:true,
            expected_generation:settings.settings.generation, recipient})}>
          {labelsFor(lang).revokeInstallationSelfEdit}
        </button>}
        <p>{t('persona.userConsent')}</p>
        <div className="persona-actions">
          {(!settings?.authorized || projectGrant) && <button className="primary" type="button" disabled={disabled || !recipient}
            onClick={()=>settings && recipient && void write({action:'configure', enabled:true, self_edit:false,
              recipient, expected_generation:settings.settings.generation})}>
            {t(projectGrant?'persona.enableProject':'persona.enable')}
          </button>}
          {(settings?.settings.enabled || readError && !settings) &&
            <button type="button" disabled={busy} onClick={()=>void write({action:'configure', enabled:false,
              ...(settings ? {expected_generation:settings.settings.generation} : {})},true)}>{t('persona.disable')}</button>}
        </div>
      </article>
      {view?.documents && view.snapshot && <DocumentShelf key={recipient?.binding ?? ''}
        view={{snapshot:view.snapshot,data:view.documents}} sid={sid} disabled={disabled} write={write}/>}
    </>}
    {section==='knowledge' && <>
      {settings && (brokerReady ? <KnowledgeControls key={JSON.stringify([recipient?.binding,broker.generation])}
        settings={settings} disabled={disabled} write={write}/>
        : <p role="alert">{t('persona.knowledgeUnavailable')}</p>)}
      {view?.records && view.snapshot && <KnowledgeShelf key={recipient?.binding ?? ''}
        view={{snapshot:view.snapshot,data:view.records}} conflicts={view.conflicts ?? []} disabled={disabled} write={write}/>}
    </>}
  </>
}

function statusMessage(t:ReturnType<typeof useI18n>['t'], status:string) {
  switch(status){
    case 'ok': case 'cancelled': case 'stale': case 'conflict': case 'offline': case 'invalid':
    case 'denied': case 'busy': case 'missing': case 'disabled':
      return t('persona.status.'+status)
    default: return t('persona.unavailable')
  }
}

function DocumentShelf({view,sid,disabled,write}:{
  view:Viewed<NonNullable<PersonaReply['documents']>>; sid:string|null; disabled:boolean; write:Write
}) {
  const {t} = useI18n()
  const available = documents.filter(name=>view.data[name])
  const [selected,select] = useState<PersonaDocumentName>('SOUL')
  const name = available.includes(selected) ? selected : available[0]
  const document = view.data[name]
  return <article>
    <label>{t('persona.document')}
      <select value={name ?? ''} onChange={event=>select(event.target.value as PersonaDocumentName)}>
        {available.map(name=><option key={name} value={name}>{name}</option>)}
      </select>
    </label>
    {document && <DocumentView key={name} name={name} document={document} snapshot={view.snapshot}
      sid={sid} disabled={disabled} write={write}/>}
  </article>
}

type DocumentDraft = {
  action:'edit'|'revert'|'erase'; revision:string; snapshot:string; external?:string
  accept?:boolean; target?:string; text?:string; erasure?:ErasePreview
}
type ErasePreview = {erasure:string; affected:Array<{
  document:PersonaDocumentName; revisions:string[]; removes_current:boolean
}>}

function DocumentView({name,document,snapshot,sid,disabled,write}:{
  name:PersonaDocumentName; document:PersonaDocument; snapshot:string; sid:string|null; disabled:boolean; write:Write
}) {
  const {t,lang} = useI18n()
  const [draft,setDraft] = useState<DocumentDraft>()
  const [text,setText] = useState('')
  const [historyStatus,setHistoryStatus] = useState('')
  const historyRequest = useRef(0)
  useEffect(()=>()=>{historyRequest.current++},[])

  function choose(action:DocumentDraft['action'], options:Partial<DocumentDraft>={}) {
    historyRequest.current++
    setHistoryStatus('')
    setText(options.text ?? '')
    setDraft({action, revision:document.revision, snapshot, external:document.external_revision, ...options})
  }

  async function readEdition(target:string) {
    const seq = ++historyRequest.current
    setDraft(undefined)
    setHistoryStatus('loading')
    const reply = await personaRequest({action:'history', document:name, revision:target, expected_snapshot:snapshot, sid})
      .catch(()=>({status:'offline'} as PersonaReply))
    if(seq!==historyRequest.current) return
    if(reply.status==='ok' && reply.snapshot===snapshot && reply.entry?.revision===target && typeof reply.entry.text==='string')
      choose('revert',{target,text:reply.entry.text})
    else setHistoryStatus(reply.status==='ok'?'stale':reply.status)
  }

  async function readErasure() {
    const seq = ++historyRequest.current
    setDraft(undefined)
    setHistoryStatus('loading')
    const expected_external = document.external_revision
    const reply = await personaRequest({action:'get', preview:'erase', document:name, sid,
      expected_revision:document.revision, expected_snapshot:snapshot,
      ...(expected_external===undefined ? {} : {expected_external})})
      .catch(()=>({status:'offline'})) as PersonaReply & Partial<ErasePreview>
    if(seq!==historyRequest.current) return
    const {erasure,affected} = reply
    const complete = Array.isArray(affected) && affected.some(row=>row?.document===name)
      && affected.every(row=>row && documents.includes(row.document) && typeof row.removes_current==='boolean'
        && Array.isArray(row.revisions) && row.revisions.length && row.revisions.every(id=>typeof id==='string'))
    if(reply.status==='ok' && reply.snapshot===snapshot && typeof erasure==='string' && erasure && complete)
      choose('erase',{erasure:{erasure,affected}})
    else setHistoryStatus(reply.status==='ok'?'stale':reply.status)
  }

  const stale = !!draft && (draft.snapshot!==snapshot || draft.revision!==document.revision
    || draft.external!==document.external_revision)
  const external = document.status==='external'
  const label = draft?.action==='revert' ? 'restore' : draft?.action==='erase' ? 'forget'
    : name==='USER' ? 'approveUser' : 'saveDocument'
  return <>
    <p>{t('persona.current')} · <code>{document.revision}</code></p>
    {document.text===null ? <p>{t('persona.noDocument')}</p> : <pre>{document.text}</pre>}
    {external && <>
      <p role="alert">{t('persona.external')}</p>
      {document.external_text!=null && <pre>{document.external_text}</pre>}
    </>}
    <div className="persona-actions">
      {external ? <>
        <button type="button" disabled={disabled || document.external_text==null}
          onClick={()=>choose('edit',{accept:true,text:document.external_text ?? ''})}>{t('persona.adoptExternal')}</button>
        <button type="button" disabled={disabled} onClick={()=>choose('edit',{accept:false,text:document.text ?? ''})}>
          {t('persona.discardExternal')}</button>
      </> : <button type="button" disabled={disabled}
        onClick={()=>choose('edit',{text:document.text ?? ''})}>{t('persona.edit')}</button>}
      {document.status!=='erased' && <button type="button" disabled={disabled}
        onClick={()=>void readErasure()}>{t('persona.forget')}</button>}
    </div>
    {!!document.history?.length && <details>
      <summary>{t('persona.history')}</summary>
      <ol className="persona-history">
        {document.history.map(edition=><li key={edition.revision}>
          <div><time dateTime={edition.at}>{new Date(edition.at).toLocaleString(lang)}</time>{' · '}
            {t('persona.source.'+edition.source)}{' · '}<code>{edition.revision}</code></div>
          <div>{edition.reason}</div>
          {edition.revision!==document.revision && edition.operation!=='erase' && <button type="button"
            disabled={disabled || external} onClick={()=>void readEdition(edition.revision)}>{t('persona.preview')}</button>}
        </li>)}
      </ol>
    </details>}
    {historyStatus && <p role={historyStatus==='loading'?'status':'alert'}>
      {historyStatus==='loading'?t('persona.loading'):statusMessage(t,historyStatus)}
    </p>}
    {draft && <DecisionForm key={JSON.stringify([draft.action,draft.target,draft.accept,draft.revision])}
      label={t('persona.'+label)} disabled={disabled} stale={stale}
      unchanged={draft.action==='edit' && draft.accept===undefined && text.replace(/\r\n?/g,'\n')===document.text}
      cancel={()=>setDraft(undefined)} onDecide={async reason=>{
        const base = {action:draft.action, document:name, reason,
          expected_revision:draft.revision, expected_snapshot:draft.snapshot}
        const reconcile = draft.external ? {expected_external:draft.external} : {}
        const accepted = await write(draft.action==='revert' ? {...base,target_revision:draft.target}
          : draft.action==='erase' ? {...base,...reconcile,expected_erasure:draft.erasure?.erasure}
          : draft.accept!==undefined ? {...base,...reconcile,accept:draft.accept}
          : {...base,text})
        if(accepted) setDraft(current=>current===draft?undefined:current)
      }}>
      {draft.action==='erase' ? <>
        <p>{t('persona.eraseDocument',{name})}</p>
        <ul className="persona-history">{draft.erasure?.affected.map(row=><li key={row.document}>
          <strong>{row.document}</strong>{' · '}{labelsFor(lang)[row.removes_current?'eraseCurrent':'keepCurrent']}
          <ul>{row.revisions.map(revision=><li key={revision}><code>{revision}</code></li>)}</ul>
        </li>)}</ul>
      </>
        : draft.action==='revert' || draft.accept!==undefined ? <pre>{draft.text}</pre>
        : <label>{t('persona.documentText')}<textarea value={text} onChange={event=>setText(event.target.value)}/></label>}
    </DecisionForm>}
  </>
}

function DecisionForm({label,disabled,stale,cancel,onDecide,children,needsReason=true,unchanged=false}:{
  label:string; disabled:boolean; stale:boolean; cancel:()=>void
  onDecide:(reason:string)=>Promise<void>; children:ReactNode; needsReason?:boolean; unchanged?:boolean
}) {
  const {t} = useI18n()
  const [reason,setReason] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(()=>heading.current?.focus(),[])
  const canDecide = !disabled && !stale && !unchanged && (!needsReason || !!reason.trim())
  return <form data-editing onSubmit={event=>{
    event.preventDefault()
    if(canDecide) void onDecide(reason.trim())
  }}>
    <h3 ref={heading} tabIndex={-1}>{label}</h3>
    {stale && <p role="alert">{t('persona.staleDraft')}</p>}
    <fieldset disabled={disabled || stale}>
      {children}
      {needsReason && <label>{t('persona.reason')}<input required maxLength={1024} value={reason}
        onChange={event=>setReason(event.target.value)}/></label>}
    </fieldset>
    <div className="persona-actions">
      <button type="button" onClick={cancel}>{t('persona.cancel')}</button>
      <button type="submit" className="primary" disabled={!canDecide}>{label}</button>
    </div>
  </form>
}

function KnowledgeControls({settings,disabled,write}:{settings:PersonaStatus; disabled:boolean; write:Write}) {
  const {t,lang} = useI18n()
  const {knowledge,recipient} = settings
  const authorized = settings.authorized && (!settings.project || settings.authorization_scope==='project')
  const configure = (change:Data)=>void write({action:'configure', expected_generation:knowledge.generation, ...change})
  return <article>
    <p>{t('persona.knowledgeHelp')}</p>
    <p>{t(knowledge.enabled?'persona.knowledgeOn':'persona.knowledgeOff')}</p>
    {knowledge.enabled && settings.project && settings.authorization_scope==='installation' &&
      <p>{labelsFor(lang).installationKnowledge}</p>}
    <p><strong>{t('persona.recipient')}</strong>{' '}
      {recipient ? <bdi>{recipient.provider} / {recipient.model}</bdi> : t('persona.noRecipient')}</p>
    {!authorized && <p>{t('persona.knowledgeNeedsConsent')}</p>}
    <button type="button" disabled={disabled || !knowledge.enabled && (!authorized || !recipient)}
      onClick={()=>configure(knowledge.enabled ? {enabled:false}
        : {enabled:true,recipient,expected_persona_generation:settings.settings.generation})}>
      {t(knowledge.enabled?'persona.knowledgeDisable':'persona.knowledgeEnable')}
    </button>
    <div className="persona-adapters">
      <Adapter kind="store" knowledge={knowledge} disabled={disabled} change={value=>configure({store:value})}/>
      <Adapter kind="retriever" knowledge={knowledge} disabled={disabled} change={value=>configure({retriever:value})}/>
    </div>
  </article>
}

function Adapter({kind,knowledge,disabled,change}:{
  kind:'store'|'retriever'; knowledge:KnowledgeSettings; disabled:boolean; change:(value:string)=>void
}) {
  const {t} = useI18n()
  const [selected,select] = useState(knowledge[kind])
  const options = kind==='store'?knowledge.stores:knowledge.retrievers
  return <fieldset disabled={disabled}>
    <label>{t('persona.'+kind)}
      <select value={selected} onChange={event=>select(event.target.value)}>
        {options.map(id=><option key={id} value={id}>{id}</option>)}
      </select>
    </label>
    <p>{t('persona.adapterCurrent',{id:knowledge[kind]})}</p>
    <button type="button" disabled={selected===knowledge[kind]} onClick={()=>change(selected)}>
      {t(kind==='store'?'persona.transferStore':'persona.changeRetriever')}
    </button>
  </fieldset>
}

type RecordDraft = {record?:KnowledgeRecord; snapshot:string; erase:boolean}

function KnowledgeShelf({view,conflicts,disabled,write}:{
  view:Viewed<KnowledgeRecord[]>; conflicts:string[]; disabled:boolean; write:Write
}) {
  const {t} = useI18n()
  const [filter,setFilter] = useState('')
  const [draft,setDraft] = useState<RecordDraft>()
  const [serial,increment] = useState(0)
  function choose(record?:KnowledgeRecord,erase=false){
    setDraft({record,erase,snapshot:view.snapshot})
    increment(id=>id+1)
  }
  const records = view.data.filter(record=>record.subject.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()))
  return <article>
    <h3>{t('persona.records')}</h3>
    <label>{t('persona.filter')}<input type="search" value={filter} onChange={event=>setFilter(event.target.value)}/></label>
    <button type="button" disabled={disabled} onClick={()=>choose()}>{t('persona.addRecord')}</button>
    {draft && <RecordForm key={serial} draft={draft} stale={draft.snapshot!==view.snapshot}
      disabled={disabled} write={write} close={()=>setDraft(current=>current===draft?undefined:current)}/>}
    {!records.length && <p>{t('persona.noRecords')}</p>}
    {records.map(record=><details key={record.id}>
      <summary><bdi>{record.subject}</bdi></summary>
      {conflicts.includes(record.subject) && <p role="alert">{t('persona.status.conflict')}</p>}
      <p>{t(record.effective?'persona.effective':'persona.inactive')} · {t('persona.source.'+record.source)}
        {' · '}{t('persona.recordVersion',{revision:record.revision})}</p>
      <pre>{formatValue(record.value)}</pre>
      {record.reason && <p>{record.reason}</p>}
      <div className="persona-actions">
        <button type="button" disabled={disabled} onClick={()=>choose(record)}>{t('persona.correctRecord')}</button>
        <button type="button" disabled={disabled} onClick={()=>choose(record,true)}>{t('persona.deleteRecord')}</button>
      </div>
    </details>)}
  </article>
}

function formatValue(value:unknown){
  return typeof value==='string'?value:JSON.stringify(value,null,2)
}

function RecordForm({draft,stale,disabled,write,close}:{
  draft:RecordDraft; stale:boolean; disabled:boolean; write:Write; close:()=>void
}) {
  const {t} = useI18n()
  const {record,snapshot,erase} = draft
  const structured = !!record && typeof record.value!=='string'
  const [subject,setSubject] = useState(record?.subject ?? '')
  const [value,setValue] = useState(record ? formatValue(record.value) ?? '' : '')
  const [invalid,setInvalid] = useState(false)
  return <DecisionForm label={t(erase?'persona.forgetRecord':'persona.saveRecord')}
    disabled={disabled} stale={stale} cancel={close} needsReason={!erase}
    onDecide={async reason=>{
      const base = {expected_snapshot:snapshot, ...(record ? {id:record.id, expected_revision:record.revision} : {})}
      let decoded:unknown = value
      if(!erase){
        try {
          if(!subject.trim() || !value.trim()) throw new Error('Empty knowledge record')
          if(structured) decoded=JSON.parse(value)
        } catch {
          setInvalid(true)
          return
        }
      }
      const ok = await write(erase ? {...base,action:'erase'}
        : {...base,action:'edit',subject:subject.trim(),value:decoded,reason,
          ...(record ? {effective_at:record.effective_at,expires_at:record.expires_at} : {})})
      if(ok) close()
    }}>
    {erase ? <p>{t('persona.eraseRecord',{subject:record?.subject})}</p> : <>
      <label>{t('persona.subject')}<input required value={subject} maxLength={256}
        onChange={event=>{setSubject(event.target.value);setInvalid(false)}}/></label>
      <label>{t(structured?'persona.jsonValue':'persona.value')}<textarea value={value}
        onChange={event=>{setValue(event.target.value);setInvalid(false)}} required/></label>
      {invalid && <p role="alert">{t('persona.status.invalid')}</p>}
    </>}
  </DecisionForm>
}
