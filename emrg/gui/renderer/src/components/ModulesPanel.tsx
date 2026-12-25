import {useContext} from 'react'
import {ForkContext} from '../lib/forkContext'

const problems:Record<string,string>={
  'linked manifest':'Описание модуля должно быть обычным файлом.',
  'conflicting identifier':'Идентификаторы модулей совпадают.',
  'incompatible API':'Версия интерфейса модуля несовместима.',
  'adapter unavailable':'Нужный адаптер недоступен.',
  'unsupported permissions or dependencies':'Недопустимые разрешения или зависимости.',
  'linked panel':'Описание панели должно быть обычным файлом.',
  'unknown field':'Неизвестное поле панели.',
  'missing or cyclic dependency':'Зависимость отсутствует или образует цикл.',
  missing_module:'Модуль отсутствует. Разрешение осталось на этом компьютере.'
}
export function ModulesPanel(){
  const {data,call}=useContext(ForkContext)
  if(!data.modules.length)return <article>Нет установленных модулей</article>
  return <div className="settings">{data.modules.map(m=>{
    const preview=m.view?.fields.map(k=><pre key={k}>{k==='generation'?'Поколение':'Коммит'} · {k==='generation'?data.active.generation:data.active.bundle}</pre>)
    return <article key={m.id}>
    <small>Личный модуль {m.version&&'· '+m.version} · {m.enabled?'Включён':m.granted?'Приостановлен':'Выключен'}</small>
    <h2>{m.view?.title??m.id}</h2>
    <p>{m.id} · {m.permissions.map(p=>p==='version.read'?'Чтение версии':p).join(', ')}</p>
    {m.error==='uncommitted_module'?<>
      <p>Черновик. Для включения сохраните файлы модуля в локальном коммите Git и перечитайте исходники. Публикация не требуется.</p>
      <details><summary>Предпросмотр без включения</summary>
        {preview}
      </details>
    </>:m.error&&<p className="fail">{problems[m.error]??'Не удалось прочитать описание модуля.'}</p>}
    {!!m.missing?.length&&<p>Сначала включите {m.missing.join(', ')}</p>}
    {!!m.dependants?.length&&<p>Сначала отключите {m.dependants.join(', ')}</p>}
    {m.enabled&&preview}
    <p>Смена модулей отменит ожидающее применение. После проверки примите правку заново.</p>
    <button disabled={m.granted?!!m.dependants?.length:!!m.error||!!m.missing?.length}
      onClick={()=>call('module',{id:m.id,enabled:!m.granted,grants:m.granted?[]:m.permissions})}>
      {m.enabled?'Отключить':m.granted?'Отозвать разрешение':'Разрешить и включить'}</button>
  </article>})}</div>
}
