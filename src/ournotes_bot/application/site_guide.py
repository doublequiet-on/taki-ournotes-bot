# L3: Reviewed Haneoka menu paths. Public navigation only, no network or account access.
"""Section summaries, specific destinations and adjacent choices share one menu."""
from __future__ import annotations

from itertools import zip_longest
import re

# Verified in both zh-CN menus on 2026-12-16. A leading slash denotes a shared
# page. Relative destinations need an explicitly selected server.
_MENU = {
    '活动': {
        '日历': 'calendar/',
        '活动': 'events/',
        '活动追踪': 'events/tracker/',
        '激奏舞台': 'arena/',
        '招募': 'gacha/',
        '交换所': 'exchange/',
        '登录奖励': 'login-campaigns/',
        '游戏公告': 'announcements/',
    },
    '图鉴': {
        '乐曲': 'songs/',
        '角色': 'characters/',
        '成员': 'member-cards/',
        '留影': 'support-cards/',
        '技能': 'skills/',
        '道具': 'items/',
        '乐队道具': 'band-items/',
        '商店': 'shop/',
        '通行证': 'passes/',
        '表情': 'stamps/',
        '贴纸': 'stickers/',
        '漫画': 'comics/',
        '背景': 'backgrounds/',
        '聊天装扮': 'chat-customizations/',
    },
    '数据': {
        '歌曲排行榜': 'song-rankings/',
        '谱面预览': 'chart-previews/',
        '乐曲分析': 'song-meta/',
        '礼包与充值比较': 'shop/?compare=1',
        '任务': 'missions/',
        'T.G.W CARD': 'tgw-card/',
        '演出奖励': 'live-rewards/',
        '录音室练习': 'studio/',
        '玩家等级': 'player-ranks/',
        '角色羁绊等级': 'friendship-ranks/',
        '乐队评分': 'band-rating/',
        '最高分评级': 'high-score-rating/',
    },
    '故事': {
        '台词检索': 'stories/search/',
        '活动故事': 'stories/event/',
        '乐队故事': 'stories/band/',
        '羁绊故事': 'stories/link/',
        '生日故事': 'stories/birthday/',
        '主页故事': 'stories/home/',
        '演出后故事': 'stories/afterlive/',
        '教程故事': 'stories/tutorial/',
    },
    '工具': {
        'Live2D': 'live2d/',
        'Spine': 'spine/',
        '资源': 'assets/',
        '帮助': 'help/',
        '配队工具': '/team-builder/',
        '乐曲进度': '/song-progress/',
        '招募记录': '/gacha-history/',
        '开支预算': 'spending-budget/',
        '表情制作': '/stamp-maker/',
        '故事制作器': '/story-editor/create/',
        '谱面编辑器': '/chart-editor/create/',
    },
    '游戏': {
        'Sonolus': '/sonolus/',
        '乐曲封面华容道': '/song-puzzle/',
        '猜歌': '/song-guess/',
        '听歌识曲': '/music-quiz/',
        '猜角色': '/character-guess/',
    },
    '社区': {
        '推荐': '/community/feeds/',
        '最新': '/community/latest/',
        '标签': '/community/tags/',
        '我的': '/community/mine/',
        '关注': '/community/following/',
        '收藏': '/community/bookmarks/',
        '通知': '/community/notifications/',
        '我的评论': '/community/activity/',
        '歌单': '/community/playlists/',
        '社区故事': '/community/stories/',
        '社区谱面': '/community/charts/',
        '板块': '/community/forums/',
        '综合讨论': '/community/forums/general/',
        '闲聊': '/community/forums/off-topic/',
        '扭蛋': '/community/forums/gacha/',
        '表情贴图': '/community/forums/stamp/',
        '谱面': '/community/forums/chart/',
        '剧情': '/community/forums/story/',
        '意见反馈': '/community/forums/feedback/',
        '错误报告': '/community/forums/bug-report/',
        '功能建议': '/community/forums/new-feature-request/',
        '求助': '/community/forums/help/',
        '配队': '/community/forums/team-building/',
        '攻略': '/community/forums/guides/',
        '站务公告': '/community/forums/admin-announcements/',
    },
}


# The short card is always available locally. Only send it for an overview;
# a specific question gets just its destinations and the closest alternatives.
_HIGHLIGHTS = {
    '活动': ('日历', '活动追踪', '招募'),
    '图鉴': ('角色', '成员', '留影', '乐曲'),
    '数据': ('谱面预览', '乐曲分析'),
    '故事': ('台词检索', '乐队故事', '羁绊故事'),
    '工具': ('配队工具', '乐曲进度', '招募记录', '表情制作', '谱面编辑器', '故事制作器'),
    '游戏': ('猜歌', '猜角色', '听歌识曲', '乐曲封面华容道'),
    '社区': ('歌单', '社区故事', '社区谱面', '板块'),
}
_OVERVIEW = '；'.join(section + '有' + '、'.join(items) for section, items in _HIGHLIGHTS.items())

_SITE_NAME = (r'haneoka(?:\.org)?|羽丘(?:站|[网網]站?|小站)|[网網][站頁页]|'
              r'(?:我[们們]?|咱[们們]?|你[们們]|本|[这這][个個]?)(?:家|的)?(?:小站|站[点點]?)')
_SITE = re.compile(_SITE_NAME + r'|羽丘(?:上|社区|社區|在哪|哪[里裡儿兒看]|要怎|怎么|怎麼|的?(?:日服|[国國][际際]服)|.{0,24}(?:工具|[谱譜]面|小[游遊][戏戲]|入口))', re.I)
_NOT_SITE = re.compile(
    r'女子[学學]|高中|教室|课桌|課桌|(?:公司|学校|別家|隔壁|其他游戏|自己搭|个人|别[人家]|他[们們]|其他|别|其它)的?[网網]站|'
    r'(?:群[里裡内]|上次|昨天|昨晚).{0,12}(?:提|说|發|发)的?|'
    r'已[经經]解[决決]|我会了|不用了|旧版|旧界面|打不[开開]|登不[上去]|[崩挂]了')
_TOUR = re.compile(
    r'(?:有|提供|支持|能用)(?:些?什[么麼]|哪些|哪[几幾][个個]|[何啥]).{0,6}'
    r'(?:功能|工具|[栏欄]目|板[块塊]|用途|用[处處]|服[务務]|[页頁]面|好[处處]|好玩|好用|亮点|玩法|可[以用])'
    r'|(?:能|可以)(?:拿[来來]|用[来來])?(?:做|[干幹]|玩|查|整|弄)(?:些|点)?(?:什[么麼]|啥|嘛)'
    r'|(?:功能|[栏欄]目|工具)(?:一[览覽]|介[绍紹]|清[单單]|大全|有哪[些几幾])|(?:全站|所有|全部)的?(?:功能|菜单|入口|[栏欄]目)'
    r'|[干幹](?:什[么麼]|嘛)的|怎么逛|有[啥何]用|有[哪什啥].{0,6}(?:能[做玩]|玩的)|[带帶]我逛|逛一?逛'
    r'|有些?(?:啥|什[么麼])[啊呀呢吗嗎]?[?。!，,]?$|(?:第一次|新[手人]|刚[来入]).{0,12}(?:看什么|[从去]哪|[怎咋][么樣样][用玩逛]|推荐|有啥)')
_INTRO = re.compile(r'介[绍紹]|[讲講说說聊]一?[下讲講说說聊]|[给給]新[人手]|[带帶]我|安利|科普|[导導][览覽]|[简簡]介')
_REQUEST = re.compile(r'入口|哪里|哪[裡兒儿]|在哪|怎[么麼]|如何|[页頁]面|去哪翻|哪[里裡兒儿]?[进進看能]|想刷|[栏欄]目|菜[单單]|'
                      r'藏哪|想[查找看翻搜做整试写玩用]|[搜查]一句|能不能|[试試]打|新建|[预預][览覽]|功能|[导導]出|png|[链連][接結]|[?？]|[吗嗎]$|'
                      r'能[看搜查做玩记記]|找不到|求[个下]|[发给]个|[给給]我|去[哪那]|上哪|啥|哪能|从哪|指[个條条]路|[截查]下|'
                      r'想自己|说说|介绍|可[以否]|有没有|支[持援]|教我|帮我找', re.I)
_FOLLOWUP = re.compile(r'入口|[前后後]者|另一[个個项項]|反[过過][来來]|[页頁]面|[栏欄]|[链連][接結]|自己[做写編编创]|'
                       r'别人[做写编创发]|他们[做写发]|大伙|玩家[做写发]|原创|整一个|有现成|那.*[?？]|回[复覆]?我|我[说說]的是|同人|[图圖][鉴鑑]|[哪怎][里裡么麼]|在哪|呢|想[看做写]|[换換](?:成|到|[国國][际際]服|日服)|同一[页頁]|在那里|零条|临时档案|自己抽|[讲說说]说|展开|那我|[导導]入|存档')
_REFERENCE = re.compile(r'入口|[前后後]者|那[个個]|[页頁]面|[链連][接結]|[图圖][鉴鑑]|同一[栏欄页頁]|[导導]入|存档|[试試]打|怎么[试試]|零条|[选選答][错錯].{0,12}[图圖]|[图圖].{0,8}[变變]大')
_MAKING = re.compile(r'自己.{0,5}[做写寫編编创发整]|(?:别人|其他人|玩家|大伙|他们).{0,5}[做写编创发]|同人|原创|整一个|有现成')
# These requests identify an ON site tool even when the user leaves off the
# site's name. A bare game term such as "卡池" or "全连" is insufficient.
_TOOL_REQUEST = re.compile(r'想(?:自己)?(?:[做写編编]谱|[写做]同人故事)|[谱譜]面[编編][辑輯]器|故事制作器|台[词詞][检檢]索|'
                           r'乐曲进度|招募记录|抽卡记录|开支预算|表情制作|封面华容道|听歌识曲|社区[故谱]|'
                           r'站[务務]公告|社[区區].{0,12}(?:评论|收藏|板块|公告|通知)|活[动動](?:追踪|日[历曆])|往期卡池|'
                           r'手动.{0,5}(?:通关|成绩)|存档.{0,8}(?:导入|成绩)|[写做]的故事.{0,10}工程|'
                           r'(?:比较|对比).{0,6}(?:礼包|充值)|抽卡[历歷]史|'
                           r'(?:[查搜检]|哪里[能可]).{0,6}台[词詞]|(?:live2d|spine|sonolus).{0,8}(?:模型|入口|场景|社区)', re.I)
_NEGATIVE = re.compile(r'(?:不用|不想|别(?![人的])|不要|不必|无需)(?:再|听|看|说|讲|提|给我|推荐|介绍|聊聊|聊)*([^，,。!?;]{1,20})')
_BROWSE = re.compile(r'全部|所有|完整|列全|列出|一[览覽]|清[单單]|逐[个個项項]')

# Nearby options are especially useful for distinguishing game records,
# personal tools and player creations. Match a new subject before inheriting one.
_ADMIN_POST = (r'(?:站[长長务務]|[网網]站管理|站方|管理[员員组組]|[网網]站(?=公告|[维維][护護])|社[区區](?=公告)).{0,15}(?:公告|通知|通告)|'
               r'(?:公告|通知|通告).{0,10}(?:站[长長务務]|站方)')
_GAME_POST = r'(?:[游遊][戏戲]|日服|[国國][际際]服|停服|更新).{0,12}(?:公告|通告|[维維][护護]通知)|[游遊][戏戲]停[机機]'
_CHOICES = (
    (_ADMIN_POST, ('站务公告',)),
    (_GAME_POST, ('游戏公告',)),
    (r'回[复覆]?我|回我帖子|未[读讀]|[没沒][读讀]的|提醒我', ('通知',)),
    (r'我.{0,8}(?:[发發]的|[写寫]的|留的)[评評][论論]', ('我的评论',)),
    (r'(?:最新|新[发發]|[刚剛][发發]|[刚剛][贴貼]).{0,6}(?:帖子?|[动動][态態])', ('最新',)),
    (r'[话話][题題]|按主[题題]|[标標][签籤]', ('标签', '板块')),
    (r'登[录錄入](?:[奖獎][励勵]|送的|[赠贈]送|送什[么麼])', ('登录奖励',)),
    (r'[兑兌][换換]所|[攒攢].{0,6}去[换換]', ('交换所',)),
    (r'台[词詞]|原[话話句]|搜一句|[对對]白', ('台词检索',)),
    (r'故事|同人[对對][话話]|[剧劇]情|小[剧劇][场場]|[剧劇]本|演出[后後]|演出[结結]束[后後]',
     ('台词检索', '故事制作器', '社区故事', '乐队故事', '活动故事', '羁绊故事', '生日故事', '主页故事', '演出后故事', '教程故事')),
    (r'[谱譜]面|[原官自]谱|[自官]制谱|[现現]成的?[谱譜]|[别別]人.{0,6}[谱譜]|玩家.{0,6}[谱譜]|[写寫做制製扒看](?:一[张張份个個面])?[谱譜]|[发發]的[谱譜]', ('谱面预览', '谱面编辑器', '社区谱面')),
    (r'表情|[贴貼][图圖]|stamp', ('表情', '表情制作', '表情贴图')),
    (r'[华華]容道|封面|滑[块塊]|小[游遊][戏戲]|拼[图圖]|猜歌|猜[歌曲]名|猜角色|[听聽](?:歌[识識]曲|.{0,6}(?:秒|片段|猜))', tuple(_MENU['游戏'])),
    (r'卡池|生日池|限定池|招募|抽[卡过過]|[转轉]蛋|抽到[什啥]|抽[过過的].{0,5}卡|抽卡[历歷]史|抽的.{0,8}(?:up|稀有度)', ('招募', '招募记录')),
    (r'[图圖][鉴鑑]|角色.{0,3}[档檔]案|留影|成[员員]卡|漫画', ('角色', '成员', '留影', '技能', '漫画')),
    (r'效率表|每分[钟鐘]分[数數]|(?:每局|每小[时時])活[动動]\s*pt|(?:歌|[乐樂]曲|[谱譜]面|表格).{0,18}平均分|'
     r'平均分(?:的?表(?![现現情达達])|.{0,16}(?:[几幾]首|[乐樂]曲|哪[张張]表))', ('乐曲分析',)),
    (r'榜[单單]|排行榜|[乐樂歌]曲.{0,5}(?:[数數][据據]|分析|比[较較])|歌[单單]', ('歌曲排行榜', '乐曲分析', '歌单')),
    (r'演出[奖獎][励勵]|玩家等[级級]|羁绊等[级級]|[乐樂][队隊][评評]分|最高分[评評][级級]',
     ('演出奖励', '玩家等级', '角色羁绊等级', '乐队评分', '最高分评级')),
    (r'成[绩績]|打歌[记記][录錄]|[记記]通[关關]次数|歌曲进度|best\s*20|(?:fc|ap|全连).{0,8}(?:进度|统计|记录|哪里看|在哪看)', ('乐曲进度',)),
    (r'日[历曆]|活[动動](?:追[踪蹤]|列表|[时時][间間]|日程)|[过過]往活[动動]|往期活[动動]', ('日历', '活动', '活动追踪')),
    (r'配[队隊]|[组組][队隊]器?|team[ -]?builder', ('配队工具',)),
    (r'礼包|充值|[预預]算|花[费費]|氪金', ('开支预算', '礼包与充值比较')),
    (r'报错|[报報].{0,3}bug|反[馈饋]|提建[议議]', ('意见反馈', '错误报告', '功能建议')),
)
_CHOICES = tuple((re.compile(pattern, re.I), names) for pattern, names in _CHOICES)
_LOCATION = {name: (section, path) for section, rows in _MENU.items() for name, path in rows.items()}
_NAVIGATION = re.compile(r'入口|[页頁]面|菜[单單]|[栏欄]目|地址|直达|[链連]接|[网網]址|在哪|去[哪那]|'
                         r'哪[里裡儿兒](?:[能可]以?)?[看找查进進]|从哪|上哪|怎么[进進]')
_AMBIGUOUS = {'我的', '最新', '推荐', '配队', '剧情', '谱面', '攻略', '闲聊', '角色', '成员', '活动', '帮助', '游戏', '标签'}
_NOTE = {
    '游戏公告': '（随区服切换。入口不能证明停服或维护时间）', '站务公告': '（站方给大家的公开消息。两服简中共用，也可从「主页 → 站务公告」进入）',
    '通知': '（本人登录后可点「筛选 → 未读」。不代表每条回复都会提醒）', '我的评论': '（本人登录后看自己发过的评论）',
    '表情制作': '（可「导出PNG」或「发布到社区」）', '社区故事': '（看玩家创作）',
    '社区谱面': '（看玩家自制谱）', '谱面编辑器': '（自己做谱）',
    '台词检索': '（「筛选」可选分类、说话人、文本）', '故事制作器': '（我的项目 → 新建项目 → 工程模板。想从头写选「空白视觉小说」）',
    '招募': '（搜池名关键词，如 Happy Birthday。往期用「筛选 → 状态 → 已结束」，也可按分类和发布日期筛选。生日池用池名搜索）',
    '招募记录': '（自己的抽卡历史。先核对顶部游戏账号或临时档案，再检查搜索和筛选。空白不能证明没抽过）',
    '乐曲进度': '（看成绩。核对顶部游戏账号，点「导入」→「从已存档导入」。无原始存档先检查账号页）',
    '猜歌': '（看局部封面四选一，选错会露出更多封面，可以接着猜）', '听歌识曲': '（听 2、5、15 或 30 秒片段。可选择、联想输入或直接输入）',
    '乐曲分析': '（按玩法和难度看表格。「平均分」用来横向比较乐曲，和「每分钟分数」分列，不能保证个人单局得分）',
    '乐曲封面华容道': '（滑块拼图）',
}


def overview(text):
    """A concise, directly displayable answer for a mixed turn."""
    if not _SITE.search(text) or _NOT_SITE.search(text):
        return ''
    # An invitation can name the site after the verb, or start with the site
    # and add an example. A specific control alone is not a request for a tour.
    examples = re.search(r'比如|例如|[举舉]例|像是?|之[类類]|等等|整体|大概|功能|[简簡]介|[栏欄]目|板[块塊]', text)
    if not (_TOUR.search(text) or _INTRO.search(text) and (examples or not _topics(text))):
        return ''
    if re.search(r'(?:别|不[要用]|无需|不想听)(?:再|给我)?介[绍紹]', text):
        return ''
    if _BROWSE.search(text) and not _NEGATIVE.search(text):
        return 'Haneoka 的主要栏目：\n' + '\n'.join(section + '：' + '、'.join(rows) for section, rows in _MENU.items())
    if _NEGATIVE.search(text):
        omitted = ' '.join(_NEGATIVE.findall(text))
        groups = []
        for section, names in _HIGHLIGHTS.items():
            selected = [name for name in names if name not in omitted and name[:2] not in omitted]
            if selected and section not in omitted:
                groups.append(section + '有' + '、'.join(selected))
        return 'Haneoka ' + '；'.join(groups) + '。'
    return 'Haneoka ' + _OVERVIEW + '。'


def _topics(text):
    folded = text.casefold()
    exact = [name for name in _LOCATION if name.casefold() in folded
             and (name not in _AMBIGUOUS or '社区' in text or '板块' in text)]
    families = [names for pattern, names in _CHOICES if pattern.search(text)]
    # The word 通知 alone can refer to an inbox or a public site announcement.
    if ('通知' in exact and (('站务公告',) in families or ('游戏公告',) in families)
            and not re.search(r'我的|个人|私信|[给給]我(?![们們])|未[读讀]|回[复覆]我|[点點][赞讚]', text)):
        exact.remove('通知')
    if (('游戏公告',) not in families and ('站务公告',) not in families
            and re.search(r'[维維][护護](?:公告|通知)', text)):
        families.append(('游戏公告', '站务公告'))
    # One result for each subject before adjacent alternatives; a large
    # story menu must not crowd out the second part of a question.
    if (re.search(r'猜(?:歌|曲名)|[听聽]歌[识識]曲', text)
            and not re.search(r'小[游遊][戏戲]|[华華]容道|猜角色|拼[图圖]|滑[块塊]|还有|[别別]的', text)):
        families = [('猜歌', '听歌识曲') if names == tuple(_MENU['游戏']) else names for names in families]
    nearby = [name for column in zip_longest(*families) for name in column if name]
    return list(dict.fromkeys(exact + nearby))


def _region(text, previous):
    for phrase in (text, previous):
        jp = re.search(r'日服|\bjp\b', phrase, re.I)
        intl = re.search(r'[国國][际際]服|[台臺]服|\bintl\b', phrase, re.I)
        if jp or intl:
            return '' if jp and intl else ('jp/' if jp else 'intl/')
    return ''


def _page(name, region):
    section, path = _LOCATION[name]
    if name == '站务公告':
        section += ' → 板块 → 公告'
    elif name in ('通知', '我的评论'):
        section += ' → 我的'
    label = section + ' → ' + name + _NOTE.get(name, '')
    if path.startswith('/'):
        return label + ' https://haneoka.org/zh-CN' + path
    if region:
        return label + ' https://haneoka.org/' + region + 'zh-CN/' + path
    return label


def _previous_pages(previous, delivered):
    if _SITE.search(previous) or _TOOL_REQUEST.search(previous):
        return _topics(previous)
    # Use only names of tools in an acknowledged reply to a short question.
    # Never forward reply text or take a URL, fact or server from it.
    if _FOLLOWUP.search(previous) or _MAKING.search(previous):
        return [name for name in ('招募记录', '乐曲进度', '故事制作器', '谱面编辑器', '表情制作')
                if name in delivered]
    return []


def menu_hint(text, previous='', *, team=False, delivered=''):
    if _NOT_SITE.search(text):
        return ''
    summary = overview(text)
    # A full menu name plus a navigation request identifies a public page on
    # its own, including when someone else asked for the site tour.
    destinations = [name for name in _LOCATION if len(name) >= 4 and name in text
                    and name not in _AMBIGUOUS] if not summary and _NAVIGATION.search(text) else []
    if previous:
        switch_server = re.fullmatch(r'(?:那|[换換]成|[换換]到|看)?\s*(?:日服|[国國][际際]服|[台臺]服|jp|intl)(?:的|呢|[吗嗎]|(?:在|去|从)?[哪怎].{0,5})?[?。!]*', text, re.I)
        # “游戏维护，不是网站维护” narrows a previous bulletin question.
        correction = ('公告' in previous and re.search(r'[游遊][戏戲].{0,15}不[是指][网網]站', text))
        if (len(text) > 100 or _NOT_SITE.search(previous) or (_SITE.search(text) and not correction)
                or not (_REQUEST.search(previous) or overview(previous) or _MAKING.search(previous))
                or not (_FOLLOWUP.search(text) or switch_server or correction)):
            return ''
        previous_names = _previous_pages(previous, delivered)
        if not (previous_names or _SITE.search(previous) or _TOOL_REQUEST.search(previous)):
            return ''
    elif not (summary or destinations) and not ((_SITE.search(text) or _TOOL_REQUEST.search(text)) and _REQUEST.search(text)):
        return ''
    names = _topics(_NEGATIVE.sub('', text))
    if destinations:
        names = [name for name in names if name in destinations] + [
            name for name in names if name not in destinations and not any(name in page for page in destinations)]
    destination = text if names else previous
    if previous and '招募记录' in previous_names and re.search(r'抽到|出过|[抽出]了.{0,6}卡|临时档案|零条', text):
        names = ['招募记录']
    if (not names and previous and '乐曲分析' in previous_names
            and re.search(r'[这這那该該]?[张張]?表[里裡上中]|表格.{0,8}(?:分数|分數|平均分)', text)):
        names = ['乐曲分析']
    if not names and previous:
        if not (_REFERENCE.search(text) or _MAKING.search(text) or switch_server):
            return ''
        names = previous_names
        if _MAKING.search(text):
            if '台词检索' in names or '社区故事' in names or '故事制作器' in names:
                names = ['故事制作器', '社区故事']
            elif '谱面预览' in names or '谱面编辑器' in names:
                names = ['谱面编辑器', '社区谱面']
            elif '表情' in names or '表情制作' in names:
                names = ['表情制作', '表情贴图']
            else:
                return ''
    if team and not previous and not summary and set(names) <= {'配队工具','成员','角色','留影','技能','漫画'}:
        return ''
    if not names and not summary and _SITE.search(text):
        # Give a section index for an explicit section request, not for
        # every reference to a website or a game.
        for section, entries in _MENU.items():
            if re.search(rf'{section}(?:区|[栏欄]目|板[块塊]|[页頁]面|[菜選]单)', text):
                names = list(entries)
                break
    show_servers = _SITE.search(text) and re.search(r'(?:日服|[国國][际際]服).{0,16}(?:[简簡]中|入口|[链連]接|[切分]服)', text)
    if not names and not summary and not show_servers:
        return ''
    region = _region(text, previous)
    if not summary and re.search(r'地址|直达|链接|網址|网址|同一页', text):
        # A direct link to 乐曲分析 should not include the 乐曲 index.
        exact = [name for name in names if len(name) >= 4 and name in destination]
        if exact:
            names = exact
    lines = [_page(name, region) for name in names[:10]]
    if show_servers and (not names or not region):
        homes = {'jp/': '日服简中 https://haneoka.org/jp/zh-CN/', 'intl/': '国际服简中 https://haneoka.org/intl/zh-CN/'}
        lines.insert(0, homes.get(region, ' '.join(homes.values())))
    if summary:
        lines.insert(0, summary)
        lines.append('优先答点名用途，略过排除项。用户没指定篇幅、清单或步骤时，直接用三四句群聊短句介绍，'
                     '合计约 120 字。各栏举一项，带上创作和社区，不写标题、分项小点或结尾总结。')
    return ('\nHaneoka 公开菜单（2026-12-16 双服核对）：\n' + '\n'.join(lines) +
            '\n菜单已覆盖的用途、入口和操作直接回答，不必再搜。需要更多步骤才用 knowledge_search。未指定区服时不猜分服链接。'
            '菜单不能证明游戏规则或个人记录，不代操作账号。')
