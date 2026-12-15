import { ref, send, toRaw } from './runtime.js';
export function sessionState() {
  const modelFailure=error=>({model_approval_rebind_unconfirmed:'模型设置已保存，但部分能力或群服务批准未确认；请核对能力状态和管理记录。',chat_capability_unverified:'当前模型尚无匹配的联网搜索验收记录。',chat_capability_configuration:'联网搜索批准文件需要核对。',model_config_permissions:'配置目录不可安全写入，请修复后端目录权限和可写路径。',model_config_conflict:'服务器配置已变化，请核对最新值后再保存。',primary_budget_configuration:'请输入非负美元金额，最多六位小数。',model_admin_busy:'另一个模型管理操作正在执行，请稍后重试。',model_not_configured:'请先保存模型配置。',chat_service_profile_mismatch:'主动参与模型版本已变化，请先重新核对本群批准。',chat_service_currency_mismatch:'服务预算币种与当前模型不一致，请核对批准。',chat_service_configuration:'限额配置需要核对；启用时请求、回复和费用上限都须为正数。',proactive_limits_unsupported:'每小时请求和回复上限均不能超过120。'})[String(error?.message||error)]||String(error?.message||error);
  const logged=ref(false), busy=ref(false), message=ref(''), pageMessages=ref({}), readMessage=ref(''), stale=ref(false), dirty=ref(false), conflict=ref(false);
  const overview=ref(null), requests=ref(null), detail=ref(null), sources=ref(null), metrics=ref(null), groups=ref(null), notices=ref(null), draft=ref(null), guard=ref(null);
  const groupId=ref(''),groupDraft=ref(null),groupRevision=ref(null),groupDirty=ref(false),groupConflict=ref(false);
  const jobs=ref(null),jobDetail=ref(null),audit=ref(null),host=ref(null),noticeTarget=ref(null),controls=ref(null),pendingJobs=new Map(),pendingControls=new Map();
  const model=ref(null),modelDraft=ref(null),modelGuard=ref(null),modelKey=ref(''),modelDirty=ref(false),modelConflict=ref(false),groupUsage=ref(null),trusted=ref(null);
  const library=ref(null),libraryKind=ref('knowledge'),libraryText=ref(''),libraryPreview=ref(null),libraryConfirmed=ref(false);
  const webEdit=ref(null),pendingWeb=new Map();
  const modelRole=ref('primary'),budgetModel=ref(null),budgetEdit=ref(null),proactiveLimits=ref(null),proactiveEdit=ref(null),proactiveReadError=ref(''),proactiveMessage=ref(''),pendingProactive=new Map();
  const chat=ref(null),chatGroup=ref(null),memory=ref(null),memoryIds=ref('');
  const chatSettings=ref(null),chatEdit=ref(null),chatUserId=ref(''),chatUserLabel=ref(''),chatReadError=ref(''),pendingChat=new Map();
  const groupRecoveryBlocked=ref(false);
  const pendingProbes=new Map(),pendingTrusted=new Map();
  let generation=0,reauthNotice='',groupEpochBeforeDisconnect;
  const sequences=new Map();
  const failed=new Set();
  function showMessage(page,text){pageMessages.value[page]=text;}
  function clearProtected(keepEdits=false) {
    const hadDraft=dirty.value||groupDirty.value||modelDirty.value||budgetEdit.value?.dirty||proactiveEdit.value?.dirty||webEdit.value?.dirty||chatEdit.value?.dirty,hadModelKey=!!modelKey.value;
    if(keepEdits&&groupDirty.value&&groupEpochBeforeDisconnect===undefined)groupEpochBeforeDisconnect=guard.value?.gateway_epoch||null;
    generation++;logged.value=false;failed.clear();sequences.clear();stale.value=false;readMessage.value='';pageMessages.value={};
    for(const value of [overview,requests,detail,sources,metrics,groups,notices,jobs,jobDetail,audit,host,noticeTarget,controls,model,budgetModel,groupUsage,trusted,chat,chatGroup,memory,library,libraryPreview,proactiveLimits,chatSettings])value.value=null;
    if(!keepEdits||!dirty.value){draft.value=null;guard.value=null;dirty.value=false;conflict.value=false;}
    if(!keepEdits||!groupDirty.value){groupId.value='';groupDraft.value=null;groupRevision.value=null;groupDirty.value=false;groupConflict.value=false;groupRecoveryBlocked.value=false;groupEpochBeforeDisconnect=undefined;}
    if(!keepEdits||!budgetEdit.value?.dirty)budgetEdit.value=null;
    if(!keepEdits||!webEdit.value?.dirty)webEdit.value=null;
    if(!keepEdits||!proactiveEdit.value?.dirty)proactiveEdit.value=null;
    else if(!groupId.value)groupId.value=proactiveEdit.value.group_id;
    proactiveReadError.value='';proactiveMessage.value='';
    if(!keepEdits||!chatEdit.value?.dirty)chatEdit.value=null;
    else groupId.value=chatEdit.value.group_id;
    chatUserId.value='';chatUserLabel.value='';chatReadError.value='';
    if(!keepEdits||!modelDirty.value){modelDraft.value=null;modelGuard.value=null;modelDirty.value=false;modelConflict.value=false;}
    modelKey.value='';memoryIds.value='';libraryText.value='';libraryConfirmed.value=false;
    if(!keepEdits){pendingWeb.clear();pendingProactive.clear();pendingChat.clear();pendingProbes.clear();pendingTrusted.clear();pendingJobs.clear();pendingControls.clear();reauthNotice='';}
    return {hadDraft,hadModelKey};
  }
  function unauthorized(error) {
    if(error!=='unauthorized'&&error?.message!=='unauthorized')return false;
    suspend();return true;
  }
  function suspend() {
    const {hadDraft,hadModelKey}=clearProtected(true);
    if(hadModelKey)reauthNotice='设置草稿已保留；未提交的密钥已清除，请重新输入。';
    else if(hadDraft&&!reauthNotice)reauthNotice='未保存的设置草稿已保留，请核对后继续。';
    message.value='管理会话已过期，请重新登录。'+reauthNotice;
  }
  function captureEdits() {
    // RPC payloads are JSON values; serialization also unwraps nested Vue proxies.
    const copy=value=>value===undefined?null:JSON.parse(JSON.stringify(value));
    return {schema:1,modelRole:modelRole.value,notice:modelKey.value?'设置草稿已保留；未提交的密钥已清除，请重新输入。':reauthNotice,
      web:webEdit.value?.dirty?copy(webEdit.value):null,webOperations:copy([...pendingWeb]),
      budget:budgetEdit.value?.dirty?copy(budgetEdit.value):null,
      proactive:proactiveEdit.value?.dirty?copy(proactiveEdit.value):null,proactiveOperations:copy([...pendingProactive]),
      chat:chatEdit.value?.dirty?copy(chatEdit.value):null,chatOperations:copy([...pendingChat]),
      global:dirty.value?{draft:copy(draft.value),guard:copy(guard.value),conflict:conflict.value}:null,
      group:groupDirty.value?{id:groupId.value,draft:copy(groupDraft.value),revision:groupRevision.value,epoch:groupEpochBeforeDisconnect===undefined?(guard.value?.gateway_epoch||null):groupEpochBeforeDisconnect}:null,
      model:modelDirty.value?{role:modelRole.value,draft:copy(modelDraft.value),guard:copy(modelGuard.value),conflict:modelConflict.value}:null,
      jobs:copy([...pendingJobs]),controls:copy([...pendingControls]),probes:copy([...pendingProbes]),trusted:copy([...pendingTrusted])};
  }
  function policyDraft(policy) {
    const draft=structuredClone(toRaw(policy)||{label:'',queries:'inherit',notifications:'inherit',natural_query:'inherit'});
    draft.haneoka_unpublished=draft.haneoka_unpublished===true;
    return draft;
  }
  function restoreEdits(snapshot) {
    if(!snapshot||snapshot.schema!==1)return;
    reauthNotice=snapshot.notice||'';
    if(['primary','fallback','proactive'].includes(snapshot.modelRole))modelRole.value=snapshot.modelRole;
    if(snapshot.web)webEdit.value=snapshot.web;
    if(snapshot.budget)budgetEdit.value=snapshot.budget;
    if(snapshot.proactive){proactiveEdit.value=snapshot.proactive;groupId.value=snapshot.proactive.group_id;}
    if(snapshot.chat){chatEdit.value=snapshot.chat;groupId.value=snapshot.chat.group_id;}
    if(snapshot.global){draft.value=snapshot.global.draft;guard.value=snapshot.global.guard;dirty.value=true;conflict.value=!!snapshot.global.conflict;}
    if(snapshot.group){groupId.value=snapshot.group.id;groupDraft.value=policyDraft(snapshot.group.draft);groupRevision.value=snapshot.group.revision;groupDirty.value=true;
      groupEpochBeforeDisconnect=snapshot.group.epoch;groupRecoveryBlocked.value=true;}
    if(snapshot.model){modelRole.value=['fallback','proactive'].includes(snapshot.model.role)?snapshot.model.role:'primary';modelDraft.value=snapshot.model.draft;modelGuard.value=snapshot.model.guard;modelDirty.value=true;modelConflict.value=!!snapshot.model.conflict;}
    for(const [map,entries] of [[pendingWeb,snapshot.webOperations],[pendingProactive,snapshot.proactiveOperations],[pendingChat,snapshot.chatOperations],[pendingJobs,snapshot.jobs],[pendingControls,snapshot.controls],[pendingProbes,snapshot.probes],[pendingTrusted,snapshot.trusted]])
      if(Array.isArray(entries))for(const [key,value] of entries)map.set(key,value);
    if(reauthNotice)message.value='管理会话已过期，请重新登录。'+reauthNotice;
  }
  async function rpc(method,...args) {
    let timer;
    try { return await Promise.race([send('taki/'+method,...args),new Promise((_,reject) => { timer=setTimeout(() => reject(Error('timeout')),2500); })]); }
    finally { clearTimeout(timer); }
  }
  async function load(target,method,...args) {
    const token=generation, seq=(sequences.get(target)||0)+1; sequences.set(target,seq);
    try {
      if(method==='groups/list'&&groupId.value)args=[{...args[0],selected:groupId.value}];
      const value=await rpc(method,...args);
      if(token!==generation || seq!==sequences.get(target))return;
      const backendMissing=method==='overview'&&value.backend?.sections?.backend?.availability==='unavailable';
      if(backendMissing&&target.value?.backend?.sections?.requests) {
        value.backend={...target.value.backend,sections:Object.fromEntries(Object.entries(target.value.backend.sections).map(([key,item])=>[key,{...item,stale:true,reason_code:'backend_unavailable'}]))};
      }
      target.value=value;
      if(backendMissing){failed.add(target);readMessage.value='后端暂不可用，保留最近请求数据和草稿；当前健康未就绪。';}else failed.delete(target);
      stale.value=failed.size>0;
      if(!stale.value&&/^(读取失败|后端暂不可用)/.test(readMessage.value))readMessage.value='连接已恢复，草稿未被覆盖。';
      if(method==='overview') {
        if(groupDirty.value&&groupEpochBeforeDisconnect!==undefined){groupRecoveryBlocked.value=!groupEpochBeforeDisconnect||groupEpochBeforeDisconnect!==value.guard?.gateway_epoch;if(groupRecoveryBlocked.value)groupConflict.value=true;}
        if(!groupRecoveryBlocked.value)groupEpochBeforeDisconnect=undefined;
        if(!dirty.value) { draft.value=structuredClone(value.settings); guard.value=value.guard; }
        else if(JSON.stringify(guard.value)!==JSON.stringify(value.guard))conflict.value=true;
      }
      if(method==='groups/list'&&groupId.value) {
        if(!groupDirty.value)selectGroup(groupId.value);
        else if(groupRevision.value!==value.policy?.revision)groupConflict.value=true;
      }
      if(target===model)acceptModel(value);
      if(target===budgetModel)acceptBudget(value.primary_budget);
    } catch (error) {
      if(token!==generation||seq!==sequences.get(target))return;
      if(unauthorized(error))return;
      failed.add(target); stale.value=true; readMessage.value='读取失败，保留上次数据和草稿。会话过期时请重新登录。';
      if(target===groups&&target.value)target.value.policyStale=true;
      if(target.value?.sections)for(const item of Object.values(target.value.sections))item.stale=true;
    }
  }
  async function login(password,ownerPassword) {
    busy.value=true;
    try { await rpc('login',password,...(ownerPassword?[ownerPassword]:[])); logged.value=true; message.value=reauthNotice;reauthNotice=''; await load(overview,'overview'); }
    catch { message.value='登录失败，请检查密码并稍后重试。'; }
    finally { busy.value=false; }
  }
  async function logout() {
    try{await rpc('logout');message.value='';}catch{message.value='退出未确认；当前页面已清除。';}finally{clearProtected();}
  }
  async function save() {
    const token=generation, submitted=JSON.stringify(draft.value);
    busy.value=true;
    try { const result=await rpc('settings/update',JSON.parse(submitted),guard.value);
      if(token!==generation)return;
      dirty.value=JSON.stringify(draft.value)!==submitted; conflict.value=false;
      guard.value=result.guard; showMessage('settings',dirty.value?'已保存提交时的设置，后续编辑仍未保存。':'全局设置已保存。');
      await Promise.all([load(overview,'overview'),groups.value&&load(groups,'groups/list')]); }
    catch(error) {if(token!==generation||unauthorized(error))return;dirty.value=true;conflict.value=true;showMessage('settings',error==='invalid_settings'?'设置格式不正确，请检查群 OpenID；草稿已保留。':'保存未确认。草稿已保留，请核对服务器当前值。');await load(overview,'overview');}
    finally { busy.value=false; }
  }
  function selectGroup(id) {
    if(groupDirty.value){if(id!==groupId.value)showMessage('groups','请先保存或放弃当前群草稿。');return;}
    if(chatEdit.value?.dirty&&id!==chatEdit.value.group_id){showMessage('groups','请先保存或放弃当前群的交流设置。');return;}
    if(proactiveEdit.value?.dirty&&groupId.value===proactiveEdit.value.group_id&&id!==groupId.value){
      showMessage('groups','请先保存或放弃当前群的主动参与限额。');return;
    }
    const changed=id!==groupId.value;
    if(changed){
      sequences.set(proactiveLimits,(sequences.get(proactiveLimits)||0)+1);
      proactiveLimits.value=null;proactiveReadError.value='';proactiveMessage.value='';
      if(!proactiveEdit.value?.dirty)proactiveEdit.value=null;
    }
    const policies=groups.value?.policy?.groups;
    groupId.value=id;groupDraft.value=policyDraft(policies&&Object.hasOwn(policies,id)?policies[id]:null);
    groupRevision.value=groups.value?.policy?.revision;groupDirty.value=false;groupConflict.value=false;groupRecoveryBlocked.value=false;
    if(changed&&groups.value?.sections?.groups&&!groups.value.sections.groups.data?.some(row=>row.group_id===id))void load(groups,'groups/list');
    noticeTarget.value=null;if(changed){chatGroup.value=null;memory.value=null;memoryIds.value='';chatSettings.value=null;chatUserId.value='';chatUserLabel.value='';}
    groupUsage.value=null;
    if(/^[A-Za-z0-9_-]{1,128}$/.test(id))void load(noticeTarget,'ops/notice-target',id);
    if(/^[A-Za-z0-9_-]{1,128}$/.test(id)){void load(groupUsage,'model/group',id);void load(chatGroup,'chat/group/status',id);void load(memory,'chat/group/memory',id);void refreshChatSettings(id);}
  }
  async function refreshChatSettings(id=groupId.value,discard=false){
    if(!id)return;
    if(chatEdit.value?.dirty&&chatEdit.value.group_id!==id)return;
    const token=generation,seq=(sequences.get(chatSettings)||0)+1;sequences.set(chatSettings,seq);
    try{
      const value=await rpc('chat/group/settings',id);
      if(token!==generation||seq!==sequences.get(chatSettings)||groupId.value!==id)return;
      if(!value.settings||!value.guard)throw Error('交流设置暂不可用');
      chatSettings.value=value;chatReadError.value='';
      if(discard||!chatEdit.value?.dirty)chatEdit.value={group_id:id,settings:structuredClone(value.settings),guard:value.guard,dirty:false,conflict:false};
      else if(JSON.stringify(chatEdit.value.guard)!==JSON.stringify(value.guard))chatEdit.value.conflict=true;
    }catch(error){if(token!==generation||seq!==sequences.get(chatSettings)||unauthorized(error))return;chatReadError.value='交流设置未读取：'+String(error?.message||error);}
  }
  function addExcludedUser(userId=chatUserId.value,label=chatUserLabel.value){
    const edit=chatEdit.value;if(!edit)return;
    userId=userId.trim();label=label.trim();
    if(!/^[A-Za-z0-9_-]{1,256}$/.test(userId)||label.length>80){showMessage('groups','请输入平台用户 ID，备注最多 80 字。');return;}
    if(edit.settings.excluded_users.some(user=>user.user_id===userId)){showMessage('groups','这位用户已在名单中。');return;}
    if(edit.settings.excluded_users.length>=200){showMessage('groups','每群最多添加 200 位用户。');return;}
    edit.settings.excluded_users.push({user_id:userId,label});edit.dirty=true;chatUserId.value='';chatUserLabel.value='';
  }
  function removeExcludedUser(userId){
    const edit=chatEdit.value;if(!edit)return;
    edit.settings.excluded_users=edit.settings.excluded_users.filter(user=>user.user_id!==userId);edit.dirty=true;
  }
  const chatSignature=settings=>JSON.stringify([!!settings.hermes_enabled,settings.followup_enabled,settings.followup_window_seconds,settings.coalesce_seconds,settings.excluded_users.map(user=>[user.user_id,user.label]).sort((a,b)=>a[0].localeCompare(b[0]))]);
  async function saveChatSettings(){
    const draft=chatEdit.value;
    if(busy.value||!draft?.dirty||draft.conflict||chatReadError.value)return;
    const token=generation,edit=JSON.parse(JSON.stringify(draft));
    const key=JSON.stringify([edit.group_id,edit.guard,edit.settings]);
    if(!pendingChat.has(key))pendingChat.set(key,crypto.randomUUID().replaceAll('-',''));
    busy.value=true;
    try{
      await rpc('chat/group/settings/save',{group_id:edit.group_id,operation_id:pendingChat.get(key),guard:edit.guard,settings:edit.settings});
      if(token!==generation)return;
      const result=await rpc('chat/group/settings',edit.group_id);
      if(token!==generation)return;
      if(!result.settings||chatSignature(result.settings)!==chatSignature(edit.settings))throw Error('保存后的设置已变化，请核对当前值');
      pendingChat.delete(key);
      if(chatEdit.value?.group_id===edit.group_id){
        chatSettings.value=result;chatReadError.value='';
        chatEdit.value.dirty=chatSignature(chatEdit.value.settings)!==chatSignature(edit.settings);
        chatEdit.value.guard=result.guard;chatEdit.value.conflict=false;
      }
      showMessage('groups',chatEdit.value?.dirty?'交流设置已保存，后续编辑仍未保存。':'交流设置已保存并确认生效。');
    }catch(error){if(token!==generation||unauthorized(error))return;
      if(chatEdit.value?.group_id===edit.group_id)chatEdit.value.conflict=true;
      showMessage('groups','交流设置未确认，草稿已保留：'+String(error?.message||error));await refreshChatSettings(edit.group_id);
    }finally{busy.value=false;}
  }
  async function saveRegion(id,region,revision) {
    if(busy.value||groupId.value!==id||!groups.value?.region_editable||groups.value.policyStale)return;
    const token=generation;
    busy.value=true;
    try {
      await rpc('groups/region',{group_id:id,region,revision});
      if(token===generation&&groupId.value===id)showMessage('groups','已保存本群默认服。个人主服和查询权限保持不变。');
    }catch(error){
      if(token!==generation||unauthorized(error))return;
      if(groupId.value===id)showMessage('groups','群默认服保存未确认，请核对所有者权限和最新设置。');
    }finally{
      if(token===generation){await load(groups,'groups/list');busy.value=false;}
    }
  }
  async function saveGroup() {
    if(groupRecoveryBlocked.value){showMessage('groups','网关状态尚未确认或已变化，请核对群草稿后继续。');return;}
    const token=generation, id=groupId.value, submitted=JSON.stringify(groupDraft.value);
    busy.value=true;
    try {
      const result=await rpc('groups/update',{group_id:id,policy:JSON.parse(submitted),revision:groupRevision.value});
      if(token!==generation)return;
      if(groupId.value===id){
        groupRevision.value=result.revision;groupDirty.value=JSON.stringify(groupDraft.value)!==submitted;groupConflict.value=false;
      }
      showMessage('groups',groupDirty.value?'已保存提交时的群策略，后续编辑仍未保存。':'群策略已保存。发送前会再次核对未公开资料权限。');
      await load(groups,'groups/list');
    }catch(error){if(token!==generation||unauthorized(error))return;if(groupId.value===id){groupDirty.value=true;groupConflict.value=true;}
      showMessage('groups',['invalid_group_id','invalid_group_policy'].includes(error)?'群 OpenID 或策略格式不正确，备注最多80字；草稿已保留。':'群策略保存未确认或版本冲突。草稿已保留，请先核对服务器值。');await load(groups,'groups/list');}
    finally{busy.value=false;}
  }
  async function startJob(action,params={}) {
    const token=generation,key=JSON.stringify([action,params]);
    if(!pendingJobs.has(key))pendingJobs.set(key,crypto.randomUUID().replaceAll('-',''));
    busy.value=true;
    try{const job=await rpc('ops/jobs/start',{operation_id:pendingJobs.get(key),action,params});
      if(token!==generation)return;
      pendingJobs.delete(key);showMessage('sources','操作已受理：'+job.id.slice(0,8));await load(jobs,'ops/jobs/list');
    }catch(error){if(token!==generation||unauthorized(error))return;showMessage('sources','操作受理未确认，请查看任务记录；重试将复用同一操作标识。');}
    finally{busy.value=false;}
  }
  async function exportDiagnostic(id,page,fixture=null) {
    const token=generation;
    try{const value=await rpc('ops/export',...(id?[id]:[]));if(token!==generation)return;
      let output=value;
      if(fixture){
        const row=value.data?.request?.sections?.request?.data;
        if(!row)throw Error('request_unavailable');
        const facts=Object.fromEntries(Object.entries(row).filter(([key])=>['created_at','business_outcome','delivery_state',
          'delivery_reason','chat_outcome','observation','confirmed_parts','part_count','release_sha','protocol'].includes(key)));
        const attempts=row.model_attempts||[];
        const attemptNumbers=new Map(attempts.map((attempt,index)=>[attempt.attempt_id,index+1]));
        const events=(row.chat_events||[]).map(({kind,data})=>{
          const {attempt_id,provider_request_id,...rest}=data||{};
          return {kind,data:rest,attempt:attemptNumbers.get(attempt_id)};
        });
        output={schema:'taki-chat-regression-v1',fixture,
          export_observation:{at:value.generated_at,gateway_sha:value.gateway?.release_sha},
          evidence:{...facts,events,model_attempts:attempts.map(({provider,model,config_version,state,duration_ms,billing_incomplete,error_code},index)=>
            ({attempt:index+1,provider,model,config_version:config_version??null,state,duration_ms,billing_incomplete,error_code}))}};
      }
      const url=URL.createObjectURL(new Blob([JSON.stringify(output,null,2)],{type:'application/json'}));
      const a=document.createElement('a');a.href=url;a.download=fixture?'taki-chat-regression.json':'taki-diagnostic.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(error){if(token!==generation||unauthorized(error))return;showMessage(page,fixture?'用例导出失败，请检查请求记录是否仍可读取。':'诊断导出失败，请稍后重试。');}
  }
  async function controlRequest(action,groupIds=[],targetId=null) {
    const page=action==='local'?'groups':'operations';
    if(dirty.value||groupDirty.value){showMessage(page,'请先保存或还原当前草稿。');return;}
    const token=generation,key=JSON.stringify([action,groupIds,targetId]);busy.value=true;
    try{
      if(!pendingControls.has(key)){
        const snapshot=await rpc('ops/controls');if(token!==generation)return;controls.value=snapshot;
        const local=action==='local'||targetId&&snapshot.items.find(e=>e.id===targetId)?.control==='local';
        if(!snapshot.available||!snapshot.settings_persistent_matches_live||local&&!snapshot.groups_persistent_matches_live)throw Error('persistent_conflict');
        pendingControls.set(key,{operation_id:crypto.randomUUID().replaceAll('-',''),guard:snapshot.guard,group_revision:snapshot.group_revision,
          ...(targetId?{target_id:targetId}:{action,group_ids:groupIds})});
      }
      const result=await rpc(targetId?'ops/controls/restore':'ops/controls/start',pendingControls.get(key));if(token!==generation)return;
      if(result.state!=='intent')pendingControls.delete(key);
      showMessage(page,result.state==='applied'?(result.no_change?'当前设置无需变更。':'管理操作已生效。'):'操作结果需要核对：'+result.state);
      await Promise.all([load(controls,'ops/controls'),load(overview,'overview'),load(groups,'groups/list'),load(audit,'ops/audit')]);
    }catch(error){if(token!==generation||unauthorized(error))return;
      const reason=String(error?.message||error);
      if(/conflict|shape|parameters|not_restorable|capacity/.test(reason))pendingControls.delete(key);
      showMessage(page,/conflict/.test(reason)?'设置已变化，操作未覆盖新值。请核对当前设置后重试。':'管理操作结果未确认；重试将复用操作标识。');
      await load(controls,'ops/controls');
    }finally{busy.value=false;}
  }
  function acceptBudget(budget){
    if(budget&&!budgetEdit.value?.dirty)budgetEdit.value={daily:budget.daily_usd,guard:budget.guard,dirty:false};
  }
  function acceptModel(value){
    if(value.web_search){
      if(!webEdit.value?.dirty)webEdit.value={role:value.role||modelRole.value,enabled:value.web_search.enabled,max_calls:value.web_search.max_calls,guard:value.web_search.guard,dirty:false,conflict:false};
      else if(webEdit.value.role!==(value.role||modelRole.value)||JSON.stringify(webEdit.value.guard)!==JSON.stringify(value.web_search.guard))webEdit.value.conflict=true;
    }else if(!webEdit.value?.dirty)webEdit.value=null;
    if(['succeeded','failed'].includes(value.capability?.state))pendingProbes.delete((value.role||modelRole.value)+'/'+value.profile?.config_version);
    if(!modelDirty.value){modelDraft.value=structuredClone(toRaw(value.profile));modelGuard.value=value.guard;}
    else if(JSON.stringify(modelGuard.value)!==JSON.stringify(value.guard))modelConflict.value=true;
  }
  async function refreshModel(){
    await load(model,modelRole.value==='primary'?'model/settings':`model/${modelRole.value}/settings`);
  }
  function selectModelRole(role,page='model'){
    if(busy.value||modelDirty.value||webEdit.value?.dirty){showMessage(page,'请先保存或放弃当前模型和联网草稿，再切换模型配置。');return;}
    if(role==='proactive'&&!groups.value)void load(groups,'groups/list');
    modelRole.value=role;webEdit.value=null;model.value=null;modelDraft.value=null;modelGuard.value=null;modelKey.value='';void refreshModel();
  }
  async function saveWeb(){
    if(!webEdit.value?.dirty||webEdit.value.conflict||modelDirty.value)return;
    const token=generation,submitted=JSON.stringify(webEdit.value),edit=JSON.parse(submitted);
    const key=JSON.stringify([edit.role,edit.guard,edit.enabled,edit.max_calls]);
    if(!pendingWeb.has(key))pendingWeb.set(key,crypto.randomUUID().replaceAll('-',''));
    busy.value=true;
    try{
      const result=await rpc(edit.role==='primary'?'model/web-search/save':'model/proactive/web-search/save',
        {operation_id:pendingWeb.get(key),guard:edit.guard,enabled:edit.enabled,max_calls:edit.max_calls});
      if(token!==generation)return;pendingWeb.delete(key);
      if(modelRole.value===edit.role){
        model.value=result;
        if(webEdit.value?.role===edit.role){webEdit.value.dirty=webEdit.value.enabled!==edit.enabled||webEdit.value.max_calls!==edit.max_calls;webEdit.value.guard=result.web_search.guard;webEdit.value.conflict=false;}
        acceptModel(result);
      }
      showMessage('model','联网搜索设置已保存，后续请求即时生效。');
    }catch(error){if(token!==generation||unauthorized(error))return;
      if(webEdit.value)webEdit.value.conflict=true;showMessage('model','联网搜索设置未确认，草稿已保留：'+modelFailure(error));await refreshModel();
    }finally{busy.value=false;}
  }
  async function refreshProactiveLimits(id=proactiveEdit.value?.group_id||groupId.value,discard=false){
    if(!id||!/^[A-Za-z0-9_-]{1,128}$/.test(id))return;
    if(proactiveEdit.value?.dirty&&proactiveEdit.value.group_id!==id){showMessage('groups','请先保存或放弃当前群的主动参与限额。');return;}
    const token=generation,seq=(sequences.get(proactiveLimits)||0)+1;sequences.set(proactiveLimits,seq);
    try{
      const value=await rpc('model/proactive/limits/settings',id);if(token!==generation||seq!==sequences.get(proactiveLimits))return;
      if(value.group_id!==id||!value.limits||!value.guard)throw Error('限额设置暂不可用');
      proactiveLimits.value=value;proactiveReadError.value='';
      if(discard||!proactiveEdit.value?.dirty)proactiveEdit.value={group_id:id,limits:structuredClone(value.limits),guard:value.guard,dirty:false,conflict:false};
      else if(JSON.stringify(proactiveEdit.value.guard)!==JSON.stringify(value.guard))proactiveEdit.value.conflict=true;
    }catch(error){if(token!==generation||seq!==sequences.get(proactiveLimits)||unauthorized(error))return;proactiveReadError.value='主动参与限额未读取：'+modelFailure(error);}
  }
  async function saveProactiveLimits(){
    if(busy.value||!proactiveEdit.value?.dirty||proactiveEdit.value.conflict||proactiveReadError.value||modelDirty.value)return;
    const token=generation,submitted=JSON.stringify(proactiveEdit.value),edit=JSON.parse(submitted);
    const key=JSON.stringify([edit.group_id,edit.guard,edit.limits]);
    if(!pendingProactive.has(key))pendingProactive.set(key,crypto.randomUUID().replaceAll('-',''));
    sequences.set(proactiveLimits,(sequences.get(proactiveLimits)||0)+1);
    busy.value=true;proactiveMessage.value='';
    try{
      const result=await rpc('model/proactive/limits/save',{operation_id:pendingProactive.get(key),group_id:edit.group_id,guard:edit.guard,limits:edit.limits});
      if(token!==generation)return;pendingProactive.delete(key);
      if(proactiveEdit.value?.group_id===edit.group_id){
        proactiveLimits.value=result;
        proactiveEdit.value.dirty=JSON.stringify(proactiveEdit.value.limits)!==JSON.stringify(edit.limits);
        proactiveEdit.value.guard=result.guard;proactiveEdit.value.conflict=false;
      }
      proactiveMessage.value=proactiveEdit.value?.dirty?'提交时的限额已保存，后续编辑仍未保存。':
        result.approved&&result.capability_approved?'主动参与限额已保存。后续任务使用新限额。':'主动参与限额已保存，群服务或能力尚待批准，暂不自动发言。';
    }catch(error){if(token!==generation||unauthorized(error))return;
      if(proactiveEdit.value)proactiveEdit.value.conflict=true;proactiveMessage.value='主动参与限额未确认，草稿已保留：'+modelFailure(error);
      await refreshProactiveLimits(edit.group_id);
    }finally{busy.value=false;}
  }
  const refreshBudget=()=>load(budgetModel,'model/settings');
  async function saveBudget(){
    const edit=budgetEdit.value;
    if(busy.value||!edit?.dirty)return;
    if(!/^\d{1,6}(?:\.\d{1,6})?$/.test(edit.daily)){showMessage('costs','请输入非负美元金额，最多六位小数。');return;}
    const token=generation,daily=edit.daily;
    busy.value=true;
    try{
      const result=await rpc('model/budget/save',{operation_id:crypto.randomUUID().replaceAll('-',''),guard:edit.guard,daily_usd:daily});
      if(token!==generation)return;
      edit.dirty=edit.daily!==daily;
      edit.guard=result.primary_budget.guard;
      budgetModel.value=result;
      acceptBudget(result.primary_budget);
      showMessage('costs','每日主模型预算已保存，重启后仍有效。');
      await Promise.all([refreshBudget(),load(overview,'overview')]);
    }catch(error){
      if(token!==generation||unauthorized(error))return;
      showMessage('costs','预算保存未确认，草稿已保留：'+modelFailure(error));
      await refreshBudget();
    }finally{busy.value=false;}
  }
  async function saveModel(group=null,limits=null){
    const page=group?'groups':'model';
    if(group&&modelRole.value!=='primary'){showMessage(page,'群额度需要在主模型配置中保存。');return;}
    const token=generation,profile=JSON.stringify(group?model.value?.profile:modelDraft.value),key=modelKey.value;
    if(group&&modelDirty.value){showMessage(page,'请先保存或放弃模型设置草稿。');return;}
    busy.value=true;
    try{
      let groups=structuredClone(toRaw(model.value?.groups)||{});
      if(group){if(limits===null)delete groups[group];else groups={...groups,[group]:limits};}
      const result=await rpc(modelRole.value==='primary'?'model/save':`model/${modelRole.value}/save`,{operation_id:crypto.randomUUID().replaceAll('-',''),guard:group?model.value.guard:modelGuard.value,
        profile:JSON.parse(profile),groups,api_key:group?'':key,api_url:JSON.parse(profile).wire_profile==='openai-responses-v1'?'https://api.openai.com/v1/responses':model.value.endpoints[JSON.parse(profile).provider]});
      if(token!==generation)return;
      if(!group)modelDirty.value=JSON.stringify(modelDraft.value)!==profile;
      modelConflict.value=false;model.value=result;modelGuard.value=result.guard;acceptModel(result);showMessage(page,'AI 设置已按新版本保存。');
      if(modelRole.value==='proactive'&&proactiveEdit.value)await refreshProactiveLimits(proactiveEdit.value.group_id);
      if(group)await load(groupUsage,'model/group',group);
    }catch(error){if(token!==generation||unauthorized(error))return;modelConflict.value=true;
      showMessage(page,'AI 设置未确认，请核对服务器值：'+modelFailure(error));await refreshModel();
    }finally{modelKey.value='';busy.value=false;}
  }
  async function probeModel(){
    const token=generation,version=model.value?.profile?.config_version,probeKey=modelRole.value+'/'+version;
    if(modelDirty.value||!version||modelRole.value==='fallback')return;
    if(!pendingProbes.has(probeKey))pendingProbes.set(probeKey,{operation_id:crypto.randomUUID().replaceAll('-',''),guard:model.value.guard,confirm:'billable_capability_probe'});
    busy.value=true;
    try{const value=await rpc(modelRole.value==='proactive'?'model/proactive/probe':'model/probe',pendingProbes.get(probeKey));if(token!==generation)return;
      model.value=value;acceptModel(value);showMessage('model','能力测试已受理；用量与结果将单独记录。');
    }catch(error){if(token!==generation||unauthorized(error))return;showMessage('model','能力测试结果未确认，请刷新记录；不会自动重复调用。');}
    finally{busy.value=false;}
  }
  async function trustedRequest(action,plan=null){
    const token=generation;busy.value=true;
    try{
      let result;
      if(!plan)result=await rpc('ops/trusted/prepare',action);
      else{
        if(!pendingTrusted.has(plan.plan_id))pendingTrusted.set(plan.plan_id,{operation_id:crypto.randomUUID().replaceAll('-',''),plan,
          confirmation:`${plan.action}:${plan.instance_id}:${plan.target_sha}`});
        result=await rpc('ops/trusted/start',pendingTrusted.get(plan.plan_id));
      }
      if(token!==generation)return;trusted.value=result;showMessage('operations',plan?'已提交；以控制器回读的运行版本和健康结果为准。':'待执行版本已核定，请核对后确认。');
    }catch(error){if(token!==generation||unauthorized(error))return;showMessage('operations','控制器状态需要核对：'+String(error?.message||error));await load(trusted,'ops/trusted');}
    finally{busy.value=false;}
  }
  async function updateMemory(action){
    if(!memory.value||busy.value||!guard.value?.gateway_epoch)return;
    const id=groupId.value,token=generation;
    const mutation={action,expected_revision:memory.value.revision};
    if(action==='delete')mutation.message_ids=memoryIds.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
    busy.value=true;
    try{
      await rpc('chat/memory/update',{group_id:id,epoch:guard.value.gateway_epoch,mutation});
      if(token!==generation)return;
      showMessage('groups','群记忆删除已确认，关联摘要及在途回答已失效。');
      if(groupId.value===id)memoryIds.value='';
    }catch(error){if(token!==generation||unauthorized(error))return;showMessage('groups','删除未确认或记忆版本已变化，请刷新核对后再操作；不会自动重试。');}
    finally{busy.value=false;if(token===generation&&groupId.value===id)await load(memory,'chat/group/memory',id);}
  }
  async function refreshLibrary(offset=0){
    const previous=JSON.stringify(library.value?.guard),kind=libraryKind.value;
    await load(library,'library/status',{kind,offset});
    if(kind===libraryKind.value&&offset>0&&previous&&previous!==JSON.stringify(library.value?.guard)){showMessage('sources','资料版本已变化，已回到第一页。');await load(library,'library/status',{kind,offset:0});}
  }
  function selectLibrary(kind){if(busy.value)return;libraryKind.value=kind;library.value=null;libraryPreview.value=null;libraryText.value='';libraryConfirmed.value=false;void refreshLibrary();}
  async function libraryAction(action,extra={}){
    if(busy.value||!guard.value?.gateway_epoch)return;
    const token=generation,kind=libraryKind.value,text=libraryText.value;busy.value=true;
    try{
      let payload=extra;
      if(action==='preview')payload={kind,content:libraryText.value};
      if(action==='publish')payload={preview_id:libraryPreview.value?.preview_id,confirm_reviewed:libraryConfirmed.value};
      if(action==='withdraw')payload={kind,id:extra.id,reason:extra.reason,guard:library.value?.guard,confirm_withdraw:true};
      const result=await rpc('library/'+action,{epoch:guard.value.gateway_epoch,payload});
      if(token!==generation||kind!==libraryKind.value)return;
      if(['preview','compare'].includes(action)&&text!==libraryText.value){showMessage('sources','内容已变化，请重新生成预览。');return;}
      if(['preview','compare'].includes(action)){libraryPreview.value=result;libraryConfirmed.value=false;showMessage('sources','差异预览已生成，请核对内容、来源及人工确认记录。');}
      else{libraryPreview.value=null;libraryConfirmed.value=false;showMessage('sources','资料操作已确认，当前状态已刷新。');await refreshLibrary();}
    }catch(error){if(token!==generation||unauthorized(error))return;libraryPreview.value=null;libraryConfirmed.value=false;showMessage('sources','资料操作未确认：'+String(error?.message||error)+'。请刷新核对后重新预览，不会自动重试。');}
    finally{busy.value=false;}
  }
  return {proactiveReadError,proactiveMessage,chatSettings,chatEdit,chatUserId,chatUserLabel,chatReadError,refreshChatSettings,saveChatSettings,addExcludedUser,removeExcludedUser,webEdit,saveWeb,proactiveLimits,proactiveEdit,refreshProactiveLimits,saveProactiveLimits,library,libraryKind,libraryText,libraryPreview,libraryConfirmed,refreshLibrary,selectLibrary,libraryAction,budgetModel,budgetEdit,refreshBudget,saveBudget,modelRole,refreshModel,selectModelRole,chat,chatGroup,memory,memoryIds,updateMemory,model,modelDraft,modelGuard,modelKey,modelDirty,modelConflict,groupUsage,trusted,saveModel,probeModel,trustedRequest,
    jobs,jobDetail,audit,host,noticeTarget,controls,startControl:(action,ids)=>controlRequest(action,ids),restoreControl:id=>controlRequest('restore',[],id),startJob,exportDiagnostic,logged,busy,message,pageMessages,showMessage,readMessage,stale,dirty,conflict,overview,requests,detail,sources,metrics,groups,notices,draft,guard,rpc,load,login,logout,save,
    groupId,groupDraft,groupRevision,groupDirty,groupConflict,groupRecoveryBlocked,selectGroup,saveGroup,saveRegion,suspend,captureEdits,restoreEdits,invalidate(){generation++;}};
}
