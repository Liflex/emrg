import {useContext} from 'react'
import {ForkContext} from '../lib/forkContext'

export function ModulesPanel(){
  const {data,call}=useContext(ForkContext)
  if(!data.modules.length)return <article>Нет установленных модулей</article>
  return <div className="settings">{data.modules.map(m=><article key={m.id}>
    <small>Личный модуль {m.version&&'· '+m.version} · {m.enabled?'Включён':m.granted?'Приостановлен':'Выключен'}</small>
    <h2>{m.view?.title??m.id}</h2>
    <p>{m.id} · {m.permissions.join(', ')}</p>
    {m.error&&<p className="fail">{m.error==='missing_module'?'Модуль отсутствует. Разрешение осталось на этом компьютере.':m.error}</p>}
    {!!m.missing?.length&&<p>Сначала включите {m.missing.join(', ')}</p>}
    {!!m.dependants?.length&&<p>Сначала отключите {m.dependants.join(', ')}</p>}
    {m.enabled&&m.view?.fields.map(k=><pre key={k}>{k} · {k==='generation'?data.active.generation:data.active.bundle}</pre>)}
    <p>Смена модулей отменит ожидающее применение. После проверки примите правку заново.</p>
    <button disabled={m.granted?!!m.dependants?.length:!!m.error||!!m.missing?.length}
      onClick={()=>call('module',{id:m.id,enabled:!m.granted,grants:m.granted?[]:m.permissions})}>
      {m.enabled?'Отключить':m.granted?'Отозвать разрешение':'Разрешить и включить'}</button>
  </article>)}</div>
}
