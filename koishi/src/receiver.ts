// L3: raw-event sequence ownership -> Koishi scope/permissions -> Python -> QQDelivery.
// Effects: bounded, ephemeral observation metadata in authenticated activity(); no message content.
import { createHash, randomUUID } from 'node:crypto'
import { Context, Session, Channel, User } from 'koishi'
import type { QQBot } from '@satorijs/adapter-qq'
import { BackendClient, BackendError, Plan, ModelPermission, AbortReason } from './backend'
import { decodeIncoming, Identity, Inbound, pairId, quoteReferenceProfile } from './ingress'
import { QQDelivery, QQInternal, type Outcome } from './delivery'
import { Notices } from './notices'
import { MaterialStore, materialRequest } from './materials'
import type { Management } from './management'

export interface ReceiverConfig extends Identity {
  management?: Management
  materialStateDir?: string
  notifications?: boolean; backendUrl: string; tokenEnv: string; permissions: string[]; maxPending: number
}
interface QuoteSource { messageId:string|null; at:number; seq:number; text?:string; images?:string }
function quoteFingerprint(text:string):string { return createHash('sha256').update(text).digest('hex') }
function imageFingerprint(attachments:Inbound['attachments']):string|undefined {
  if(attachments?.length)return quoteFingerprint(JSON.stringify(attachments.map(a=>[a.content_type,a.url])))
}
interface Raw { unpublishedGrant?:()=>boolean; raw: unknown; seq: number; backendSeq:number; at: number; fingerprint: string; bytes:number; conflict?: boolean }
interface Observation {
  key:string; input:Inbound; session:Session; seq:number; backendSeq:number; fingerprint:string; bytes:number; attempt:number
  policyVersion:string; continuation:boolean
  reviewedSeq?:number; predecessor?:Promise<void>; superseded?:boolean
  finishReviewWait?:()=>void
  cancelled:boolean; accepted:boolean; cancelReason?:AbortReason; timer?:ReturnType<typeof setTimeout>; promise?:Promise<void>
}
interface ObservationDiagnostic {
  at: number; correlation: string; event_type: 'GROUP_MESSAGE_CREATE'; trigger: 'observation'; stage: 'decoded' | 'backend_response' | 'backend_error'; observed: boolean | null
}
interface Job { unpublishedGrant?:()=>boolean; input: Inbound; promise: Promise<void>; delivery?: QQDelivery; plan?: Plan; session:Session; permissionAttempts:Set<string>; proactive?:Observation }
interface Flight { source: Raw; promise: Promise<boolean>; accepted: boolean }

// QQ can paste an @ as plain text and leave invisible separators next to the
// slash. Never rewrite arguments or turn an unaddressed bare slash into a ping.
function pastedSlashCommand(body: string, addressed: boolean) {
  const text = body.replace(/^[\s\u200B\u2060]+/u, '')
  const prefix = /^[@＠]?(taki|立希)[\s\u200B\u2060]*(?:[，,:：][\s\u200B\u2060]*)?/iu.exec(text)
  if (!addressed && !prefix) return
  const command = text.slice(prefix?.[0].length ?? 0).replace(/^([/／])[\u200B\u2060\uFEFF]+/u, '$1')
  if (command === body || !/^[/／][^\s/／]/u.test(command)) return
  return { name: prefix?.[1], command }
}

const admissionOutcomes = ['duplicate', 'conflict', 'capacity_rejected_unclassified', 'decode_ignored', 'decode_rejected',
  'scope_denied', 'unrecognized', 'permission_denied', 'management_denied', 'disposed', 'accepted',
  'ledger_capacity', 'context_capacity', 'epoch_capacity', 'plan_capacity', 'byte_capacity',
  'backend_unavailable', 'backend_rejected', 'integration_error'] as const
type AdmissionOutcome = typeof admissionOutcomes[number]
function admissionFailure(error: unknown): AdmissionOutcome {
  if (!(error instanceof BackendError)) return 'integration_error'
  switch (error.code) {
    case 'ledger_capacity': case 'context_capacity': case 'epoch_capacity': case 'plan_capacity': case 'byte_capacity':
      return error.code
    default:
      if (error.code === 'startup_cancelled') return 'disposed'
      if (error.status >= 500 || ['backend_transport', 'startup_timeout', 'backend_not_ready', 'not_ready'].includes(error.code)) return 'backend_unavailable'
      return error.status >= 400 || error.code === 'incompatible_backend' ? 'backend_rejected' : 'integration_error'
  }
}

export class Receiver {
  readonly epoch = randomUUID()
  readonly client: BackendClient
  private active = true
  private notices?: Notices
  private materials?: MaterialStore
  health() { return { active:this.active && (this.notices?.healthy() ?? true), handshake:!!this.client.readiness, epoch:this.client.epoch, backend:this.client.readiness } }
  activity() {
    const accepted = [...this.flights.values()].filter(flight => flight.accepted).length
      + [...this.observationTasks].filter(task=>task.accepted).length
    const total=this.flights.size+this.observationTasks.size
    return { accepted_inflight:accepted, admission_inflight:total-accepted,
      pending_total:total, capacity:this.config.maxPending, epoch:this.epoch,
      started_at:this.startedAt, startup_error:this.startupError ?? null, admission_attempts:{...this.admissionCounts},
      materials:this.materials?.diagnostics() ?? null, observation_pending:this.observations.size,
      observation_bytes:this.observationBytes(),
      observation_diagnostics:this.observationDiagnostics() }
  }
  private readonly diagnosticSalt = randomUUID()
  private diagnosticRows: ObservationDiagnostic[] = []
  private observationDiagnostics(): ObservationDiagnostic[] {
    const cutoff=Date.now()/1000-900
    this.diagnosticRows=this.diagnosticRows.filter(row=>row.at>cutoff)
    return this.diagnosticRows.map(row=>({...row}))
  }
  private diagnoseObservation(input:Inbound,stage:ObservationDiagnostic['stage'],observed:boolean|null=null):void {
    this.observationDiagnostics()
    this.diagnosticRows.push({at:Date.now()/1000,event_type:'GROUP_MESSAGE_CREATE',trigger:'observation',
      correlation:createHash('sha256').update(this.diagnosticSalt+'\0'+input.requestId).digest('hex').slice(0,24),
      stage,observed})
    if(this.diagnosticRows.length>64)this.diagnosticRows.shift()
  }
  private readonly startedAt = Date.now()/1000
  private startupError?: AdmissionOutcome
  private admissionCounts = Object.fromEntries(admissionOutcomes.map(outcome => [outcome, 0])) as Record<AdmissionOutcome,number>
  private observed(outcome: AdmissionOutcome): void {
    this.admissionCounts[outcome] = Math.min(Number.MAX_SAFE_INTEGER, this.admissionCounts[outcome]+1)
  }
  private sequence = 0
  private raw = new Map<string, Raw>()
  private jobs = new Map<string, Job>()
  private flights = new Map<string, Flight>()
  private observations = new Map<string, Observation>()
  private observedIds = new Map<string,number>()
  private quoteSources = new Map<string,QuoteSource>()
  private observationTasks = new Set<Observation>()
  private groupArrivals = new Map<string,{seq:number;backendSeq:number;at:number;addressedSeq:number}>()
  private speakerArrivals = new Map<string,{seq:number;at:number}>()
  private admission: Promise<void> = Promise.resolve()
  readonly ready: Promise<void>
  private log: ReturnType<Context['logger']>
  constructor(private ctx: Context, readonly config: ReceiverConfig, client?: BackendClient) {
    this.client = client ?? new BackendClient(config.backendUrl, process.env[config.tokenEnv] ?? '', config.instanceId, this.epoch)
    this.log = ctx.logger('taki')
    this.ready = this.client.initialize()
    // Mark rejection observed even when no message arrives; ingress still sees the same rejection.
    void this.ready.catch(error => {
      this.startupError = admissionFailure(error)
      this.log.warn('backend initialization failed; admission disabled')
    })
    ctx.effect(() => ctx.root.on('internal/session', session => this.capture(session as Session)))
    ctx.effect(() => ctx.root.middleware(async (session, next) => {
      if (!await this.receive(session)) return next()
    }, true))
    if (config.notifications) this.notices=new Notices(ctx,this.client,config,this.ready,
      id => config.management?.noticesAllowed(id) ?? true, () => config.management?.noticeScope() ?? {kind:'all',exclude_group_ids:[]})
    ctx.on('dispose', () => this.dispose())
    const sweep=setInterval(()=>this.sweep(),1000)
    sweep.unref()
    ctx.on('dispose',()=>clearInterval(sweep))
  }
  private sweep():void {
    this.observationDiagnostics()
    const now=Date.now()
    for(const [key,value] of this.raw) if(now-value.at>=298000)this.raw.delete(key)
    for(const [key,at] of this.observedIds)if(now-at>=298000)this.observedIds.delete(key)
    for (const [key,source] of this.quoteSources) if (now-source.at>=298000) this.quoteSources.delete(key)
    for(const [key,value] of this.groupArrivals)if(now-value.at>=298000)this.groupArrivals.delete(key)
    for(const [key,value] of this.speakerArrivals)if(now-value.at>=298000)this.speakerArrivals.delete(key)
    for(const task of this.observations.values()) if(!this.observationAlive(task))this.cancelObservation(task.key,this.observationStopReason(task))
  }
  private groupKey(group:string):string {
    return JSON.stringify([this.config.instanceId,this.config.appId,'qq','group',group])
  }
  private speakerKey(group:string,user:string):string { return JSON.stringify([this.groupKey(group),user]) }
  private quoteReference(input: Inbound, source: Raw): Inbound['reference'] | undefined {
    const key = (index: string) => JSON.stringify([input.kind,input.conversationId,index])
    const quoted = input.quotedIndex ? this.quoteSources.get(key(input.quotedIndex)) : undefined
    if (input.ownQuoteIndex) {
      const ownKey = key(input.ownQuoteIndex)
      const previous = this.quoteSources.get(ownKey)
      if (!previous || source.at-previous.at>=298000) {
        this.quoteSources.set(ownKey, { messageId:input.messageId, at:source.at, seq:source.seq,
          text:quoteFingerprint(input.body),images:imageFingerprint(input.attachments) })
      } else if (previous.messageId!==input.messageId) {
        this.quoteSources.set(ownKey, { messageId:null, at:source.at, seq:source.seq })
      }
      while (this.quoteSources.size>2048) this.quoteSources.delete(this.quoteSources.keys().next().value!)
    }
    const matched=quoted?.messageId && quoted.messageId!==input.messageId && input.ownQuoteIndex!==input.quotedIndex
      && quoted.seq<source.seq && source.at-quoted.at<298000 ? quoted : undefined
    if(input.quotedText && matched?.text!==quoteFingerprint(input.quotedText))delete input.quotedText
    if(input.quotedAttachments && matched?.images!==imageFingerprint(input.quotedAttachments))delete input.quotedAttachments
    if(!matched?.messageId)return
    if(input.quotedText || input.quotedAttachments)input.verifiedQuoteSourceId=matched.messageId
    if(input.kind==='group' && this.client.readiness?.reference_profiles?.includes(quoteReferenceProfile))
      return {message_id:matched.messageId, adapter_profile_version:quoteReferenceProfile}
  }
  private latestObservation(input:Inbound,seq:number,continuation:boolean):boolean {
    return (continuation?this.speakerArrivals.get(this.speakerKey(input.conversationId,input.userId))
      :this.groupArrivals.get(this.groupKey(input.conversationId)))?.seq===seq
  }
  private observationBytes():number {
    const sources=new Set([...this.raw.values(),...[...this.flights.values()].map(flight=>flight.source)])
    return [...sources].reduce((total,item)=>total+item.bytes,0)
      + [...this.observationTasks].reduce((total,item)=>total+item.bytes,0)
  }
  private cancelObservation(key:string,reason:AbortReason='observation_replaced',drain=false):void {
    const task=this.observations.get(key)
    if(!task)return
    task.cancelReason=reason
    task.superseded=drain && task.reviewedSeq!==undefined
    task.cancelled=true
    task.finishReviewWait?.()
    if(task.timer)clearTimeout(task.timer)
    task.timer=undefined
    this.observations.delete(key)
    for(const job of this.jobs.values())if(job.proactive===task)job.delivery?.dispose()
    if(!task.promise)this.observationTasks.delete(task)
  }
  private observationAlive(task:Observation):boolean {
    const management=this.config.management
    return this.active && !task.cancelled && this.observations.get(task.key)===task
      && (task.reviewedSeq!==undefined && !task.continuation
          || this.latestObservation(task.input,task.seq,task.continuation))
      && Date.now()<task.input.timestampMs+298000 && (management?.accepts(task.input)??true)
      && (management?.policySnapshot(task.input).natural_query??'model')==='model'
      && this.policyVersion(task.input)===task.policyVersion
  }
  private observationCurrent(task:Observation):boolean {
    return this.observationAlive(task) && (task.continuation || task.reviewedSeq===undefined
      || this.groupArrivals.get(task.key)?.backendSeq===task.reviewedSeq)
  }
  private async waitForObservationReview(task:Observation, remainingMs=2500):Promise<void> {
    if(!this.observationAlive(task) || this.observationCurrent(task))return
    // A raw arrival can precede its admission flight. Wait for the review or cancellation,
    // with a short bound for messages that never reach the observation endpoint.
    const waitMs=Math.min(2500,remainingMs,task.input.timestampMs+298000-Date.now())
    if(waitMs<=0)return
    await new Promise<void>(resolve=>{
      const finish=()=>{
        clearTimeout(timer)
        task.finishReviewWait=undefined
        resolve()
      }
      const timer=setTimeout(finish,waitMs)
      task.finishReviewWait=finish
    })
  }
  private drainingObservation(job:Job):boolean {
    return !!job.proactive?.superseded && this.active && Date.now()<job.input.timestampMs+298000
  }
  private observationStopReason(task:Observation):AbortReason {
    if(!this.active)return 'gateway_stopped'
    if(Date.now()>=task.input.timestampMs+298000)return 'candidate_expired'
    if(!(this.config.management?.accepts(task.input)??true))return 'scope_denied'
    if((this.config.management?.policySnapshot(task.input).natural_query??'model')!=='model'
      || this.policyVersion(task.input)!==task.policyVersion)return 'policy_changed'
    return 'observation_replaced'
  }
  private policy(input:Inbound) {
    return this.config.management?.policySnapshot(input)
      ?? {natural_query:'model' as const,haneoka_unpublished:false,epoch:this.epoch,global_revision:0,group_revision:0}
  }
  private policyVersion(input:Inbound):string {
    const policy=this.policy(input)
    return JSON.stringify([policy.epoch,policy.global_revision,policy.group_revision,policy.natural_query])
  }
  private scheduleObservation(task:Observation,delayMs:number):void {
    task.timer=setTimeout(()=>{
      task.timer=undefined
      task.promise=this.runObservation(task).finally(()=>{
        task.promise=undefined
        if(task.cancelled)this.observationTasks.delete(task)
      })
    },delayMs)
    task.timer.unref()
  }
  private queueObservation(input:Inbound,session:Session,source:Raw,delayMs:number,continuation=false,turnAware=false):void {
    const key=this.groupKey(input.conversationId)
    if((!turnAware || continuation) && !this.latestObservation(input,source.seq,continuation))return
    if((this.groupArrivals.get(key)?.addressedSeq ?? 0)>source.seq)return
    const current=this.observations.get(key)
    if(current && current.seq>source.seq)return
    if(current?.continuation && current.input.userId!==input.userId)return
    const predecessor=current?.promise ?? current?.predecessor
      ?? [...this.observationTasks].find(task=>task.key===key && task.superseded && task.promise)?.promise
    this.cancelObservation(key,'observation_replaced',turnAware)
    const bytes=Buffer.byteLength(JSON.stringify(input))+Buffer.byteLength(JSON.stringify(session.event))
    // The current ingress flight releases its slot on return; the timer takes it.
    if(this.flights.size+this.observationTasks.size-1>=this.config.maxPending
        || this.observationBytes()+bytes>8*1024*1024)return
    const task:Observation={key,input,session,seq:source.seq,backendSeq:source.backendSeq,fingerprint:source.fingerprint,bytes,
      attempt:0,cancelled:false,accepted:false,policyVersion:this.policyVersion(input),continuation,
      ...(turnAware?{reviewedSeq:source.backendSeq,predecessor}:{})}
    this.observations.set(key,task)
    this.observationTasks.add(task)
    this.scheduleObservation(task,delayMs)
  }
  private async runObservation(task:Observation):Promise<void> {
    let again=false
    try {
      await task.predecessor
      if(task.reviewedSeq!==undefined)await this.admission
      if(!this.observationAlive(task) || task.attempt>=3)return
      const current=this.ctx.reflect.trace(task.session.bot.session({...task.session.event}))
      if(!await this.permitted(current) || !this.observationAlive(task))return
      const proactiveId=randomUUID().replaceAll('-','')
      const input:Inbound={...task.input,trigger:'proactive',proactiveId,
        requestId:createHash('sha256').update(JSON.stringify([task.input.instanceId,task.input.appId,'qq','group',
          task.input.conversationId,task.input.userId,task.input.messageId,proactiveId])).digest('hex')}
      task.attempt++
      const candidate=await this.client.chatCandidate(input,task.backendSeq,this.policy(input))
      if(!candidate.candidate)return
      const job:Job={input,plan:candidate.plan,session:task.session,permissionAttempts:new Set(),
        promise:Promise.resolve(),proactive:task}
      this.jobs.set(input.requestId,job)
      task.accepted=true
      job.promise=this.deliver(job,task.session.bot as unknown as QQBot)
      await job.promise
      task.accepted=false
      again=this.observationAlive(task) && task.attempt<3 && job.plan?.status==='finished'
    } catch(error) {
      this.log.warn('proactive candidate stopped: %s',error instanceof BackendError?error.code:'integration_error')
    } finally {
      task.accepted=false
      if(again)this.scheduleObservation(task,5000)
      else if(this.observations.get(task.key)===task)this.cancelObservation(task.key)
    }
  }
  capture(session: Session): void {
    if (!this.active || session.platform !== 'qq' || session.bot.config.id !== this.config.appId || session.type !== 'internal') return
    const types: Record<string, string> = { 'qq/group-at-message-create': 'GROUP_AT_MESSAGE_CREATE',
      'qq/group-message-create': 'GROUP_MESSAGE_CREATE', 'qq/c2c-message-create': 'C2C_MESSAGE_CREATE' }
    const type = types[session.event._type ?? ''], data = session.event._data as Record<string, unknown> | undefined
    if (!type || !data || typeof data.id !== 'string' || !data.id || data.id.length>256 || typeof data.content !== 'string'
        || Buffer.byteLength(data.content) > 16384 || Buffer.byteLength(JSON.stringify(data)) > 32768) return
    if(data.author && typeof data.author==='object' && (data.author as {bot?:unknown}).bot===true)return
    if(data.author && typeof data.author==='object') {
      const author=data.author as Record<string,unknown>
      if([author.id,author.member_openid,author.user_openid].some(value=>value===this.config.selfId || value===this.config.appId))return
    }
    const now = Date.now()
    for (const [key, value] of this.raw) if (now - value.at > 298000) this.raw.delete(key)
    const fingerprint = JSON.stringify([type, data.content, data.timestamp, data.author, data.group_id, data.group_openid, data.mentions, data.attachments, data.message_type, data.msg_elements, data.message_scene])
    const existing = this.raw.get(data.id)
    if (existing) {
      // Do not let a conflicting raw event replace the first identity/body while decode is waiting.
      if (existing.fingerprint !== fingerprint) existing.conflict = true
      return
    }
    if(type==='GROUP_MESSAGE_CREATE' && this.observedIds.has(data.id))return
    const group=data.group_id??data.group_openid
    const seq=this.sequence+1
    let backendSeq=seq
    if(type!=='C2C_MESSAGE_CREATE' && typeof group==='string' && group.length>0 && group.length<=256) {
      const groupKey=this.groupKey(group)
      const previous=this.groupArrivals.get(groupKey)
      backendSeq=previous ? previous.backendSeq+1 : seq
      const current=this.observations.get(groupKey)
      if(current?.input.messageId===data.id && current.fingerprint===fingerprint)return
      const author=data.author as Record<string,unknown> | undefined
      const speaker=pairId(author?.id,author?.member_openid)
      if(speaker) {
        const speakerKey=this.speakerKey(group,speaker)
        this.speakerArrivals.delete(speakerKey);this.speakerArrivals.set(speakerKey,{seq,at:now})
        while(this.speakerArrivals.size>2048)this.speakerArrivals.delete(this.speakerArrivals.keys().next().value!)
      }
      // Turn-aware observations suspend send permission until authenticated classification.
      // Explicit addressing and speaker-owned continuations keep their immediate cancellation.
      if(type==='GROUP_AT_MESSAGE_CREATE' || !speaker
          || current?.continuation && speaker===current.input.userId
          || !current?.continuation && current?.reviewedSeq===undefined)
        this.cancelObservation(groupKey)
      this.groupArrivals.delete(this.groupKey(group))
      this.groupArrivals.set(groupKey,{seq,backendSeq,at:now,
        addressedSeq:type==='GROUP_AT_MESSAGE_CREATE'?seq:previous?.addressedSeq ?? 0})
      while(this.groupArrivals.size>512) {
        const oldest=this.groupArrivals.keys().next().value!
        this.cancelObservation(oldest)
        this.groupArrivals.delete(oldest)
      }
    }
    this.sequence=seq
    const bytes=Buffer.byteLength(JSON.stringify(data))+Buffer.byteLength(fingerprint)
    if(this.raw.size>=512 || this.observationBytes()+bytes>8*1024*1024)return
    // Assigned at raw arrival, before adapter async work, permissions or HTTP can reorder.
    const unpublishedGrant=type!=='C2C_MESSAGE_CREATE' && typeof group==='string' && group.length<=128
      ? this.config.management?.unpublishedGrant?.(group) : undefined
    this.raw.set(data.id, { unpublishedGrant, raw: { t: type, d: structuredClone(data) }, seq, backendSeq, at: now, fingerprint,bytes })
  }
  private async permitted(session: Session): Promise<boolean> {
    if (!this.ctx.filter(session)) return false
    if (this.ctx.database) {
      if (!session.isDirect) {
        const fields = new Set<Channel.Field>(['flag', 'assignee', 'guildId', 'permissions', 'locales'])
        this.ctx.emit('before-attach-channel', session, fields)
        const channel = await session.observeChannel(fields)
        if (session.guildId) channel.guildId = session.guildId
        if (await this.ctx.serial(session, 'attach-channel', session)) return false
        if (channel.flag & Channel.Flag.ignore || channel.assignee !== session.selfId && !session.stripped.atSelf) return false
      }
      const fields = new Set<User.Field>(['id', 'flag', 'authority', 'permissions', 'locales'])
      this.ctx.emit('before-attach-user', session, fields)
      const user = await session.observeUser(fields)
      if (await this.ctx.serial(session, 'attach-user', session)) return false
      if (user.flag & User.Flag.ignore) return false
    }
    return this.ctx.permissions.test(this.config.permissions, session)
  }
  async receive(session: Session): Promise<boolean> {
    if (!this.active || session.platform !== 'qq' || session.bot.config.id !== this.config.appId) return false
    const source = this.raw.get(session.messageId ?? '')
    if (!source) return false // never reconstruct identity from an ordinary Koishi message
    if (source.conflict) { this.observed('conflict'); return true }
    const key = session.messageId!, existing = this.flights.get(key)
    if (existing) {
      if (existing.source.fingerprint !== source.fingerprint) { this.observed('conflict'); return true }
      this.observed('duplicate')
      return existing.promise
    }
    if (this.flights.size+this.observationTasks.size >= this.config.maxPending) { this.observed('capacity_rejected_unclassified'); return true }
    // Reserve once before the first await. Retries join this owner even while admission is waiting.
    const flight: Flight = { source, promise:Promise.resolve(true), accepted:false }
    this.flights.set(key, flight)
    flight.promise = this.receiveOwned(session, key, flight)
    return flight.promise
  }
  private async receiveOwned(session: Session, key: string, flight: Flight): Promise<boolean> {
    const source = flight.source
    const previous = this.admission
    let release!: () => void
    this.admission = new Promise<void>(resolve => { release = resolve })
    let input: Inbound | undefined
    try {
      // Serialize recognition/permissions/admission only; preparation and delivery run independently.
      await previous
      if (!this.active) { this.observed('disposed'); return true }
      if (source.conflict) { this.observed('conflict'); return true }
      const queryLocal = this.client.readiness?.execution_profile === 'query-local-v1'
      const decoded = await decodeIncoming(session.bot as unknown as QQBot, source.raw, this.config, () => true,true,
        !queryLocal)
      if (decoded.status !== 'accepted') { this.observed(decoded.status === 'ignored' ? 'decode_ignored' : 'decode_rejected'); return false }
      input=decoded.inbound
      if(this.config.management?.inScope && !this.config.management.inScope(input)){this.observed('management_denied');return false}
      if(input.trigger==='observation')this.diagnoseObservation(input,'decoded')
      const canonical = this.ctx.reflect.trace(decoded.session)
      if (!this.ctx.filter(canonical)) { this.observed('scope_denied'); return false }
      await this.ready
      if (!this.active) { this.observed('disposed'); return true }
      if (!queryLocal && this.client.readiness?.execution_profile === 'query-local-v1' && input.trigger !== 'observation') {
        const legacy = await decodeIncoming(session.bot as unknown as QQBot, source.raw, this.config, () => true,true,false)
        if (legacy.status !== 'accepted') { this.observed(legacy.status === 'ignored' ? 'decode_ignored' : 'decode_rejected'); return false }
        input=legacy.inbound
      }
      const addressed = input.trigger !== 'observation'
      const pasted = pastedSlashCommand(input.body, addressed)
      // An ordinary group message still needs the backend's name trigger. Check
      // the name separately so a second command line cannot mask that trigger.
      const named = !addressed && await this.client.directChat(pasted?.name ?? input.body)
      if (pasted && (addressed || named)) {
        input = { ...input, body: pasted.command, trigger: undefined }
      }
      let query=false
      if (input.trigger!=='observation' && (!input.attachments?.length || /^[/／]/u.test(input.body))) {
        const result=source.unpublishedGrant ? await this.client.classify(input.body)
          : {recognized:await this.client.recognizes(input.body),query:false}
        if(!result.recognized){this.observed('unrecognized');return false}
        query=result.query
      }
      const directChat = named && !pasted
      if(directChat) input={...input,trigger:'command'}
      if (!this.active) { this.observed('disposed'); return true }
      if (!await this.permitted(canonical)) { this.observed('permission_denied'); return input.trigger!=='observation' }
      if (!this.active) { this.observed('disposed'); return true }
      if (this.config.management && !this.config.management.accepts(input)) { this.observed('management_denied'); return input.trigger!=='observation' }
      if (source.conflict) { this.observed('conflict'); return true }
      const reference = this.quoteReference(input,source)
      if (reference && !input.quotedAttachments?.length && (input.trigger==='observation' || directChat
          || await this.client.directChat(input.body,true))) {
        input={...input,reference,trigger:input.trigger==='observation'?'observation':'quoted_reply'}
      }
      if (!this.active) { this.observed('disposed'); return true }
      if (source.conflict) { this.observed('conflict'); return true }
      if(input.trigger==='observation') {
        if(this.client.readiness?.execution_profile==='query-local-v1')return false
        const policy=this.policy(input)
        if(policy.natural_query!=='model')return false
        const version=this.policyVersion(input)
        let observed
        try {
          observed=await this.client.chatObservation(input,source.backendSeq,policy)
        } catch(error) {
          this.diagnoseObservation(input,'backend_error')
          throw error
        }
        this.diagnoseObservation(input,'backend_response',observed.observed)
        if(observed.preserve!==undefined && !source.conflict) {
          this.observedIds.set(input.messageId,source.at)
          while(this.observedIds.size>2048)this.observedIds.delete(this.observedIds.keys().next().value!)
        }
        const current=this.observations.get(this.groupKey(input.conversationId))
        if(observed.preserve && current && !current.continuation && current.reviewedSeq!==undefined
            && source.backendSeq===current.reviewedSeq+1 && !source.conflict
            && this.observationAlive(current) && this.policyVersion(input)===version) {
          current.reviewedSeq=source.backendSeq
          if(this.observationCurrent(current))current.finishReviewWait?.()
          return false
        }
        if(observed.observed && this.active && !source.conflict
            && (this.config.management?.accepts(input)??true) && this.policyVersion(input)===version) {
          this.queueObservation(input,canonical,source,observed.delay_ms,observed.continuation,observed.preserve!==undefined)
        } else if(current && !current.continuation && source.backendSeq>(current.reviewedSeq ?? current.backendSeq)) {
          this.cancelObservation(current.key,'observation_replaced',observed.preserve!==undefined)
        }
        return false // Observation never consumes another plugin's ordinary message.
      }
      if(input.kind==='group')this.cancelObservation(this.groupKey(input.conversationId))
      const existing = this.jobs.get(input.requestId)
      if (existing) {
        if (JSON.stringify(existing.input) !== JSON.stringify(input)) throw new BackendError('local_request_conflict')
        release()
        await existing.promise
        return true
      }
      const current=this.policy(input)
      const unpublishedGrant=query && current.haneoka_unpublished && source.unpublishedGrant?.()
        ? source.unpublishedGrant : undefined
      const policy=Object.freeze({...current,haneoka_unpublished:!!unpublishedGrant})
      const plan = await this.client.submit(input, source.backendSeq, policy, unpublishedGrant)
      const job: Job = { input, plan, unpublishedGrant, promise: Promise.resolve(), session:canonical, permissionAttempts:new Set() }
      this.jobs.set(input.requestId, job)
      flight.accepted = true
      this.observed('accepted')
      job.promise = this.deliver(job, session.bot as unknown as QQBot)
      release()
      await job.promise
      return true
    } catch (error) {
      this.observed(admissionFailure(error))
      this.log.warn('request stopped: %s', error instanceof BackendError ? error.code : 'integration_error')
      return input?.trigger!=='observation'
    } finally {
      if (this.raw.get(key) === source) this.raw.delete(key)
      release()
      if (this.flights.get(key) === flight) this.flights.delete(key)
    }
  }
  private async currentDeliveryPermission(job:Job):Promise<boolean> {
    if(!this.active||!(this.config.management?.sendsAllowed(job.input)??true))return false
    const current=this.ctx.reflect.trace(job.session.bot.session({...job.session.event}))
    return this.ctx.filter(current)&&await this.permitted(current)&&this.active
      &&(this.config.management?.sendsAllowed(job.input)??true)
  }
  private validate(plan: Plan, input: Inbound): void {
    if (plan.request_id !== input.requestId || !/^[a-f0-9]{32}$/.test(plan.delivery_id) || plan.plan_version !== 1
        || typeof plan.send_allowed !== 'boolean' || !Number.isFinite(plan.expires_at)
        || !Array.isArray(plan.parts) || plan.parts.length > 5
        || plan.parts.some((p, i) => p.position !== i || !new RegExp('^' + i + '(:f)?$').test(p.id))) {
      throw new BackendError('plan_shape')
    }
  }
  private async deliver(job: Job, bot: QQBot): Promise<void> {
    let completed = false
    let stopReason:AbortReason = 'delivery_incomplete'
    let hint: Promise<boolean> | undefined
    const alive = () => this.active && Date.now() < job.input.timestampMs + 298000
      && (!job.unpublishedGrant || job.unpublishedGrant())
      && (!job.proactive || this.observationAlive(job.proactive))
    try {
      if (!job.plan) throw new BackendError('missing_admitted_plan')
      this.validate(job.plan, job.input)
      if(job.proactive && job.plan.status==='finished' && !job.plan.parts.length) {completed=true;return}
      if(job.proactive && job.plan.processing_hint)throw new BackendError('proactive_hint')
      // The same delivery owner counts the slow hint and final answer together.
      const api = Object.create(bot.internal) as QQInternal & { http: () => typeof bot.http }
      api.http = () => bot.http.extend({ timeout: 15000 })
      if (!this.materials && this.config.materialStateDir) {
        this.materials = new MaterialStore(this.config.materialStateDir, this.config.appId,
          (method, path, data) => materialRequest(()=>bot.http(path, { method, data, timeout: 15000 })))
      }
      const proactive=job.proactive
      let platformAllowed=true
      const events=proactive ? {
        intent:async(attempt:Parameters<BackendClient['intent']>[0])=> {
          if(proactive.reviewedSeq===undefined || proactive.continuation)await this.admission
          if(!await this.currentProactivePermission(proactive))return 'denied' as const
          const permission=await this.client.intent(attempt)
          if(permission==='granted')await this.waitForObservationReview(proactive)
          return permission
        },
        current:()=>this.observationCurrent(proactive),
        acknowledge:async(attempt:Parameters<BackendClient['acknowledge']>[0],result:Parameters<BackendClient['acknowledge']>[1])=> {
          if(result.status==='success')await this.waitForObservationReview(proactive)
          return this.client.acknowledge(attempt,result,undefined,()=>this.observationCurrent(proactive)
            &&(this.config.management?.sendsAllowed(job.input)??true))
        },observe:this.client.observe?.bind(this.client),
      }:{
        intent:async(attempt:Parameters<BackendClient['intent']>[0])=>{
          if(!alive() || !await this.currentDeliveryPermission(job) || !alive())return 'denied' as const
          const permission=await this.client.intent(attempt)
          if(permission==='granted' && job.unpublishedGrant){
            try{platformAllowed=await this.currentDeliveryPermission(job)}catch{platformAllowed=false}
          }
          return permission
        },
        current:()=>platformAllowed && (this.config.management?.sendsAllowed(job.input)??true),
        unpublishedGrant:job.unpublishedGrant,
        acknowledge:async(attempt:Parameters<BackendClient['acknowledge']>[0], result:Parameters<BackendClient['acknowledge']>[1])=> {
          let permitted=false
          try{permitted=await this.currentDeliveryPermission(job)}catch{ /* ACK facts must still be stored. */ }
          return this.client.acknowledge(attempt,result,job.input.kind==='group' && result.status==='success'
            ? this.groupArrivals.get(this.groupKey(job.input.conversationId))?.backendSeq : undefined,
            ()=>permitted&&this.active&&(!job.unpublishedGrant || job.unpublishedGrant())&&(this.config.management?.sendsAllowed(job.input)??true))
        },
        observe:this.client.observe?.bind(this.client),
      }
      job.delivery = new QQDelivery(api, job.input, job.plan.delivery_id, this.client.epoch, events, alive,
        undefined, undefined, this.materials, job.plan.reply_mention)
      while ((alive() || this.drainingObservation(job)) && job.plan.status === 'preparing') {
        if(job.plan.pending_model_permission) await this.authorizeModel(job,job.plan.pending_model_permission)
        if(job.plan.processing_hint && job.plan.send_allowed && !hint) {
          const part=job.plan.parts[0]
          if(job.plan.parts.length!==1 || part.id!=='0' || part.status!=='pending' || part.kind!=='text' || typeof part.text!=='string') return
          const delivery=job.delivery, text=part.text
          // Keep polling permits while QQ is uploading/sending/acknowledging.
          hint=(async()=>{
            try {
              const result=await delivery.deliver('0',0,{kind:'text',text})
              if(delivery.acknowledgementPending && !await delivery.retryAcknowledgement()) return false
              return result.status==='success'
            } catch { return false }
          })()
        }
        await new Promise(resolve => setTimeout(resolve, 100))
        job.plan = await this.client.lookup(job.input.requestId,job.unpublishedGrant)
        this.validate(job.plan, job.input)
      }
      if(hint) {
        if(!await hint) return
        job.plan=await this.client.lookup(job.input.requestId,job.unpublishedGrant)
        this.validate(job.plan,job.input)
      }
      if(job.proactive && job.plan.status==='finished' && !job.plan.parts.length) {completed=true;return}
      if (!alive()) {
        stopReason=job.proactive ? job.proactive.cancelReason ?? this.observationStopReason(job.proactive)
          : !this.active?'gateway_stopped':'candidate_expired'
        return
      }
      if (!job.plan.send_allowed) return
      // Keep installed official methods and live token headers, but bound each transport call.
      // A per-delivery facade avoids changing other plugins' HTTP configuration.
      for (let index = 0; index < job.plan.parts.length; index++) {
        let part = job.plan.parts[index]
        if(index===0 && hint && job.plan.processing_hint && part.status==='success') continue
        // A resumed plan with any prior attempt belongs to the original sender; never rebuild sequence state.
        if (!alive() || part.status !== 'pending') return
        if (part.kind !== 'text' && part.kind !== 'image' || typeof part.text !== 'string') throw new BackendError('part_shape')
        let result: Outcome
        let bytes: Uint8Array | undefined
        try {
          if (part.kind === 'image') bytes = await this.client.image(job.plan, part)
        } catch (error) {
          // Image acquisition precedes intent. Only these bounded acquisition
          // failures may ask the backend to replace this still-pending part.
          if (!(error instanceof BackendError) || !['image_admission','response_size','image_mime','backend_transport'].includes(error.code)) throw error
        }
        if (part.kind === 'image' && !bytes) result = {status:'upload_failed',reason:'image_acquisition'}
        else result = await job.delivery.deliver(part.id, index, part.kind === 'text'
          ? {kind:'text',text:part.text} : {kind:'image',bytes:bytes!,caption:part.text,box:part.image_box})
        if (result.status === 'upload_failed' && alive()) {
          const fallback: Plan = await this.client.event(job.plan, 'upload_failed', part.id, 'none', undefined, job.unpublishedGrant)
          this.validate(fallback, job.input)
          job.plan = fallback
          if (!fallback.send_allowed) return
          part = fallback.parts[index]
          if (part.mode !== 'fallback' || part.kind !== 'text' || typeof part.text !== 'string') return
          result = await job.delivery.deliver(part.id, index, { kind: 'text', text: part.text })
        }
        if (job.delivery.acknowledgementPending && !await job.delivery.retryAcknowledgement()) return
        if (result.status !== 'success' || job.unpublishedGrant && !alive()) return
        job.plan = await this.client.lookup(job.input.requestId,job.unpublishedGrant)
        this.validate(job.plan, job.input)
        if (!job.plan.send_allowed) { completed = job.plan.status === 'finished'; return }
      }
      completed = true
    } catch(error) {
      if(error instanceof BackendError && error.code==='policy_changed'){stopReason='policy_changed';return}
      stopReason='gateway_error'
      throw error
    } finally {
      job.delivery?.dispose()
      if (job.plan && !completed) {
        // Diagnostic lookup must not prevent the existing abort cleanup request.
        if(job.proactive?.cancelReason)stopReason=job.proactive.cancelReason
        else if(!this.active)stopReason='gateway_stopped'
        else if(Date.now()>=job.input.timestampMs+298000)stopReason='candidate_expired'
        else if(job.unpublishedGrant && !job.unpublishedGrant())stopReason='policy_changed'
        try { await this.client.event(job.plan, 'aborted','batch','none',stopReason) }
        catch { this.log.warn('delivery close unconfirmed; backend expiry retains unresolved intent') }
      }
      // Polling may fail while the hint still owns a send/ACK. Stop new sends
      // and close the plan first, then retain its reservation until facts settle.
      if (hint) await hint
      this.jobs.delete(job.input.requestId)
    }
  }
  private async currentProactivePermission(task:Observation, expires=Infinity):Promise<boolean> {
    const reviewDeadline=Math.min(expires,performance.now()+2500)
    while(this.observationAlive(task) && performance.now()<expires) {
      const reviewedSeq=task.reviewedSeq
      const current=this.ctx.reflect.trace(task.session.bot.session({...task.session.event}))
      if(!await this.permitted(current) || performance.now()>=expires)return false
      // A classification completed during the permission read can make a
      // stale permission look current. Re-read against the new sequence.
      if(this.observationCurrent(task) && task.reviewedSeq===reviewedSeq)return true
      const remaining=reviewDeadline-performance.now()
      if(remaining<=0)return false
      await this.waitForObservationReview(task,remaining)
      if(!this.observationCurrent(task))return false
      // Classification can suspend the decision while Koishi permissions change.
    }
    return false
  }
  private async authorizeModel(job:Job, challenge:ModelPermission):Promise<void> {
    const input=job.input
    const scope={instance_id:input.instanceId,app_id:input.appId,platform:input.platform,
      kind:input.kind,conversation_id:input.conversationId}
    if(challenge.request_id!==input.requestId || challenge.gateway_epoch!==this.epoch
      || challenge.backend_epoch!==this.client.readiness?.backend_epoch || challenge.user_id!==input.userId
      || !/^[a-f0-9]{32}$/.test(challenge.attempt_id) || !/^[a-f0-9]{32}$/.test(challenge.nonce)
      || !Number.isInteger(challenge.remaining_ms) || challenge.remaining_ms<=0 || challenge.remaining_ms>3000
      || !challenge.scope || Object.keys(challenge.scope).length!==Object.keys(scope).length
      || Object.entries(scope).some(([k,v])=>challenge.scope[k]!==v)) throw new BackendError('model_permission_binding')
    const expires=performance.now()+challenge.remaining_ms
    if(job.permissionAttempts.has(challenge.attempt_id)) return
    job.permissionAttempts.add(challenge.attempt_id)
    if(job.permissionAttempts.size>6) throw new BackendError('model_attempt_limit')
    if(job.proactive?.continuation && job.proactive.reviewedSeq!==undefined)await this.admission
    // Re-evaluate current plugin scope/platform permission and current management state.
    // observeUser reuses the old Session's loaded fields. A new Session forces a
    // fresh database read; reusing the admitted Session would miss a revoked user.
    const permitted=job.proactive ? await this.currentProactivePermission(job.proactive,expires)
      : this.active && await this.permitted(this.ctx.reflect.trace(job.session.bot.session({...job.session.event})))
    if(performance.now()>=expires)return
    const management=this.config.management
    const policy=this.policy(input)
    const allowed=permitted && this.active && (!job.unpublishedGrant || job.unpublishedGrant()) && (!job.proactive || this.observationCurrent(job.proactive))
      && (management?.accepts(input) ?? true) && policy.natural_query==='model'
    await this.client.modelPermission(challenge,policy,allowed)
  }
  private closing?: Promise<void>
  private retired = false
  private drained = false
  recoveryDrained(): boolean { return this.retired && this.drained }
  dispose(): Promise<void> {
    return this.closing ??= this.drain()
  }
  private async drain(): Promise<void> {
    this.active = false
    this.client.deactivate()
    const noticesClosed=this.notices?.close()
    this.raw.clear()
    this.observedIds.clear()
    this.quoteSources.clear()
    for(const key of this.observations.keys())this.cancelObservation(key,'gateway_stopped')
    this.groupArrivals.clear()
    this.speakerArrivals.clear()
    for (const job of this.jobs.values()) job.delivery?.dispose()
    const materialsClosed=this.materials?.close()
    // Retire before waiting for in-flight sends. Their late ACK may record facts, never context.
    try { await this.ready; await this.client.retire(); this.retired = true }
    catch { this.log.warn('gateway retirement unconfirmed; no new local sends') }
    await Promise.allSettled([...this.flights.values()].map(flight => flight.promise))
    await Promise.allSettled([...this.observationTasks].map(task=>task.promise))
    await (materialsClosed ?? this.materials?.close())
    await noticesClosed
    await this.client.telemetry?.close()
    this.drained = true
  }
}
