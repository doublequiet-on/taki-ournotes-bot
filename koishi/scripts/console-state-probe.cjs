// Exercise the shipped state module with real Vue refs and delayed RPC receipts.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path')
async function groupConversationViewProbe(state,costsModule){
  const source=fs.readFileSync(require.resolve('../console/chat.js'),'utf8')
    .replace(/^import .*?;\r?\n/gm,'')
  const fixture="const {h}=globalThis.consoleStateFixture;const button=(label)=>h('button',label);"
  const imports=`import {chatEventsView,money,proactiveBudgetObservation} from '${costsModule}';`
  const url='data:text/javascript;base64,'+Buffer.from(imports+fixture+source).toString('base64')
  const {conversationSettings}=await import(url)
  const recent_events=Array.from({length:50},(_,i)=>({
    request_id:'synthetic-'+i,kind:'decision',observed_at:i+1,
    data:{decision:'skip',reason:'excluded_user',continuation:true,research_fallback:true,
      total:7,completed:3,task_missing:4,elapsed_ms:100+i},
  }))
  state.chatSettings.value={group_id:'fixture',tasks:{
    active_tasks:2,waiting_tasks:3,partial_tasks:4,completed_tasks:5,window_seconds:900,
  },recent_events}
  function nodes(node){
    if(!node||typeof node!=='object')return []
    return [node,...(Array.isArray(node.children)?node.children.flatMap(nodes):[])]
  }
  const rendered=nodes(conversationSettings(state))
  const tasks=rendered.find(node=>node.props?.class==='conversation-tasks')
  assert.ok(tasks)
  const taskNodes=nodes(tasks)
  assert.ok(taskNodes.some(node=>node.children==='进行中 2 · 待补充 3 · 部分完成 4 · 已完成 5'))
  assert.ok(taskNodes.some(node=>typeof node.children==='string'&&node.children.includes('15 分钟')))
  assert.equal(taskNodes.filter(node=>['input','button','select'].includes(node.type)).length,0)
  const events=rendered.find(node=>node.props?.class==='conversation-events')
  assert.ok(events)
  const items=nodes(events).filter(node=>node.type==='li')
  assert.equal(items.length,50)
  items.forEach((item,i)=>{
    const detail=nodes(item).find(node=>node.type==='p').children
    for(const text of ['跳过','命中不主动搭话名单','免 @ 续聊','知识库后继续补查 Haneoka',
      '字段进度 3 / 7','待补字段 4',`耗时 ${100+i} ms`])assert.ok(detail.includes(text),text)
  })
}

function personaRequestDetails(chatEventsView){
  const data={reason:'approved',persona_version:'a'.repeat(64)}
  const event={request_id:'fixture-persona-request',kind:'persona',data,observed_at:1}
  const view=chatEventsView([event])
  assert.equal(view.children[0].children,'交流处理记录')
  const events=view.children.find(node=>node && node.type==='ol')
  const record=events.children[0]
  assert.equal(record.children[0].children[0].children,'人格选择')
  const details=record.children.find(node=>node.type==='details')
  assert.equal(details.children[0].children,'技术记录')
  assert.deepEqual(JSON.parse(details.children[1].children),{
    request_id:event.request_id,kind:'persona',...data,
  })
}

async function main(){
  const vue=fs.readFileSync(path.join(path.dirname(require.resolve('@koishijs/plugin-console/package.json')),'dist/vue.js'),'utf8')
  globalThis.consoleStateFixture={...await import('data:text/javascript;base64,'+Buffer.from(vue).toString('base64'))}
  const source=fs.readFileSync(require.resolve('../console/state.js'),'utf8').replace(/^import .*?;\r?\n/,
    'const {ref,toRaw}=globalThis.consoleStateFixture;const send=(...args)=>globalThis.consoleStateFixture.send(...args);\n')
  const {sessionState}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'))
  const settings={queriesEnabled:true,privateEnabled:true,groupsEnabled:true,groupAllowlist:[],notificationsEnabled:true}
  let server=structuredClone(settings),revision=0,receipt
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method.startsWith('taki/chat/group/'))return {availability:'unavailable',reason_code:'chat_unavailable'}
    if(method==='taki/model/group')return{daily_limit:1000}
    if(method==='taki/ops/notice-target')return{sections:{notice_target:{availability:'unsupported'}}}
    if(method==='taki/settings/update')return new Promise(resolve=>{receipt=()=>{server=structuredClone(value);resolve({guard:{gateway_epoch:'fixture',revision:++revision}})}})
    if(method==='taki/overview')return {settings:structuredClone(server),guard:{gateway_epoch:'fixture',revision}}
    throw Error('unexpected RPC '+method)
  }
  const state=sessionState();state.logged.value=true;await state.load(state.overview,'overview')
  state.draft.value.privateEnabled=false;state.dirty.value=true
  const saving=state.save()
  state.draft.value.groupsEnabled=false;state.dirty.value=true
  receipt();await saving
  assert.equal(server.groupsEnabled,true,'only the submitted snapshot was saved')
  assert.equal(state.draft.value.groupsEnabled,false,'later edits survive the save response and refresh')
  assert.equal(state.dirty.value,true)
  assert.equal(state.guard.value.revision,1)
  const resaving=state.save();receipt();await resaving
  assert.equal(server.groupsEnabled,false);assert.equal(state.dirty.value,false)
  const stale=state.save();state.invalidate();state.draft.value=null;state.guard.value=null
  receipt();await stale
  assert.equal(state.draft.value,null);assert.equal(state.guard.value,null,'an invalidated response cannot restore protected state')
  let policies={},groupRevision=0
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method.startsWith('taki/chat/group/'))return {availability:'unavailable',reason_code:'chat_unavailable'}
    if(method==='taki/model/group')return{daily_limit:1000}
    if(method==='taki/ops/notice-target')return{sections:{notice_target:{availability:'unsupported'}}}
    if(method==='taki/groups/update')return new Promise(resolve=>{receipt=()=>{policies[value.group_id]=structuredClone(value.policy);resolve({revision:++groupRevision})}})
    if(method==='taki/groups/list')return {policy:{groups:structuredClone(policies),revision:groupRevision}}
    throw Error('unexpected RPC '+method)
  }
  const groups=sessionState();groups.logged.value=true;await groups.load(groups.groups,'groups/list');groups.selectGroup('alpha')
  groups.groupDraft.value.label='submitted';groups.groupDirty.value=true
  const groupSaving=groups.saveGroup();groups.groupDraft.value.label='later edit';receipt();await groupSaving
  assert.equal(policies.alpha.label,'submitted')
  assert.equal(groups.groupDraft.value.label,'later edit');assert.equal(groups.groupDirty.value,true)
  assert.equal(groups.groupRevision.value,1)
  const groupResaving=groups.saveGroup();receipt();await groupResaving
  assert.equal(policies.alpha.label,'later edit');assert.equal(groups.groupDirty.value,false)
  const switchSaving=groups.saveGroup();groups.selectGroup('beta');groups.groupDraft.value.label='beta draft';groups.groupDirty.value=true
  receipt();await switchSaving
  assert.equal(groups.groupId.value,'beta');assert.equal(groups.groupDraft.value.label,'beta draft');assert.equal(groups.groupDirty.value,true)
  const expired=groups.saveGroup();groups.invalidate();groups.groupDraft.value=null;groups.groupRevision.value=null
  receipt();await expired
  assert.equal(groups.groupDraft.value,null);assert.equal(groups.groupRevision.value,null)
  const model=sessionState();model.logged.value=true
  const modelValue={profile:{provider:'deepseek',model:'fixture',config_version:'1',price:{}},guard:{backend_epoch:'e',fingerprint:'old'},groups:{},endpoints:{deepseek:'https://api.deepseek.com/chat/completions'}}
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method==='taki/model/settings')return structuredClone(modelValue)
    if(method==='taki/model/save')return new Promise(resolve=>{receipt=()=>resolve({...structuredClone(modelValue),profile:value.profile,guard:{backend_epoch:'e',fingerprint:'new'}})})
    if(method==='taki/logout')return true
    throw Error('unexpected model RPC')
  }
  await model.load(model.model,'model/settings');model.modelKey.value='private-new-key';model.modelDirty.value=true
  const savingModel=model.saveModel();model.modelDraft.value.model='later edit';receipt();await savingModel
  assert.equal(model.modelKey.value,'');assert.equal(model.modelDraft.value.model,'later edit');assert.equal(model.modelDirty.value,true)
  assert.equal(model.modelConflict.value,false)
  await model.logout();assert.equal(model.model.value,null);assert.equal(model.modelDraft.value,null);assert.equal(model.modelKey.value,'')
  modelValue.role='primary';modelValue.web_search={enabled:true,code:'enabled',editable:true,max_calls:1,guard:{backend_epoch:'e',fingerprint:'web-old'}}
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method==='taki/model/settings')return structuredClone(modelValue)
    if(method==='taki/model/web-search/save')return new Promise(resolve=>{receipt=()=>resolve({...structuredClone(modelValue),web_search:{...modelValue.web_search,enabled:value.enabled,max_calls:value.max_calls,guard:{backend_epoch:'e',fingerprint:'web-new'}}})})
    throw Error('unexpected web RPC '+method)
  }
  await model.refreshModel();model.webEdit.value.enabled=false;model.webEdit.value.dirty=true
  const webSaving=model.saveWeb();model.webEdit.value.max_calls=2;receipt();await webSaving
  assert.equal(model.webEdit.value.dirty,true);assert.equal(model.webEdit.value.max_calls,2)
  const webRecovery=sessionState();webRecovery.restoreEdits(model.captureEdits());assert.equal(webRecovery.webEdit.value.max_calls,2)
  await model.refreshModel();assert.equal(model.webEdit.value.conflict,true)
  model.selectModelRole('proactive');assert.equal(model.modelRole.value,'primary')
  const dedicated=sessionState(),dedicatedCalls=[]
  globalThis.consoleStateFixture.send=async(method,value)=>{
    dedicatedCalls.push(method)
    if(method==='taki/groups/list')return {policy:{groups:{alpha:{label:'合成测试群'}}},sections:{groups:{data:[{group_id:'alpha',policy:{label:'合成测试群'}}]}}}
    if(method==='taki/model/proactive/limits/settings')return {group_id:'alpha',currency:'USD',approved:false,capability_approved:false,guard:{backend_epoch:'e',fingerprint:'limits-old',model_fingerprint:'fixture'},limits:{enabled:false,max_calls_per_hour:24,max_replies_per_hour:2,max_cost_micro_per_hour:500000,cooldown_seconds:600}}
    if(method==='taki/model/proactive/limits/save')return new Promise(resolve=>{receipt=()=>resolve({group_id:value.group_id,currency:'USD',approved:false,capability_approved:false,guard:{backend_epoch:'e',fingerprint:'limits-new',model_fingerprint:'fixture'},limits:value.limits})})
    if(method==='taki/model/proactive/settings')return {...structuredClone(modelValue),role:'proactive'}
    if(method==='taki/model/proactive/save')return {...structuredClone(modelValue),role:'proactive',profile:{...value.profile,config_version:'proactive-new'}}
    if(method==='taki/model/proactive/probe')return {...structuredClone(modelValue),role:'proactive',profile:{...modelValue.profile,config_version:'proactive-new'},capability:{state:'intent'}}
    throw Error('unexpected proactive RPC '+method)
  }
  dedicated.selectModelRole('proactive');await dedicated.refreshModel()
  dedicated.modelDraft.value.model='cheap-fixture';dedicated.modelDirty.value=true
  const dedicatedRecovery=dedicated.captureEdits(),restoredDedicated=sessionState();restoredDedicated.restoreEdits(dedicatedRecovery)
  assert.equal(restoredDedicated.modelRole.value,'proactive');assert.equal(restoredDedicated.modelDraft.value.model,'cheap-fixture')
  await dedicated.saveModel();await dedicated.probeModel()
  assert.equal(dedicatedCalls.includes('taki/model/proactive/save'),true)
  assert.equal(dedicatedCalls.includes('taki/model/proactive/probe'),true)
  assert.equal(dedicatedCalls.some(m=>m==='taki/model/save'||m==='taki/model/probe'),false)
  await dedicated.refreshProactiveLimits('alpha');dedicated.proactiveEdit.value.limits.max_calls_per_hour=30;dedicated.proactiveEdit.value.limits.max_cost_micro_per_day=2000000;dedicated.proactiveEdit.value.limits.max_evaluations_per_hour=30;dedicated.proactiveEdit.value.dirty=true
  const savingLimits=dedicated.saveProactiveLimits();dedicated.proactiveEdit.value.limits.max_replies_per_hour=6;receipt();await savingLimits
  assert.equal(dedicated.proactiveLimits.value.limits.max_calls_per_hour,30)
  assert.equal(dedicated.proactiveLimits.value.limits.max_cost_micro_per_day,2000000)
  assert.equal(dedicated.proactiveLimits.value.limits.max_evaluations_per_hour,30)
  assert.equal(dedicated.proactiveEdit.value.limits.max_replies_per_hour,6);assert.equal(dedicated.proactiveEdit.value.dirty,true)
  const quotaRecovery=sessionState();quotaRecovery.restoreEdits(dedicated.captureEdits())
  assert.equal(quotaRecovery.modelRole.value,'proactive');assert.equal(quotaRecovery.proactiveEdit.value.limits.max_cost_micro_per_day,2000000);assert.equal(quotaRecovery.proactiveEdit.value.limits.max_evaluations_per_hour,30);
  assert.equal(quotaRecovery.proactiveEdit.value.group_id,'alpha');assert.equal(quotaRecovery.proactiveEdit.value.limits.max_replies_per_hour,6)
  await dedicated.refreshProactiveLimits('alpha');assert.equal(dedicated.proactiveEdit.value.conflict,true)
  assert.equal(dedicated.proactiveEdit.value.limits.max_replies_per_hour,6)
  const entry=fs.readFileSync(require.resolve('../console/index.js'),'utf8')
  const parser=entry.slice(entry.indexOf('function takeRecovery(){'),entry.indexOf('function clearStoredRecovery'))
  const readRecovery=value=>new Function('sessionStorage','storageKey','let recoveryReadError=false;'+parser+';return takeRecovery();')({getItem:()=>JSON.stringify(value)},'fixture')
  const actualRecovery=readRecovery(dedicated.captureEdits())
  assert.equal(actualRecovery.modelRole,'proactive');assert.equal(actualRecovery.proactive.group_id,'alpha')
  assert.equal(readRecovery({...actualRecovery,modelRole:'untrusted-role'}),null)
  await quotaRecovery.logout();assert.equal(quotaRecovery.proactiveEdit.value,null)
  await dedicated.refreshProactiveLimits('alpha',true)
  dedicated.modelDraft.value.reasoning_effort='high';dedicated.modelDirty.value=true
  await dedicated.saveModel()
  assert.equal(dedicated.proactiveEdit.value.dirty,false)
  assert.equal(dedicated.proactiveEdit.value.conflict,false,'a clean limit editor must reload after saving the model')
  assert.equal(dedicated.proactiveLimits.value.group_id,'alpha')


  let epoch='gateway-before',attempted=[],trustedAttempts=[],finishJob,finishTrusted
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method==='taki/overview')return {settings:structuredClone(settings),guard:{gateway_epoch:epoch,revision:0}}
    if(method==='taki/groups/list')return {policy:{groups:{},revision:0}}
    if(method==='taki/model/group'||method==='taki/ops/notice-target')return {sections:{}}
    if(method==='taki/ops/jobs/start'){attempted.push(value.operation_id);return new Promise(resolve=>{finishJob=resolve})}
    if(method==='taki/ops/trusted/start'){trustedAttempts.push(value.operation_id);return new Promise(resolve=>{finishTrusted=resolve})}
    if(method==='taki/ops/jobs/list')return {items:[]}
    if(method==='taki/logout')return true
    throw Error('unexpected recovery RPC '+method)
  }
  const before=sessionState();before.logged.value=true;await before.load(before.overview,'overview');await before.load(before.groups,'groups/list')
  before.draft.value.privateEnabled=false;before.dirty.value=true;before.selectGroup('alpha');before.groupDraft.value.label='unsaved';before.groupDirty.value=true
  before.modelDraft.value={provider:'fixture',model:'unsaved'};before.modelGuard.value={backend_epoch:'old'};before.modelDirty.value=true;before.modelKey.value='secret-must-not-be-retained'
  before.trusted.value={plan:{plan_id:'fixture-plan',action:'restart',instance_id:'fixture',target_sha:'fixture'}}
  const uncertain=before.startJob('fixture',{}),uncertainTrusted=before.trustedRequest('restart',before.trusted.value.plan)
  before.suspend();finishJob({id:'fixture-id'});finishTrusted({state:'fixture'});await Promise.all([uncertain,uncertainTrusted])
  const recovery=before.captureEdits();assert.equal(JSON.stringify(recovery).includes('secret-must-not-be-retained'),false)
  const after=sessionState();after.restoreEdits(recovery);assert.equal(after.modelKey.value,'');assert.equal(after.draft.value.privateEnabled,false)
  assert.equal(after.groupDraft.value.label,'unsaved');assert.equal(after.groupRecoveryBlocked.value,true)
  epoch='gateway-after';await after.load(after.overview,'overview');assert.equal(after.groupRecoveryBlocked.value,true);assert.equal(after.conflict.value,true)
  const retry=after.startJob('fixture',{});assert.equal(attempted[0],attempted[1]);finishJob({id:'fixture-id'});await retry
  const retryTrusted=after.trustedRequest('restart',{plan_id:'fixture-plan',action:'restart',instance_id:'fixture',target_sha:'fixture'})
  assert.equal(trustedAttempts[0],trustedAttempts[1]);finishTrusted({state:'fixture'});await retryTrusted
  await after.logout();const cleared=after.captureEdits();assert.equal(cleared.global,null);assert.equal(cleared.group,null);assert.equal(cleared.model,null)
  const missing=sessionState();await missing.load(missing.groups,'groups/list');missing.selectGroup('alpha');missing.groupDirty.value=true;missing.suspend()
  const restored=sessionState();restored.restoreEdits(missing.captureEdits());await restored.load(restored.overview,'overview');assert.equal(restored.groupRecoveryBlocked.value,true)
  for(const original of [null,'gateway-before']){
    let current=restored;const snapshot=current.captureEdits();snapshot.group.epoch=original;current=sessionState();current.restoreEdits(snapshot)
    for(let reconnect=0;reconnect<2;reconnect++){
      await current.load(current.overview,'overview');current.suspend();const next=sessionState();next.restoreEdits(current.captureEdits());await next.load(next.overview,'overview')
      assert.equal(next.groupRecoveryBlocked.value,true,'repeated reconnects must not replace the draft original gateway identity')
      assert.equal(next.captureEdits().group.epoch,original,'the original gateway must stay unchanged until the draft is discarded')
      await next.saveGroup();assert.match(next.pageMessages.value.groups,/网关状态尚未确认或已变化/);current=next
    }
  }
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method==='taki/groups/list')return {policy:{groups:{},revision:0}}
    if(method==='taki/groups/update')return {revision:1}
    if(method==='taki/model/group'||method==='taki/ops/notice-target')throw Error('fixture_backend_unavailable')
    throw Error('unexpected status RPC '+method)
  }
  const status=sessionState();await status.load(status.groups,'groups/list');status.selectGroup('alpha');status.groupDraft.value.label='fixture';status.groupDirty.value=true
  await status.saveGroup();assert.equal(status.pageMessages.value.groups,'群策略已保存。发送前会再次核对未公开资料权限。')
  assert.match(status.readMessage.value,/读取失败/);assert.equal(status.stale.value,true)
  let chatServer={hermes_enabled:false,followup_enabled:true,followup_window_seconds:180,coalesce_seconds:1.5,excluded_users:[]},chatRevision=0,chatRelease;
  const chatAttempts=[];
  globalThis.consoleStateFixture.send=async(method,value)=>{
    if(method==='taki/chat/group/settings')return {group_id:value,guard:{backend_epoch:'fixture',revision:chatRevision},settings:structuredClone(chatServer),hermes_available:true,recent_users:[{user_id:'u1',display_name:'同名'}],tasks:{active_tasks:0,waiting_tasks:0,partial_tasks:0,completed_tasks:0,window_seconds:900}};
    if(method==='taki/chat/group/settings/save'){chatAttempts.push(value);return new Promise(resolve=>{chatRelease=()=>{chatServer=structuredClone(value.settings);chatRevision++;resolve({});};});}
    if(method==='taki/logout')return true;
    if(method==='taki/model/group'||method==='taki/ops/notice-target'||method.startsWith('taki/chat/group/'))return {};
    throw Error('unexpected conversation RPC '+method);
  };
  const conversation=sessionState();conversation.groupId.value='alpha';await conversation.refreshChatSettings();
  assert.equal(conversation.chatEdit.value.settings.hermes_enabled,false);
  conversation.chatEdit.value.settings.hermes_enabled=true;
  conversation.addExcludedUser('u1','同名');conversation.addExcludedUser('u1','重复');
  assert.equal(conversation.chatEdit.value.settings.excluded_users.length,1);
  conversation.selectGroup('beta');assert.equal(conversation.groupId.value,'alpha','dirty conversation settings hold their group');
  const chatSaving=conversation.saveChatSettings();conversation.chatEdit.value.settings.followup_window_seconds=240;chatRelease();await chatSaving;
  assert.equal(conversation.chatEdit.value.dirty,true,'edits made while saving survive readback');
  assert.equal(conversation.chatSettings.value.settings.followup_window_seconds,180);
  assert.equal(chatAttempts[0].settings.hermes_enabled,true);
  assert.equal(conversation.chatSettings.value.settings.hermes_enabled,true);
  assert.equal(conversation.chatEdit.value.settings.followup_window_seconds,240);
  conversation.suspend();const chatRecovery=conversation.captureEdits(),chatRestored=sessionState();chatRestored.restoreEdits(chatRecovery);
  assert.equal(chatRestored.groupId.value,'alpha');assert.equal(chatRestored.chatEdit.value.settings.followup_window_seconds,240);
  chatRevision++;await chatRestored.refreshChatSettings();assert.equal(chatRestored.chatEdit.value.conflict,true);
  assert.equal(chatRestored.chatEdit.value.settings.followup_window_seconds,240,'refresh never replaces a draft');
  await chatRestored.refreshChatSettings('alpha',true);chatRestored.removeExcludedUser('u1');
  chatRestored.chatEdit.value.settings.hermes_enabled=false;
  const removal=chatRestored.saveChatSettings();chatRelease();await removal;
  assert.equal(chatRestored.chatEdit.value.dirty,false);assert.deepEqual(chatRestored.chatSettings.value.settings.excluded_users,[]);
  assert.equal(chatRestored.chatSettings.value.settings.hermes_enabled,false);
  assert.equal(chatRestored.pageMessages.value.groups,'交流设置已保存并确认生效。');
  await chatRestored.logout();assert.equal(chatRestored.captureEdits().chat,null);
  const costsSource=fs.readFileSync(require.resolve('../console/costs.js'),'utf8')
    .replace(/^import .*?;\r?\n/gm,'')+'\nconst {h}=globalThis.consoleStateFixture;const stamp=String;'
  const costsModule='data:text/javascript;base64,'+Buffer.from(costsSource).toString('base64')
  const {requestConclusion,chatEventsView,chatOutcomeLabel}=await import(costsModule)
  await groupConversationViewProbe(sessionState(),costsModule)
  const chatEvents=[
    {kind:'transport',data:{attempt_id:'lookup',stage:'complete',name:'none'}},
    {kind:'transport',data:{attempt_id:'final',stage:'wait_headers',name:'disconnected',elapsed_ms:16925,wait_headers_ms:14703}},
  ]
  const attempts=[
    {attempt_id:'final',started_at:12,state:'settled',model:'fixture',config_version:17},
    {attempt_id:'lookup',started_at:10,state:'settled',model:'fixture',config_version:16},
    {attempt_id:'unused',started_at:null,state:'released',model:'fixture'},
  ]
  assert.equal(requestConclusion({model_attempts:attempts,chat_events:chatEvents}),
    '第 2 次模型尝试 · 等待响应头 · 连接断开 · 总耗时 16925 ms · 等待响应头 14703 ms')
  assert.equal(requestConclusion({model_attempts:[attempts[2]],chat_events:chatEvents}),
    '模型传输 · 等待响应头 · 连接断开 · 总耗时 16925 ms · 等待响应头 14703 ms')
  assert.equal(requestConclusion({model_attempts:[attempts[0]],
    chat_events:[{kind:'transport',data:{...chatEvents[1].data,http_version:'HTTP/2'}}]}),
    '第 1 次模型尝试 · HTTP/2 · 等待响应头 · 连接断开 · 总耗时 16925 ms · 等待响应头 14703 ms')
  for(const [outcome,label] of Object.entries({
    proactive_skip:'本轮跳过接话',proactive_defer:'暂缓接话，等更多上下文',
    proactive_generation_skipped:'生成阶段撤回回复',proactive_context_gap:'当前前文不完整，已跳过',
    observation_replaced:'群聊有新进展，旧候选已取消',generation_permission_denied:'初判后生成许可未获通过',
    chat_service_cost_limit:'本群小时费用额度不足',platform_reply_failed:'QQ 平台返回发送失败',
  })){
    assert.equal(chatOutcomeLabel(outcome),label)
    assert.equal(requestConclusion({chat_outcome:outcome}),label)
  }
  assert.equal(chatOutcomeLabel('unrecognized_status'),undefined)
  assert.match(requestConclusion({delivery_state:'uncertain',chat_outcome:'observation_replaced',
    chat_events:chatEvents,model_attempts:attempts}),/平台回执未齐/)
  const viewsSource=fs.readFileSync(require.resolve('../console/views.js'),'utf8').replace(/^import .*?;\r?\n/gm,'')
    +'\nconst {h}=globalThis.consoleStateFixture;const {chatOutcomeLabel,requestConclusion,executionView}=await import('+JSON.stringify(costsModule)+');'
  const {requestsView}=await import('data:text/javascript;base64,'+Buffer.from(viewsSource).toString('base64'))
  const closed={request_id:'fixture-closed',delivery_state:'closed_unsent',delivery_reason:'completed_without_output',
    chat_outcome:'generation_permission_denied',business_outcome:'failed'}
  const historical={...closed,request_id:'fixture-historical',chat_outcome:null}
  const testState={requests:{value:{sections:{requests:{data:{items:[closed,historical]}}}}},
    detail:{value:{sections:{request:{data:closed}}}},groups:{value:null}}
  function statePills(node){
    if(!node||typeof node!=='object')return []
    if(node.props?.class?.includes?.('state-pill'))return [node.children]
    return Array.isArray(node.children)?node.children.flatMap(statePills):[]
  }
  assert.deepEqual(statePills(requestsView(testState,()=>{},{},()=>{},()=>{},()=>{},()=>{},closed.request_id,true)),
    ['初判后生成许可未获通过','已完成，无输出','初判后生成许可未获通过'])
  const noHits={business_outcome:'unavailable',delivery_state:'complete',
    chat_events:[{kind:'evidence',data:{action:'story_search',status:'no_results'}}]}
  assert.match(requestConclusion({...noHits,business_outcome:'ok',spans:[{kind:'upload',outcome:'error',duration_ms:15748},{kind:'send',outcome:'ok'}]}),/图片上传失败 1 次，最近一次耗时 15.7 秒/)
  assert.equal(requestConclusion(noHits),'资料阶段 · 检索无结果')
  assert.equal(requestConclusion({...noHits,business_outcome:'ok'}),'交付阶段 · 平台已确认各部分发送')
  for(const [status,label] of Object.entries({
    partial:'只有相关或部分日程',no_results:'未找到所问日程',not_available:'日程暂不可用',
  })){
    const calendar=[{kind:'evidence',data:{action:'catalog_info',status}}]
    assert.equal(requestConclusion({...noHits,chat_events:calendar}),'资料阶段 · '+label)
    assert.ok(JSON.stringify(chatEventsView(calendar)).includes('活动日程 · '+label))
  }

  const premise=[{kind:'evidence',data:{action:'story_premise',status:'provided'}}]
  assert.ok(JSON.stringify(chatEventsView(premise)).includes('按给定关系推导 · 前提来自群友'))

  personaRequestDetails(chatEventsView)

  const provider=[{kind:'provider_chat',data:{stage:'decision',model:'fixture-model',
    persona_reason:'revision_mismatch',context:{observed:3,images:1}}}]
  const providerView=JSON.stringify(chatEventsView(provider))
  for(const label of ['实际模型请求','只判断是否接话','fixture-model','群观察 3 条','图片 1 张']) {
    assert.ok(providerView.includes(label))
  }

  const originalDocument=globalThis.document
  let download
  try{
    globalThis.document={createElement:()=>({click(){download=this.href}})}
    globalThis.consoleStateFixture.send=async(method,id)=>{
      assert.equal(method,'taki/ops/export');assert.equal(id,'fixture-request')
      return {data:{request:{sections:{request:{data:{group_id:'fixture-private-group',
        model_attempts:attempts,chat_events:[{kind:'transport',data:{...chatEvents[1].data,provider_request_id:'req_fixture_private'}}]}}}}}}
    }
    await state.exportDiagnostic('fixture-request','requests',{title:'fixture',sample:'fixture',expected:'fixture'})
    const output=await (await fetch(download)).json()
    assert.deepEqual(output.evidence.model_attempts.map(a=>a.config_version),[17,16,null])
    assert.equal(output.evidence.events[0].attempt,1)
    assert.doesNotMatch(JSON.stringify(output),/fixture-private-group|req_fixture_private|attempt_id/)
  }finally{globalThis.document=originalDocument}
  console.log(JSON.stringify({passed:true,chatRegressionDiagnostics:true,chatSettingsReadback:true,chatSettingsSaveRace:true,chatSettingsRecovery:true,chatSettingsConflict:true,chatSettingsGroupIsolation:true,proactiveQuotaSaveRace:true,proactiveQuotaRecovery:true,proactiveQuotaConflict:true,proactiveRoleRouting:true,proactiveDraftRecovery:true,saveDraftRace:true,groupSaveDraftRace:true,groupSwitchDuringSave:true,invalidatedSave:true,recoveredDrafts:true,secretCleared:true,groupEpochBlocked:true,operationIdReused:true,logoutCleared:true,actionAndReadStatusSeparated:true}))
}
main().catch(error=>{console.error(error);process.exitCode=1}).finally(()=>{delete globalThis.consoleStateFixture})
