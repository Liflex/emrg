import {useLayoutEffect} from 'react'
import {forkRequest,type Data} from './forkProtocol'

// Read once at mount. Keep late-mounted panels until their first snapshot arrives.
let restored:Data={}
const parts=new Map<string,()=>unknown>()
export async function restoreWindow(){
  if(!window.liflex) return
  const reply=await forkRequest('window_state') as {state?:Data}
  if(reply.state?.format===1) restored=reply.state
}
export function initial<T>(key:string, fallback:T):T{
  return Object.hasOwn(restored,key)?restored[key] as T:fallback
}
export function useWindowPart(key:string, capture:()=>unknown){
  useLayoutEffect(()=>{
    if(!window.liflex)return
    delete restored[key]
    parts.set(key,capture)
    return ()=>{parts.delete(key)}
  })
}

export const pending='Обновление окна начнётся после завершения задач.'
const failed='Не удалось обновить окно. Черновики сохранены в текущем окне. Проверьте исходники и повторите.'
let running=false
export async function refreshWindow(generation:number, notify:(message:string)=>void){
  if(running)return
  running=true
  let committed=false
  const root=document.body
  try{
    notify('Готовим обновление интерфейса…')
    const result=await forkRequest('window_prepare',{generation}) as {status:string;id?:string}
    if(result.status!=='ready'){
      notify(result.status==='failed'?failed:pending)
      return
    }
    const state:Data={...restored,format:1}
    for(const [key,capture] of parts){
      const value=capture()
      if(value===undefined){
        notify('Завершите редактирование формы или сохраните её перед обновлением.')
        return
      }
      state[key]=value
    }
    // No field scraping, click replay, credentials or provider settings.
    root.inert=true
    const reply=await forkRequest('window_apply',{generation,id:result.id,state})
    committed=reply.status==='ok'
    if(!committed) notify(reply.status==='failed'?failed:pending)
  }catch{notify(failed)}
  finally{
    if(!committed){
      root.inert=false
      running=false
    }
  }
}
