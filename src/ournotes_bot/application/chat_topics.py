# L3: Explicit chat topics, public navigation and search cues. No I/O.
"""Keep local directions distinct from gameplay claims and real-time news."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from ..query.story_retrieval import cast_subject_groups
from .persona import PUBLIC_IP_NAME, explicit_evidence_route, public_story_subject, team_builder_help_question


_SITE = re.compile(r'haneoka|羽丘(?:站|网|那个|的|上|怎么|老给我配|配队|[拿用].{0,6}卡)|网站|網[站頁]|网页|配[队隊](?:工具|器|页)|组队器|team[ -]?builder', re.I)
_TEAM = re.compile(r'配[队隊]|组队器|team[ -]?builder|多曲(?:设置|平均)|各曲分别|老给我配', re.I)
_HELP = re.compile(r'怎么|怎麼|怎样|如何|哪里|哪裡|哪[个個儿项]|在哪|入口|找不到|看不到|没有的卡|没抽到|想用|想看|想让|想自己|想做|自己的卡跑|共用|最强|一定最优|保证最优|[?？]')
_OTHER = re.compile(r'原神|崩铁|世界计划|世界計畫|pjsk|プロセカ|ガルパ|gbp|代配|代登|帮我(?:直接)?(?:配|算|登|绑)|替我|密码|登录|账号|帐号', re.I)
_MULTI = re.compile(r'多曲|多首|[几两兩三四五\d]首|共用|同一[支个]?队|一队打')
_MULTI_STEPS = '「乐曲 → 多曲设置」里，共用一队选「多曲平均最优」，分开算选「各曲分别配队」。'
_TEAM_LINK = '\nhttps://haneoka.org/zh-CN/team-builder/'
_OWNED = re.compile(r'(?:自己|我)(?:已有|有|持有)?的卡|自有卡|持有卡|没有的卡|没抽到|录入卡|卡牌范围|卡库')
_SELECT_CHART = re.compile(r'选[择擇]?(?:乐曲|曲|歌)|挑歌|选谱面|换歌|指定.{0,10}(?:谱面|曲目|歌曲)')
_OBVIOUS_TOOL = re.compile(r'多曲平均最优|各曲分别配队|多曲设置|配[队隊].{0,8}(?:时间上限|搜.{0,6}秒)|'
                           r'(?:多首|[两兩三四五\d]首).{0,24}各自配一[支个個]?[队隊]|'
                           r'(?:多首|[两三四五\d]首).{0,8}(?:共用|同一[支个]?[队隊]|分[别別开開](?:跑|配|算)(?:[几两兩三四五\d]支?)?[队隊])')
# Public Haneoka controls, checked 2026-12-15. UI directions alone cannot
# substantiate personal results, live availability or game mechanics.
_TOOLS = (
    (r'乐曲进度|歌曲进度|进度统计|best\s*20|(?:fc|ap|全连).{0,8}(?:进度|统计|记录|哪里看|在哪看)',
     'song-progress', '去「乐曲进度」导入成绩，再看统计。'),
    (r'谱面编辑|自制谱|做谱|写谱', 'chart-editor/create', '从「工具」打开「谱面编辑器」。'),
    (r'招募记录|抽卡记录|抽过什么', 'gacha-history', '从「工具」打开「招募记录」。'),
)


# Match the subject, then show the model the small set of nearby choices.
# A regional page must not silently open on a different server. Without a
# specified region the menu path is sufficient, including for follow-ups.
_PAGES = (
    (r'台[词詞]|原[话話句]|搜一句|[对對]白', (
        ('故事 → 台词检索', 'stories/search'),)),
    (r'故事|同人[对對][话話]|[剧劇]情|小[剧劇][场場]|[剧劇]本|演出[后後]|演出[结結]束[后後]', (
        ('故事 → 生日故事', 'stories/birthday'), ('故事 → 演出后故事', 'stories/afterlive'),
        ('故事 → 乐队故事', 'stories/band'), ('故事 → 活动故事', 'stories/event'),
        ('故事 → 羁绊故事', 'stories/link'), ('故事 → 主页故事', 'stories/home'),
        ('工具 → 故事制作器（自己创作）', '/story-editor/create'),
        ('社区 → 社区故事（看玩家创作）', '/community/stories'))),
    (r'[谱譜]面|[写寫做制製](?:一[张張份个個面])?[谱譜]|[发發]的[谱譜]', (
        ('数据 → 谱面预览', 'chart-previews'), ('工具 → 谱面编辑器（自己做谱）', '/chart-editor/create'),
        ('社区 → 社区谱面（看玩家自制谱）', '/community/charts'))),
    (r'表情|[贴貼][图圖]|stamp', (
        ('图鉴 → 表情', 'stamps'), ('工具 → 表情制作（可「导出PNG」或「发布到社区」）', '/stamp-maker'))),
    (r'[华華]容道|封面|滑[块塊]|小[游遊][戏戲]|猜歌|猜角色|[听聽]歌[识識]曲', (
        ('游戏 → 乐曲封面华容道', '/song-puzzle'), ('游戏 → 猜歌', '/song-guess'),
        ('游戏 → 听歌识曲', '/music-quiz'), ('游戏 → 猜角色', '/character-guess'))),
    (r'卡池|招募|抽[卡过過]|[转轉]蛋', (
        ('活动 → 招募', 'gacha'), ('工具 → 招募记录（自己的抽卡记录）', '/gacha-history'))),
    (r'[图圖][鉴鑑]|角色.{0,3}[档檔]案|留影|成[员員]卡|漫画', (
        ('图鉴 → 角色', 'characters'), ('图鉴 → 成员', 'member-cards'),
        ('图鉴 → 留影', 'support-cards'), ('图鉴 → 技能', 'skills'), ('图鉴 → 漫画', 'comics'))),
    (r'榜[单單]|排行榜|[乐樂歌]曲.{0,5}(?:[数數][据據]|分析|比[较較])|歌[单單]', (
        ('数据 → 歌曲排行榜', 'song-rankings'), ('数据 → 乐曲分析', 'song-meta'),
        ('社区 → 歌单', '/community/playlists'))),
    (r'演出[奖獎][励勵]|玩家等[级級]|羁绊等[级級]|[乐樂][队隊][评評]分|最高分[评評][级級]', (
        ('数据 → 演出奖励', 'live-rewards'), ('数据 → 玩家等级', 'player-ranks'),
        ('数据 → 角色羁绊等级', 'friendship-ranks'), ('数据 → 乐队评分', 'band-rating'),
        ('数据 → 最高分评级', 'high-score-rating'))),
)
_PAGE_SITE = re.compile(r'haneoka|[网網][站頁页]|羽丘(?:[网網站上]|社区|社區|在哪|要怎|怎么|怎麼|.{0,24}(?:工具|[谱譜]面|小[游遊][戏戲]|入口))', re.I)
_PAGE_REQUEST = re.compile(r'入口|哪里|哪[裡兒儿]|在哪|怎[么麼]|如何|[页頁]面|[栏欄]目|菜[单單]|'
                           r'想[看找翻搜做整]|[搜查]一句|新建|预览|預覽|功能|[导導]出|png|[链連][接結]|[?？]', re.I)


def _page_request(text):
    return (_PAGE_SITE.search(text) and _PAGE_REQUEST.search(text)
            and not re.search(r'女子[学學]|高中|教室|课桌|課桌', text))


def site_page_hint(question, previous=''):
    """Select related public pages, not proof of account or game behavior."""
    text = unicodedata.normalize('NFKC', question).strip()
    if (len(text)>500 or _OTHER.search(text) or _TEAM.search(text)
            or re.search(r'已[经經]解[决決]|我会了|不用了|旧版|旧界面', text)):
        return ''
    if previous:
        if (len(text)>80 or not _page_request(previous) or _OTHER.search(previous) or _TEAM.search(previous)
                or _PAGE_SITE.search(text) or not re.search(
                    r'入口|[前后後]者|另一[个個项項]|反[过過][来來]|[页頁]面|[栏欄]|[链連][接結]|自己[做写編编创]|别人[做写编创]|同人|[图圖][鉴鑑]|[哪怎][里裡么麼]', text)):
            return ''
    elif not _page_request(text):
        return ''
    region = ''
    for phrase in (text, previous):
        jp = re.search(r'日服|\bjp\b', phrase, re.I)
        intl = re.search(r'[国國][际際]服|[台臺]服|\bintl\b', phrase, re.I)
        if jp or intl:
            if not (jp and intl):
                region = 'jp/' if jp else 'intl/'
            break
    pages = []
    for keywords, entries in _PAGES:
        if re.search(keywords, text, re.I) or previous and re.search(keywords, previous, re.I):
            for label, path in entries:
                if path.startswith('/'):
                    label += f' https://haneoka.org/zh-CN{path}/'
                elif region:
                    label += f' https://haneoka.org/{region}zh-CN/{path}/'
                pages.append(label)
    if not pages:
        return ''
    return ('\nHaneoka 公开菜单（2026-12-15 核对）：\n' + '\n'.join(pages) +
            '\n只用命中所问用途的菜单回答入口问题，不必搜索。没指定区服时给菜单路径，不猜链接。'
            '你不能代用户操作账号，菜单也不能证明个人记录或游戏规则。')


def site_directions(question, *, continuing=False):
    """Return only public page controls. A follow-up needs a confirmed topic."""
    text = unicodedata.normalize('NFKC', question).strip()
    if _OTHER.search(text) or re.search(r'已经解决|我会了|不用了', text):
        return ''
    if continuing and re.search(r'(?:没(?:有|看见|找到|看到)?|找不到|看不到).{0,6}(?:按钮|选项)|旧版|不一样', text):
        return '先确认页面上选的是哪种玩法、使用哪个版本的界面，不重复上一条按钮路径。'
    if not _HELP.search(text) or re.search(r'旧版|旧界面', text):
        return ''
    site = _SITE.search(text) or team_builder_help_question(text)
    for pattern, path, instruction in _TOOLS:
        if (site or re.search(r'哪里看|在哪看|自己做谱|想做谱|谱面编辑器', text)) and re.search(pattern, text, re.I):
            return f'{instruction}\nhttps://haneoka.org/zh-CN/{path}/'
    select_chart = _SELECT_CHART.search(text)
    if not ((site and (_TEAM.search(text) or _OWNED.search(text) or select_chart))
            or _OBVIOUS_TOOL.search(text) or continuing):
        return ''
    steps = []
    if _OWNED.search(text) and '自由演出' in text and not re.search(r'活[动動]|挑[战戰]', text):
        steps.append('在配队工具里选「自由演出」。')
    if _OWNED.search(text):
        steps.append('在「录入卡牌」里填好自己的成员卡和留影，再把「卡牌范围」设成「我的卡牌」。')
    if select_chart:
        steps.append('在配队工具里点「选择乐曲」，再选曲目和难度。')
    if _MULTI.search(text) and (_TEAM.search(text) or _OBVIOUS_TOOL.search(text) or continuing):
        steps.append(_MULTI_STEPS)
    if re.search(r'时间上限|搜索时限|限时|搜.{0,6}秒|超时', text):
        steps.append('配队工具里可以看「时间上限」。限时内找到的队伍只能当候选，只有明确证明最优时，才算在这次设置下最优。')
    if re.search(r'必选|必带|强制[上带选]|锁定|固定上场|(?:指定|固定|强制).{0,8}(?:留影|成[员員]|卡牌)|'
                 r'(?:留影|成[员員]卡).{0,6}(?:一定|必须|必須)(?:要)?上', text):
        steps.append('在「卡牌与限制」里用「必选成员」或「必选留影」添加指定卡牌，再点「寻找队伍」。')
    if '寻找队伍' in text and re.search(r'写回|同步|自动.{0,4}(?:编队|更新)|游戏里', text):
        steps.append('「寻找队伍」用于搜索并显示候选阵容，仅凭结果页无法确认游戏内的队伍有过变动。')
    if not steps and re.search(r'在哪|入口|怎么用|怎么打开', text) and _TEAM.search(text):
        steps.append('打开 Haneoka「配队工具」，先选你要玩的模式。')
    return ''.join(steps) + _TEAM_LINK if steps else ''


def multi_song_setup(question):
    """Only a settings request. A new chart, score or gameplay ask needs its own read."""
    text = re.sub(r'[\s,，]', '', unicodedata.normalize('NFKC', question))
    if re.fullmatch(r'(?:换主意了|改一下|那|所以)?(?:我)?(?:只?想|要)?用同一[支个個]?[队隊]打[这這那]?'
                    r'(?:两|兩|二|2|多|几)首(?:歌|曲子|曲目)?[。!?]*', text):
        return _MULTI_STEPS + _TEAM_LINK
    if re.fullmatch(
            r'(?:那|所以)?(?:我是?|我就)?(?:只?想[要让讓]?|要)?[这這那]?(?:两|兩|二|2|多|几)首(?:歌|曲子|曲目)?'
            r'(?:(?:共?用|配)同?一[支个個]?[队隊]|(?:一起|分[开開別别])(?:算|配[队隊]?))'
            r'(?:[该該要]?(?:怎[么麼](?:[选選]|[设設]置|弄|操作)|[选選]哪[个個]))?[呢吗嗎]?[?。!]*', text):
        return _MULTI_STEPS + _TEAM_LINK
    return ''


def required_card_setup(question, previous=''):
    """A correction of the required card, without accepting a new gameplay request."""
    text = re.sub(r'[\s,，]', '', unicodedata.normalize('NFKC', question))
    match = re.fullmatch(r'(?:那|我|我刚才)?(?:[说說]错了|搞错了|改一下)?(?:我)?(?:想|要)?(?:强制|必选|固定|必带|指定)'
                         r'(?:上|带)?(?:的是|的|改成|换成)?(?:一张|那个)?(留影|成员卡?)(?:呢|吗)?[?。!]*', text)
    if not match and re.search(r'必带|必选|指定|固定|强制',previous):
        # "改成留影，别选成员" only has meaning after a required-card question.
        change = re.fullmatch(r'(?:更正(?:一?下)?|改成|换成|[说說]错了)(?:是|要)?(?:一张)?'
                              r'(留影|成员卡?)(?:(?:别选|不要|不是)(留影|成员卡?))?[。!]*',text)
        if change and (not change[2] or change[1][0]!=change[2][0]):
            match = change
    if not match:
        return ''
    label = '必选留影' if match[1]=='留影' else '必选成员'
    return f'在「卡牌与限制 → {label}」点「添加卡牌」，选好后再点「寻找队伍」。' + _TEAM_LINK


def previous_team_question(text):
    return bool((_SITE.search(text) or _OBVIOUS_TOOL.search(text))
                and (_TEAM.search(text) or _OWNED.search(text) or _OBVIOUS_TOOL.search(text))
                and not _OTHER.search(text))


_TOUR_DATE = re.compile(r'[\u3400-\u9fff]{2,6}[场場].{0,15}(?:[周週][一二三四五六日天几幾]|星期|[几幾][号號月]|哪天|哪一?日|[几幾][点點])')
_PUBLIC_EVENT = re.compile(r'演唱会|巡演|公演|音乐节|音樂節|anisama|演出名[单單]|[开開][唱演]|[场場][馆館]|[场場]地|[开開][场場]|lisani|リスアニ|'
                           r'新[单單]曲|新[专專][辑輯]|(?:数字|数位|數位)[发發]行|出席|出演|到场|登场|阵容|开票|延期|直播|生放送|'
                           r'开播|播出|首播|放送|配信|特番|上映|发售|官宣|定档|新作|'
                           r'(?<![a-z])(?:xr|live)(?![a-z])', re.I)
_GROUP = re.compile(r'本群|群[里裡内]|群友|咱们群|咱群|我们群|群聊|QQ群', re.I)
_HISTORY = re.compile(r'你还记得|上次说|聊天记录|暗号|谁说的|谁提的|约好的?|说过|群规|原聊天|以前.{0,6}说')
_MEETUP = re.compile(r'(?:咱[们們]?|我[们們]|群[里裡内友]?|大家[约約]|[约約]好|[说說]好).{0,72}'
                      r'(?:集合|碰[头頭]|[汇會会]合|在哪(?:[儿兒里裡]|[个個]?(?:[车車]?站|出口|[门門]口))?等|[排彩][练練]|[坐搭]哪(?:班|[趟辆輛])|出[发發]|[约約]在哪|[见見]面地[点點])')
_PUBLIC_REPORT = re.compile(r'官方|主办方|官宣|[核求][实证]|公告')
_NO_WEB = re.compile(r'(?:别|別|不[许許]|禁止|请勿|不准|不要|不用|不需要|无需|不)(?:再|去|给我|帮我)*'
                     r'(?:搜|网搜|联网|聯網|上网|上網|外搜|查网|查资料|(?:在)?(?:互联)?网上(?:搜|查|找)|外面[搜查找])'
                     r'|(?:[别別]|不用|不要)(?:再|去|帮我)?查(?:了|呀|[，,。！!\s]|$)'
                     r'|只(?:查|用|看|按)(?:本地|你(?:手[里裡]|[现現]有)的?(?:[说說]明|[资資]料))'
                     r'|只(?:查|用|看|按)\s*(?:日服\s*)?(?:(?:ON|游戏|遊戲|站[内內])\s*的?\s*)?角色(?:[资資]料|[档檔]案|表)', re.I)
_SPOILERS = re.compile(r'(?:别|不要|不想|不许|请勿|求无|无|避免|禁止|不要给我)(?:给我|被|再)?[剧劇]透|'
                       r'(?:别|別|不要|不想|不许)(?:给我|再)?透(?:后面|後面|后续|後續|结局|結局|剧情|劇情)|'
                       r'(?:才|刚|只)(?:刚)?(?:看|追)到第?.{1,4}[集话話章]')
_QUESTION = re.compile(r'[?？]|怎么|如何|哪里|在哪|什么时候|哪天|什么|多少|谁|为何|为什么|几[点号级]|求证|核实|查[查下]|[吗呢嘛]$')


def avoid_spoilers(text):
    return bool(_SPOILERS.search(text))


def private_context(text):
    return bool(_GROUP.search(text) or _MEETUP.search(text) or _HISTORY.search(text))


def web_excluded(text):
    if _NO_WEB.search(text) or _MEETUP.search(text):
        return True
    if _HISTORY.search(text):
        # "谁冲谁说的" can ask about a published scene. Do not make plain
        # "谁说的" or an exchange in this group eligible for public search.
        scene = (public_story_subject(text) == '这句台词的出处'
                 and re.search(r'谁[对冲跟向]着?谁说的', text)
                 and not re.search(r'朋友|同学|同學|我们|昨天|刚才|刚刚|私聊|群', text))
        if not scene or _HISTORY.search(text.replace('谁说的', '')):
            return True
    # Users may bring a rumour from a group and ask for a public announcement.
    return bool(_GROUP.search(text) and not public_event_question(text))


def public_event_question(text):
    """Require named public evidence only for factual, non-game event questions."""
    return bool(PUBLIC_IP_NAME.search(text) and (_PUBLIC_EVENT.search(text) or _TOUR_DATE.search(text))
                and _QUESTION.search(text)
                and not _MEETUP.search(text) and (not _GROUP.search(text) or _PUBLIC_REPORT.search(text))
                and not (_HISTORY.search(text) or avoid_spoilers(text) or re.search(
                    r'你觉得|你喜欢|最喜欢|你想|好听|好看|假设|如果|游戏里|自由演出|活动加成|谱面|配队|官配|同人|海希|希海|'
                    r'剧情|剧中|[单單]曲.{0,5}(?:音符|[几幾]级)|活动奖励|活动开始|活动结束|哪张卡|哪[集话話]|难度|怎么玩|怎么打|怎么配', text)))


def public_source_question(text):
    """Named shows, releases and requests to check a published character profile."""
    return public_event_question(text) or bool(
        PUBLIC_IP_NAME.search(text) and _QUESTION.search(text)
        and re.search(r'(?:[动動][画畫]|作品)?官[网網].{0,8}(?:角色|人物|人[设設])|(?:角色|人物).{0,8}官[网網]', text)
        and not (private_context(text) or avoid_spoilers(text) or _SITE.search(text)
                 or re.search(r'你觉得|最喜欢|如果|好看|同人|[剧劇]情|代[办辦]', text)))


def premiere_question(text):
    return bool(public_event_question(text) and re.search(
        r'首播|[开開]播|播出|初回|首集|第[一1][集话話]|放送|改[档檔]', text))


def public_event_followup(previous, text):
    """A different stop or a correction needs its own notice, even for one tour."""
    if (len(text)>80 or not (_QUESTION.search(text) or re.search(r'[呢吗嗎][,，。]', text))
            or avoid_spoilers(text)
            or private_context(text) or private_context(previous) or PUBLIC_IP_NAME.search(text)
            or not public_event_question(previous)):
        return False
    if multiple_questions(previous):
        # A weekday and a local rendering of the start time refer to one
        # show. Keep separate events or any other second subject ambiguous.
        first, _, rest = previous.replace('？','?').partition('?')
        if not (public_event_question(first+'?') and re.search(r'星期|[周週][几幾一二三四五六日天]|哪天|日期', first)
                and re.fullmatch(
                    r'\s*(?:我在[\u3400-\u9fff]{2,4}看(?:时间表|日程)[，, ]*)?'
                    r'(?:(?:按|用|[换換](?:成|算成)?|折合)?[\u3400-\u9fff]{2,4}[时時][间間])?'
                    r'[，, ]*[几幾][点點](?:[开開][始演場场]|入[场場])\s*\??\s*',rest)):
            return False
    return bool(re.match(
        r'^(?:那[么麼]?|所以|还有|還有|换成|換成|改成)\s*'
        r'(?:[\w・]{1,8}(?<![市上下入登出])[场場](?:次|呢|也|的|有|还|会|[?？])|'
        r'主办方|官方公告|票价|开票|几点开[始演]|延期|直播|售票|加场|补场|改期|配信)', text))


def multiple_questions(text):
    """Give multi-part questions room for independent supporting passages."""
    clauses = re.split(r'(?<=[?？])|[,，;；。\n]', text)
    return sum(bool(_QUESTION.search(clause)) for clause in clauses) > 1


_PART = re.compile(r'鼓手|打鼓|鼓谁打|贝斯|貝斯|主唱|吉他|键盘|鍵盤|担当|擔當|'
                   r'(?<![a-z])(?:dj|drums?|bass|guitars?|keyboard|key\.|vocal)(?![a-z])', re.I)


def catalog_profile_question(text):
    """A profile/credit lookup can use ON's public roster. A scene or specific production cannot."""
    if (_PUBLIC_EVENT.search(text) or private_context(text) or _SITE.search(text)
            or re.search(r'接梗|编一句|开玩笑|假如|你觉得|声优梗|官[网網]|上[网網]|[联聯][网網]|[动動][画畫]|'
                         r'[剧劇][场場]|舞台[剧劇]|配音版|中配|英配|国语|粤语|演员表|原文|[现現][场場]|'
                         r'客串|[临臨][时時]|配[队隊]|配[卡装裝]|交往|绯闻|私下|亲戚|同人|官配|恋人|情侣', text)):
        return False
    if public_story_subject(text) in ('配音名单', '公开演职员表'):
        return True
    if not (PUBLIC_IP_NAME.search(text) or cast_subject_groups(text)
            or re.search(r'日服|(?<![a-z])on(?![a-z])', text, re.I)):
        return False
    if (re.search(r'[\u3400-\u9fff]{2,6}配[\u3400-\u9fff]{2,6}', text)
            and re.search(r'对不对|没问题|没错|没记错|没搞错|正确|是不是|没毛病|对吗', text)):
        return True
    return bool(re.search(r'声优|聲優|声優|配音|[谁誰]配的|配[她他]的人|(?<![a-z])cv(?![a-z])|角色(?:档案|资料|表)', text, re.I)
                and (_QUESTION.search(text) or re.search(
                    r'角色(?:表|档案|资料).{0,6}找|(?:我要|我想要|列一下).{0,18}(?i:cv|配音|声优)|[誰几幾哪]|各写|各列|列出|对不对|没问题|配音表|分别|查[找询詢]|给我', text)))


def fixed_role_question(text):
    """A request for the group's usual lineup. An event needs its own credits."""
    return bool(PUBLIC_IP_NAME.search(text) and _PART.search(text)
                and re.search(r'[谁誰]|哪[位几幾个個]|分[工别別]|[担擔][当當]|[吗嗎]|代[号號]|[?？]', text)
                and not (_PUBLIC_EVENT.search(text) or private_context(text) or avoid_spoilers(text)
                         or re.search(r'上网|联网|上網|聯網|搜一下|官网|官網|现实|現實|真人|临时|臨時|代打|客串|'
                                      r'现场|現場|演出|打[得的]怎|觉得|喜[欢歡]|如果|假如|陪我|接梗|好笑|剧情|劇情', text)))


def source_guidance(text):
    if (len(text) <= 50 and re.search(r'(?:羊|[猫貓])[推厨廚粉]|(?:[爱愛]上|推|喜[欢歡])(?:羊|[猫貓])', text)
            and not (_QUESTION.search(text) or _MEETUP.search(text) or PUBLIC_IP_NAME.search(text))
            and not re.search(r'声优|聲優|配音|真人|角色|[动動]画|厨[房師师]|[宠寵]物|[养養]的|羊[宫宮]|青木', text)):
        return ('\n单凭一个外号和推、厨这样的词还不确定指谁。前文没说清对象时，'
                '顺着原称呼接话或随口问一句。别擅自补人名、群友偏好或宣称记住了。')
    if _MEETUP.search(text):
        return ('\n对方要找群友私下约好的安排。只用群内可见的约定，演出公告不能证明集合时间或地点。'
                '找不到就说没看到哪条约定，请对方贴一下原消息。没有新线索时不用拿单字反复搜。')
    if (re.search(r'自[编編创創]|[现現][写寫编編]|我(?:自己)?[写寫编編]的|同人', text)
            and re.search(r'模仿|假[装裝]|陪我|接(?:一[句下])?[梗戏戲]|演一下', text)):
        return ('\n对方在玩自己写的段子，顺着内容演。用台词里的细节接梗，'
                '别暗示正片有这句话、对应画面或能找到原作截图。')
    if (re.search(r'接(?:一?[个個句])?[^。！？?\n]{0,12}梗|陪我(?:演|骂|吐槽)|别讲剧情', text)
            and not re.search(r'出处|来源|出自|求证|什么梗|什么意思|谁说的', text)):
        return ('\n对方要你一起演。接住他那句里具体的动作或情绪，像在现场一样回一句。'
                '不顺手编游戏机制，不复读，不解说，不随手塞日语口癖，也不用查典故。')
    if _SITE.search(text) and re.search(r'替我|帮我|给我', text) and re.search(r'修改|改[卡队]|写回|改动', text):
        return ('\n你不能代操作账户，也没读过对方的卡库。别假报完成。'
                '若要改配队工具的个人录入，提示可在「我的资料」自己改，具体意图不清就只问要改什么。')
    if (_SITE.search(text) and re.search(r'替我|帮我|给我', text)
            and re.search(r'锁[住定]|锁卡|强制上场|直接操作', text)):
        return ('\n没有账户操作权限，明确说还没改。若「锁」的意思不清楚，'
                '只问是希望配队必带还是想保护卡牌。别猜页面有锁卡按钮。')
    if (re.search(r'那张(?:票|券)|那张.{1,4}券|上季.{0,10}票|(?:新|旧)券.{0,10}(?:抽|卡)', text)
            and not re.search(r'演唱会|巡演|门票|车票', text)):
        return ('\n先确认具体票券与赛季，分开查兑换截止和已兑换券的使用期限。'
                '仅凭相似的检索段落不能认定是哪张票，上文也没说清时只问票名。')
    if not (PUBLIC_IP_NAME.search(text) or public_story_subject(text) or catalog_profile_question(text)
            or re.search(r'梗|二创|声优|声優|配音|官配|剧透|同人|海希|希海', text)):
        return ''
    if not (_QUESTION.search(text) or re.search(r'出处|梗|声优|配音|官配|同人', text)):
        return ''
    hint = ('\n分清动画、游戏各作和现实活动。角色、扮演者、乐队与同名曲的不同版本分开查。'
            '配音署名只证明谁配谁。未核实具体演出时，不认定台上是谁、谁到场或做了什么。称呼只帮定位，二创和群内玩笑不证明原作关系或真人表现。'
            '公开资料不能证明群友的具体动机或经历。随口玩梗顺着接，问出处才查。要引原话先读对应场景。')
    if _PART.search(text) or catalog_profile_question(text):
        hint += ('固定分工和角色资料先用 catalog_info，kind 用 character，query 原样摘取角色名、舞台代号或团名。'
                 '全团可用一次查询核对担当和配音。只要姓名时按已确认的分工列名，不推断其他属性。只报所问的字段，不主动补外号、评价或剧情。'
                 '临时阵容另看当场公告。已查清不再联网或建任务。')
    if premiere_question(text):
        hint += ('查首播时优先搜作品名和「初回放送時間 変更」。除非对方限定来源，不加 site:，'
                 '要能找到制片方或电视台的临时调档。区分首集、常规时段和香港平台上线时间。')
    if public_source_question(text):
        hint += ('问官网资料或新消息时主动查公开的日文原名和官方公告，核对节目、场次、频道、时区、更正和生效时间。'
                 '开场是入场，开演才是正式开始。先报举办地时间并注明时区，不替对方猜时间口径。预告不代表已经发生。没查到和官方否认要分开。')
    return hint


@dataclass(frozen=True)
class Topic:
    text: str
    route: str
    directions: str

    @property
    def needs_tools(self):
        return not (self.route or self.directions)


def independent_topics(question):
    """Split only independent, differently sourced asks. Preserve qualifiers."""
    text = unicodedata.normalize('NFKC', question)
    if len(text) > 1000 or avoid_spoilers(text):
        return ()
    parts = [s.strip() for s in re.split(r'(?<=\?)|[;。\n]+|[,，]\s*(?=(?:另外|顺便|还有|再问|Haneoka|羽丘|配队工具|激奏\s*JUST|JUST))', text, flags=re.I) if s.strip()]
    if not 2 <= len(parts) <= 6 or not all(_QUESTION.search(s) for s in parts):
        return ()
    topics = tuple(Topic(s, explicit_evidence_route(s), site_directions(s)) for s in parts)
    # A dependent follow-up ("那另一个呢？") belongs to the original resolver.
    if any(re.match(r'^(?:那|所以|然后|随后|接着|后来|那之后|当时|之后)?\s*(?:他|她|它|这|那|另一个|第[一二两三\d]+[个张首])', t.text)
           and not (t.route or t.directions or PUBLIC_IP_NAME.search(t.text)) for t in topics):
        return ()
    if all(t.directions and not t.route for t in topics):
        return topics if len({t.directions for t in topics}) > 1 else ()
    # Calendar-only follow-ups can contain an unrecognized second time field.
    # The calendar resolver has its own region and countdown continuation.
    if not any(t.route in ('just_score', 'just_window', 'story_fact') or t.directions for t in topics):
        return ()
    if any(t.route not in ('', 'story_fact', 'just_score', 'just_window', 'activity_time') for t in topics):
        return ()
    if not any(t.route or public_event_question(t.text) for t in topics):
        return ()
    if len({t.route or ('site' if t.directions else 'chat') for t in topics}) == 1:
        return ()
    return topics
