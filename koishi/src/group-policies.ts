// Instance-bound policy state. No business ledger or platform permission ownership.
import { existsSync, readFileSync, writeFileSync, renameSync, openSync, fsyncSync, closeSync, lstatSync } from 'node:fs'
import { join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'
import { createHash, randomUUID } from 'node:crypto'
import type { RankingRegion } from './group-regions'
import type { ManagementSettings } from './management'
export type Mode = 'off' | 'local' | 'model'
export interface GroupPolicy { label: string; queries: 'inherit' | 'allow' | 'pause'; notifications: 'inherit' | 'allow' | 'pause'; natural_query: 'inherit' | Mode; haneoka_unpublished: boolean }
export interface PolicyVersion { epoch: string; global_revision: number; group_revision: number }
export interface PolicySnapshot extends PolicyVersion { natural_query: Mode; haneoka_unpublished: boolean; group_region?: RankingRegion }
export type NoticeScope = { kind:'all'; exclude_group_ids:string[] } | { kind:'selected'; group_ids:string[] } | { kind:'none' }
const inherited: GroupPolicy = { label:'', queries:'inherit', notifications:'inherit', natural_query:'inherit', haneoka_unpublished:false }
const gid = (id: unknown): id is string => typeof id==='string' && /^[A-Za-z0-9_-]{1,128}$/.test(id)
export function validateGroupPolicy(value: unknown): GroupPolicy {
  const p=value as GroupPolicy
  if(!p || typeof p!=='object' || Array.isArray(p))throw Error('invalid_group_policy')
  const fields=Object.keys(p).sort().join()
  const legacy=fields==='label,natural_query,notifications,queries'
  if((!legacy && (fields!=='haneoka_unpublished,label,natural_query,notifications,queries' || typeof p.haneoka_unpublished!=='boolean'))
    || typeof p.label!=='string' || [...p.label].length>80 || /[\u0000-\u001f\u007f]/.test(p.label)
    || !['inherit','allow','pause'].includes(p.queries) || !['inherit','allow','pause'].includes(p.notifications)
    || !['inherit','off','local','model'].includes(p.natural_query))throw Error('invalid_group_policy')
  return {...structuredClone(p),haneoka_unpublished:!legacy && p.haneoka_unpublished}
}
interface Document { schema:1; instance:{platform:'qq';app_id:string;instance_id:string};revision:number;groups:Record<string,GroupPolicy> }
// A pre-upgrade gateway accepts exactly four fields per group. Keep that
// contract on disk. A recreated file can have the same groups and revision,
// so match the saved file identity as well as its contents.
function policyDigest(text:string, info:{dev:bigint;ino:bigint;mtimeNs:bigint}) {
  return createHash('sha256').update(text).update('\0'+[info.dev,info.ino,info.mtimeNs].join(':')).digest('hex')
}
function persist(file:string,text:string) {
  const temporary=file+'.'+randomUUID()+'.tmp'
  writeFileSync(temporary,text,{mode:0o600,flag:'wx'})
  const fd=openSync(temporary,'r+')
  try{fsyncSync(fd)}finally{closeSync(fd)}
  renameSync(temporary,file)
  if(process.platform!=='win32'){
    const dir=openSync(join(file,'..'),'r')
    try{fsyncSync(dir)}finally{closeSync(dir)}
  }
}
export class GroupPolicies {
  private value: Document
  private file: string
  private grants: string
  error: string | null = null
  constructor(directory: string, private identity: Document['instance']) {
    this.file=join(directory,'group-policies.v1.json')
    this.grants=join(directory,'group-unpublished.v1.json')
    this.value={schema:1,instance:identity,revision:0,groups:{}}
    try { this.value=this.read() }
    catch(error) { if((error as NodeJS.ErrnoException).code!=='ENOENT')this.error='group_policy_unavailable' }
  }
  private read(): Document {
    const grants=lstatSync(this.grants,{throwIfNoEntry:false})
    if(grants && !existsSync(this.file))throw Error('orphan_group_grants')
    const info=lstatSync(this.file,{bigint:true})
    if(!info.isFile()||info.isSymbolicLink()||info.size>131072n)throw Error('invalid_group_document')
    const text=readFileSync(this.file,'utf8')
    const p=JSON.parse(text) as Document
    if(!p || Object.keys(p).sort().join()!=='groups,instance,revision,schema' || p.schema!==1
      || !p.instance || Object.keys(p.instance).sort().join()!=='app_id,instance_id,platform'
      || Object.keys(this.identity).some(k=>(p.instance as any)[k] !== (this.identity as any)[k])
      || !Number.isSafeInteger(p.revision) || p.revision<0 || !p.groups || typeof p.groups!=='object'
      || Array.isArray(p.groups) || Object.keys(p.groups).length>128)throw Error('invalid_group_document')
    for(const [id,policy] of Object.entries(p.groups)){
      if(!gid(id))throw Error('invalid_group_id')
      const checked=validateGroupPolicy(policy)
      if(Object.hasOwn(policy,'haneoka_unpublished'))throw Error('invalid_group_document')
      p.groups[id]=checked
    }
    if(!grants)return p
    if(!grants.isFile()||grants.isSymbolicLink()||grants.size>32768)throw Error('invalid_group_grants')
    const access=JSON.parse(readFileSync(this.grants,'utf8'))
    if(!access||Object.keys(access).sort().join()!=='groups,policy_sha256,schema'||access.schema!==1
      ||typeof access.policy_sha256!=='string'||!/^[a-f0-9]{64}$/.test(access.policy_sha256)
      ||!Array.isArray(access.groups)||access.groups.length>128||!access.groups.every(gid)
      ||new Set(access.groups).size!==access.groups.length)throw Error('invalid_group_grants')
    if(access.policy_sha256!==policyDigest(text,info))return p
    for(const id of access.groups){
      if(!Object.hasOwn(p.groups,id))throw Error('invalid_group_grants')
      p.groups[id].haneoka_unpublished=true
    }
    return p
  }
  reloadRecovered() {
    const next=this.read()
    this.value=next;this.error=null
  }
  snapshot(){return {...structuredClone(this.value),availability:this.error?'unavailable':'available',reason_code:this.error}}
  get(id:string):GroupPolicy { return Object.hasOwn(this.value.groups,id)?structuredClone(this.value.groups[id]):{...inherited} }
  unpublishedPolicy(id:string):Readonly<GroupPolicy>|undefined {
    const p=Object.hasOwn(this.value.groups,id) ? this.value.groups[id] : undefined
    if(!this.error && p?.haneoka_unpublished===true && p.queries!=='pause')return Object.freeze(p)
  }
  assertPersistent(required=false) {
    let disk=this.value
    try{disk=this.read()}catch(error){if(required||(error as NodeJS.ErrnoException).code!=='ENOENT'||this.value.revision!==0)throw Error('group_policy_conflict')}
    if(!isDeepStrictEqual(disk,this.value))throw Error('group_policy_conflict')
  }
  persistenceTag() {
    const info=lstatSync(this.file,{bigint:true})
    if(!info.isFile()||info.isSymbolicLink())throw Error('group_policy_conflict')
    return {sha256:createHash('sha256').update(readFileSync(this.file)).digest('hex'),inode:String(info.ino),mtime:String(info.mtimeNs),size:String(info.size)}
  }
  update(id:unknown,policy:unknown,revision:unknown) {
    if(!gid(id))throw Error('invalid_group_id')
    return this.save({[id]:validateGroupPolicy(policy)},revision)
  }
  updateMany(policies:Record<string,GroupPolicy>,revision:unknown) {
    const entries=Object.entries(policies)
    if(!entries.length||entries.length>128)throw Error('invalid_group_batch')
    const batch=entries.map(([id,value])=>{
      if(!gid(id))throw Error('invalid_group_id')
      const policy=validateGroupPolicy(value)
      if(policy.haneoka_unpublished && !this.get(id).haneoka_unpublished)throw Error('invalid_group_batch')
      return [id,policy] as const
    })
    return this.save(Object.fromEntries(batch),revision)
  }
  private save(policies:Record<string,GroupPolicy>,revision:unknown) {
    if(this.error)throw Error('group_policy_unavailable')
    let disk=this.value
    try{disk=this.read()}catch(error){if((error as NodeJS.ErrnoException).code!=='ENOENT'){this.error='group_policy_unavailable';throw Error('group_policy_unavailable')}
      if(this.value.revision!==0)throw Error('group_policy_conflict')}
    if(revision!==disk.revision || revision!==this.value.revision || !isDeepStrictEqual(disk,this.value))throw Error('group_policy_conflict')
    if(disk.revision>=Number.MAX_SAFE_INTEGER)throw Error('group_policy_revision_capacity')
    const groups={...this.value.groups,...policies}
    if(Object.keys(groups).length>128)throw Error('group_policy_capacity')
    const next:Document={...disk,revision:disk.revision+1,groups}
    const allowed=Object.keys(groups).filter(id=>groups[id].haneoka_unpublished)
    const legacy=Object.fromEntries(Object.entries(groups).map(([id,{haneoka_unpublished,...policy}])=>[id,policy]))
    const text=JSON.stringify({...next,groups:legacy},null,2)+'\n'
    if(Buffer.byteLength(text)>131072)throw Error('group_policy_capacity')
    try {
      // Publish the new revision first. An interrupted write or an edit by
      // the old gateway can only leave a mismatch, which grants no access.
      persist(this.file,text)
      if(allowed.length||existsSync(this.grants)){
        const digest=policyDigest(text,lstatSync(this.file,{bigint:true}))
        persist(this.grants,JSON.stringify({schema:1,policy_sha256:digest,groups:allowed})+'\n')
      }
    } catch {
      // Resolve a lost write result from both files. Never retry a mutation.
      let seen:Document
      try { seen=this.read() }
      catch { this.error='group_policy_unavailable';throw Error('group_policy_save_unconfirmed') }
      if(!isDeepStrictEqual(seen,next)){
        this.value=seen
        throw Error('group_policy_save_unconfirmed')
      }
    }
    this.value=next
    return this.snapshot()
  }
  effective(id:string,settings:ManagementSettings) {
    const p=this.get(id),reasons:string[]=[],noticeReasons:string[]=[]
    const globalGroup=settings.groupsEnabled&&(!settings.groupAllowlist.length||settings.groupAllowlist.includes(id))
    if(this.error)reasons.push(this.error)
    if(!settings.queriesEnabled)reasons.push('global_queries_disabled')
    if(!globalGroup)reasons.push('global_group_excluded')
    if(p.queries==='pause')reasons.push('group_queries_paused')
    if(this.error)noticeReasons.push(this.error)
    if(!settings.notificationsEnabled)noticeReasons.push('global_notifications_disabled')
    if(!globalGroup)noticeReasons.push('global_group_excluded')
    if(p.notifications==='pause')noticeReasons.push('group_notifications_paused')
    const queries=!this.error&&settings.queriesEnabled&&globalGroup&&p.queries!=='pause'
    return { queries, haneoka_unpublished:queries && p.haneoka_unpublished,
      notifications:!this.error&&settings.notificationsEnabled&&globalGroup&&p.notifications!=='pause',
      natural_query:p.natural_query==='inherit'?'model':p.natural_query,reasons,notification_reasons:noticeReasons,
      model_ceiling:'backend_configuration_and_quota',policy:p }
  }
  noticeScope(settings:ManagementSettings):NoticeScope {
    if(this.error||!settings.notificationsEnabled||!settings.groupsEnabled)return{kind:'none'}
    if(settings.groupAllowlist.length){
      const ids=settings.groupAllowlist.filter(id=>this.effective(id,settings).notifications)
      return ids.length?{kind:'selected',group_ids:ids}:{kind:'none'}
    }
    return{kind:'all',exclude_group_ids:Object.keys(this.value.groups).filter(id=>!this.effective(id,settings).notifications)}
  }
}
