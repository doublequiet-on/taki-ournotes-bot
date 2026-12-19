# L3: Bounded lexical index, optional semantic vectors, ranking and evidence serialization.
# Pos: Query knowledge retrieval. Encoder/cache are injected; no source or network imports.
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, replace
from functools import cached_property
import hashlib
import json
import math
import re
import unicodedata

from ..domain.knowledge import EvidenceChunkV1, KnowledgeError, SemanticEncoder

CHUNK_CHARS = 360
MAX_CHUNKS = 2_000
# Candidate retrieval threshold measured on isolated Chinese paraphrases;
# this is not a factual-confidence score. Real content is evaluated in package 5.
SEMANTIC_FLOOR = 0.50


def normalized(text):
    return unicodedata.normalize('NFKC', text).casefold()


# Only rewrite a search copy. These terms link ON UI vocabulary to the
# Chinese section headings. Do not use them to infer scope or change facts.
_CHAT_TERMS = (
    ('ライブスキップ|スキップ|掃蕩|扫荡|跳過', '演出跳过'),
    ('チャレンジライブ', '挑战演出'), ('フリーライブ', '自由演出'),
    ('未プレイ|未打过|没打过|沒打過|沒玩過|没玩过', '未游玩'), ('報酬|獎勵', '奖励'), ('スコアランク', '评分档'),
    ('スナップ|snapshots?|(?<!榜)(?<!榜单)(?<!榜线)(?<!排名)(?<!数据)(?<!缓存)(?<!历史)快照', '留影'), ('バンド評価値|band rank', '乐队评价值'),
    ('メンバー|成員', '成员'), ('未所持', '缺少'),
    ('撃奏アリーナ', '激奏竞技场'), ('シーズンミッションパス|通行證', '赛季任务通行证'),
    ('ピック(?!アップ)', '拨片'), ('ガチャチケット|轉蛋券|保底票', '抽卡券'),
    # A ticket already exchanged is governed by its usage window, not the shop deadline.
    ('(?<!已)(?<!已經)兌換', '兑换'), ('終了時刻', '结束'), ('過期', '过期'), ('補償', '补偿'),
    ('編成シミュレーター|组队器|配隊器|配队器|team builder', '配队工具'),
    ('(?:配[队隊]|[队隊]伍|[阵陣]容).{0,40}(?:全局|理[论論]|[证證]明|保[证證]).{0,6}最[优優佳强強]', '证明最优'),
    ('所持カード|卡牌範圍|持有卡牌', '我的卡牌'), ('衝榜', '冲榜'), ('記錄|紀錄', '纪录'),
    ('(?:自己|我)(?:有|抽到|持有|已有)?的卡.{0,16}(?:配队|目标|队伍|范围|录入|网站)', '我的卡牌'),
    ('(?:[上本这当]期|挑战|没打过|没玩过).{0,20}跳(?:了|掉|过|能|给|按|算|有|完|$)', '演出跳过'),
    ('(?:配[队隊]|羽丘|haneoka).{0,40}(?:指定|固定|强制|锁定).{0,8}留影', '必选留影'),
    ('(?:配[队隊]|羽丘|haneoka).{0,40}(?:指定|固定|强制|锁定).{0,8}成[员員]', '必选成员'),
    ('必帶|必带|鎖定', '必选'), ('(?:歌|曲|演出)(?:直接)?跳(?:了|过|過)', '演出跳过'),
    ('(?:上季|上赛季|赛季|兑换|換好|换好).{0,8}(?:券|票).{0,10}(?:作废|过期|失效|有效|用到|到期)', '使用期限'),
    ('(?:券|票).{0,6}抽.{0,6}卡|(?:券|票).{0,6}卡池', '招募券'),
    ('受け取り忘|受け取り損|受け取っていな|忘了領|忘记领|忘領|未受取', '尚未领取'),
    # Player descriptions of site tasks should find the matching controls.
    # A score discrepancy alone does not identify which setting caused it.
    ('(?:[网網][页頁站]|工具|配[队隊]).{0,24}(?:打出[来來]|[实實][际際]打|[实實]打).{0,14}(?:差|不同|不一[样樣])', '配队结果'),
    ('(?:配[队隊]|[编編][队隊]|[编編]成).{0,28}(?:[选選][歌曲]|指定.{0,6}[谱譜]面|挑[难難]度|固定.{0,8}曲)', '选择乐曲'),
    ('自有卡|自己有的卡|[已持]有的卡', '我的卡牌'), ('活[动動][奖獎]品', '活动奖励'),
    ('(?:必[须須][带帶].{0,8}留影|留影.{0,8}必[须須][带帶]).{0,12}(?:[开開][关關]|[设設]置|[哪怎])', '必选留影'),
    # A request for more than one control may omit the tool name entirely.
    ('(?:指定|固定|[锁鎖]定)(?:一[张張]|这[张張])?留影.{0,26}(?:[哪怎]|入口|地方|[设設]置)', '必选留影'),
    ('(?:指定|固定)(?:一首|这首)?(?:[乐樂]曲|歌曲).{0,24}(?:[哪怎]|入口|地方|[设設]置)', '选择乐曲'),
    ('微操|[触觸][发發][时時][机機]|提前[触觸][发發]|[断斷][连連]|松手|[释釋]放[条條]件', '触发 释放 持续 判定 扩窗 激奏'),
    ('[贴貼][纸紙]|sp[机機]制|sp[贴貼][纸紙]|(?<![市水油矿])井(?![号號字盖蓋])|[换換]卡|ssr碎片|碎片商店|[满滿]破|突破', '兑换 点数 交换所 抽卡 概率 保底 突破 碎片'),
)


def chat_search_terms(query, *, question=''):
    """Bounded query expansion for chat, after determining the original scope."""
    # A bot address in a website request is not a character lookup.
    if re.search(r'网站|網站|羽丘站|haneoka', query, re.I):
        query = re.sub(r'^\s*(?:taki|立希)[，,：:\s]*(?=介绍|介紹|[请請]问|帮我|[我咱]们|网站|網站|[说說][说說])',
                       '', query, flags=re.I)
    folded = normalized(query)
    extra = [term for pattern, term in _CHAT_TERMS if term not in folded and re.search(pattern, folded)]
    # Tool rewrites can accidentally drop the game in a comparison.
    # Restore only an explicitly named title, never the rest of the message.
    if question and not OTHER_RHYTHM_GAME.search(folded):
        original = normalized(question)
        if (re.search(r'(?<![a-z])on(?![a-z])|our\s*notes', original)
                and not re.search(r'不[要用问問是看]|[别別](?:拿|[说說]|[提比])|排除|只[问問看]', original)):
            extra.extend(label for pattern, label in _COMPARISONS if pattern.search(original))
    if re.search(r'混\s*fr(?![a-z])|混フレ', folded) and 'arcaea' not in folded:
        extra.append('混合声部')
    if '照片' in folded and '留影' not in folded and re.search('乐队|评价|成员卡|育成', folded):
        extra.append('留影')
    if ('拨片' not in folded and re.search(r'(?<![a-z])picks?(?![a-z]|[\s-]+up|\s*[谁誰])', folded)
            and re.search(r'[赛賽]季|[竞競]技[场場]|激奏|[余餘][额額]|[兑兌][换換]|arena|season|(?<![a-z])s\d', folded)):
        extra.append('拨片')
    if seasons := _unclaimed_seasons(folded):
        extra.extend(number for number in sorted(seasons) if number.lower() not in folded)
        if '未领取' not in folded:
            extra.append('未领取')
    # A more specific match already includes e.g. 成员 inside 必选成员.
    terms = dict.fromkeys(extra)
    specific = [term for term in terms if not any(term != other and term in other for other in terms)]
    expanded = ' '.join([query, *specific])
    return expanded if len(expanded) <= 500 else query


# These checks only report missing literal conditions. A hit still needs its
# surrounding rule, date and server. Do not infer that a feature is impossible.
_SEASON = re.compile(r'(?:(?<![a-z0-9])s(?:eason)?|[赛賽]季)\s*(\d{1,3})(?!\d)|第?\s*(\d{1,3})\s*[赛賽]季')
_SEASON_CN = re.compile(r'第\s*([一二三四五六七八九十])\s*[赛賽]季')


def _seasons(text):
    values = {'S'+(a or b) for a, b in _SEASON.findall(text)}
    values.update('S'+str('一二三四五六七八九十'.index(n)+1) for n in _SEASON_CN.findall(text))
    values.update('S'+n for n in re.findall(r'(?:[竞競]技[场場]|激奏舞台)\s*第?\s*(\d{1,3})\s*期', text))
    return values


_NUMBER = r'(?<![第\d零一二三四五六七八九十两兩百千万])(?:\d+(?:\.\d+)?|[零一二三四五六七八九十两兩百千万]+)'
_COUNT = r'(?<![好哪这這那])(?:几|幾|多少)\s*'
# Match controls in passages themselves. Page-level tags often name every
# setting, even on chunks that only explain how score estimates work.
_CONTROLS = ('必选成员', '必选留影', '多曲设置', '多曲平均最优', '各曲分别配队', '选择乐曲', '卡牌范围', '录入卡牌')
_RESET = r'(?:刷新|重置|リセット)'
_CLOCK = r'(?:\d{1,2}:\d{2}|[零一二三四五六七八九十\d]+[点點時时])'
_DAY = r'(?:每[天日]|(?:[周週]|星期)[一二三四五六日天]|\d{1,2}[日号號])'
_MISSING_MEMBER = (
    r'(?:[没沒]有?|缺(?:少|的是)?|未|[无無]|不)(?:[拥擁]有|持有|[获獲]得|[拿抽]到|解[锁鎖])?'
    r'(?:[对對][应應]的?|[该該]|[这這那]个(?:角色的)?)?成[员員]|'
    r'メンバー(?:を|が)?(?:未所持|いな|いません|所持していな)')


_TICKET_SEASON = re.compile(r'(?<![a-z0-9])s\s*(\d{1,3})(?!\d)(?=[^。!?;,、\n]{0,14}[券票])')
_USE_WINDOW = r'可用至|使用期限|失效|作废|有[效効]期|有效至|到期|过期|過期'
_USE_LABEL = '到手后的使用期限'


_CONDITIONS = (
    ('兑换期限', r'(?:兑换|兌換|换到|换券).{0,6}(?:截止|期限|最晚|到期|哪天)|最晚.{0,8}换', r'兑换|兌換|交換'),
    (_USE_LABEL, r'使用期限|可用至|用到哪天|(?:换好|换了|背包|到手|已兑换).{0,12}(?:作废|有效|到期|过期|留到)|'
     r'[券票].{0,10}(?:抽卡|用券|使用|能用).{0,6}(?:最后一天|截止|期限|哪天|几号)', _USE_WINDOW),
    ('分解', r'分解|拆解', r'分解|拆解'),
    ('星石', r'星石', r'星石|スター'),
    ('会员', r'[会會][员員]', r'[会會][员員]|メンバーシップ'),
    ('概率', r'概率|[机機几幾]率|掉率|排出率', r'概率|[机機几幾]率|掉率|排出率|出[现現]率|確率'),
    ('转赠', r'[转轉][赠贈]|送[给給]好友', r'[转轉][赠贈]|送[给給](?:好友|其他玩家)|譲渡'),
    ('同步', r'同步(?![帮幫给給让讓]我|把)', r'同步|データ同期'),
    ('协作编辑', r'(?:好友|朋友|他人|多人).{0,6}(?:共同|一起|[协協]作)?[编編][辑輯]', r'(?:一起|共同|[协協]作|多人)[编編][辑輯]'),
    ('分享链接', r'分享.{0,6}(?:[链連]接|[连鏈]結|只[读讀])|只[读讀].{0,6}分享', r'分享|共有[链鏈]|シェア'),
    ('自动读卡', r'自[动動].{0,5}(?:[读讀]|[导導]入).{0,4}卡', r'自[动動].{0,6}(?:[读讀]|[导導]入|同步).{0,6}卡'),
    ('自动领取', r'自[动動].{0,4}[领領]', r'自[动動].{0,6}(?:[领領]|[发發]放)|自動受取'),
    ('刷新时间', rf'(?:[几幾][点點時]|何[时時]).{{0,6}}{_RESET}|{_RESET}.{{0,6}}(?:[几幾][点點時]|何[时時])',
     rf'{_RESET}.{{0,14}}{_CLOCK}|{_CLOCK}.{{0,14}}{_RESET}'),
    ('刷新日期', rf'[哪何]天.{{0,6}}{_RESET}|{_RESET}.{{0,6}}[哪何]天',
     rf'{_RESET}.{{0,14}}{_DAY}|{_DAY}.{{0,14}}{_RESET}'),
    ('刷新间隔', rf'{_RESET}.{{0,8}}{_COUNT}分[钟鐘]|{_COUNT}分[钟鐘].{{0,6}}{_RESET}',
     rf'{_RESET}.{{0,12}}{_NUMBER}\s*分[钟鐘]|{_NUMBER}\s*分[钟鐘].{{0,8}}{_RESET}'),
    ('系数', r'系[数數]', r'系[数數]|倍率'),
    ('经验值', r'[经經][验驗]值', r'[经經][验驗]|経験値|(?<![a-z])exp(?![a-z])'),
    ('自动写入游戏', r'自[动動].{0,6}(?:上[传傳]|[写寫]).{0,5}[游遊][戏戲]',
     r'自[动動].{0,6}(?:上[传傳]|[写寫]|同步).{0,5}[游遊][戏戲]'),
    ('比例', r'百分比|比例(?:是|为|精确|多少)', r'\d\s*%|百分之|[零一二三四五六七八九十]+成'),
    ('价格', r'[价價]格|多少[钱錢]|售[价價]', r'\d\s*(?:元|円|星石|拨片|撥片)|(?:[价價]格|售[价價]).{0,8}\d'),
    ('次数', r'(?<!好)(?:几|幾|多少)\s*次|次[数數].{0,5}上限',
     r'\d+\s*次|(?:每日|每天|一天|最多|上限).{0,8}[一二三四五六七八九十两]+\s*次'),
)
_AMOUNTS = (
    ('歌曲数量', _COUNT + '首', _NUMBER + '首'),
    ('张数', _COUNT + '[张張]', _NUMBER + '[张張]'),
    ('枚数', _COUNT + '枚', _NUMBER + '枚'),
    ('颗数', _COUNT + '[颗顆]', _NUMBER + '[颗顆]'),
    ('条数', _COUNT + '[条條]', _NUMBER + '[条條]'),
    ('等级', _COUNT + '[级級]', rf'{_NUMBER}[级級]|(?<![a-z])lv\.?{_NUMBER}'),
    # "想看能有多少分，选哪个目标" is about the tool, not a numeric result.
    # Flag an actual point question or a score attached to a ranking.
    ('分数', rf'{_COUNT}分(?:呢|啊|呀|吗|嗎)?\s*(?:[?。!;]|$)|'
     rf'(?:排名|榜首|榜上|第.{{1,6}}名)[^。!?;\n]{{0,12}}{_COUNT}分(?![钟鐘秒]|之)',
     _NUMBER + r'分(?![钟鐘秒]|之)'),
    # A ticket list may mention two gacha banners (两档招募) in the same
    # article. Only count tiers tied to the pass, not arbitrary 档 matches.
    ('通行证档数', r'通行[证證][^。!?;\n]{0,12}' + _COUNT + '[档檔]',
     rf'通行[证證][^。!?;\n]{{0,24}}{_NUMBER}[档檔](?!招募|卡池|[转轉]蛋)|{_NUMBER}[档檔]的?通行[证證]'),
    ('体力数量', _COUNT + '[点點]?[体體]力', rf'{_NUMBER}[点點]?[体體]力|[体體]力[×x+:]{_NUMBER}'),
    ('拨片数量', _COUNT + '[拨撥]片', rf'{_NUMBER}[枚个個]?[拨撥]片|[拨撥]片[×x+:]{_NUMBER}'),
    ('乐队评价值', _COUNT + '(?:[点點]?[乐樂][队隊]|具[体體])[评評][价價]', rf'{_NUMBER}[点點]?[乐樂][队隊][评評][价價]|[乐樂][队隊][评評][价價]值?[+:]{_NUMBER}'),
    ('羁绊值', _COUNT + '(?:角色)?[羁羈][绊絆]', rf'{_NUMBER}(?:[点點]|角色)?[羁羈][绊絆]|[羁羈][绊絆]值?[+:]{_NUMBER}'),
)


_UNCLAIMED = re.compile(r'(?:未|[没沒]|漏|忘[记記了]?).{0,5}(?:[领領]|拿|[点點])|[补補][领領拿]|[礼禮]物盒|受け取[りっ]')
_REJECTED_SEASON = re.compile(r'(?:不是|不[问問]|不看|排除|[别別]算|不用[查看])\s*(?:s(?:eason)?\s*\d{1,3}|'
                              r'第[一二三四五六七八九十\d]{1,3}[赛賽]?季|首[赛賽]?季)')
_PASS = re.compile(r'通行[证證]|(?<![a-z])pass(?![a-z])|ミッションパス')


def _unclaimed_seasons(text):
    if not (_PASS.search(text) and _UNCLAIMED.search(text)):
        return set()
    text = _REJECTED_SEASON.sub('', text)
    # Only infer that 第一季 is a game season in a pass question.
    return _seasons(re.sub(r'首[赛賽]?季', '第一赛季', re.sub(r'第([一二三四五六七八九十\d])季', r'第\1赛季', text)))


def _reward_seasons(text, server=None):
    # Bind the reward to its own sentence. A heading or a different region's
    # announcement cannot prove where this season's rewards will go.
    result = set()
    for statement in re.split(r'[。!?;\n]|[,，](?=(?:日|[国國][际際])服)', text):
        if not (_UNCLAIMED.search(statement) and re.search(r'獎勵|奖励|報酬|[礼禮]物盒', statement)):
            continue
        jp = '日服' in statement
        intl = bool(re.search(r'[国國][际際]服|[台臺]服', statement))
        if server and jp != intl and server != ('jp' if jp else 'intl'):
            continue
        result.update(_seasons(statement))
    return result


def chat_evidence_gaps(question, chunks, *, server=None):
    """Compare the original terms to read passages, never the document labels."""
    asked = normalized(question)
    rewards = _unclaimed_seasons(asked)
    wanted = _seasons(_REJECTED_SEASON.sub('', asked)) | rewards
    fields = [(label, pattern) for label, trigger, pattern in _CONDITIONS if re.search(trigger, asked)]
    if re.search(r'留影|照片|快照|スナップ|snap', asked) and re.search(_MISSING_MEMBER, asked):
        fields.append(('未持有成员', _MISSING_MEMBER))
    amounts = [(label, pattern) for label, trigger, pattern in _AMOUNTS if re.search(trigger, asked)]
    controls = [name for name in _CONTROLS if name in asked]
    if not wanted and not fields and not amounts and not controls:
        return []
    body = normalized('\n'.join(chunk.text for chunk in chunks))
    found = _seasons(body)
    gaps = sorted(wanted-found) + [label for label, pattern in fields if not re.search(pattern, body)]
    if _USE_LABEL not in gaps and any(name == _USE_LABEL for name, _ in fields):
        # The exchange list for S2 can share a passage with an S1 expiry.
        # Require usage evidence for the named ticket in the same sentence.
        seasons = set(_TICKET_SEASON.findall(asked))
        for statement in re.split(r'[。!?;\n]', body):
            if re.search(_USE_WINDOW, statement):
                seasons.difference_update(_TICKET_SEASON.findall(statement))
        gaps.extend('S'+s+'券使用期限' for s in sorted(seasons) if 'S'+s in found)
    if rewards:
        targets = ('jp', 'intl') if server == 'common' else (server,)
        for target in targets:
            label = {'jp': '日服', 'intl': '国际服'}.get(target, '')
            gaps.extend(label+s+'通行证未领奖励' for s in sorted((rewards & found) - _reward_seasons(body, target)))
    gaps.extend(name for name in controls if name not in body)
    # Ignore Markdown emphasis and spaces. Keep line boundaries between passages.
    if amounts:
        compact = re.sub(r'[ \t*]', '', body)
        gaps.extend(label for label, pattern in amounts if not re.search(pattern, compact))
    return gaps


def tokens(text):
    words = []
    for part in re.findall(r'[a-z_]+|[0-9]+|[\u3400-\u9fff]+', normalized(text)):
        if '\u3400' <= part[0] <= '\u9fff':
            words.extend(part[i:i+2] for i in range(max(1, len(part)-1)))
        else:
            words.append(part)
    return Counter(words)


def _latin_terms(text):
    # Keep S distinct from season S1. Multi-letter names such as SSR must
    # still align between “SSR50” and “SSR 50”.
    return frozenset(re.findall(r'[a-z_]{2,}|[a-z_]\d*', normalized(text)))


@dataclass(frozen=True)
class IndexRow:
    chunk: EvidenceChunkV1
    search_text: str
    terms: tuple[str, ...]
    vector: tuple[float, ...] | None = None

    @cached_property
    def lexical(self) -> tuple[Counter[str], int, tuple[str, ...]]:
        bag = tokens(self.search_text)
        return bag, sum(bag.values()), tuple(normalized(term) for term in self.terms)

    @cached_property
    def passage_terms(self) -> frozenset[str]:
        return _latin_terms(self.chunk.text)


class SemanticBuildError(KnowledgeError):
    """The encoder failed to produce usable document vectors."""


def labelled_tables(body):
    """Repeat source column labels for simple Markdown tables; no new facts.

    Ambiguous/escaped pipes are kept verbatim. Source hashes and approval are
    still bound to the original document; lease validation repeats this transform.
    """
    lines=body.splitlines(keepends=True)
    output=[];i=0
    def cells(line): return [cell.strip() for cell in line.strip().strip('|').split('|')]
    while i<len(lines):
        if (i+1<len(lines) and lines[i].lstrip().startswith('|') and '\\|' not in lines[i]
                and re.fullmatch(r'[\s|:\-]+',lines[i+1]) and '-' in lines[i+1]):
            headers=cells(lines[i]);end=i+2;rows=[]
            while end<len(lines) and lines[end].lstrip().startswith('|'):
                rows.append(cells(lines[end]));end+=1
            if (all(headers) and rows and all(len(row)==len(headers) for row in rows)
                    and not any('\\|' in line for line in lines[i:end])):
                output.extend('；'.join(f'{key}：{value}' for key,value in zip(headers,row))+'\n' for row in rows)
                i=end;continue
        output.append(lines[i]);i+=1
    return ''.join(output)


def split_document(doc, approval):
    # Section identity permits bounded completion without joining unrelated
    # chapters. Heading context counts toward the encoder's existing size cap.
    sections = re.split(r'(?=^#{1,4} )', labelled_tables(doc.body), flags=re.M)
    parents = {}
    for section, body in enumerate(sections):
        heading = re.match(r'^(#{1,4}) (.+)\n?', body)
        if heading:
            level = len(heading[1])
            parents = {k: v for k, v in parents.items() if k < level}
            parents[level] = heading[0].strip()
            body = body[heading.end():]
        prefix = '\n'.join(parents.values())[:120]
        prefix = prefix+'\n' if prefix else ''
        size = CHUNK_CHARS-len(prefix)
        start = 0
        part = 0
        while start < len(body):
            end = min(start+size, len(body))
            if end < len(body):
                boundary = max(body.rfind('\n\n', start+size//2, end),
                               body.rfind('\n', start+size//2, end),
                               body.rfind('。', start+size//2, end))
                if boundary >= 0:
                    end = boundary+1
            text = prefix+body[start:end]
            start = end
            if not text[len(prefix):].strip():
                continue
            part += 1
            chunk_hash = hashlib.sha256(text.encode('utf-8')).hexdigest()
            yield EvidenceChunkV1(doc.id, doc.content_sha256, approval.approval_revision,
                f'{doc.id}:s{section}:p{part}:{chunk_hash[:16]}', chunk_hash, text, doc.sources,
                doc.applicability, doc.evidence_type, doc.limitations, doc.servers)


def checked_vector(value, dimensions):
    if not isinstance(value, (tuple, list)) or len(value) != dimensions:
        raise KnowledgeError('semantic_vector_shape')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in value):
        raise KnowledgeError('semantic_vector_value')
    norm = math.sqrt(sum(v*v for v in value))
    if not 0.99 <= norm <= 1.01:
        raise KnowledgeError('semantic_vector_norm')
    return tuple(float(v) for v in value)


def build_lexical_index(documents):
    rows = []
    for doc, approval in sorted(documents, key=lambda pair: pair[0].id):
        for chunk in split_document(doc, approval):
            labels = doc.keywords + doc.aliases
            search_text = '\n'.join((doc.title, ' '.join(labels), chunk.text))
            rows.append(IndexRow(chunk, search_text, labels + (doc.title,)))
            if len(rows) > MAX_CHUNKS:
                raise KnowledgeError('knowledge_chunk_limit')
    return tuple(rows)


def _encode_vectors(encoder: SemanticEncoder, texts):
    try:
        vectors = encoder.encode(texts)
        if not isinstance(vectors, (tuple, list)) or len(vectors) != len(texts):
            raise KnowledgeError('semantic_batch_shape')
        return tuple(checked_vector(vector, encoder.dimensions) for vector in vectors)
    except KnowledgeError as exc:
        raise SemanticBuildError(str(exc)) from None
    except Exception:
        raise SemanticBuildError('knowledge_index_build_failed') from None


def add_vectors(rows, encoder: SemanticEncoder, cached):
    keys, missing, updates = [], {}, {}
    for row in rows:
        title = row.terms[-1]
        labels = ' '.join(row.terms[:-1])
        embedding_text = '\n'.join((title[:64], labels[:64], row.chunk.text))
        key = hashlib.sha256((encoder.identity+'\0'+embedding_text).encode('utf-8')).hexdigest()
        keys.append(key)
        if cached.get(key) is None:
            missing[key] = embedding_text
    missing = tuple(missing.items())
    for offset in range(0, len(missing), 16):
        batch = missing[offset:offset+16]
        vectors = _encode_vectors(encoder, tuple(text for _, text in batch))
        updates.update((key, vector) for (key, _), vector in zip(batch, vectors))
    available = {**cached, **updates}
    index = tuple(replace(row, vector=checked_vector(available[key], encoder.dimensions))
                  for row, key in zip(rows, keys))
    if index and not missing:
        # A complete cache can rebuild the document side while the query
        # encoder is unavailable. Initialize it without re-encoding passages.
        _encode_vectors(encoder, ())
    # Only vectors used by this generation survive. No persistent questions.
    return index, {key: available[key] for key in keys}, len(missing)


# Match the subject of a request to article labels, not merely a number or a
# repeated acronym in another article. Multiple intents may share one turn.
# These anchors change ordering only inside the already approved scope.
_CHAT_TOPICS = (
    (r'挑[战戰].{0,22}跳|跳(?:过|過|了|掉|歌|一下|一首)|扫荡|スキップ|live\s*skip', ('演出跳过', '跳过奖励')),
    (r'平均分|单次最高分|[时時]限.{0,12}最优|保证最优|证明最优|(?:配队|队伍|阵容).{0,20}(?:差|不同|不一样|结果|限时)|'
     r'卡牌范围|录入卡牌|我的卡牌|自己抽到的卡|必选成员|必选留影', ('配队工具怎么用', '配队器', '编成模拟器')),
    (r'(?:[网網][页頁站]|haneoka|羽丘|队伍|配队).{0,30}(?:[填选叠摆练]|录入|目标|范围|全[部员])|'
     r'(?:抽到|自有|录入|卡库|自己的卡).{0,20}(?:队|阵容|谱面|目标)', ('我的卡牌', '配队器', '卡库', '自己的卡配队')),
    (r'(?:自己的卡|自己有的卡).{0,12}配队', ('自己的卡配队',)),
    (r'招募记录|抽卡(?:记录|历史)|抽[过到].{0,5}[啥什]', ('抽卡记录', '招募记录')),
    (r'多曲|分别配队|选择乐曲|配队选曲|指定谱面', ('配队选曲', '多曲设置', '配队工具')),
    (r'(?:[赛賽]季|通行[证證]).{0,18}(?:忘|没领|漏领|没拿|领奖)', ('赛季任务通行证', '通行证期间')),
    (r'(?:段位[奖獎]|[赛賽]季[奖獎]|[上本下]季.{0,6}[奖獎]).{0,20}(?:登[录錄入]|登不[上了]|[发發]放|[补補][领領发發])|'
     r'(?:[没沒未]登|[补補][领領]).{0,12}(?:段位|[赛賽]季[奖獎])', ('段位奖补领', '赛季奖励发放期间')),
    (r'(?:[击撃激]奏|[竞競]技[场場]|舞台|段位|arena).{0,25}(?<![a-z])ap(?![a-z])|'
     r'(?<![a-z])ap(?![a-z]).{0,25}(?:[击撃激]奏|[竞競]技[场場]|舞台|段位|arena)', ('舞台点数 ap', 'ap变化')),
    (r'(?:舞萌|maimai).{0,45}(?<![a-z])ap(?![a-z])|(?<![a-z])ap(?![a-z]).{0,45}(?:舞萌|maimai)', ('舞萌的 ap',)),
    (r'混合声部|混フレ', ('混合声部',)),
    (r'第?[六6]次.{0,10}(?:[开開发發]动?|安可|技能|live)|(?:[队隊][长長]|live|技能).{0,14}第[六6]次',
     ('第六次技能', '队长安可', '技能发动次数')),
    (r'(?:[赛賽]季|[上首旧舊]季|[竞競]技[场場]|激奏|通行[证證]|(?<![a-z])s\s*\d).{0,20}(?:延[长長到]|[顺順]延|[维維][护護])|'
     r'[维維][护護].{0,18}(?:[赛賽]季|[竞競]技[场場]|舞台|pass|通行[证證]|(?<![a-z])s\s*\d)|'
     r'(?:首[赛賽]?季|第[1一][赛賽]?季|(?<![a-z])s\s*1(?!\d)).{0,15}(?:[结結]束|截止|通行[证證]|pass|延[至到])',
     ('赛季切换', '赛季延长')),
    (r'(?:第[2二][赛賽]?季|(?<![a-z])s\s*2(?!\d)|season\s*2(?!\d)).{0,16}(?:通行[证證]|pass|开[始场]|[领領]取|[结結]束)|'
     r'(?:通行[证證]|pass).{0,15}(?:第[2二][赛賽]?季|(?<![a-z])s\s*2(?!\d))',
     ('第二赛季通行证', '通行证 season 2', '第二季通行证')),
    (r'[拨撥]片|ピック|[赛賽]季.{0,12}匹克', ('拨片',)),
    (r'(?:[拨撥]片|匹克|ピック).{0,20}(?:保留|[继繼]承|[赛賽]季|会[被清]|回收|计数|不[够夠]|[过過]期|[吞清]|清零)|'
     r'(?:[剩餘余]|[上首旧舊下]季|[没沒]花|[赛賽]季).{0,15}(?:[拨撥]片|匹克)', ('拨片合并', '上季拨片', '拨片跨季')),
    (r'[兑兌][换換]所.{0,12}(?:关[门閉]|[关關]|限[制购購]|次数)', ('拨片兑换所', '跨季限购')),
    (r'通行[证證].{0,20}(?:[结結]束|到[几哪])', ('赛季任务通行证', '结束时间')),
    # A ticket can designate a new lineup, an exchange window or the
    # deadline to use an item the player already received.
    (r'(?:新增|追加|增加|多了|新[加增]|初登[场場]).{0,12}(?:池|名[单單]|成[员員]|留影|快照|照片)|'
     r'(?:券|票).{0,10}(?:新增|追加|多了|加了|哪.{0,4}池)|[兑兌][换換]所[换換]券|开始换|[换換]成.{0,8}[券票]',
     ('追加卡池', '新增名单', '兑换所换券', '新加的两池')),
    (r'[券票].{0,20}(?:作废|使用期限|失效|过期|烂手|到期|能用|用到|能换|截止|下架|能兑|再兑|停止|能留|保质期)|'
     r'(?:已[经經]?[兑兌]?[换換]|还[能可]以?[兑兌换換用]|截止|有效期).{0,15}[券票]', ('使用期限', '抽卡券', '券兑换')),
    (r'(?:留影|照片|スナップ|快照|snap).{0,30}(?:[评評][价價]|评级|band rank)|'
     r'(?:[评評][价價]|band rank).{0,30}(?:留影|照片|スナップ|快照|snap)',
     ('留影计入', '留影评价', '乐队评价值')),
    (r'流速|落速|下落速度|判定(?:提前|时机)|往[正负]调', ('流速', '判定时机')),
    (r'(?:判定|great|perfect).{0,15}(?:显示|在哪开|哪里开)|(?:实时|演出中|打[着著]歌).{0,15}(?:判定|great|perfect)', ('判定细项', '判定详情')),
    (r'试炼(?:活动|演出|次数|任务|关卡)|トライイベント', ('试炼',)),
    (r'网站.{0,6}(?:功能|导航|介绍|有啥)|(?:介绍|说说).{0,10}(?:haneoka|网站|羽丘站)', ('网站功能', '网站介绍')),
    (r'报错|报.{0,4}bug|反馈.{0,6}(?:错误|问题)|提建议', ('错误报告', '意见反馈', '功能建议')),
)
_CHAT_TOPICS = tuple((re.compile(trigger), labels) for trigger, labels in _CHAT_TOPICS)


_SNAPSHOT_ID = re.compile(r'(?:留影|快照|スナップ|(?<![a-z])snap(?:shot)?)\s*(?:#|编号|id)?\s*(\d{1,6})(?![\d.])')


def _topic_hits(text, rows):
    subjects = [labels for trigger, labels in _CHAT_TOPICS if trigger.search(text)]
    # Match a season and its ticket together. Loose S1 and S2 mentions
    # also occur in transition notices and do not identify a voucher.
    if re.search(r'[券票]|チケット', text):
        seasons = _seasons(text.replace('首赛季', '第一赛季').replace('首賽季', '第一赛季').replace('首季', '第一赛季'))
        seasons.update('S'+str('一二三四五六七八九十'.index(n)+1)
                       for n in re.findall(r'第([一二三四五六七八九十])季', text))
        for number in sorted(seasons):
            token = number.lower()
            subjects.append((token+'券', token+'转蛋券', token+'的券'))
        if re.search(r'(?:上[赛賽]?季|[旧舊]的?|前一季).{0,10}[券票]', text):
            subjects.append(('上季券', '上季换好的券'))
    numbers = set(_SNAPSHOT_ID.findall(text))
    if not (subjects or numbers):
        return {}
    hits = {}
    for row in rows:
        key = row.chunk.key
        if key not in hits:
            labels = ' '.join(row.lexical[2])
            matches = {i for i, topic in enumerate(subjects) if any(label in labels for label in topic)}
            if numbers:
                # A specific card and a general rule are independent sources.
                matches.update(numbers.intersection(_SNAPSHOT_ID.findall(labels)))
            hits[key] = frozenset(matches)
    return hits


def _distinct_documents(query_terms, rows, ranked, semantic, *, topic_leaders=()):
    """Omit redundant documents only after a positive title or keyword match.

    All scores come from the current scope. Keep the strongest semantic match,
    any document with its own keyword hit, and new evidence for another term.
    Preserve the full ranking for paraphrases with no label match on the leader.
    """
    scope_words = {'日服','国际','际服','版本','国服','on','jp','intl','游戏'}
    terms = {t for t in query_terms if len(t)>1 and not t.isdecimal() and t not in scope_words}
    if not ranked or not terms:
        return ranked
    first = ranked[0].key
    labelled = set()
    overlaps = {}
    for row in rows:
        key = row.chunk.key
        if key not in overlaps:
            overlaps[key] = set()
            if not terms.isdisjoint(tokens(' '.join(row.terms))):
                labelled.add(key)
        overlaps[key].update(terms & row.lexical[0].keys())
    if first not in labelled:
        return ranked
    # A season such as S2 tokenizes to two single characters. A passage
    # already selected for a distinct subject must survive the overlap filter.
    labelled.update(chunk.key for chunk in topic_leaders)
    if semantic:
        best = max(semantic.values())
        labelled.update(rows[i].chunk.key for i,value in semantic.items() if value == best)
    # A second article may correct the first. Keep evidence matching multiple
    # content terms even if its title does not mention them.
    return tuple(c for c in ranked if c.key in labelled or len(overlaps[c.key]) >= 2
                 or not overlaps[c.key] <= overlaps[first])


# This opt-in namespace is for cross-game comparisons and glossary notes.
# AP, FC, JUST, FR and other shared abbreviations alone don't identify a game.
_GBP_TITLE = r'(?<![a-z])(?:gbp|garupa)(?![a-z])|ガルパ|少女[乐樂][团團]派[对對]'
_SEKAI = r'(?<![a-z])(?:pjsk|pro(?:ject)?\s*sekai)(?![a-z])|世界[计計][划畫]|プロセカ|啤酒[烧燒]'
_ARCAEA = r'(?<![a-z])arcaea(?![a-z])|[韵韻]律源[点點]'
_MAIMAI = r'(?<![a-z])maimai(?![a-z])|舞萌|でらっくす'
_CHUNITHM = r'(?<![a-z])chunithm(?![a-z])|中二[节節]奏|打中二|中二.{0,12}(?<![a-z])aj(?![a-z])'
# A franchise nickname alone is insufficient to override an explicit ON
# question. Named games share the same recognition at routing and retrieval.
OTHER_RHYTHM_GAME = re.compile('|'.join((_GBP_TITLE, _SEKAI, _ARCAEA, _MAIMAI, _CHUNITHM,
                                         r'(?<![a-z])phigros(?![a-z])|音[击擊]')), re.I)
_COMPARISONS = tuple((re.compile(rx), title) for rx, title in (
    (_GBP_TITLE + r'|老邦邦', 'Garupa'), (_SEKAI, 'PJSK'), (_ARCAEA, 'Arcaea'),
    (_MAIMAI, 'maimai'), (_CHUNITHM, 'CHUNITHM')))
_GBP = r'邦邦|' + _GBP_TITLE
_RHYTHM = {
    'arcaea': _ARCAEA + r'|pure (?:late|early)|full recall',
    'maimai': _MAIMAI + r'|dx[ 分谱譜]',
    'chunithm': _CHUNITHM + r'|(?<![a-z])ajc(?![a-z])',
    'good-combo': _GBP + '|' + _SEKAI,
    'offset-sign': _GBP,
    'trace-slide': _GBP + r'|trace|slide|跟随节奏图示',
    'flick-direction': _SEKAI,
    'rank-match': _SEKAI,
    'skill-encore': _GBP + '|' + _SEKAI + r'|第[六6]次安可',
    'auto-skip': _SEKAI + r'|[辅輔]助.{0,8}(?:自[动動]|auto)',
}
_RHYTHM = {'game-rhythm-' + key: re.compile(pattern) for key, pattern in _RHYTHM.items()}


def rank(query, rows, query_vector, *, distinct_documents=False):
    if distinct_documents:
        text = normalized(query)
        rows = tuple(row for row in rows if row.chunk.doc_id not in _RHYTHM
                     or _RHYTHM[row.chunk.doc_id].search(text))
    if not rows:
        return ()
    query_terms = tokens(query)
    # Explicit Latin names (LUCK, COMBO, SSR) must be present in the
    # passage, not merely repeated in every passage's document keywords.
    # ON identifies this entire corpus, not a gameplay entity. Treating it as
    # one promotes source footers ("ON新手教程") above actual skill passages.
    query_text = normalized(query)
    entities = _latin_terms(query_text)-{'lv','jp','intl','id','on'}
    controls = [name for name in _CONTROLS if name in query_text]
    features = [row.lexical for row in rows]
    average = sum(length for _, length, _ in features)/len(features) or 1
    # Corpus statistics belong to the rows authorized for this request.
    frequency = Counter(t for bag, _, _ in features for t in bag if t in query_terms)
    weights = [(t, math.log(1+(len(rows)-frequency[t]+0.5)/(frequency[t]+0.5)))
               for t in query_terms if frequency[t]]
    lexical, semantic = {}, {}
    for i, (row, (bag, length, labels)) in enumerate(zip(rows, features)):
        denominator = 1.2*(0.25+0.75*length/average)
        score = sum(weight * (bag[t]*2.2)/(bag[t]+denominator) for t, weight in weights if bag[t])
        score += 3*sum(1 for term in labels if term in query_text)
        if score > 0:
            lexical[i] = score
        if row.vector is not None and query_vector is not None:
            similarity = sum(a*b for a, b in zip(row.vector, query_vector))
            if similarity >= SEMANTIC_FLOOR:
                semantic[i] = similarity
    topics = _topic_hits(query_text, rows) if distinct_documents else {}
    fused = {}
    for scores in (lexical, semantic):
        ordered = sorted(scores, key=lambda i: (-scores[i], rows[i].chunk.chunk_id))
        for position, i in enumerate(ordered, 1):
            fused[i] = fused.get(i, 0)+1/(60+position)
    ranked = tuple(rows[i].chunk for i in sorted(fused, key=lambda i: (
        bool(re.search(r'^## 依据与边界', rows[i].chunk.text, re.M)),
        -len(topics[rows[i].chunk.key]) if topics else 0,
        -len(entities & rows[i].passage_terms) if entities else 0,
        -sum(name in rows[i].chunk.text for name in controls) if controls else 0,
        -fused[i], rows[i].chunk.chunk_id)))
    if not distinct_documents:
        return ranked
    first = []
    if topics:
        # Give each requested subject a first passage before repeating one
        # article. Never insert an unranked document just for its label.
        seen = set()
        rest = []
        for chunk in ranked:
            matches = topics[chunk.key]
            (rest if matches <= seen else first).append(chunk)
            seen.update(matches)
        ranked = tuple(first + rest)
    if seasons := _unclaimed_seasons(query_text):
        # Prefer a passage that binds the named season to the unclaimed
        # reward itself over one that only matches the pass title.
        ranked = tuple(sorted(ranked, key=lambda c: -len(seasons & _reward_seasons(normalized(c.text)))))
    return _distinct_documents(query_terms, rows, ranked, semantic, topic_leaders=first)


def complete_sections(ranked, rows):
    """Yield each ranked hit with a window of up to three same-section passages.

    Remaining ranked sections still compete for the same six-chunk/6000-char
    budget. Companions come only from the already scope-filtered index.
    """
    if not ranked:
        return

    def section_key(chunk):
        return chunk.key, chunk.chunk_id.rsplit(':', 2)[0]

    sections = {}
    for row in rows:
        sections.setdefault(section_key(row.chunk), []).append(row.chunk)

    seen = set()
    for chunk in ranked:
        if chunk.chunk_id in seen:
            continue
        siblings = sections.get(section_key(chunk), [])
        position = siblings.index(chunk)
        companions = siblings[max(0, position-1):max(0, position-1)+3]
        # Relevance first, then source order; no speculative distant completion.
        for item in (chunk, *companions):
            if item.chunk_id not in seen:
                seen.add(item.chunk_id)
                yield item


def evidence_json(chunks) -> str:
    """Untrusted tool evidence, not a system message; size includes metadata."""
    documents, passages = {}, []
    for chunk in chunks:
        value = asdict(chunk)
        passage = {key: value.pop(key) for key in ('chunk_id', 'chunk_sha256', 'text')}
        key = '\u0000'.join(map(str, chunk.key))
        if key not in documents:
            documents[key] = value
        passage['document'] = list(documents).index(key)
        passages.append(passage)
    return json.dumps({'documents': list(documents.values()), 'passages': passages},
                      ensure_ascii=False, separators=(',', ':'))


def bounded(chunks, limit=6, max_chars=6000, *, prioritize_adjacent=False):
    if type(limit) is not int or not 1 <= limit <= 6 or type(max_chars) is not int or max_chars < 0:
        raise KnowledgeError('retrieval_budget')
    max_chars = min(max_chars, 6000)
    if not prioritize_adjacent:
        counts, candidates, deferred = Counter(), [], []
        for chunk in chunks:
            # Repeated sections of one article must not hide other relevant sources.
            (candidates if counts[chunk.key] < 2 else deferred).append(chunk)
            counts[chunk.key] += 1
        chunks = (*candidates, *deferred)
    # Mechanic excerpts use completion order so that an adjacent qualifier
    # can fit before lower-ranked documents take the remaining slots.
    result = []
    for chunk in chunks:
        if len(evidence_json(result+[chunk])) <= max_chars:
            result.append(chunk)
        if len(result) == limit:
            break
    return tuple(result)
