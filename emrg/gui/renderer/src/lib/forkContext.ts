import {createContext} from 'react'
import type {Data,Reply,Snapshot} from './forkProtocol'

export const ForkContext=createContext<{
  data:Snapshot; call:(op:string,payload?:Data)=>Promise<Reply>
}>({data:{providers:[],choices:[],modules:[]} as unknown as Snapshot,
  call:async()=>({status:'offline'})})
