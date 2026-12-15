// Official Koishi web UI with a bounded administrator surface; no general config/marketplace loader.
const { createHash, timingSafeEqual, randomUUID } = require('node:crypto')
const path = require('node:path')
const NodeConsole = require('@koishijs/plugin-console').default
const Server = require('@koishijs/plugin-server').default
const { Management, validateSettings } = require('./lib/management')
const { validateGroupPolicy } = require('./lib/group-policies')
const { OperationJournal } = require('./operation-journal.cjs')
const { readHostSnapshot } = require('./ops-host.cjs')
const { Controls } = require('./ops-controls.cjs')
const { TrustedActions } = require('./trusted-actions.cjs')

function configuration(env) {
  if (env.TAKI_CONSOLE_ENABLED !== '1') return
  const port = Number(env.TAKI_CONSOLE_PORT || 5140)
  const password = env.TAKI_CONSOLE_PASSWORD || ''
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('console port')
  if (password.length < 20 || password.length > 256 || password === env.OURNOTES_BACKEND_TOKEN || password === env.QQ_APP_SECRET) throw Error('console requires a separate password of 20-256 characters')
  const ownerPassword = env.TAKI_CONSOLE_OWNER_PASSWORD || ''
  if (ownerPassword && (ownerPassword.length < 20 || ownerPassword.length > 256
      || [password,env.OURNOTES_BACKEND_TOKEN,env.QQ_APP_SECRET].includes(ownerPassword))) throw Error('console owner password must be separate')
  if (!env.TAKI_CONSOLE_STATE_DIR || !path.isAbsolute(env.TAKI_CONSOLE_STATE_DIR)) throw Error('console state directory required')
  const state=env.TAKI_POLICY_RECOVERY_STATE||'unknown',reason=env.TAKI_POLICY_RECOVERY_REASON||null
  if(!['unknown','current','restored','frozen','conflict'].includes(state)||reason&&!['settings_changed','policy_changed'].includes(reason))throw Error('policy recovery state')
  if(env.TAKI_ACTION_SOCKET&&env.TAKI_ACTION_SOCKET!=='/run/taki-actions/control.sock')throw Error('controller socket')
  return { port, password, ownerPassword, directory: env.TAKI_CONSOLE_STATE_DIR, recoveryPolicy:{state,reason},actionSocket:env.TAKI_ACTION_SOCKET }
}

function install(ctx, config, manifest, assetsDirectory = path.join(__dirname, 'node_modules/taki-console-assets')) {
  const management = new Management(config.directory, config.identity, config.scope, config.assertRecoveryCurrent)
  const readHealth = config.readHealth || require('./health.cjs').healthReader(ctx, manifest, config.identity || {})
  const methods = ['overview', 'requests/list', 'requests/detail', 'sources', 'notices/list', 'query-metrics', 'groups/list', 'groups/update', 'groups/region', 'settings/update',
    'ops/jobs/list','ops/jobs/detail','ops/jobs/start','ops/export','ops/audit','ops/host','ops/notice-target',
    'ops/controls','ops/controls/start','ops/controls/restore',
    'library/status','library/preview','library/compare','library/publish','library/withdraw','chat/status','chat/group/status','chat/group/memory','chat/memory/update','chat/group/settings','chat/group/settings/save','model/budget/save','model/proactive/limits/settings','model/proactive/limits/save','model/proactive/settings','model/proactive/save','model/proactive/probe','model/fallback/settings','model/fallback/save','model/web-search/save','model/proactive/web-search/save','model/settings','model/save','model/probe','model/group','ops/trusted','ops/trusted/prepare','ops/trusted/start']
  const journal = new OperationJournal(config.directory, management.groups.snapshot().instance ? JSON.stringify(management.groups.snapshot().instance) : manifest.commit)
  journal.reconcile(management)
  const controls=new Controls(management,journal)
  const trusted=new TrustedActions(management,journal,{socket:config.actionSocket,instance:config.identity?.instanceId})
  ctx.setInterval(()=>{try{management.assertRuntimeCurrent()}catch{return}journal.prune()},60000)
  const reads = new Map()
  const groupPages = new Map()
  let lastObservedGroups, lastNoticeGroups
  async function readBackend(resource, params = {}) {
    const receiver = ctx.takiTransport?.receiver
    if (!receiver) throw Error('backend_unavailable')
    const query = new URLSearchParams(params).toString()
    const url = '/v1/admin/' + resource + (query ? '?' + query : '')
    const existing = reads.get(url)
    if (existing && Date.now() < existing.until) return existing.value
    const maxResponse = /^chat\/groups\/[A-Za-z0-9_-]+\/settings$/.test(resource) ? 1048576 : 131072
    const value = receiver.client.request(url, undefined, maxResponse, false, AbortSignal.timeout(2000))
    reads.set(url, { until: Date.now()+5000, value })
    if (reads.size > 64) reads.delete(reads.keys().next().value)
    try { return await value } catch (error) { reads.delete(url); throw Error(error.code || 'backend_unavailable') }
  }
  function noticePolicies(value, section) {
    const data=value?.sections?.[section]?.data
    if(!Array.isArray(data?.targets))return value
    const targets=data.targets.map(target=>{
      const policy=management.effective(target.group_id)
      return {...target,backend_stage:target.stage,effective_notifications:policy.notifications,
        notification_reasons:policy.notification_reasons,
        stage:!policy.notifications&&['pending','claimed','lease_expired'].includes(target.stage)?'policy_blocked':target.stage}
    })
    return {...value,sections:{...value.sections,[section]:{...value.sections[section],
      data:{...data,targets,policy_observed_at:Date.now()/1000}}}}
  }
  const sessions = new WeakMap()
  const sessionIds = new WeakMap()
  const hash = value => createHash('sha256').update(value).digest()
  const passwordHash = hash(config.password)
  const ownerHash = config.ownerPassword && config.ownerPassword !== config.password && hash(config.ownerPassword)
  const owners = new WeakSet()
  // Failed guesses must not reserve the login budget of other connections.
  const nextLogin = new WeakMap()
  let closing = false, closePromise
  const valid = client => (sessions.get(client) || 0) > Date.now()
  // The console is reachable only through loopback (or an explicit SSH tunnel).
  // Reject foreign browser origins before the upstream WebSocket message dispatcher runs.
  class LocalConsole extends NodeConsole {
    broadcasts = new Set()
    broadcast(...args) {
      const task = super.broadcast(...args)
      this.broadcasts.add(task)
      task.then(() => this.broadcasts.delete(task), () => this.broadcasts.delete(task))
      return task
    }
    async drain() { while (this.broadcasts.size) await Promise.all([...this.broadcasts]) }
    accept(socket, request) {
      // Observe ws protocol errors (including maxPayload) without logging frame contents.
      socket.on('error', () => { if(socket.readyState===1)socket.close(1008) })
      const host = request.headers.host
      const origin = request.headers.origin
      if (closing || ![`127.0.0.1:${config.port}`, `localhost:${config.port}`].includes(host)
          || origin && ![`http://127.0.0.1:${config.port}`, `http://localhost:${config.port}`].includes(origin)
          || Object.keys(this.clients).length >= 16) { socket.close(1008); return }
      super.accept(socket, request)
      const client = Object.values(this.clients).find(value => value.socket === socket)
      socket.removeEventListener('message', client.receive)
      // Upstream dispatch assumes valid JSON/args and logs unknown method arguments.
      // Keep this deployment's wire surface small and never log login payloads.
      socket.addEventListener('message', event => {
        let value
        try { value = JSON.parse(event.data.toString()) } catch { socket.close(1008); return }
        if (!value || !['ping', 'taki/login', 'taki/logout', 'taki/status', 'taki/settings', ...methods.map(m => 'taki/'+m)].includes(value.type)
            || !Array.isArray(value.args) || value.args.length > 2
            || typeof value.id !== 'string' || value.id.length > 128) { socket.close(1008); return }
        void client.receive(event).catch(() => socket.close(1011))
      })
    }
  }
  ctx.on('console/intercept', (client, listener) => !!listener.authority && !valid(client))
  const server = ctx.plugin(Server, { host: '127.0.0.1', port: config.port, maxPort: config.port })
  const consoleScope = ctx.plugin(LocalConsole, { uiPath: '', apiPath: '/status', open: false, devMode: false })
  const registration = ctx.inject(['console', 'server'], scoped => {
    const listen = (name, callback, options) => scoped.console.addListener(name, async function(...args) {
      try {
        management.assertRuntimeCurrent()
        return await callback.apply(this, args)
      }
      catch (error) {
        const safe = Error(typeof error === 'string' ? error : error.message || 'management_failed')
        safe.stack = safe.message
        throw safe
      }
    }, options)
    // A bounded 200-user exclusion list can exceed 32 KiB with Chinese remarks.
    scoped.server._ws.options.maxPayload = 131072
    scoped.console.addEntry(assetsDirectory)
    listen('taki/login', function(password, ownerPassword) {
      if (Date.now() < (nextLogin.get(this) || 0)) throw Error('请稍后再登录')
      nextLogin.set(this, Date.now() + 1000)
      owners.delete(this)
      if (typeof password !== 'string' || password.length > 256 || !timingSafeEqual(hash(password), passwordHash)) throw Error('登录失败')
      if (ownerPassword !== undefined) {
        if (!ownerHash || typeof ownerPassword !== 'string' || ownerPassword.length > 256
            || !timingSafeEqual(hash(ownerPassword),ownerHash)) throw Error('登录失败')
        owners.add(this)
      }
      sessions.set(this, Date.now() + 30 * 60 * 1000)
      sessionIds.set(this,randomUUID())
      management.record('管理员已登录')
      return true
    })
    listen('taki/logout', function() { sessions.delete(this); owners.delete(this); return true })
    listen('taki/status', function() {
      const receiver = ctx.takiTransport?.receiver
      const health = receiver?.health()
      const bot = ctx.bots.find(b => b.platform === 'qq' && b.config.id === receiver?.config.appId)
      return { ...management.snapshot(), release: manifest.commit, uptime: Math.floor(process.uptime()),
        handshake: !!health?.handshake, receiverActive: !!health?.active,
        backendNotices: !!health?.backend?.notices_enabled, botStatus: bot?.status ?? null }
    }, { authority: 5 })
    listen('taki/settings', function(value, revision) {
      throw Error('upgrade_required')
    }, { authority: 5 })
    listen('taki/settings/update', function(value, guard) {
      try { value=validateSettings(value);return journal.apply('settings/update',management.snapshot().settings,value,()=>management.updateGuarded(value, guard),{session:sessionIds.get(this),accepted_guard:management.snapshot().guard}) }
      catch (error) {
        if (error.message === 'settings_conflict') throw error
        throw Error(error.message==='invalid management settings'?'invalid_settings':'settings_save_unconfirmed')
      }
    }, { authority: 5 })
    listen('taki/overview', async function() {
      const [health,backend] = await Promise.all([readHealth(),readBackend('overview').catch(() =>
        ({ sections: { backend: { availability: 'unavailable', data: null, reason_code: 'backend_unavailable', stale: true } } }))])
      return { ...management.snapshot(), health, backend,
        current_policy_version:{...management.snapshot().guard,group_revision:management.groups.snapshot().revision},
        recovery_policy:config.recoveryPolicy||null,
        policy_health:{availability:management.groups.error?'unavailable':'available',reason_code:management.groups.error},
        gateway_observation: ctx.takiTransport?.receiver?.client.telemetry?.snapshot() || null,
        activity:ctx.takiTransport?.receiver?.activity?.()||null }
    }, { authority: 5 })
    listen('taki/ops/jobs/list', function() { return readBackend('ops/jobs') }, {authority:5})
    listen('taki/ops/jobs/detail', function(id) {
      if(typeof id!=='string'||!/^[a-f0-9]{32}$/.test(id))throw Error('ops_identity')
      return readBackend('ops/jobs/'+id)
    }, {authority:5})
    listen('taki/ops/jobs/start', async function(value) {
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='action,operation_id,params')throw Error('ops_shape')
      const client=ctx.takiTransport?.receiver?.client
      if(!client)throw Error('backend_unavailable')
      const result=await client.request('/v1/admin/ops/jobs',value,131072,false,AbortSignal.timeout(2000))
      reads.delete('/v1/admin/ops/jobs');return result
    }, {authority:5})
    listen('taki/ops/audit', function() { return journal.publicSnapshot() }, {authority:5})
    listen('taki/library/status',function(value){
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='kind,offset'
        ||!['knowledge','story'].includes(value.kind)||!Number.isSafeInteger(value.offset)||value.offset<0||value.offset>10000)throw Error('library_shape')
      return readBackend('library/'+value.kind+'/'+value.offset)
    },{authority:5})
    for(const action of ['preview','compare','publish','withdraw'])listen('taki/library/'+action,async function(value){
      const client=ctx.takiTransport?.receiver?.client
      if(!client)throw Error('backend_unavailable')
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='epoch,payload'
        ||typeof value.epoch!=='string'||value.epoch!==client.epoch)throw Error('ops_gateway_epoch')
      if(!value.payload||typeof value.payload!=='object'||Array.isArray(value.payload)
        ||Buffer.byteLength(JSON.stringify(value),'utf8')>28000)throw Error('library_shape')
      try{
        const result=await client.request('/v1/admin/library/'+action,value.payload,131072,false,AbortSignal.timeout(2000))
        if(['publish','withdraw'].includes(action))management.record('管理员操作了知识资料：'+action)
        return result
      }finally{reads.clear()}
    },{authority:5})
    listen('taki/chat/status',function(){return readBackend('chat/status')},{authority:5})
    for(const resource of ['status','memory','settings'])listen('taki/chat/group/'+resource,function(id){
      if(typeof id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(id))throw Error('admin_group')
      return readBackend('chat/groups/'+id+'/'+resource)
    },{authority:5})
    listen('taki/chat/group/settings/save',async function(value){
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='group_id,guard,operation_id,settings'
        ||typeof value.group_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(value.group_id))throw Error('chat_settings_shape')
      const client=ctx.takiTransport?.receiver?.client
      if(!client)throw Error('backend_unavailable')
      const {operation_id,guard,settings}=value
      try{
        const result=await client.request('/v1/admin/chat/groups/'+value.group_id+'/settings',{operation_id,guard,settings},1048576,false,AbortSignal.timeout(2000))
        management.record('管理员更新了群交流设置');return result
      }finally{reads.clear()}
    },{authority:5})
    listen('taki/chat/memory/update',async function(value){
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='epoch,group_id,mutation')throw Error('chat_memory_shape')
      if(typeof value.group_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(value.group_id))throw Error('admin_group')
      const client=ctx.takiTransport?.receiver?.client
      if(!client)throw Error('backend_unavailable')
      if(typeof value.epoch!=='string'||!value.epoch||value.epoch!==client.epoch)throw Error('ops_gateway_epoch')
      const m=value.mutation
      if(!m||typeof m!=='object'||Array.isArray(m)||!Number.isSafeInteger(m.expected_revision)||m.expected_revision<0
        ||!['clear','delete'].includes(m.action)||Object.keys(m).sort().join()!==(m.action==='clear'?'action,expected_revision':'action,expected_revision,message_ids')
        ||m.action==='delete'&&(!Array.isArray(m.message_ids)||!m.message_ids.length||m.message_ids.length>100
          ||m.message_ids.some(id=>typeof id!=='string'||id.length<1||id.length>256)))throw Error('chat_memory_shape')
      try{const result=await client.request('/v1/admin/chat/groups/'+value.group_id+'/memory',m,131072,false,AbortSignal.timeout(2000));management.record('管理员删除了群记忆');return result}
      finally{reads.clear()}
    },{authority:5})
    listen('taki/model/fallback/settings',function(){return readBackend('model/fallback')},{authority:5})
    listen('taki/model/proactive/limits/settings',function(id){
      if(typeof id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(id))throw Error('admin_group')
      return readBackend('model/proactive/groups/'+id+'/limits')
    },{authority:5})
    listen('taki/model/proactive/limits/save',async function(value){
      if(!value||typeof value!=='object'||Array.isArray(value)||typeof value.group_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(value.group_id))throw Error('model_admin_shape')
      const client=ctx.takiTransport?.receiver?.client
      if(!client)throw Error('backend_unavailable')
      const {operation_id,guard,limits}=value
      const result=await client.request('/v1/admin/model/proactive/groups/'+value.group_id+'/limits',{operation_id,guard,limits},131072,false,AbortSignal.timeout(2000))
      reads.clear();return result
    },{authority:5})
    listen('taki/model/proactive/settings' ,function(){return readBackend('model/proactive')},{authority:5})
    listen('taki/model/settings', function(){return readBackend('model')},{authority:5})
    listen('taki/model/group', function(id){
      if(typeof id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(id))throw Error('admin_group')
      return readBackend('model/groups/'+id)
    },{authority:5})
    for(const [method,url] of [['web-search/save','/v1/admin/model/web-search'],['proactive/web-search/save','/v1/admin/model/proactive/web-search'],['proactive/save','/v1/admin/model/proactive'],['proactive/probe','/v1/admin/model/proactive/probe'],['budget/save','/v1/admin/model/budget'],['fallback/save','/v1/admin/model/fallback'],['save','/v1/admin/model'],['probe','/v1/admin/model/probe']]){
      listen('taki/model/'+method,async function(value){
        if(!value||typeof value!=='object'||Array.isArray(value))throw Error('model_admin_shape')
        const client=ctx.takiTransport?.receiver?.client
        if(!client)throw Error('backend_unavailable')
        const result=await client.request(url,value,131072,false,AbortSignal.timeout(2000))
        reads.clear();return result
      },{authority:5})
    }
    listen('taki/ops/trusted',function(){return trusted.status()},{authority:5})
    listen('taki/ops/trusted/prepare',function(action){return trusted.prepare(action)},{authority:5})
    listen('taki/ops/trusted/start',function(value){return trusted.start(value,sessionIds.get(this))},{authority:5})
    listen('taki/ops/controls', function() { return controls.snapshot() }, {authority:5})
    listen('taki/ops/controls/start', function(value) { return controls.start(value,sessionIds.get(this)) }, {authority:5})
    listen('taki/ops/controls/restore', function(value) { return controls.restore(value,sessionIds.get(this)) }, {authority:5})
    listen('taki/ops/notice-target', async function(id) {
      if(typeof id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(id))throw Error('admin_group')
      return noticePolicies(await readBackend('ops/notice-targets/'+id),'notice_target')
    }, {authority:5})
    listen('taki/ops/host', async function() {
      const snapshot=readHostSnapshot(config.hostSnapshotPath)
      const health=await readHealth()
      const observed=snapshot.data?.processes,controller=snapshot.data?.controller
      return {...snapshot,data:{...snapshot.data,runtime:{gateway_sha:manifest.commit,gateway_pid:process.pid,
        backend_pid:health.backend_pid??null,backend_code_digest:health.backend_code_digest??null,observed_at:health.observed_at,stale:health.stale,
        backend_digest_matches:!health.stale&&health.backend_code_digest&&manifest.backend_code_digest?health.backend_code_digest===manifest.backend_code_digest:null,
        controller_matches_gateway:!snapshot.stale&&observed?.gateway?.pid===process.pid&&controller?.current_sha?controller.current_sha===manifest.commit:null,
        expected_backend_digest:manifest.backend_code_digest??null}}}
    }, {authority:5})
    listen('taki/ops/export', async function(id) {
      if(id!==undefined&&(typeof id!=='string'||!/^[a-f0-9]{64}$/.test(id)))throw Error('admin_request_id')
      const result=await readBackend('ops/export'+(id?'/'+id:''))
      const settings=management.snapshot(),policy=management.groups.snapshot(),audit=journal.snapshot()
      return {...result,gateway:{release_sha:manifest.commit,protocol:manifest.protocol,health:await readHealth(),
        controls:{queries_enabled:settings.settings.queriesEnabled,notifications_enabled:settings.settings.notificationsEnabled,
          configured_group_count:settings.settings.groupAllowlist.length,policy_revision:policy.revision,policy_health:policy.reason_code,
          recovery_policy:config.recoveryPolicy||null}},host:readHostSnapshot(config.hostSnapshotPath),
        management_audit:{available:audit.available,items:audit.items.slice(0,20).map(({id,at,action,state,code})=>({id,at,action,state,code}))}}
    }, {authority:5})
    for (const [method, resource] of [['requests/list','requests'], ['sources','sources'], ['notices/list','notices'],
      ['query-metrics','query-metrics']]) {
      listen('taki/'+method, async function(params = {}) {
        if (!params || typeof params !== 'object' || Array.isArray(params) || Object.keys(params).length > 8
            || Object.values(params).some(v => typeof v !== 'string' || v.length > 2048)) throw Error('admin_parameters')
        const value=await readBackend(resource, params)
        return resource==='notices'?noticePolicies(value,'notices'):value
      }, { authority: 5 })
    }
    listen('taki/requests/detail', function(id) {
      if (typeof id !== 'string' || !/^[a-f0-9]{64}$/.test(id)) throw Error('admin_request_id')
      return readBackend('requests/'+id)
    }, { authority: 5 })
    listen('taki/groups/list', async function(params = {}) {
      if(!params||typeof params!=='object'||Array.isArray(params)||Object.keys(params).some(k=>!['limit','cursor','selected'].includes(k))
        || params.selected!==undefined && !/^[A-Za-z0-9_-]{1,128}$/.test(params.selected)
        || Object.values(params).some(v=>typeof v!=='string'||v.length>256))throw Error('admin_parameters')
      const limit=Number(params.limit||25)
      if(!Number.isInteger(limit)||limit<1||limit>100)throw Error('admin_limit')
      const candidates = new Map()
      let observation = null, notice = null, stale = false
      await Promise.all([
        readBackend('groups').then(value=>{observation=value;lastObservedGroups=value}).catch(()=>{observation=lastObservedGroups;stale=true}),
        readBackend('notices').then(value=>{notice=value;lastNoticeGroups=value}).catch(()=>{notice=lastNoticeGroups;stale=true})])
      const policy=management.groups.snapshot(),guard=management.snapshot().guard
      const regions=management.regions?.list() || {}
      for (const row of observation?.sections?.groups?.data || []) candidates.set(row.group_id, {...row, origins:['observed']})
      for (const row of notice?.sections?.notices?.data?.groups || []) candidates.set(row.group_id,
        {...candidates.get(row.group_id),...row,origins:[...(candidates.get(row.group_id)?.origins||[]),'notice']})
      for (const id of [...management.snapshot().settings.groupAllowlist,...Object.keys(policy.groups),...Object.keys(regions)])
        candidates.set(id,{...candidates.get(id),group_id:id,origins:[...(candidates.get(id)?.origins||[]),'configured']})
      const sorted=[...candidates.keys()].sort((a,b)=>Number(Object.hasOwn(policy.groups,b))-Number(Object.hasOwn(policy.groups,a))||a.localeCompare(b))
      for(const [key,entry] of groupPages)if(entry.until<Date.now())groupPages.delete(key)
      let ids=sorted,offset=0
      if(params.cursor){
        const saved=groupPages.get(params.cursor)
        if(!saved||saved.owner!==this.id||saved.revision!==policy.revision||saved.guard!==JSON.stringify(guard))throw Error('group_cursor_invalid')
        ids=saved.ids;offset=saved.offset
      }
      let next_cursor=null
      if(offset+limit<ids.length){
        next_cursor=randomUUID();groupPages.set(next_cursor,{ids,offset:offset+limit,owner:this.id,revision:policy.revision,guard:JSON.stringify(guard),until:Date.now()+300000})
        while(groupPages.size>16)groupPages.delete(groupPages.keys().next().value)
      }
      const selected=params.selected && {group_id:params.selected,effective:management.effective(params.selected)}
      return {policy,selected,regions,region_editable:!!management.regions && owners.has(this),generated_at:Date.now()/1000,sections:{groups:{availability:policy.reason_code?'unavailable':'partial',reason_code:policy.reason_code||'observed_groups_not_platform_roster',
        observed_at:observation?.generated_at||null,stale:stale||!observation,next_cursor,total:ids.length,
        data:ids.slice(offset,offset+limit).map(id=>({...candidates.get(id),group_id:id,
          policy:management.groups.get(id),effective:management.effective(id)}))}}}
    }, { authority:5 })
    listen('taki/groups/region', function(value) {
      if (!valid(this) || !owners.has(this) || !management.regions) throw Error('owner_required')
      const result = management.regions.update(value)
      management.record('所有者凭据会话保存了群默认服')
      return result
    }, { authority:5 })
    listen('taki/groups/update', function(value) {
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='group_id,policy,revision')throw Error('group_update_shape')
      if(typeof value.group_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(value.group_id))throw Error('invalid_group_id')
      const policy=validateGroupPolicy(value.policy)
      const result=journal.apply('groups/update',management.groups.get(value.group_id),policy,
        ()=>management.groups.update(value.group_id,policy,value.revision),{group_id:value.group_id,session:sessionIds.get(this),accepted_guard:{group_revision:management.groups.snapshot().revision}})
      management.record('管理员保存了分群策略')
      return result
    }, { authority:5 })
  })
  return { management, async ready() {
    if (!ctx.console?.listeners['taki/status']) throw Error('console registration failed')
    if (!ctx.server._http.listening) await require('node:events').once(ctx.server._http, 'listening', { signal: AbortSignal.timeout(5000) })
  }, close() { return closePromise ||= (async () => {
    closing = true
    const console = ctx.console
    // Entry disposal broadcasts asynchronously. Finish connected clients and pending
    // broadcasts before removing the console service that EntryProvider still needs.
    await Promise.all(Object.values(console?.clients || {}).map(client => new Promise(resolve => {
      if (client.socket.readyState === 3) return resolve()
      const timer = setTimeout(() => client.socket.terminate(), 2000)
      client.socket.once('close', () => { clearTimeout(timer); resolve() })
      client.socket.close(1001)
    })))
    await console?.drain()
    await registration.dispose()
    await console?.drain()
    await consoleScope.dispose()
    await server.dispose()
  })() } }
}
module.exports = { configuration, install }
