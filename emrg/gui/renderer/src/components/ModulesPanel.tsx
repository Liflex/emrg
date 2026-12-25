import {useContext} from 'react'
import {ForkContext} from '../lib/forkContext'

export function ModulesPanel(){
  const {data,call}=useContext(ForkContext)
  if(!data.modules.length)return <article>Нет установленных модулей</article>
  return <div className="settings">{data.modules.map(m=><article key={m.id}>
    <small>Личный модуль · {m.version}</small>
    <h2>{m.view?.title??m.id}</h2>
    <p>{m.id} · {m.permissions.join(', ')}</p>
    {m.error&&<p className="fail">{m.error}</p>}
    {m.enabled&&m.view?.fields.map(k=><pre key={k}>{k} · {k==='generation'?data.active.generation:data.active.bundle}</pre>)}
    <p>Смена состава вернёт ожидающие предложения на проверку.</p>
    <button disabled={!!m.error} onClick={()=>call('module',{id:m.id,enabled:!m.enabled,grants:m.enabled?[]:m.permissions})}>
      {m.enabled?'Отключить':'Разрешить и включить'}</button>
  </article>)}</div>
}
