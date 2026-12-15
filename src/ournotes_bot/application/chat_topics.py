# L3: Explicit chat topics, public navigation and search cues. No I/O.
"""Keep local directions distinct from gameplay claims and real-time news."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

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
                           r'(?:多首|[两三四五\d]首).{0,8}(?:共用|同一[支个]?[队隊]|分[别別开開](?:跑|配|算)(?:[几两兩三四五\d]支?)?[队隊])')
# Public Haneoka controls, checked 2026-12-15. UI directions alone cannot
# substantiate personal results, live availability or game mechanics.
_TOOLS = (
    (r'乐曲进度|歌曲进度|进度统计|best\s*20|(?:fc|ap|全连).{0,8}(?:进度|统计|记录|哪里看|在哪看)',
     'song-progress', '去「乐曲进度」导入成绩，再看统计。'),
    (r'谱面编辑|自制谱|做谱|写谱', 'chart-editor/create', '从「工具」打开「谱面编辑器」。'),
    (r'招募记录|抽卡记录|抽过什么', 'gacha-history', '从「工具」打开「招募记录」。'),
)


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
    if re.fullmatch(
            r'(?:那|所以)?(?:我是?|我就)?(?:只?想[要让讓]?|要)?[这這那]?(?:两|兩|二|2|多|几)首(?:歌|曲子|曲目)?'
            r'(?:(?:共?用|配)同?一[支个個]?[队隊]|(?:一起|分[开開別别])(?:算|配[队隊]?))'
            r'(?:[该該要]?(?:怎[么麼](?:[选選]|[设設]置|弄|操作)|[选選]哪[个個]))?[呢吗嗎]?[?。!]*', text):
        return _MULTI_STEPS + _TEAM_LINK
    return ''


def previous_team_question(text):
    return bool((_SITE.search(text) or _OBVIOUS_TOOL.search(text))
                and (_TEAM.search(text) or _OWNED.search(text) or _OBVIOUS_TOOL.search(text))
                and not _OTHER.search(text))


_PUBLIC_EVENT = re.compile(r'演唱会|巡演|公演|音乐节|音樂節|anisama|演出名单|出席|出演|到场|登场|阵容|开票|延期|直播|生放送|'
                           r'开播|播出|首播|放送|配信|特番|上映|发售|官宣|定档|新作|(?<![a-z])(?:xr|live)(?![a-z])', re.I)
_GROUP = re.compile(r'本群|群[里裡内]|群友|咱们群|咱群|我们群|群聊|QQ群', re.I)
_HISTORY = re.compile(r'你还记得|上次说|聊天记录|暗号|谁说的|谁提的|约好的?|说过|群规|原聊天|以前.{0,6}说')
_MEETUP = re.compile(r'(?:咱[们們]?|我[们們]|群[里裡内友]?|大家[约約]|[约約]好|[说說]好).{0,72}'
                      r'(?:集合|碰[头頭]|[汇會会]合|在哪[儿兒里裡]?等|[排彩][练練]|出[发發]|[约約]在哪|[见見]面地[点點])')
_PUBLIC_REPORT = re.compile(r'官方|主办方|官宣|[核求][实证]|公告')
_NO_WEB = re.compile(r'(?:别|別|不[许許]|禁止|请勿|不准|不要|不用|不需要|无需|不)(?:再|去|给我|帮我)*'
                     r'(?:搜|网搜|联网|聯網|上网|上網|外搜|查网|查资料|(?:在)?(?:互联)?网上(?:搜|查|找)|外面[搜查找])'
                     r'|只(?:查|用|看)(?:本地|你(?:手[里裡]|[现現]有)的?(?:[说說]明|[资資]料))')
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
    return bool(PUBLIC_IP_NAME.search(text) and _PUBLIC_EVENT.search(text) and _QUESTION.search(text)
                and not _MEETUP.search(text) and (not _GROUP.search(text) or _PUBLIC_REPORT.search(text))
                and not (_HISTORY.search(text) or avoid_spoilers(text) or re.search(
                    r'你觉得|你喜欢|最喜欢|你想|好听|好看|假设|如果|游戏里|自由演出|活动加成|谱面|配队|官配|同人|海希|希海|'
                    r'剧情|剧中|活动奖励|活动开始|活动结束|哪张卡|哪[集话話]|难度|怎么玩|怎么打|怎么配', text)))


def premiere_question(text):
    return bool(public_event_question(text) and re.search(
        r'首播|[开開]播|播出|初回|首集|第[一1][集话話]|放送|改[档檔]', text))


def public_event_followup(previous, text):
    """A different stop or a correction needs its own notice, even for one tour."""
    if (len(text)>80 or not _QUESTION.search(text) or avoid_spoilers(text)
            or private_context(text) or private_context(previous) or PUBLIC_IP_NAME.search(text)
            or not public_event_question(previous) or multiple_questions(previous)):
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
                   r'(?<![a-z])(?:drums?|bass|guitars?|keyboard|key\.|vocal)(?![a-z])', re.I)


def fixed_role_question(text):
    """A request for the group's usual lineup. An event needs its own credits."""
    return bool(PUBLIC_IP_NAME.search(text) and _PART.search(text)
                and re.search(r'[谁誰]|哪[位几幾个個]|分[工别別]|[担擔][当當]|[吗嗎]|代[号號]|[?？]', text)
                and not (_PUBLIC_EVENT.search(text) or private_context(text) or avoid_spoilers(text)
                         or re.search(r'上网|联网|上網|聯網|搜一下|官网|官網|现实|現實|真人|临时|臨時|代打|客串|'
                                      r'现场|現場|演出|打[得的]怎|觉得|喜[欢歡]|如果|假如|陪我|接梗|好笑|剧情|劇情', text)))


def source_guidance(text):
    if _MEETUP.search(text):
        return ('\n对方要找群友私下约好的安排。只用群内可见的约定，演出公告不能证明集合时间或地点。'
                '找不到就请对方贴一下约定的原消息。')
    if (re.search(r'接(?:个|個|句)?梗|陪我(?:演|骂|吐槽)|别讲剧情', text)
            and not re.search(r'出处|来源|出自|求证|什么梗|什么意思|谁说的', text)):
        return ('\n对方要你一起演。接住他那句里具体的动作或情绪，像在现场一样回一句。'
                '不复读，不解说，不随手塞日语口癖，也不用查典故。')
    if (_SITE.search(text) and re.search(r'替我|帮我|给我', text)
            and re.search(r'锁[住定]|锁卡|强制上场|直接操作', text)):
        return ('\n没有账户操作权限，明确说还没改。若「锁」的意思不清楚，'
                '只问是希望配队必带还是想保护卡牌。别猜页面有锁卡按钮。')
    if (re.search(r'那张(?:票|券)|那张.{1,4}券|上季.{0,10}票|(?:新|旧)券.{0,10}(?:抽|卡)', text)
            and not re.search(r'演唱会|巡演|门票|车票', text)):
        return ('\n先确认具体票券与赛季，分开查兑换截止和已兑换券的使用期限。'
                '仅凭相似的检索段落不能认定是哪张票，上文也没说清时只问票名。')
    if not (PUBLIC_IP_NAME.search(text) or public_story_subject(text)
            or re.search(r'梗|二创|声优|声優|配音|官配|剧透|同人|海希|希海', text)):
        return ''
    if not (_QUESTION.search(text) or re.search(r'出处|梗|声优|配音|官配|同人', text)):
        return ''
    hint = ('\n分清动画、游戏各作和现实活动。角色、扮演者、乐队与同名曲的不同版本分开查。'
            '角色登场不代表声优到场。外号、组合简称只帮定位，二创和群内玩笑不证明原作关系或真人表现。'
            '随口玩梗顺着接，问出处才查。简介只支持梗概，要引原话先读对应场景。')
    if _PART.search(text) or re.search(r'声优|聲優|配音', text):
        hint += ('固定分工先用 catalog_info 查角色或乐队，kind 用 character，query 原样摘取题中的角色名、舞台代号或团名。'
                 '多个人可直接查该团的担当表。用角色名说清谁负责什么，别自称是演员或角色本人。'
                 '声优看角色详情，临时阵容另看当场公告。已查清的担当和配音直接答，不再联网或建任务。')
    if premiere_question(text):
        hint += ('查首播时优先搜作品名和「初回放送時間 変更」。除非对方限定来源，不加 site:，'
                 '要能找到制片方或电视台的临时调档。区分首集、常规时段和香港平台上线时间。')
    if public_event_question(text):
        hint += ('问新消息时主动查公开的日文原名和官方公告，核对节目、场次、频道、时区、更正和生效时间。'
                 '预告不代表已经发生。没查到和官方否认要分开。')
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
