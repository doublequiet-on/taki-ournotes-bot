'use strict'
function readSheet(){
  // The approved DOM uses HTML strings. Encode untrusted game labels once at entry.
  const chars={'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}
  const encode=v=>typeof v==='string'?v.replace(/[&<>"']/g,m=>chars[m])
    :Array.isArray(v)?v.map(encode)
    :v&&typeof v==='object'?Object.fromEntries(Object.entries(v).map(([k,s])=>[k,encode(s)])):v
  return encode(window.__TAKI__)
}
function renderLabels(root,locale){
  if(!['ja','en'].includes(locale))return
  document.documentElement.lang=locale
  const index=locale==='ja'?0:1
  const labels={
    "即将开放":["開催予定","Upcoming gacha"],
    "日服":["日本版","JP"],"抽":["回","draws"],"港澳台服":["香港・マカオ・台湾版","HK/TW/MO"],
    "韩服":["韓国版","KR"],"英服":["英語版","EN"],
    "活动":["イベント","Events"],"活动候选":["イベント候補","Matches"],"历史活动":["過去のイベント","Past events"],
    "卡池":["ガチャ","Gacha"],"当前卡池":["開催中のガチャ","Open gacha"],"最近卡池":["最近のガチャ","Recent gacha"],
    "卡池候选":["ガチャ候補","Matches"],"历史卡池":["過去のガチャ","Past gacha"],"最近结束":["終了直後","Recently ended"],
    "进行中":["開催中","Active"],"开放中":["開催中","Open"],"已结束":["終了","Ended"],"未开始":["開始前","Upcoming"],"结算中":["集計中","Tallying"],
    "活动开始":["開始","Starts"],"活动结束":["終了","Event ends"],"开始":["開始","Starts"],"结束":["終了","Ends"],
    "时间未知":["日時未定","Unknown"],"暂无图像":["画像なし","No image"],"未知":["不明","?"],
    "当期精选":["ピックアップ","Featured"],"累计 PT":["累計 PT","Total PT"],"徽章兑换":["バッジ交換","Badges"],
    "成员卡":["メンバー","Members"],"留影卡":["スナップ","Snaps"],"活动加成":["イベントボーナス","Event bonuses"],
    "活动奖励":["イベント報酬","Event rewards"],"挑战演出":["チャレンジライブ","Challenge LIVE"],"演出试炼":["ライブ試練","LIVE trials"],
    "挑战曲":["チャレンジ曲","Challenge songs"],"试炼曲":["試練曲","Trial songs"],"关联曲":["関連楽曲","Related songs"],
    "关联卡池":["関連ガチャ","Related gacha"],"关联活动":["関連イベント","Related events"],"徽章、战力":["バッジ・総合力","Badges, power"],"PT、战力":["PT・総合力","PT, power"],
    "红色":["赤","Red"],"蓝色":["青","Blue"],"绿色":["緑","Green"],"黄色":["黄","Yellow"],"紫色":["紫","Purple"],
    "星钻招募":["スターガチャ","Star gacha"],"票券招募":["チケットガチャ","Ticket gacha"],"通行证招募":["パスガチャ","Pass gacha"],
    "广告招募":["広告ガチャ","Ad gacha"],"限定":["限定","Limited"],"UP 卡":["ピックアップ","Featured"],"全池构成":["ラインナップ","Lineup"],
    "每张":["各","Each"],"十连第 10 抽":["10連の10回目","10th slot"],"及以上":["以上","or above"],
    "兑换":["交換","Exchange"],"单价":["単価","Cost"],"限换":["上限","Limit"],"招募点数":["ガチャポイント","Gacha points"],
    "招募点数兑换":["ガチャポイント交換","Point exchange"],"SP 贴纸":["SPシール","SP seals"],"SP 贴纸交换所":["SPシール交換所","SP shop"],
    "用券截止":["利用期限","Use by"],"活动券截止":["利用期限","Use by"],"用券":["利用","Use"],"销售":["販売","Sale"],
    "点":["pt","pt"],"枚":["枚","seals"],"不限":["無制限","∞"],"不限次":["無制限","∞"],
    "卡牌":["カード","Cards"],"道具":["アイテム","Items"],"装饰贴纸":["ステッカー","Sticker"],"每日":["毎日","Daily"],"每周":["毎週","Weekly"],"每月":["毎月","Monthly"],
  }
  const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT)
  while(walk.nextNode()){
    const node=walk.currentNode, text=node.textContent.trim()
    if(!text||node.parentElement.closest('.eventname,.song strong,.pool-name strong,.recruit h1,article h2,figcaption,.event-layout h3,.summary h1'))continue
    let value=Object.hasOwn(labels,text)?labels[text][index]:text
    if(node.parentElement.matches('.query-missing')){
      value=value.replace(/^未找到卡池 ID/,index?'Gacha IDs not found':'見つからないガチャ ID')
      if(index)value=value.replaceAll('、',', ')
    }
    if(node.parentElement.matches('.gh-zone,.gl-srv')){
      value=value.replace(/^(日服|港澳台服|韩服|英服)(?= UTC)/,name=>labels[name][index])
    }
    if(node.parentElement.closest('.obtain'))value=value.replace(/礼包$/,index?' pack':'パック')
    if(node.parentElement.closest('.campaign .ticket-badge')&&/^\d+ 张$/.test(text))value=text.replace(" 张",index?" tickets":"枚")
    if(node.parentElement.closest('.access-count'))value=value.replace(/^每周 /,index?'Weekly ':'毎週 ').replace(/^每日 /,index?'Daily ':'毎日 ').replace(/(\d+) 次，每次 (\d+) 抽$/,index?'$1 × $2 draws':'$1回 × $2連')
    const suffix={"期":["件"," events"],"池":["件"," pools"],"档":["段階",""],"张":["枚",""],"次":["回","×"],"抽":["回"," draws"]}
    value=value.replace(/^(\d+)\s*([期池档张次抽])$/,(_,n,k)=>n+suffix[k][index])
      .replace(/^截止 /,index?'Until ':'期限 ').replace(/^每种 /,index?'Each ':'各 ')
      .replace(/^其他 /,index?'Other ':'その他 ').replace(/ 成员卡$/,index?' members':' メンバー')
      .replace(/ 留影卡$/,index?' snaps':' スナップ').replace(/^第 (\d+) 期演出试炼$/,index?'LIVE trials #$1':'ライブ試練 #$1')
      .replace(/^(\d+) 券 (\d+) 抽$/,(_,n,k)=>index?n+(n==='1'?' ticket':' tickets')+' → '+k:n+'枚 '+k+'回')
      .replace(/^(\d+) 枚$/,index?'$1 seals':'$1枚')
      .replace(/^限换 (\d+) 次$/,index?'$1×':'$1回').replace(/^各 (\d+) 次$/,index?'$1× each':'各$1回')
    if(value!==text)node.textContent=node.textContent.replace(text,()=>value)
  }
}
