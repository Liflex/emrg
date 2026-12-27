export type Data = Record<string, unknown>
export type Card = {
  id:string; rev:number; version:number; source:string; state:string; base:string
  summary:string; paths:string[]; diff:string; previous_diff:string; checks:Record<string,boolean>
  risks:string[]; permissions:string[]; modules:string[]; comments:string[]; dialog:string
  resolution?:string; excluded?:string[]; commits?:string[]; commit_count?:number; attention?:string[]; dependencies?:Record<string,string[]>
  agent_review?:string; review_model?:string; review_partial?:boolean
  blockers:string[]; applications:number; can_recheck?:boolean; blocked_by?:string[]; conflicts?:string[]
  target_commit?:string; checked_generation?:number; installed_commit?:string; redacted?:boolean
  proof?:{
    ready:boolean; revision:string; reason:string
    participants?:Record<string,{provider:string;model:string}>
    reviews?:Record<string,{status:string;assessment:string}>
    dissent?:{kind:string;reason?:string}[]
    author_overlap?:boolean; author_provider_overlap?:boolean; shared_provider?:boolean
  }
  evidence?:{
    checks?:string[]; cost?:{calls?:number;tokens?:number}
    comparison?:string; choice?:string; controls?:Record<string,string>
    archive_candidate?:{id:string}
  }
  effects?:{
    startup?:{ok:boolean}
    operations?:{before:number;after:number}
    owner?:{verdict:string}
  }
  followup?:{rollback_available:boolean}
}
export function initiativeTarget(card:Card) {
  return card.target_commit??card.installed_commit??card.evidence?.archive_candidate?.id
}
export type ProviderKind = 'http' | 'codex'
export type Provider = {id:string; url:string; models:string[]; has_key:boolean; delegation?:boolean; vision:boolean; context_window:number; kind?:ProviderKind; effort?:string; efforts?:Record<string,string[]>}
export type CodexModel = {model:string; efforts:string[]}
export type Choice = {scope:string; provider:string; model:string; effort?:string}
export type Panel = {id:string; version:string; permissions:string[]; enabled:boolean; granted?:boolean; missing?:string[]; dependants?:string[]; error:string; view?:{title:string; fields:string[]}}
export type Note = {id:number; version:number; text:string; state:string; source:string; sid?:string; message?:string; history?:{action:string}[]}
export type InitiativeMode = 'off' | 'local' | 'auto'
export const initiativeModes:InitiativeMode[] = ['off','local','auto']
export type InitiativeDirection = 'defect' | 'improvement' | 'capability'
export const initiativeDirections:InitiativeDirection[] = ['defect','improvement','capability']
export type Observation = {
  id:string; source:string; component:string; operation:string; outcome:string; version:string
  episodes:number; repeats:number; operations:number; gap:boolean
}
export type InitiativeStatus = {
  mode:InitiativeMode; directions:InitiativeDirection[]; routes:string[]; available:string[]; background:string
  route_snapshot?:string; routes_confirmed?:boolean
  calls:number; tokens:number; paused:boolean; reason:string; observations:Observation[]
  jobs:Partial<Record<'queued'|'running'|'waiting'|'finished'|'revoked',number>>
  limits:Partial<Record<'idle_seconds'|'interval_seconds'|'lease_seconds'|'variant_seconds'|'variants'|'candidates'|'calls'|'tokens',number>>
}
export type Reply = {status:string; notes?:Note[]; missing?:number[]; note?:Note; error?:string; card?:Card; ticket?:string; catalog?:CodexModel[]; initiative?:InitiativeStatus}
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
  interface Window {liflex:{request:(op:string,payload:Data,rid?:string)=>Promise<Reply>}}
}

export function forkRequest(op:string,payload:Data={},rid:string=crypto.randomUUID()):Promise<Reply> {
  return window.liflex.request(op,payload,rid)
}

export type PersonaDocumentName = 'SOUL' | 'USER' | 'MEMORY' | 'TOOLS' | 'PROJECT'
export type PersonaRecipient = {provider:string; model:string; kind:ProviderKind; binding:string}
type PersonaSettings = {enabled:boolean; self_edit:boolean; generation:string}
export type KnowledgeSettings = {
  status?:string; enabled:boolean; generation:string; store:string; retriever:string; stores:string[]; retrievers:string[]
}
export type PersonaStatus = {
  recipient:PersonaRecipient|null; settings:PersonaSettings
  authorized:boolean; project:boolean; knowledge:KnowledgeSettings
  authorization_scope?:'installation'|'project'|null
}
type PersonaEdition = {revision:string; source:string; reason:string; operation:string; at:string}
export type PersonaDocument = PersonaEdition & {
  text:string|null; status:'ok'|'external'|'erased'; history:PersonaEdition[]
  external_revision?:string; external_text?:string|null
}
export type KnowledgeRecord = {
  id:string; revision:number; subject:string; value:unknown; source:string; reason:string
  effective:boolean; recorded_at:number; effective_at:number; expires_at:number|null
}
export type PersonaReply = Reply & Partial<PersonaStatus> & {
  snapshot?:string
  documents?:Partial<Record<PersonaDocumentName,PersonaDocument>>
  entry?:PersonaEdition & {text:string}
  records?:KnowledgeRecord[]
  conflicts?:string[]
}

export async function personaRequest({sid, ...payload}:Data):Promise<PersonaReply> {
  const body = sid == null ? payload : {...payload, sid}
  const read = ['status','list','get','history','search'].includes(String(payload.action))
  return read ? window.liflex.request('persona',body) : forkRequest('persona',body)
}
