export type Data = Record<string, unknown>
export type Card = {
  id:string; rev:number; version:number; source:string; state:string; base:string
  summary:string; paths:string[]; diff:string; previous_diff:string; checks:Record<string,boolean>
  risks:string[]; permissions:string[]; modules:string[]; comments:string[]; dialog:string
  resolution?:string; excluded?:string[]; commits?:string[]; commit_count?:number; attention?:string[]; dependencies?:Record<string,string[]>
  agent_review?:string; review_model?:string; review_partial?:boolean
  blockers:string[]; applications:number; can_recheck?:boolean; blocked_by?:string[]; conflicts?:string[]
}
export type ProviderKind = 'http' | 'codex'
export type Provider = {id:string; url:string; models:string[]; has_key:boolean; delegation?:boolean; vision:boolean; context_window:number; kind?:ProviderKind; effort?:string; efforts?:Record<string,string[]>}
export type CodexModel = {model:string; efforts:string[]}
export type Choice = {scope:string; provider:string; model:string; effort?:string}
export type Panel = {id:string; version:string; permissions:string[]; enabled:boolean; granted?:boolean; missing?:string[]; dependants?:string[]; error:string; view?:{title:string; fields:string[]}}
export type Note = {id:number; version:number; text:string; state:string; source:string; sid?:string; message?:string; history?:{action:string}[]}
export type Reply = {status:string; notes?:Note[]; missing?:number[]; note?:Note; error?:string; card?:Card; ticket?:string; catalog?:CodexModel[]}
export type UpstreamStatus = '' | 'checking' | 'new' | 'unchanged' | 'failed' | 'stale'
  | 'reviewing' | 'review_failed' | 'needs_model' | 'reviewed'
export type Snapshot = Reply & {
  rules?:{id:string; scope:string; target:string; body:string}[]
  providers:Provider[]; choices:Choice[]; modules:Panel[]; cards:Card[]
  messages:{sid:string;rid:string;body:string;state:string;result:string;partial:string}[]
  active:{generation:number;bundle:string;previous:string|null}
  schedule?:{feedback:string;paths:string[];due:number}
  upstream_daily?:boolean; upstream_hours?:number; upstream_ai?:boolean; upstream_due?:number|null
  upstream_status?:UpstreamStatus
  model_revision?:number; sourceChanged?:boolean; windowVersion?:string
  jobs:string[]; draining:boolean; errors:string[]
}

declare global {
  interface Window {liflex:{request:(op:string,payload:Data,rid:string)=>Promise<Reply>}}
}

export function forkRequest(op:string,payload:Data={},rid:string=crypto.randomUUID()):Promise<Reply> {
  return window.liflex.request(op,payload,rid)
}
