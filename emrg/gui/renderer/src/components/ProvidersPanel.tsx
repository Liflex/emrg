import {useContext,useId,useState} from 'react'
import {ForkContext} from '../lib/forkContext'
import type {ProviderKind} from '../lib/forkProtocol'
import {effortLabel} from '../lib/modelEffort'
import {CodexProvider} from './CodexProvider'

const profileSaved='Профиль сохранён'

export function PickModel({scope,label}:{scope:string;label:string}){
  const {data,call}=useContext(ForkContext)
  const selected=data.choices.find(x=>x.scope===scope)
  const inherited=scope.startsWith('chat/')&&!selected?data.choices.find(x=>x.scope==='default'):undefined
  const choice=selected??inherited
  const provider=data.providers.find(p=>p.id===choice?.provider)
  const knownEfforts=choice&&provider?.kind==='codex'&&provider.models.includes(choice.model)
    ?provider.efforts?.[choice.model]:undefined
  const showEffort=choice&&Array.isArray(knownEfforts)
  const background=scope==='background'
  const hintId=useId()
  return <div>
    <div className={showEffort?'line':undefined}>
      <label style={showEffort?{minWidth:0,maxWidth:'100%'}:undefined}>{label}<select style={{maxWidth:'100%'}}
        aria-label={label} aria-describedby={background?hintId:undefined}
        value={selected?JSON.stringify([selected.provider,selected.model]):''} onChange={e=>{
          if(!e.target.value){
            void call('select',{scope,clear:true})
            return
          }
          const [provider,model]=JSON.parse(e.target.value)
          void call('select',{scope,provider,model})
        }}>
        <option value="" disabled={scope==='default'}>{background?'Отключено':scope.startsWith('chat/')?(inherited?'По умолчанию · '+inherited.provider+' / '+inherited.model:'По умолчанию'):'Выберите модель'}</option>
        {data.providers.flatMap(p=>p.models.map(model=>{
          const key=JSON.stringify([p.id,model])
          return <option key={key} value={key}>{p.id} / {model}</option>
        }))}
      </select></label>
      {showEffort&&<label>Уровень рассуждений<select aria-label={label+' — уровень рассуждений'}
        value={choice.effort??''} onChange={e=>{
          void call('select',{scope,provider:choice.provider,model:choice.model,effort:e.target.value})
        }}>
        <option value="">Как в профиле</option>
        <option value="default">По умолчанию для модели</option>
        {choice.effort&&choice.effort!=='default'&&!knownEfforts.includes(choice.effort)&&
          <option value={choice.effort} disabled>{effortLabel(choice.effort)} (недоступен)</option>}
        {[...new Set(knownEfforts)].filter(value=>value&&value!=='default').map(value=>
          <option key={value} value={value}>{effortLabel(value)}</option>)}
      </select></label>}
    </div>
    {background&&<p id={hintId}>{choice?'Фоновая модель выбирается отдельно от модели для чатов.':
      'Самоулучшение выключено, пока вы отдельно не выберете фоновую модель.'}</p>}
  </div>
}

export function ProvidersPanel(){
  const {data,call}=useContext(ForkContext)
  const [id,select]=useState(()=>data.choices.find(c=>c.scope==='default')?.provider??'')
  const item=data.providers.find(p=>p.id===id)
  const [newKind,setKind]=useState<ProviderKind>('http')
  const kind=item?(item.kind??'http'):newKind
  const [notice,setNotice]=useState('')
  const formKey=JSON.stringify([id,kind,!!item])
  function open(id:string,kind:ProviderKind='http'){
    select(id)
    setKind(kind)
    setNotice('')
  }
  function saved(id:string,kind:ProviderKind){
    open(id,kind)
    setNotice(profileSaved)
  }
  return <div className="settings"><article>
    <h2>Выбор моделей</h2>
    <p>Провайдер получает запрос и контекст задачи. Смена модели действует со следующего хода.</p>
    <PickModel scope="default" label="Новые чаты"/>
    <PickModel scope="background" label="Самоулучшение"/>
    <h2>Правила подзадач</h2>
    <p>Опишите в чате, кому поручать работу. Например, «Для ревью в этом проекте выбирай вторую модель». Если срок действия непонятен, агент уточнит его.</p>
    {!data.rules?.length&&<small>Сохранённых правил пока нет.</small>}
    {data.rules?.map(rule=><blockquote key={rule.id}>
      <small>{rule.scope==='global'?'Все проекты':(rule.scope==='chat'?'Чат · ':'Проект · ')+rule.target}</small>
      <p>{rule.body}</p>
      <button onClick={()=>call('remove_rule',{id:rule.id,scope:rule.scope,target:rule.target})}>Удалить правило</button>
    </blockquote>)}
    <p>Профили хранятся на этом компьютере. Ключи защищены учётной записью Windows.</p>
  </article><article>
    <h2>Провайдер</h2>
    {!data.providers.length&&!id&&<p>Добавьте провайдера, чтобы выбрать модель для чатов.</p>}
    <div className="line">
      {!data.providers.length&&!id&&kind!=='codex'&&<button className="primary" onClick={()=>open('','codex')}>Подключить Codex</button>}
      <button onClick={()=>open('')}>＋ Новый</button>
      {data.providers.map(p=><button key={p.id} aria-pressed={p.id===id} onClick={()=>open(p.id,p.kind)}>{p.id}</button>)}
    </div>
    <label>Тип провайдера<select value={kind} disabled={!!id} onChange={e=>open('',e.target.value==='codex'?'codex':'http')}>
      <option value="http">HTTP</option>
      <option value="codex">Codex через локальный CLI</option>
    </select></label>
    {kind==='codex'?<CodexProvider key={formKey} id={id} item={item} onSaved={id=>saved(id,'codex')}
      clearSavedNotice={()=>setNotice('')}/>:<form key={formKey}
      onChange={e=>{e.currentTarget.dataset.editing='true'}}
      onReset={e=>{delete e.currentTarget.dataset.editing;setNotice('')}} onSubmit={async e=>{
      e.preventDefault()
      const form=e.currentTarget
      const f=new FormData(form)
      const secret=String(f.get('secret')||'')
      const provider={id:f.get('id'),url:f.get('url'),models:String(f.get('models')).split(',').map(s=>s.trim()),
        delegation:f.has('delegation'),delegation_url:f.has('delegation')?f.get('url'):null,
        context_window:Number(f.get('limit')),vision:f.has('vision')}
      if(data.providers.some(p=>p.id===provider.id&&p.kind==='codex')){
        setNotice('Это имя уже занято профилем Codex. Укажите другое имя.')
        return
      }
      const reply=await call('provider',{provider,secret:secret||(f.has('clear')?'':null)})
      if(!form.isConnected)return
      if(reply.status==='ok'){
        form.reset()
        saved(String(provider.id),'http')
      }else setNotice('Проверьте адрес, модели и ключ. Для смены адреса повторно укажите ключ.')
    }}>
      <label>Имя<input required name="id" readOnly={!!id} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]*" placeholder="local" defaultValue={id}/></label>
      <label>Адрес API<input onChange={e=>{
        const checkbox=e.currentTarget.form?.querySelector<HTMLInputElement>('[name=delegation]')
        if(checkbox)checkbox.checked=false
      }} required type="url" name="url" placeholder="http://127.0.0.1:11434/v1" defaultValue={item?.url}/></label>
      <label>Модели через запятую<input required name="models" defaultValue={item?.models.join(', ')}/></label>
      <label>Ключ API<input autoComplete="new-password" name="secret" type="password" placeholder={item?.has_key?'Сохранён':'Необязателен'}/></label>
      {item?.has_key&&<label><input type="checkbox" name="clear"/>Удалить ключ</label>}
      <label>Контекст в токенах<input required type="number" min="1" name="limit" defaultValue={item?.context_window??131072}/></label>
      <label><input type="checkbox" name="vision" defaultChecked={item?.vision}/>Поддержка изображений</label>
      <label><input type="checkbox" name="delegation" defaultChecked={item?.delegation}/>Разрешить подзадачи из других провайдеров</label>
      <small>Основная модель увидит имена доступных моделей. Выбранный провайдер получит задание и контекст подзадачи.</small>
      <button className="primary">Сохранить</button>{' '}
      <button type="reset">Сбросить ввод</button>
    </form>}
    <output>{notice}</output>
    {kind==='codex'&&notice===profileSaved&&<p>Выберите сохранённую модель в списке «Новые чаты» или «Текущий чат».</p>}
  </article></div>
}
