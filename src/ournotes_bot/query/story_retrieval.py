# L3: Scene-level Japanese lexical retrieval with explicit cross-language aliases; no IO.
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
import re
import unicodedata

from ..data import CHARACTER_GROUPS
from ..domain.story import StoryBundle,require


def normalized(text):
    return unicodedata.normalize('NFKC',text).casefold()


def terms(text):
    result=[]
    for word in re.findall(r'[a-z0-9_]+|[\u3040-\u30ff\u3400-\u9fff]+',normalized(text)):
        result.append(word)
        if re.search('[\u3040-\u30ff\u3400-\u9fff]',word):
            result.extend(word[i:i+2] for i in range(max(1,len(word)-1)))
    return Counter(result)


def rewrite(query,aliases):
    value=normalized(query);trace=[]
    for alias,target in sorted(aliases,key=lambda row:(-len(row[0]),row[0])):
        needle,replacement=normalized(alias),normalized(target)
        if needle in value and needle!=replacement:
            value=value.replace(needle,replacement)
            require(len(value)<=1200 and len(trace)<16,'story_query_too_complex')
            trace.append({'from':alias,'to':target})
    return value,trace


# Resolve only established names and pair shorthands. A shorthand identifies
# the people to look up, independently of what any source says about them.
_PAIR_NAMES = re.compile(r'海希|希海')
_SAKIKO_FATHER = re.compile(r'祥爹|祥子(?:他|她|的)?(?:爹|爸爸|父亲|父親)(?:大人)?')
_STORY_NAMES = (
    ('立希', '椎名立希'), ('海鈴', '海铃', '八幡海鈴', '八幡海铃'),
    ('愛音', '爱音', '千早愛音', '千早爱音'), ('燈', '灯', '高松燈', '高松灯'),
    ('楽奈', '乐奈'), ('祥子',), ('そよ', '爽世'), ('睦', '若叶睦', '若葉睦'),
    ('初華', '初华'), ('初音',), ('清告',), ('定治',),
    ('にゃむ', '若麦', '若麥', '祐天寺若麦', '祐天寺若麥'),
    ('まほろ', '茉幌', '滨崎茉幌', '濱崎茉幌'),
)
_OUR_NOTES = re.compile(r'our\s*notes|(?<![a-z0-9])on(?![a-z0-9])')
_WORKS = (
    (_OUR_NOTES, re.compile(r'our\s*notes')),
    (re.compile(r'ガルパ|少女乐团派对|(?<![a-z0-9])gbp(?![a-z0-9])'), re.compile(r'ガルパ|girls band party|gbp')),
)
_SERIES = (
    (re.compile(r'mygo'), re.compile(r"it.s mygo")),
    (re.compile(r'ave\s*mujica|母[鸡雞]卡'), re.compile(r'ave\s*mujica')),
    (re.compile(r'[梦夢]限大|ゆめ∞みた|yumemita'), re.compile(r'ゆめ∞みた|夢限大')),
)
_FILM = re.compile(r'[剧劇][场場]版|[电電]影|映画|前[后後]篇')
_SCREEN = re.compile(r"动画|動畫|アニメ|it.s mygo|第.{1,4}[集話话]|哪一?[集話话]|tv版")
_SCHOOL = r'班[级級]|(?:[几幾哪][个個一]?|同)班|年[级級]|[学學][园園校]|就[读讀]'
_REVERSE_CAST = (r'配(?:的?是)?[谁誰]|配的(?:是)?哪(?:一)?(?:[个個位])?(?:角色|成[员員])|配的角色叫')
_CAST_KEYWORD = (r'声优|聲優|声優|配音|(?<![a-z])cv(?![a-z])|[给給][^，,。?]{1,12}配的音|'
                 r'(?:[谁誰](?:[给給为為是][^，,。?]{1,12})?|是[\w々]{2,10})配的(?=音|呀|呢|[吗嗎嘛吧啊\s,.。?!]|$)|'
                 r'是不是配[\w々]{2,8}的(?=[\s,.。?!]|$)|' + _REVERSE_CAST)
_PROFILE = re.compile(r'兴趣|興趣|爱好|愛好|趣味|生日|喜欢吃|喜歡吃|爱吃|愛吃|食物|' + _CAST_KEYWORD + '|' + _SCHOOL)
_SINGING = re.compile(r'(?:声优|聲優|配音演员)(?:本人|自己|亲自|真[声音的]+)?(?:演?唱|翻唱)')
_SPOILERS = re.compile(
    r'(?:[别別]|不[要想许許用]?|请勿|[无無]|避免|禁止)(?:给我|被|再|带|[要有含]|任何|一点|的|涉及|[剧劇]情){0,3}[剧劇]透|'
    r'(?:别|別|不要|不想|不许)(?:给我|再)?透(?:后面|後面|后续|後續|结局|結局|剧情|劇情)|'
    r'(?:才|刚|只)(?:刚)?(?:看|追)到第?.{1,4}[集话話章]|(?:[没沒未]看|还没追).{0,25}[别別不].{0,4}[讲講说說]|'
    r'(?:[别別]|不要|[请請]勿)(?:再)?往[后後下][讲講说說]|[后後]面(?:的)?(?:先)?(?:[别別]|不要)[讲講说說]|'
    r'[看追](?:了|到)?半[集话話]|'
    r'spoiler[- ]free', re.I)
_REAL_STAGE = re.compile(r'[现現][实實](?:[里中]的?)?[演舞]|[联聯]演|[专專][场場]|演唱[会會]|音[楽樂乐][会會]|[公巡]演|'
                         r'(?<![a-z])(?:[0-9]+(?:st|nd|rd|th)\s*)?live(?![a-z])')
_EXCLUDED_WORK = re.compile(r'(?:不[是问看要含]|并非|排除|[别別][提算])\s*(?:[指说講]的?)?\s*'
                            r'(?:our\s*notes|on(?![a-z])|gbp(?![a-z])|游戏(?:里|中)?|游[戏戲]版|[动動][画畫](?:版)?)')


def avoid_spoilers(text):
    return bool(_SPOILERS.search(text) or (_SCREEN.search(text) and re.search(
        r'[看追](?:了|到)?一半|[没沒未][看追]完|[集话話]的?一半', text)))


_PARTIAL_VIEW = re.compile(
    r'[没沒]|尚未|未[看追补補]|不曾|一半|半[集话話]|[开開][头頭]|[刚剛][开開]始|[前后後]半|分[钟鐘鍾]|'
    r'[预預]告|片[段头尾]|剪[辑輯]|花絮|[节節][选選]|[看追]了[几幾一]|(?:等|想|打算|如果|[准準][备備]).{0,12}[看追补補]完')


def seen_episode_query(text):
    """For a completed TV episode, build one bounded synopsis lookup.

    The speaker may cite a mistaken character or name the next episode as
    off limits. Neither should be a retrieval term.
    """
    text = normalized(text)
    if (not avoid_spoilers(text) or _FILM.search(text)
            or any(pattern.search(text) for pattern, _ in _WORKS)
            or _PARTIAL_VIEW.search(text)
            or re.search(r'原文|原[话話句]|逐字|[台臺][词詞]|[对對]白|日[语語文]|[语語]音|'
                         r'只接梗|不用查|[别別]查|谁说的|谁先|哪[个位]群友|翻.{0,6}记录|你[觉覺]得|最喜[欢歡]', text)):
        return ''
    titles = [match for name, _ in _SERIES if (match := name.search(text))]
    episodes = list(_EPISODE.finditer(text))
    if len(titles) != 1 or not 1 <= len(episodes) <= 2:
        return ''
    if any(not _episode_number(found[1]) for found in episodes):
        return ''
    seen = episodes[0]
    # Require the completion verb to govern this very episode. In
    # particular "看完前五集，想知道第六集" does not authorize episode 6.
    lead = re.sub(r'[\s!《》]', '', text[:seen.start()].replace(titles[0].group(), ''))
    tail = text[seen.end():]
    speaker = r'(?:我|本人)?(?:才|刚刚?|刚才|剛剛?|剛才|已[经經]?|[仅僅只])?(?:完整)?[看追补補]完'
    address = r'(?:taki[,。:]?)?'
    medium = r'(?:[动動][画畫]|tv版)?'
    before = (re.fullmatch(address + speaker + r'了?' + medium, lead)
              and re.match(r'了?(?:[,.。!?:\s]|$)', tail))
    # When the episode comes first, require an actual completion statement.
    # "第三集看完了吗" and "第三集看完再说" don't establish the viewer's progress.
    after = (re.fullmatch(address + medium, lead)
             and re.match(speaker + r'了(?:\s*[,。.!:]|$)', tail.strip()))
    if not (before or after):
        return ''
    if len(episodes) == 2:
        boundary = episodes[1]
        if (_episode_number(boundary[1]) <= _episode_number(seen[1])
                or not re.match(r'^(?:[开開]始|以后|以後|起|之后|之後)?(?:都|先|请|[，,。 ]){0,4}(?:[别別]|不要|请勿)[剧劇]透',
                                text[boundary.end():])):
            return ''
        text = text[:boundary.start()]
    if not re.search(r'[谁誰]|[讲講说說].{0,6}[什啥哪]|是不是|真的吗|[发發]生|[记記]错|[记記]岔|'
                     r'[几幾]年[级級]|[初高][几幾]|[几幾][岁歲]|多大|[什甚]么时候|什麼時候|在哪[里裡儿兒]', text):
        return ''
    return titles[0].group() + ' 动画' + seen.group() + '，别剧透后面'


def _safe_synopsis(question, series, episode, scene, source):
    """Keep direct fact searches inside one approved introduction or one explicitly seen episode."""
    if len(series) != 1 or _FILM.search(question) or source.source_kind != 'official_summary':
        return False
    if episode is None:
        return scene.chapter == '作品导读'
    if len(_EPISODE.findall(question)) != 1:
        return False
    if _PARTIAL_VIEW.search(question):
        return False
    if not re.search(r'(?:看到|看完|追到).{0,16}第|[别不].{0,6}透(?:后面|後面|后续|後續)', question):
        return False
    label = _EPISODE.fullmatch(normalized(scene.chapter))
    return bool(label and _episode_number(label[1]) == episode)


def _stage_question(text):
    if re.search(r'live[ -]*house|ライブハウス|兼职|打工|バイト', text):
        return False
    if _REAL_STAGE.search(text):
        return True
    # A numbered band's show can omit "LIVE" in a comparison. Two release
    # numbers without the band or with record credits don't identify a gig.
    return (any(band.search(text) for band, _ in _SERIES)
            and not re.search(r'专辑|单曲|シングル|アルバム|single|album|(?<![a-z])cd(?![a-z])', text)
            and len(set(re.findall(r'[0-9]+(?:st|nd|rd|th)', text))) > 1)


def screen_titles(text):
    """Use a named adaptation for episode questions, not a mention in another work."""
    if not (_SCREEN.search(text) or _FILM.search(text) or avoid_spoilers(text)):
        return ()
    return tuple(work for name, work in _SERIES if name.search(text))


def _profile_subjects(text):
    """Resolve independent profile fields. Relationship claims stay joint."""
    if subjects := _profile_pages(text):
        return subjects
    if (not _PROFILE.search(text) or _SINGING.search(text) or _EPISODE.search(text)
            or re.search(r'关系|關係|恋爱|官配|亲戚|哪一?[集话話]|原文|[台臺][词詞]|[对對]白|[剧劇]情|'
                         r'故事|羁绊|羈絆|主[线線]|another|第.{1,4}章', text)):
        return ()
    text = ''.join(text.split())
    people = list(cast_subject_groups(text))
    for group in _subject_groups(text):
        if not any(set(group).intersection(person) for person in people):
            people.append(group)
    people.sort(key=lambda group: min(text.index(name) for name in group if name in text))
    return tuple(people) if 2 <= len(people) <= 3 else ()


_LINK_STORY = re.compile(r'羁绊|羈絆|絆ストーリー|キズナ')
_CHAPTER_KINDS = (re.compile(r'主[线線]'), _LINK_STORY, re.compile(r'another'))
_EXCLUSIVE = r'(?:只|仅|僅|限)(?:限|允[许許]|接受|要|看|按|用|[说說]|信|引[用述]?|读|查|提供|[认認]){0,3}'
_OFFICIAL_ONLY = re.compile(_EXCLUSIVE + r'(?:官[方网網]|原作)|官[网網](?:上|里|有|写|的介绍)|'
                            r'(?:别|不要|排除|不用).{0,5}(?:同人|二创|社区|非官方)')
_ORIGINAL_ONLY = re.compile(_EXCLUSIVE + r'(?:官方|原作|正片|日文|游戏|[动動][画畫]){0,2}(?:原文|原[话話]|[台臺][词詞]|[对對]白)')


def _episode_matches(number, label, query):
    if any(_episode_number(n) == number for n in _EPISODE.findall(label)):
        return True
    # Some link-story titles use “愛音&立希1” instead of a numbered subtitle.
    return bool(_LINK_STORY.search(query) and _LINK_STORY.search(label)
                and re.search(rf'(?<!\d){number}(?:$|[\s:：／|｜])', label))


def _profile_match(scene, group):
    title = normalized(scene.title).split('｜', 1)[0]
    return any(name in title for name in group)


_NUMBER = r'[0-9一二三四五六七八九十]+'
_EPISODE = re.compile(rf'第\s*({_NUMBER})\s*[集話话]')
_KINSHIP_PASSAGE = (r'小姨|姨母|祖父|外公|姪|侄女|亲属|親屬|同父异母|同父異母|'
                    r'同母异父|同母異父|妹妹|姉妹|父亲|父親|母亲|母親|[姐姊妹]夫|同[辈輩]')
_CAST_CREDIT = re.compile(r'声优|聲優|声優|配音|キャスト|(?<![a-z])cv(?![a-z])')


# Only expand known catalog entries. Never simplify a free-form question
# into a different name or infer credits from an alias.
_TRADITIONAL = str.maketrans('乐麦滨见萤泽枣樱绘桥长叶仓须贺宫宁丰梦', '樂麥濱見螢澤棗櫻繪橋長葉倉須賀宮寧豐夢')
_PERFORMER = str.maketrans('宮陽澤岡夢結凜々', '宫阳泽冈梦结凛佐')


def _cast_roles():
    # Catalog spellings are lookup keys only. Never infer a performer or
    # a story relationship from the alias table or from a Latin user handle.
    for display, full, aliases in CHARACTER_GROUPS:
        names = {normalized(n) for n in (display, *full, *aliases) if not n.isascii()}
        for group in _STORY_NAMES:
            if names.intersection(group):
                names.update(group)
        names.update(name.translate(_TRADITIONAL) for name in tuple(names))
        yield tuple(sorted(names))


_CAST_ROLES = tuple(_cast_roles())


def cast_subject_groups(text):
    text = ''.join(normalized(text).split())
    return tuple(group for group in _CAST_ROLES if any(len(name)>1 and name in text for name in group))


def unrelated_cast(text):
    """Reject lookalike requests about gameplay, dubbing by fans or a real person."""
    return bool(re.search(r'配的(?:技能|[队隊]|眼[镜鏡]|卡[组組]|[装裝][备備])|同人配音|'
                          r'本人.{0,6}配音演[员員]|[别別不].{0,4}(?:[讲講提查搜]|[说說])(?:声优|聲優|配音)', text))


def cast_question(text):
    text = normalized(text)
    if (not re.search(_CAST_KEYWORD, text) or _SINGING.search(text) or unrelated_cast(text)
            or re.search(r'接梗|假如|仿[写寫]|同人|私下|绯闻|[别別不].{0,4}(?:查|搜)|'
                         r'上[网網]|[联聯][网網]|[动動][画畫]|[剧劇][场場]|[现現][场場]|[语語]版|中配|英配|'
                         r'配[队隊]|技能|[机機]率|最新|[群私]聊|群[友里裡]|[剧劇]透', text)):
        return False
    if not cast_subject_groups(text):
        # An actor lookup needs an explicit work, not a generic "who?".
        return bool(re.search(_REVERSE_CAST, text) and
                    (any(rx.search(text) for rx, _ in _WORKS + _SERIES)
                     or re.search(r'邦邦|バンドリ|bang\s*dream|millsage|一家\s*dumb\s*rock', text)))
    return bool(re.search(r'[谁誰哪各几幾吗嗎?]|什[么麼]|分[别別]|[对對]不[对對]|[记記写寫弄搞颠顛]反|'
                          r'[报報列查填写寫核][下出个個一全对對]|按[顺順]序', text))


def _credited(group, title, passages, *, performer_in=''):
    """The named role and a filled credit must belong to the same entry."""
    for passage in passages:
        for raw in (passage.text_ja, passage.translation or ''):
            for line in re.split(r'[\n。;；!?！？]', normalized(raw)):
                for marker in _CAST_CREDIT.finditer(line):
                    role = ''.join(line[:marker.start()].split()).rstrip('([【「:')
                    role = role.removesuffix('的').removesuffix('の').removesuffix('役')
                    if not (any(role.endswith(name) for name in group) or
                            not role and cast_subject_groups(title)==(group,)):
                        continue
                    value = line[marker.end():].lstrip(':.=「【[ (是为為は')
                    if re.match(r'[^\W\d_]', value) and not re.match(r'谁|誰|未公布|未公开|未発表|未定|待定|不明|暂无|tba\b', value):
                        if performer_in:
                            # The requested performer must match the credited
                            # name, never a mention elsewhere in the profile.
                            name = re.split(r'[、,，。;；()（）【】|/」]', value)[0]
                            name = ''.join(name.strip().split()).translate(_PERFORMER)
                            if len(name) < 2 or name not in performer_in:
                                continue
                        return True
    return False


_WATCH_ORDER = re.compile(r'(?:观[看影]|觀看|先看|補番|补番|[动動][画畫]).{0,6}(?:[顺順]序|次序)|先看哪')
_STORY_COUNT = re.compile(r'(?:主[线線]|[剧劇]情|故事)[^第]{0,10}(?:多少|[几幾])\s*[话話]')
_LOCATE_EPISODE = re.compile(r'(?:哪一?|第\s*[几幾])\s*[集话話]')
_CLASSMATES = re.compile(r'同班|同じクラス')
_SONG_NAMES = (re.compile(r'春日影'), re.compile(r'[詩诗]超[絆绊]'))
_DEBUT = re.compile(r'(?:初次|第一次|首次)演出|初演|初ライブ')
_PLAY = r'(?:演(?:奏|出)?|唱)(?:了|过|過|的)?\s*《?'


_DESIGN = re.compile(r'衣服|服[装裝]|衣[装裝]|[视視][觉覺][图圖]|[乐樂][队隊]形象|ビジュアル')
_PROFILE_SOURCE = re.compile(r'角色(?:介[绍紹]|[页頁]|[资資]料|[档檔]案)|人物(?:介[绍紹]|[档檔]案)|人[设設]')


_BAND_LABELS = (
    ('mygo',), ('ave mujica', 'avemujica', '母鸡卡', '母雞卡'),
    ('夢限大', '梦限大', 'ゆめ∞みた', 'yumemita'), ('millsage', '茉团', '茉團'),
    ('一家dumb rock', '一家 dumb rock', '一家团', '一家團'),
)


def _band_pages(text):
    """Only use band introductions for explicit ON line-up or style questions."""
    if not (_OUR_NOTES.search(text)
            and re.search(r'[乐樂][队隊](?:[简簡]介|介[绍紹]|[档檔]案|[风風]格)|'
                          r'(?:曲[风風]|音[乐樂][风風]格|成[员員]分工)', text)):
        return ()
    if re.search(r'[剧劇]情|[动動][画畫]|哪一?[集話话]|[现現][场場]|[声聲][优優]|配音|私下|[见見]面|同人|演唱[会會]', text):
        return ()
    groups = tuple(group for group in _BAND_LABELS if any(alias in text for alias in group))
    return groups if len(groups) <= 3 else ()


_INTRO_PAGE = re.compile(r'[简簡]介|(?:[学學]校|生日|[兴興]趣|[爱愛]好|食物).{0,3}[栏欄]|(?:各自|[她他][俩倆们們]|[这這那][页頁]|角色|人物)的?介[绍紹]|'
                         r'(?:人物|角色)(?:[页頁]|[档檔]案).{0,12}(?:[写寫]|[说說]|列|提到)')


def _profile_pages(text):
    """Questions about the text of a profile need evidence from that page alone."""
    if (not _INTRO_PAGE.search(text) or _EPISODE.search(text) or _SINGING.search(text)
            or re.search(r'同人|二[创創]|恋爱|官配|亲戚|[关關]系[图圖]|[动動][画畫]|'
                         r'[台臺][词詞]|[对對]白|[剧劇]情|故事|[羁羈][绊絆]|主[线線]|'
                         r'自己[写寫]|[帮幫]我[写寫]|[编編][写寫]|[别別]看|不要看|不(?:是|想)?[问問]|哪一?[集話话]|'
                         r'私[聊下]|私信|朋友的|自[编編]|自我[简簡]介', text)):
        return ()
    groups = cast_subject_groups(text)
    return groups if 1 <= len(groups) <= 3 else ()


def cross_reference(text):
    """Narrow a specific public reference to its own source, not all story scenes."""
    text = normalized(text)
    if (_DESIGN.search(text) and _SCREEN.search(text) and any(n.search(text) for n, _ in _SERIES)
            and any(n.search(text) for n, _ in _WORKS)
            and re.search(r'看得?到|有[没沒]有|[联聯][动動]|[吗嗎?]|同款|一[样樣]', text)):
        return '作品联动公告'
    if _band_pages(text):
        return '乐队介绍'
    if _profile_pages(text):
        return '角色介绍'
    if (_PROFILE_SOURCE.search(text) and cast_subject_groups(text)
            and re.search(r'[传傳][闻聞]|听说|聽說|[实實][锤錘]|[写寫]了|真的[吗嗎]', text)):
        return '角色介绍'
    return ''


def story_reference_question(text):
    """Recognize a request for a specific source, not commentary about a show."""
    text = normalized(text)
    if avoid_spoilers(text) or re.search(
            r'接梗|随便聊|好看[吗嗎]|你[觉覺]得|[你妳].{0,6}(?:喜[欢歡]|[怎咋]么看|最爱)|最喜[欢歡]|假[如设設]|'
            r'[陪跟和]我|[一块起]看|[谁誰]想看|仿[写寫]|改[写寫编編]|[编編]句|脑补|创作|写个|写一|'
            r'(?:[别別]|不要|不用|不必|不想).{0,6}(?:查|搜|[讲講说說]|解[释說说])|'
            r'保底|抽卡|招募|卡池|生日(?:限定|纪念|紀念)?[池卡]|[谱譜]面|[难難]度|卡[片牌]?技能|'
            r'上[网網]|[联聯][网網]|官[网網]|最新|首[播放]|[几幾]点|什么时候|[网網][站頁页]|哪里看|群[里裡友]|我们群', text):
        return False
    adaptation = any(name.search(text) for name, _ in _SERIES)
    game = any(name.search(text) for name, _ in _WORKS)
    if cross_reference(text):
        return True
    if (adaptation and _WATCH_ORDER.search(text)) or (game and _STORY_COUNT.search(text)):
        return True
    if adaptation or game:
        if _LOCATE_EPISODE.search(text):
            return True
        if _EPISODE.search(text):
            return bool(re.search(r'[讲講说說唱演写寫做弹彈了].{0,4}(?:什[么麼]|啥|哪)|[发發]生|[剧劇]情|'
                                  r'[谁誰](?:在|负责|[写寫演唱弹彈说說问問]|[对對跟和]|出[演场場])|'
                                  r'[内內]容|[台臺][词詞]|[对對]白|[说說].{0,10}[吗嗎?]|原文|[概简簡]述', text))
    return bool(_PROFILE.search(text) and re.search(r'各|分[别別]|哪|什[么麼]|[谁誰]|[吗嗎?]', text)
                and _profile_subjects(text))


_FIELDS = (
    (_SCHOOL, r'[学學][园園校]|高校|[中高]等部|アカデミー|オンラインコース|同班|同じクラス|\d[-－][a-z]'),
    (_WATCH_ORDER, r'续篇|續篇|続編|先看|观看顺序|观看次序'),
    (_STORY_COUNT, r'(?:共|各有|全|合计|总计)\s*[0-9]+\s*[话話]'),
    (r'生日|誕生日|诞生日', r'誕生日|诞生日|生日'),
    (r'喜欢吃|喜歡吃|爱吃|愛吃|喜欢的食物|喜歡的食物|好きな食べ物',
     r'喜欢吃|喜歡吃|爱吃|愛吃|喜欢的食物|喜歡的食物|好きな食べ物|好物'),
    (r'兴趣|興趣|爱好|愛好|趣味', r'[兴興]趣[是为為在:]|[爱愛]好|趣味'),
    (r'打工|兼职|兼職|バイト', r'打工|兼职|兼職|バイト|勤務'),
    (r'咖啡|拉花|ラテアート', r'咖啡|拉花|ラテアート|コーヒー'),
    (r'作曲', r'作曲'),
    (r'作词|作詞', r'作词|作詞'),
    (_CAST_KEYWORD, _CAST_CREDIT),
    (_DESIGN, _DESIGN),
    (r'什么关系|什麼關係|关系怎么|關係怎麼', r'同じクラス|同級生|同班|同学|同學|相处|相處|搭档|搭檔|情侣|付き合|' + _KINSHIP_PASSAGE),
    (r'官配|官方情侣|(?:海希|希海).{0,10}官宣', r'同じクラス|同級生|同班|同学|同學|相处|相處|搭档|搭檔|情侣|付き合'),
    (r'[辈輩][分份]|亲属关系|親屬關係|血[缘緣]|外祖父|(?:父亲|父親|爸爸|母亲|母親|妈妈|媽媽)(?:是)?(?:谁|誰)',
     _KINSHIP_PASSAGE),
    (r'小姨|姨妈|姨媽|姨母', r'小姨|姨妈|姨媽|姨母|姪|侄女|同父异母|同父異母'),
    (r'(?:差|隔)(?:了)?[几幾][辈輩]|[姐姊妹]夫',
     r'同[辈輩]|[姐姊妹]夫|小姨子|姪|侄女|同父异母|同父異母'),
    (r'真正的|本来的|本來的|本名|真名|同一(?:个|個)?人|名[义義].{0,8}出道',
     r'本名|真名|妹妹|姉妹|借用.{0,8}名|冒名|冒用|名乗|以.{0,12}(?:之名|的名字)'),
    (r'[见見][过過]|[见見]面|碰[过過]面|[说說](?:[过過])?[话話]|交[谈談]',
     r'[见見]面|碰面|当面|當面|交[谈談]|会った|会う|向[^，。]{1,15}(?:透露|坦白)'),
    (r'(?:在哪|哪[里裡]|何[处處]).{0,24}(?:[见見]面|[说說](?:[过過])?[话話]|交[谈談])',
     r'会[场場]|[现現][场場]|開業|揭幕|活动上|活動上'),
    (r'(?:知道|知[晓曉]|得知).{0,22}(?:身世|出身|冒名|借用.{0,9}(?:名|身份))',
     r'(?:(?:听|聽)(?:完|到)|知[晓曉]|得知|才知道|听说|聽說|被告知).{0,18}(?:身世|出身|冒名|借用)'),
    (r'对.{0,8}(?:特别|特別)|對.{0,8}(?:特别|特別)', r'甘い|更宽容|更寬容|特别|特別|偏心'),
    (r'一辈子乐队|一輩子樂隊|一生.{0,5}バンド', r'一辈子.{0,4}乐队|一輩子.{0,4}樂隊|一生.{0,5}バンド|一直.{0,5}乐队'),
    (r'羁绊|羈絆|キズナ', r'羁绊|羈絆|キズナ'),
)
_FIELDS = tuple((re.compile(question), re.compile(content)) for question, content in _FIELDS)
_SOURCE_PRIORITY = {'official_original': 0, 'official_summary': 1}
_STORY_REGIONS = (
    (re.compile(r'日服|(?<!\w)jp(?!\w)'), 'jp'),
    (re.compile(r'国际服|國際服|台服|臺服|(?<!\w)intl(?!\w)'), 'intl'),
    (re.compile(r'国服|國服|港服|(?<!\w)(?:hk|tw)(?!\w)'), 'tw'),
    (re.compile(r'韩服|韓服|(?<!\w)kr(?!\w)'), 'kr'),
    (re.compile(r'英服|美服|欧服|歐服|(?<!\w)en(?!\w)'), 'en'),
)


def _story_region(source):
    if normalized(source.work) != 'bang dream! our notes':
        return None
    match = re.match(r'https://haneoka\.org/(jp|intl)/', source.uri)
    return match[1] if match else None


def _episode_number(value):
    if value.isdecimal():
        return int(value)
    digits = '零一二三四五六七八九'
    before, tens, after = value.partition('十')
    if {before, after} <= (set(digits) | {''}):
        if tens:
            return (digits.index(before) if before else 1) * 10 + (digits.index(after) if after else 0)
        return digits.index(before)
    return None


def _subject_groups(rewritten):
    names = re.sub(r'初音(?:未来|未來)', '', rewritten)
    return tuple(group for group in _STORY_NAMES if any(name in names for name in group))


def chapter_numbers(text):
    return {_episode_number(number) for number in re.findall(rf'第\s*({_NUMBER})\s*章', normalized(text))}


def chapter_subject_query(rewritten, participants):
    """Preserve scene-level fact constraints when looking inside an already pinned source and chapter."""
    groups = _subject_groups(rewritten)
    subjects = [group[0] for group in groups]
    if 'mygo' in rewritten and not subjects:
        subjects.append('mygo')
    subjects.extend(re.findall(r'《[^》]{2,80}》', rewritten))
    episode = _EPISODE.search(rewritten)
    if episode:
        subjects.append(episode.group())
    # For names outside the known groups, the search only has lexical scores.
    # Preserve literal cast identities corroborated by the seed and request.
    extra_cast = frozenset(name for name in participants if normalized(name) in rewritten
                           and not any(alias in normalized(name) for group in groups for alias in group))
    return ' '.join([*subjects,*sorted(extra_cast)]), extra_cast


def _fact_score(scene, source, query, needles, groups, work, regions, episode, facets):
    title = normalized(scene.title)
    chapter = normalized(scene.chapter)
    if work and not work.search(normalized(source.work)):
        return None
    if regions and _story_region(source) not in regions:
        return None
    locating = _LOCATE_EPISODE.search(query)
    if episode is not None and not _episode_matches(episode, chapter + ' ' + title, query):
        return None
    if (episode is not None or locating) and '主线' in chapter:
        if any(band.search(query) and not band.search(title) for band, _ in _SERIES):
            return None

    # The first passage of the IP reference records is the actual summary.
    # Their later fields contain citation inventories, negative examples and
    # collection notes, which can mention subjects absent from the summary.
    passages = scene.utterances[:1] if scene.scene_id.startswith('bdip-') else scene.utterances
    body = normalized(' '.join(passage.text_ja + ' ' + (passage.translation or '') for passage in passages))
    # Matching a different profile field or another role's generic CV label
    # cannot establish a credit. Unresolved roles need a public cast list.
    if _DESIGN in facets and work and _SCREEN.search(query):
        # An animation tie-in can establish a design change only for the
        # named band. A matching outfit alone says nothing about the plot.
        if (not _DESIGN.search(body) or not _SCREEN.search(chapter + body)
                or not all(not name.search(query) or name.search(title + body) for name, _ in _SERIES)):
            return None
    if _CAST_CREDIT in facets:
        # A checked, explicitly unlisted field can answer a question about
        # the profile page. Silence in an excerpt cannot establish absence.
        unlisted = (scene.chapter == '人物介绍' and source.source_kind == 'official_summary'
                    and len(groups) == 1 and _profile_match(scene, groups[0])
                    and re.search(r'官[网網]|角色[页頁]|(?:cv|配音|声优|聲優)\s*[栏欄]|(?:是否|有[没沒]有)列[出明]', query)
                    and re.search(r'(?:角色[页頁]|官[网網])未(?:另|单独)?列(?:出)?\s*(?:cv\b|配音)', body))
        if not groups and re.search(_REVERSE_CAST, query) and scene.chapter == '人物介绍':
            actors = ''.join(query.split()).translate(_PERFORMER)
            roles = cast_subject_groups(title)
            if (source.source_kind not in _SOURCE_PRIORITY or len(roles) != 1
                    or not _credited(roles[0], title, passages, performer_in=actors)):
                return None
        elif not unlisted and (not groups or source.source_kind=='fan_analysis' or not _CAST_CREDIT.search(body)
                               or not all(_credited(group,title,passages) for group in groups)):
            return None
    labels = ' '.join((title, chapter, *(normalized(name) for name in scene.participants)))
    if _CLASSMATES in facets:
        # Scene participants can include unrelated classmates. A joint
        # source needs the named people and the relation in one sentence.
        if not any(_CLASSMATES.search(line) and all(any(alias in line for alias in group) for group in groups)
                   for line in re.split(r'[。！？!?;；\n]', body)):
            return None
    if any(song.search(query) and not song.search(labels + ' ' + body) for song in _SONG_NAMES):
        return None
    named_titles = re.findall(r'《([^》]{2,80})》', query)
    if any(name not in labels + ' ' + body for name in named_titles):
        return None
    if any(not any(name in labels or name in body for name in group) for group in groups):
        return None
    if ('mygo' in query and not groups and 'mygo' not in labels + ' ' + body + ' ' + normalized(source.work)
            and not re.search(r'ave\s*mujica|夢限大', query)):
        return None
    covered = sum(bool(facet.search(body)) for facet in facets)
    # A named profile cannot cover an absent field. A story excerpt can be a
    # candidate for a named chapter or link story even if little text is kept.
    if facets and not covered and not (work and any(facet.search(title) for facet in facets)):
        return None
    haystack = labels + ' ' + body
    words = terms(haystack)
    score = sum(min(count, words[term]) * (2 if len(term) > 2 else 1) for term, count in needles.items())
    if not score and not covered:
        return None
    score += 8 * sum(any(name in title for name in group) for group in groups)
    main_title = re.split(r'[|｜／]', title, maxsplit=1)[0].strip()
    if len(main_title)>=4 and main_title in query:
        score += 12
    # Only promote a source after subject, scope and topic have matched.
    # Lexical scoring still decides among equally suitable sources.
    if locating:
        # A guide may mention an episode in passing. Prefer the episode
        # itself for TV, but keep non-numbered game stories in contention.
        if not work and _EPISODE.search(chapter):
            score += 10
        for song in _SONG_NAMES:
            if not song.search(query):
                continue
            if re.search(r'(?:是|叫|名[为為])\s*《?' + song.pattern, query) and song.search(title):
                score += 8
            if re.search(_PLAY + song.pattern, query) and re.search(_PLAY + song.pattern, body):
                score += 12
        if '主线' in chapter and _DEBUT.search(query):
            # A main story may cover both the current band and a former
            # band. A promise to perform is insufficient to locate a show.
            debut = re.search(r'(crychic\s*)?(?:初演|初ライブ|首次演出).{0,12}(?:成功|开始|開始|登台)', body)
            if not debut or bool(debut[1]) != ('crychic' in query):
                return None
    priority = _SOURCE_PRIORITY.get(source.source_kind, 2) if covered or episode is not None or work else 2
    return -covered, priority, -score, scene.scene_id


def search_scenes(bundle:StoryBundle,query,filters=None,*,limit=6,excluded_sources=(),facts_only=False,
                  pinned_source_id=None,required_participants=()):
    require(isinstance(query,str) and 0<len(query.strip())<=300,'story_query')
    require(type(limit) is int and 1<=limit<=10,'story_limit')
    filters={} if filters is None else filters
    require(isinstance(filters,dict) and set(filters)<={'work','source_kind','character','source_id','chapter'},'story_filter')
    require(all(isinstance(value,str) and 0<len(value)<=100 for value in filters.values()),'story_filter')
    if facts_only:
        question = normalized(query)
        expanded = _PAIR_NAMES.sub('八幡海鈴 椎名立希', question)
        trace = [{'from': name, 'to': '八幡海鈴 椎名立希'}
                 for name in dict.fromkeys(_PAIR_NAMES.findall(query))]
        father_roles = dict.fromkeys(_SAKIKO_FATHER.findall(expanded))
        if father_roles:
            expanded = _SAKIKO_FATHER.sub('豐川清告', expanded)
            trace.extend({'from': role, 'to': '豐川清告'} for role in father_roles)
        rewritten, alias_trace = rewrite(expanded, bundle.aliases)
        trace.extend(alias_trace)
        groups = _subject_groups(rewritten)
        requested = _EXCLUDED_WORK.sub('', rewritten)
        work = next((target for pattern, target in _WORKS if pattern.search(requested)), None)
        if not work and _stage_question(requested) and not _SCREEN.search(requested):
            work = re.compile(r'现实演出|現実|演唱会|公演|ライブ|(?<![a-z])live(?![a-z])')
        regions = tuple(region for pattern, region in _STORY_REGIONS if pattern.search(rewritten))
        episode_match = _EPISODE.search(rewritten)
        episode = _episode_number(episode_match[1]) if episode_match else None
        official_only = bool(_OFFICIAL_ONLY.search(question))
        original_only = bool(_ORIGINAL_ONLY.search(question))
        # A numbered main story and a link story can share a cast and number.
        # Category overviews, on the other hand, may name several kinds.
        chapter_kind = None
        if episode is not None or _LOCATE_EPISODE.search(question) or re.search(r'原文|[台臺][词詞]|[对對]白', question):
            chapter_kind = next((kind for kind in _CHAPTER_KINDS if kind.search(rewritten)), None)
        facets = tuple(content for pattern, content in _FIELDS if pattern.search(question)
                       and not (content is _CAST_CREDIT and _SINGING.search(question)))
        if _PROFILE_SOURCE.search(question) and not facets and (roles := cast_subject_groups(rewritten)):
            groups = roles
        if _CAST_CREDIT in facets and unrelated_cast(question):
            facets = tuple(f for f in facets if f is not _CAST_CREDIT)
            if not facets:
                return {'query_rewrites': trace, 'rewritten_query': rewritten, 'total_matches': 0,
                        'truncated': False, 'scenes': []}
        if _CAST_CREDIT in facets:
            groups = cast_subject_groups(rewritten) or groups
        series = () if work or chapter_kind or _WATCH_ORDER.search(requested) else screen_titles(requested)
        bands = profiles = ()
        if not (episode or series or pinned_source_id):
            bands = _band_pages(rewritten)
            profiles = bands or _profile_subjects(rewritten)
        intro = avoid_spoilers(question)
        separate = len(profiles) or (len(series) if len(series) > 1 and episode else 0)
    else:
        rewritten,trace=rewrite(query,bundle.aliases)
    needles=terms(rewritten);excluded=set(excluded_sources)
    required_participants=frozenset(required_participants)
    sources={source.source_id:source for source in bundle.sources}
    scored=[]
    grouped = {}
    classmates = []
    for scene in bundle.scenes:
        source=sources[scene.source_id]
        if scene.source_id in excluded:continue
        if pinned_source_id is not None and scene.source_id != pinned_source_id:continue
        if not required_participants.issubset(scene.participants):continue
        # The published expression namespace contains original dialogue
        # examples. Those examples are useful for tone, never story evidence.
        if facts_only and scene.scene_id.startswith('taki-expression-guide-'):continue
        match_values={'work':source.work,'source_kind':source.source_kind,'source_id':source.source_id,'chapter':scene.chapter}
        if any(normalized(value)!=normalized(match_values[key]) for key,value in filters.items() if key!='character'):continue
        if 'character' in filters:
            character,_=rewrite(filters['character'],bundle.aliases)
            if not any(character==normalized(name) for name in scene.participants):continue
        if facts_only:
            if original_only and source.source_kind != 'official_original':
                continue
            if official_only and source.source_kind not in _SOURCE_PRIORITY:
                continue
            if chapter_kind and not chapter_kind.search(normalized(scene.chapter)):
                continue
            subject = 0
            local_groups = groups
            if intro and not _safe_synopsis(requested, series, episode, scene, source):
                continue
            if series:
                name = normalized(source.work)
                subject = next((i for i, pattern in enumerate(series) if pattern.search(name)), None)
                if subject is None or bool(_FILM.search(name)) != bool(_FILM.search(rewritten)):
                    continue
            if profiles:
                # Some editions document classmates together, with no
                # separate biography for one of the people being compared.
                if '同班' in question and scene.chapter != '人物介绍':
                    rank = _fact_score(scene, source, rewritten, needles, profiles, work, regions, episode,
                                       (_CLASSMATES,))
                    if rank is not None:
                        classmates.append((rank, scene))
                if scene.chapter != ('乐队介绍' if bands else '人物介绍') or source.source_kind not in _SOURCE_PRIORITY:
                    continue
                subject = next((i for i, group in enumerate(profiles) if _profile_match(scene, group)), None)
                if subject is None:
                    continue
                local_groups = (profiles[subject],)
            rank = _fact_score(scene, source, rewritten, needles, local_groups, work, regions, episode, facets)
            if rank is not None:
                if separate:
                    grouped.setdefault(subject, []).append((rank, scene))
                else:
                    scored.append((rank, scene))
            continue
        # Translation helps finding Japanese original but never replaces its layer.
        haystack=' '.join((scene.title,scene.chapter,*scene.participants,
                          *(utterance.text_ja for utterance in scene.utterances),
                          *(utterance.translation or '' for utterance in scene.utterances)))
        words=terms(haystack)
        score=sum(min(count,words[term])*(2 if len(term)>2 else 1) for term,count in needles.items())
        if rewritten in normalized(haystack):score+=8
        if score:
            scored.append(((-score, scene.scene_id),scene))
    scored.sort(key=lambda row:row[0])
    coverage = {}
    if classmates and len(grouped) < separate:
        scored.append(min(classmates, key=lambda row: row[0]))
    elif facts_only and separate:
        # One candidate per requested subject before alternate readings. Only
        # explicitly read handles count as evidence in the chat controller.
        for key in sorted(grouped):
            scored.append(min(grouped[key], key=lambda row: row[0]))
        coverage = {'subject_count': separate}
    return {'query_rewrites':trace,'rewritten_query':rewritten,'total_matches':len(scored),**coverage,
            'truncated':len(scored)>limit,'scenes':[row[1] for row in scored[:limit]]}


def scene_data(scene,source):
    return {'scene_id':scene.scene_id,'source_id':scene.source_id,'title':scene.title,'chapter':scene.chapter,
            'locator':scene.locator,'participants':list(scene.participants),'story_time':scene.story_time,
            'utterances':[asdict(utterance) for utterance in scene.utterances],
            'source_kind':source.source_kind,'work':source.work,'medium':source.medium,'server':_story_region(source),
            'language':source.language,'source_uri':source.uri,
            'source_version':source.version,'source_content_sha256':source.content_sha256,
            'published_at':source.published_at,'acquired_at':source.acquired_at,
            'use_scope':source.use_scope,'coverage_note':source.coverage_note}
