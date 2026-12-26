import {useLayoutEffect} from 'react'
import {forkRequest,type Data} from './forkProtocol'

// Read once at mount. Keep late-mounted panels until their first snapshot arrives.
let restored:Data={}
let ticket:string|undefined
let initialized=false
export function windowInitialized(){ initialized=true }
export async function windowRendered(){
  if(!ticket || !initialized) return
  const ack=await forkRequest('window_ready',{ticket})
  if(ack.status==='ok'){
    ticket=undefined
    // While the host holds the handoff ticket it rejects model_state.
    // Refresh from the controller once admission reopens. Never replay a choice.
    window.dispatchEvent(new Event('liflex-models-changed'))
  }
}
const parts=new Map<string,()=>unknown>()
export async function restoreWindow(){
  if(!window.liflex) return
  const reply=await forkRequest('window_state') as {state?:Data;ticket?:string}
  if(reply.state?.format===1){
    restored=reply.state
    ticket=reply.ticket
  }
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
  let timer:ReturnType<typeof setTimeout>|undefined
  let roots:HTMLElement[]=[]
  try{
    notify('Готовим обновление интерфейса…')
    const result=await forkRequest('window_prepare',{generation}) as {status:string;id?:string}
    if(result.status!=='ready'){
      notify(result.status==='failed'?failed:pending)
      return
    }
    // A modal dialog escapes an inert ancestor. Freeze both before collecting.
    roots=[document.body,...document.querySelectorAll<HTMLDialogElement>('dialog[open]')].filter(el=>!el.inert)
    for(const root of roots) root.inert=true
    const state:Data={...restored,format:1}
    for(const [key,capture] of parts){
      const value=capture()
      if(value===undefined){
        notify('Завершите редактирование формы или работу с вложениями перед обновлением.')
        return
      }
      state[key]=value
    }
    // No field scraping, click replay, credentials or provider settings.
    const expires=Date.now()+9000
    const reply=await Promise.race([
      forkRequest('window_apply',{generation,id:result.id,state,expires}),
      new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('Update expired')),10000)})
    ])
    committed=reply.status==='ok'
    if(!committed) notify(reply.status==='failed'?failed:pending)
  }catch{notify(failed)}
  finally{
    clearTimeout(timer)
    if(!committed){
      for(const root of roots) root.inert=false
      running=false
    }
  }
}
