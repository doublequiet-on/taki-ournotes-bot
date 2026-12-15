// L3: Captured parts + original inbound + durable-event port -> per-part outcomes.
// Pos: Thin QQ delivery adapter. Effects: official upload/send calls; no automatic retry.
import { createHash, randomUUID } from 'node:crypto'
import type { QQBot } from '@satorijs/adapter-qq'
import type { Inbound } from './ingress'
import { imageShape, MaterialAborted, type ImageMaterials, type MaterialLease } from './materials'
import { outputLimits, privateImageBytes, type ImageBox } from './wire'

export type QQInternal = Pick<QQBot['internal'], 'sendFileGuild' | 'sendFilePrivate' | 'sendMessage' | 'sendPrivateMessage'>
export type Part =
  | { kind: 'text'; text: string }
  | { kind: 'image'; bytes: Uint8Array; caption: string; box?: ImageBox }
export type Outcome = { status: 'success' | 'failure' | 'uncertain' | 'aborted' | 'upload_failed'; reason?: string; messageId?: string }
/** Offline port for the Python GroupInvitation, outside the generic reply wire. */
export interface GroupInvitation {
  request_id: string
  reference: string
  expires_at_ms: number
}
interface InvitationOptions {
  button: boolean
  expiresAt: number
}
export interface Attempt {
  requestId: string; deliveryId: string; partId: string; attemptId: string; gatewayEpoch: string
}
export interface DeliveryEvents {
  intent(attempt: Attempt): Promise<'granted' | 'existing' | 'denied'>
  acknowledge(attempt: Attempt, result: Outcome): Promise<void>
  current?(): boolean
  unpublishedGrant?(): boolean
  observe?(span: { request_id: string; delivery_id: string; kind: 'upload' | 'send' | 'receipt_submit';
    position: number; attempt: string | null; duration_ms: number; outcome:'ok'|'error'|'unknown' }): void
}
export interface Limits {
  maxSends: number
  replyWindowMs: number
  maxImageBytes: number
  maxTextChars: number
}
export const candidateLimits: Readonly<Limits> = outputLimits

function object(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' ? value as Record<string, unknown> : undefined
}
export function classifyReceipt(value: unknown): Outcome {
  const data = object(value)
  if (data?.audit_id || object(data?.data)?.message_audit) return { status: 'uncertain', reason: 'audit_pending' }
  if (typeof data?.code === 'number' && data.code !== 0) return { status: 'failure', reason: 'platform_rejected' }
  if (typeof data?.id === 'string' && data.id.trim()) return { status: 'success', messageId: data.id }
  return { status: 'uncertain', reason: 'missing_receipt' }
}
function imageMarkdown(material: MaterialLease, box?: ImageBox): string {
  const { width, height, url } = material
  const scale = box ? Math.min(1, box[0] / width, box[1] / height) : 1
  const w = Math.max(1, Math.round(width * scale)), h = Math.max(1, Math.round(height * scale))
  return `![查询结果 #${w}px #${h}px](${url})`
}

function haneokaKeyboard(userId: string) {
  return { content: { rows: [{ buttons: [{
    id: 'haneoka-account',
    render_data: { label: '前往 Haneoka', visited_label: '再次打开', style: 1 },
    action: {
      type: 0, data: 'https://haneoka.org/zh-CN/account/',
      permission: { type: 0, specify_user_ids: [userId] },
      unsupport_tips: '请手动打开 Haneoka 账号页，输入请求号。',
    },
  }] }] } }
}

function fingerprint(part: Part): string {
  return createHash('sha256').update(JSON.stringify([part.kind, part.kind === 'text' ? part.text : [part.caption, part.box]]))
    .update(part.kind === 'image' ? part.bytes : '').digest('hex')
}

/** One original inbound, one sequence owner. The event port is implemented by M2. */
export class QQDelivery {
  private sequence = 0
  private disposed = false
  private readonly materialWait = new AbortController()
  private halted = false
  private nextIndex = 0
  private tail: Promise<unknown> = Promise.resolve()
  private readonly parts = new Map<string, { fingerprint: string; index: number; promise: Promise<Outcome> }>()
  private pendingAck?: { attempt: Attempt; result: Outcome; advance: boolean }
  constructor(
    private readonly api: QQInternal,
    private readonly inbound: Inbound,
    private readonly deliveryId: string,
    private readonly gatewayEpoch: string,
    private readonly events: DeliveryEvents,
    private readonly alive: () => boolean,
    private readonly limits: Readonly<Limits> = candidateLimits,
    private readonly now: () => number = Date.now,
    private readonly materials?: ImageMaterials,
    private readonly mentionSender = true,
  ) {
    if (!deliveryId || !gatewayEpoch || !Number.isInteger(limits.maxSends) || limits.maxSends < 1
        || limits.maxSends > 5 || !Number.isFinite(limits.replyWindowMs) || limits.replyWindowMs <= 0
        || limits.replyWindowMs > candidateLimits.replyWindowMs
        || !Number.isInteger(limits.maxImageBytes) || limits.maxImageBytes < 1 || limits.maxImageBytes > candidateLimits.maxImageBytes
        || !Number.isInteger(limits.maxTextChars) || limits.maxTextChars < 1 || limits.maxTextChars > candidateLimits.maxTextChars) {
      throw new Error('invalid delivery limits')
    }
    // Identity is captured from verified ingress, never from generated prose.
    if (inbound.kind === 'group' && (!inbound.userId || inbound.userId.length > 256
        || /[\s<>"'&\u0000-\u001f\u007f]/u.test(inbound.userId))) throw new Error('invalid mention identity')
    this.inbound = Object.freeze({ ...inbound })
  }
  private content(part: Part): string {
    const text = part.kind === 'image' ? part.caption || ' ' : part.text
    if (this.inbound.kind !== 'group') return text
    // Group text mentions render in Markdown; native image captions stay plain.
    // Image mentions are composed only after official material upload succeeds.
    const body = text.replace(/<(?=@|\/?qqbot-)/giu, '＜')
    return part.kind === 'text' && this.mentionSender ? `<qqbot-at-user id="${this.inbound.userId}" />\n` + body : body
  }
  dispose(): void { this.disposed = true;this.materialWait.abort() }
  get usedSlots(): number { return this.sequence }
  private valid(): boolean {
    const age = this.now() - this.inbound.timestampMs
    return !this.disposed && this.alive() && age >= 0 && age < this.limits.replyWindowMs
  }
  deliver(partId: string, index: number, part: Part): Promise<Outcome> {
    return this.enqueue(partId, index, part)
  }
  /** Only a trusted caller can opt in a verified QQ app. No live route calls this port. */
  deliverHaneokaInvite(partId: string, index: number, invite: GroupInvitation, customButtonAppId?: string): Promise<Outcome> {
    const input = this.inbound
    const now = this.now()
    if (input.platform !== 'qq' || input.kind !== 'group' || input.body !== '/关联'
        || (input.trigger !== undefined && input.trigger !== 'command') || input.reference || input.quotedIndex
        || input.verifiedQuoteSourceId || input.quotedText || input.quoteHint || input.quotedAttachments?.length
        || input.attachments?.length || input.proactiveId || !invite || invite.request_id !== input.requestId
        || typeof invite.reference !== 'string' || !/^R[0-9A-F]{12}$/u.test(invite.reference)
        || !Number.isSafeInteger(invite.expires_at_ms) || invite.expires_at_ms <= now || invite.expires_at_ms > now + 300_000) {
      return Promise.resolve({ status: 'aborted', reason: 'invalid_invitation' })
    }
    const text = `关联请求 ${invite.reference}（5 分钟有效）\n请到 Haneoka 账号页输入请求号，再回本群发送自己页面上的确认指令。请勿使用他人发来的指令。`
    return this.enqueue(partId, index, { kind: 'text', text }, {
      button: Boolean(customButtonAppId) && customButtonAppId === input.appId, expiresAt: invite.expires_at_ms,
    })
  }
  private enqueue(partId: string, index: number, part: Part, invite?: InvitationOptions): Promise<Outcome> {
    if (!partId || !Number.isInteger(index) || index < 0) return Promise.reject(new Error('invalid part identity'))
    if ([...this.content(part)].length > this.limits.maxTextChars || (part.kind === 'image'
      ? !part.bytes.length || part.bytes.length > this.limits.maxImageBytes
        || (this.inbound.kind !== 'group' && part.bytes.length > privateImageBytes)
      : !part.text)) {
      return Promise.resolve({ status: part.kind === 'image' ? 'upload_failed' : 'aborted', reason: 'part_size' })
    }
    if (part.kind === 'image') {
      try { imageShape(part.bytes) }
      catch { return Promise.resolve({status:'upload_failed',reason:'image_encoding'}) }
    }
    const key = (invite ? `invite:${invite.button}:${invite.expiresAt}:` : '') + fingerprint(part)
    const existing = this.parts.get(partId)
    if (existing) {
      if (existing.fingerprint !== key || existing.index !== index) return Promise.reject(new Error('conflicting part replay'))
      return existing.promise
    }
    if (this.parts.size >= this.limits.maxSends * 2) return Promise.resolve({ status: 'aborted', reason: 'part_capacity' })
    // Capture bytes now; queued callers cannot alter the payload after its digest.
    const captured: Part = part.kind === 'image' ? { ...part, bytes: Uint8Array.from(part.bytes), box: part.box && [...part.box] } : { ...part }
    const promise = this.tail.then(() => this.send(partId, index, captured, invite)).then(result => {
      // No upload/intent/send occurred: a caller may retry after the prerequisite ACK.
      if (result.reason === 'previous_part_unresolved' || result.reason === 'out_of_order') this.parts.delete(partId)
      return result
    })
    this.tail = promise.catch(() => undefined)
    this.parts.set(partId, { fingerprint: key, index, promise })
    return promise
  }
  private async ack(attempt: Attempt, result: Outcome, advance: boolean): Promise<Outcome> {
    const started = performance.now()
    let observed:'ok'|'error'='error'
    try { await this.events.acknowledge(attempt, result); observed='ok' }
    catch {
      this.pendingAck = { attempt, result, advance }
      this.halted = true
      // Preserve the real platform fact; callers must inspect acknowledgement state.
      return result
    } finally { this.observe('receipt_submit', Number(attempt.partId.split(':')[0]), attempt.attemptId, started, observed) }
    if (advance) this.nextIndex++
    return result
  }
  get acknowledgementPending(): boolean { return Boolean(this.pendingAck) }
  private observe(kind: 'upload' | 'send' | 'receipt_submit', position: number, attempt: string | null, started: number, outcome:'ok'|'error'|'unknown') {
    this.events.observe?.({ request_id: this.inbound.requestId, delivery_id: this.deliveryId,
      kind, position, attempt, duration_ms: performance.now()-started, outcome })
  }
  async retryAcknowledgement(): Promise<boolean> {
    // Serialize with deliver(), including repeated ACK recovery callbacks.
    const work = this.tail.then(async () => {
      const pending = this.pendingAck
      if (!pending) return true
      try { await this.events.acknowledge(pending.attempt, pending.result) } catch { return false }
      this.pendingAck = undefined
      if (pending.advance) this.nextIndex++
      this.halted = pending.result.status !== 'success'
      return true
    })
    this.tail = work.catch(() => undefined)
    return work
  }
  private async send(partId: string, index: number, part: Part, invite?: InvitationOptions): Promise<Outcome> {
    if (index !== this.nextIndex) return { status: 'aborted', reason: 'out_of_order' }
    if (this.halted || this.pendingAck) return { status: 'aborted', reason: 'previous_part_unresolved' }
    if (!this.valid()) return { status: 'aborted', reason: 'inactive_or_expired' }
    if (this.sequence >= this.limits.maxSends) return { status: 'aborted', reason: 'send_budget' }
    let media: { file_info: string } | undefined
    let material: MaterialLease | undefined
    try {
    if (part.kind === 'image') {
      const started = performance.now()
      let observed:'ok'|'error'='error'
      try {
        if (this.inbound.kind === 'group') {
          if (!this.materials) throw Error('material store unavailable')
          material = await this.materials.acquire(part.bytes,{signal:this.materialWait.signal,current:this.events.unpublishedGrant,
            deadline:this.inbound.timestampMs+this.limits.replyWindowMs})
        } else {
        const payload = { file_type: 1, srv_send_msg: false, file_data: Buffer.from(part.bytes).toString('base64') }
        const uploaded = await this.api.sendFilePrivate(this.inbound.userId, payload)
        if (!uploaded || typeof uploaded.file_info !== 'string' || !uploaded.file_info.trim()) {
          return { status: 'upload_failed', reason: 'missing_file_info' }
        }
        media = { file_info: uploaded.file_info }
        }
        observed='ok'
      } catch(error) {
        if(error instanceof MaterialAborted) return {status:'aborted',reason:'inactive_or_expired'}
        return { status: 'upload_failed', reason: 'upload_error' }
      }
      finally { this.observe('upload', index, null, started, observed) }
    }
    if (!this.valid()) return { status: 'aborted', reason: 'inactive_or_expired' }
    const markdown = this.inbound.kind === 'group'
    const body = material ? imageMarkdown(material, part.kind === 'image' ? part.box : undefined) + (this.mentionSender ? `\n<qqbot-at-user id="${this.inbound.userId}" />` : '')
      + (part.kind === 'image' && part.caption ? '\n' + this.content(part) : '') : this.content(part)
    if ([...body].length > this.limits.maxTextChars) return { status: 'upload_failed', reason: 'material_caption_size' }
    const attempt: Attempt = { requestId: this.inbound.requestId, deliveryId: this.deliveryId, partId,
      attemptId: randomUUID(), gatewayEpoch: this.gatewayEpoch }
    let permission: 'granted' | 'existing' | 'denied'
    try { permission = await this.events.intent(attempt) }
    catch {
      this.halted = true
      return { status: 'aborted', reason: 'intent_unconfirmed' }
    }
    if (permission !== 'granted') {
      this.halted = true
      return { status: 'aborted', reason: 'intent_not_granted' }
    }
    if (!this.valid() || (invite && this.now() >= invite.expiresAt) || this.events.current?.() === false) {
      this.halted = true
      return this.ack(attempt, { status: 'aborted', reason: 'inactive_or_expired' }, false)
    }
    const payload = { msg_id: this.inbound.messageId, msg_seq: ++this.sequence,
      msg_type: markdown ? 2 : part.kind === 'image' ? 7 : 0,
      ...(markdown ? { markdown: { content: body, ...(material ? { force_verify_image_resource: true } : {}) } } : { content: body }),
      ...(invite?.button ? { keyboard: haneokaKeyboard(this.inbound.userId) } : {}),
      ...(media ? { media } : {}) }
    let result: Outcome
    const started = performance.now()
    let observed:'ok'|'error'|'unknown'='unknown'
    try {
      result = classifyReceipt(this.inbound.kind === 'group'
        ? await this.api.sendMessage(this.inbound.conversationId, payload)
        : await this.api.sendPrivateMessage(this.inbound.userId, payload))
      observed=result.status==='success'?'ok':result.status==='uncertain'?'unknown':'error'
    } catch (error) {
      const data = object(object(error)?.response)?.data
      result = object(data) ? classifyReceipt(data) : { status: 'uncertain', reason: 'transport_error' }
    } finally { this.observe('send', index, attempt.attemptId, started, observed) }
    if (result.status !== 'success') this.halted = true
    return await this.ack(attempt, result, result.status === 'success')
    } finally { material?.release() }
  }
}
