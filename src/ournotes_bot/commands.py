# L3
# Input: 命令文本、SongRepository；handle_command 可复用已捕获的 CommandResult。
# Output: resolve_command → CommandResult | None；handle_command → str | None，含确定性查询、帮助或状态文本。
# Pos: Query / Deterministic 的直接命令入口与结果契约；见 query/L2-2.md。
# Effects/Dependencies: 依赖 query 专项模块、文案与进程内调试计数；实体解析可读别名，详情可经 Data 联网或读写缓存，不调用模型。

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import TypeVar

from .data import Card, CatalogView, Skill, Song, SongRepository, SupportCard, character_identity, localized_text, normalize, resolve_character_alias
from .query.entity_lexicon import alias_status, band_id, resolve_exact_alias, unverified_alias_count
from .query.chart_parameters import parse_chart_parameters
from .query.release_query import release_query, split_dated_head, unquote_title
from .query.song_parameters import DECIMAL_LEVEL, SongFilter
from .i18n import tr
from .natural_query.query_debug import QUERY_DEBUG_COUNTERS
from .query.song_query import SongAnswer, parse_filter, execute as execute_song_filter, song_order
from .query.song_identity import direct_song_names, exact_songs, song_suggestions, song_suggestion_text
from .sources.haneoka.song_traits import describe as describe_song
from .query.card_catalog import CardAnswer, query_cards
from .query.skill_table import SkillTable, skill_table
from .query.event_cutoff_query import CutoffAnswer, parse_cutoff, execute_cutoff
from .domain.watch_records import WatchAnswer
from .query.contracts.info import InfoAnswer
from .bot_info import INTRO
from .domain.regions import CURRENT_REGION, RANKING_HEADS, REGION_ALIASES, ranking_arguments
from .domain.query_dates import DATE_HINT


HELP_TEXT = """Taki · Our Notes 资料查询
群内查询先 @机器人，回复 @发送者；启用聊天后，/聊 或叫立希、taki 无需 @，回复不 @。
/查曲 迷星叫、/查曲 #100001、/查曲 MyGO 绀碧 J?L EX25
歌曲、谱面和卡牌可按首次上线时间筛选，如 /查卡 爱音 11月、/查曲 日服 10~12月。日期形状的名称用双引号括起。
不写服取全服首次上线，指定区服按当地日历。查卡面仍需完整 ID。
/查谱面 迷星叫 [EX] [镜像] [5 或 5/6.5/8/5/5]
/主服务器 [日服/港澳台服/韩服/英服/重置]：查看或设置当前群或私聊的个人主服，未设置时跟随群默认服。
歌曲、谱面、角色、卡牌和卡面共用图鉴。活动、卡池和榜线按服查询，例如 /查卡池 港服 30。
/查榜线 [jp/hk/kr/en] [id7、第7期或日期] [总榜或单曲] [排名] 默认综合榜和所有课题曲，每榜六档。单曲会同时列出全部课题曲。
/查榜线 查岗 T10 id7 记录 查看第 7 期玩家的涨分和编队变更
/查榜线 查岗 55094686404 历史 id1,3,5-7 按玩家 ID 查历届战绩
/查活动 [区服] [列表/all/历史/ID/名称/加成/类型/日期] 默认查看当前活动
/一图流 [区服] 查看主服当前或最近一期活动攻略，例如 /一图流 韩服
/查卡池 [区服] [列表/all/历史/ID/名称/分类/日期] 默认查看开放卡池，可查 灯+爱音、留影卡89
/查角色 [姓名/昵称/ID/乐队/担当] 默认查看角色目录，可用 MyGO 吉他
榜线按位置查分，实际名次可能并列。已保存观测不代表终榜。
四服：日服（jp）、港澳台服（hk）、韩服（kr）、英服（en）。
/查卡 id、/查留影卡 id 查看各自的技能 ID 表
/查卡 [卡名或ID] [乐队或角色] [稀有度] [属性] [获取分类] [技能]，如 /查卡 梦限大 SSR 155P
/查留影卡 灯+爱音、/查留影卡 EX 延时、/查留影卡 黄 扩判，兼容 /查支援卡、/查SNAP
/查卡面 #65、/查留影卡面 #51 只输出卡面
/聊 想聊的内容：聊天；也可在正文提到立希或 taki（需启用聊天 Agent）
/问、/ask：兼容 /查 的旧查询入口
/查 想查的内容：歌曲、谱面、成员卡和SNAP；活动、卡池和人物资料支持本地固定问法（其他复杂问法需配置 AI）
需要 AI 的问题会发往配置的 AI 服务；短期上下文最多保留 10 分钟。
/查 迷星叫 EX 物量：等级、Note、颜色、激奏、难度、数量及明确卡牌类型与ID的技能可本地短答
/继续：续发未发送完的结果；/详情：查看单项或已选结果；列表详情请按ID查询
自然续查支持 /查 第 N 个、看详情、换成 EX；10 分钟未成功续查失效，请单独发送
/数据状态：查看最近同步、缓存、可统计的未确认项与最近新增
/调试数据：本进程 AI API 成功调用与有效检索次数
/帮助 查榜线、/帮助 查激奏榜线 等可查看单条指令用法
/介绍：了解 Taki 与数据来源
示例：/查曲 蓝色 MyGO EX 激奏 just、/查 哪些歌是纯COMBO、/查谱面 100001 EX
歌曲颜色和激奏来自 Haneoka 图鉴。"""
HELP_TEXTS = {
    "zh": HELP_TEXT + "\n/语言：查看英文和日文指令",
    "en": """Our Notes commands
/song [title keywords or ID] [level or lv level] (separate title keywords with spaces)
/chart <title or ID> [difficulty]: view level and note count
/card <character, title or ID>: search cards
/support <character, title or ID> searches support cards. Use + for joint appearances.
/查活动 [ID or title], /查卡池 [ID or title], /查角色 [name or ID]: catalog information in Chinese
/查榜线 [jp/hk/kr/en] T10 checks event rankings. /查激奏榜线 MyGO T10 checks Arena.
Use a release date with songs, charts or cards, e.g. /song 2026-11.
/一图流 [jp/hk/kr/en] shows the current or latest event guide in Chinese.
Songs, charts, characters and cards share a catalog. /主服务器 [jp/hk/kr/en] sets the server for events, gachas and rankings.
/ask <query>: song, chart, member-skill or SNAP lookup; bounded Chinese event/gacha/profile questions also run locally
/status: process and data status  /language: language guide  /help: this guide
Example: /song mygo 27, /chart 100001 EXPERT, /card tomori""",
    "ja": """Our Notes コマンド
/曲 [曲名のキーワードまたはID] [レベルまたはlvレベル]（キーワードは空白で区切る）
/譜面 <曲名またはID> [難易度]：レベルとノーツ数
/カード <キャラクター名・カード名・ID>：カードを検索
/サポート <キャラクター名・カード名・ID> で検索。共演するキャラクターは + でつなぐ。
/查活动 [ID・名称]、/查卡池 [ID・名称]、/查角色 [名前・ID]（中国語表示）
/查榜线 [jp/hk/kr/en] T10 でイベント順位、/查激奏榜线 MyGO T10 でアリーナ順位を確認できます。
楽曲・譜面・カードは初登場日で絞り込めます。例 /曲 2026-11
/一图流 [jp/hk/kr/en]：開催中または直近のイベント早見表（中国語表示）
楽曲・譜面・キャラクター・カードの図鑑は全サーバー共通です。/主服务器 [jp/hk/kr/en] でイベント・ガチャ・ランキングのサーバーを設定。
/問 <内容>：楽曲・譜面・メンバースキル・SNAPを検索。中国語の定型文でイベント・ガチャ・人物資料もローカル検索
/状態：プロセスとデータの状態  /言語：言語案内  /ヘルプ：この案内
例：/曲 mygo 27、/譜面 100001 EXPERT、/カード ともり""",
}
HELP_TEXT += ('\n/查激奏舞台 [服] [乐队] [赛季=N] 查看五队或单队概览，兼容 /查竞技场'
              '\n/查激奏榜线 [服] [乐队] [赛季=N 或日期] [排名] 默认查看五团。指定一团可用 单档 100 历史 或 前十竞速 30分 对比 T3'
              '\n两种榜线都可用 T50 查前后各十位，单档 50 只看一档，榜单 查前20，20-40 查区间，T1 T10 T50 最多自选六档。国际服或 intl 指港澳台服。'
              '\n两种榜线均支持查岗，须紧跟主命令。例如 /查激奏榜线 查岗 MyGO T10 历史 11月'
              '\n/查活动 ID 2到5 MyGO 红,蓝 挑战演出：筛选活动')
HELP_TEXTS['zh'] = HELP_TEXT + '\n/语言：查看英文和日文指令'

COMMAND_HELP = {
    "songs": "/查曲 迷 叫、/查曲 MyGO 绀碧 EX25、/查曲 100001\n按歌名、完整 ID 或条件查歌。详见 /帮助 查曲。",
    "chart": "/查谱面 迷星叫 EX 5\n可用完整歌曲 ID，默认 EX。镜像和时长可选。",
    "cards": "/查卡 灯 SSR、/查卡 155P、/查卡 #65\n数字查卡号，150% 查满级最高加分。/查卡 id 看技能表。/查卡面 65 只发卡面。",
    "support_cards": "/查留影卡 灯+爱音、/查留影卡 EX 延长、/查留影卡 #51\n/查留影卡 id 看技能表。/查留影卡面 51 只发卡面。",
}
COMMAND_HELPS = {
    "zh": COMMAND_HELP,
    "en": {
        "songs": "Use a title, a full song ID, or filters such as /song MyGO Azure EX25. Levels must be integers.",
        "chart": "/chart 100001 EX mirror 5. Use EZ, NM, HD or EX. One duration sets all five skills.",
        "cards": "/card tomori SSR or /card #65. Use 150% for maximum score gain. /card id lists skill IDs.",
        "support_cards": "/support EX or /support #51. Use + to require both characters. /support id lists skill IDs.",
    },
    "ja": {
        "songs": "曲名、曲ID、または条件で検索できます。例 /曲 MyGO 紺碧 EX25。レベルは整数で指定してください。",
        "chart": "/譜面 100001 EX mirror 5。難易度は EZ、NM、HD、EX。秒数を1つ指定すると5回すべてに適用します。",
        "cards": "/カード 祥子 SSR、/カード #65。最大スコア上昇率は 150% のように指定します。/カード id でスキルID表を表示します。",
        "support_cards": "/サポート EX、/サポート #51。2人を + でつなぐと両方が登場するカードを検索します。/サポート id でスキルID表を表示します。",
    },
}
QUERY_GUIDES = {
    "查角色": (
        "/查角色 查看全部角色，/查角色 灯 查看个人档案。\n"
        "可按姓名、别名、ID、乐队和担当筛选，例如 /查角色 MyGO 吉他。"
    ),
    "查活动": (
        "/查活动 查看主服当前活动，空档期优先显示已公开的下一期。\n"
        "/查活动 日服 all、/查活动 历史、/查活动 ID 2到5 MyGO 红,蓝 挑战演出。\n"
        "日期与开放期有交集即可，例如 /查活动 11月。"
    ),
    "查卡池": (
        "/查卡池 查看开放中的卡池，/查卡池 all 查看全部。\n"
        "/查卡池 灯 爱音 匹配任一人，灯+爱音 要求同池。可按乐队、类别、状态和开放时间筛选。\n"
        "按卡牌反查可用 /查卡池 成员卡65 或 /查卡池 留影卡89。"
    ),
    "一图流": "/一图流 查看主服当前或最近一期活动攻略，可指定服务器，例如 /一图流 韩服。",
    "event_cutoff": (
        "/查榜线 默认综合榜及全部课题曲，每榜 T1、T2、T3、T10、T50、T100。\n"
        "T10 看前后各十位，单档 10 只看一档，1-20 看区间，1 3 10 可自选最多六档。\n"
        "/查榜线 日服 id7 单曲 T10、/查榜线 总榜 11月 按活动开始日筛选。\n"
        "查岗紧跟主命令。/查榜线 查岗 T10 id7 记录、/查榜线 查岗 55094686404 历史 id1,3,5-7。"
    ),
    "查激奏榜线": (
        "/查激奏榜线 默认五团九档，/查激奏榜线 MyGO T10 查看单团附近排名。\n"
        "支持单档、区间、最多六档和开季日期。/查激奏榜线 MyGO 单档 100 历史 对齐往季进度。\n"
        "/查激奏榜线 MyGO 前十竞速 30分 对比 T3、/查激奏榜线 查岗 MyGO T10 历史 11月。"
    ),
    "songs": (
        "/查曲 迷星叫  或  /查曲 100001 100004\n"
        "按首次可玩时间筛选，例如 /查曲 11月、/查曲 日服 10~12月。歌名里的日期可加双引号。\n"
        "支持歌名片段、别名、多个乐队、原创、翻唱或虚拟、J-POP、动画、游戏、其他。\n"
        "属性可用绯红、绀碧、翡翠、琉金、紫苑，也可用红、蓝、绿、黄、紫。\n"
        "J、C、L 对应 JUST、COMBO、LUCK。JC 不限顺序，J?L 按位置，? 表示任意一段。\n"
        "用整数等级筛选。25 或 25-27 看任意一档，25以上看最高档，HD18 EX25 要求两档都满足。"
    ),
    "chart": (
        "/查谱面 歌名或完整ID [EZ/NM/HD/EX] [镜像] [秒数]\n"
        "日期按该难度首次可玩时间筛选，例如 /查谱面 11月 HD。\n"
        "默认 EX，五段各 5 秒。可用 6.5 指定全部，或按顺序写 5/6.5/8/5/5。\n"
        "每段最长到下次技能开始，最后一段到谱面结束。匹配多首时用 /2 HD 5 选第二首并修改参数。"
    ),
    "cards": (
        "/查卡 mygo SSR 限定 155P\n"
        "按首次登场日期筛选，例如 /查卡 日服 11月。查卡面须指定一个完整卡号。\n"
        "成员可多选。稀有度有 R、SR、SSR、BD。限定包含生日，也可单查普通限定。\n"
        "150 查卡号，150% 查满级最高加分。可组合基础145% 155P、150血 血量900、130分。\n"
        "队长可写同团、同色红、同技P、同激J、异色黄、Tec150。血J4 指血量型 JUST，血 J4 分别限定演出与激奏。\n"
        "/查卡 id 看技能表。演出id7、激奏id17、队长id49 可按技能编号查卡。"
    ),
    "support_cards": (
        "/查留影卡 灯 爱音 匹配其中一人，灯+爱音 要求两人同框。仅MyGO 排除其他乐队。支持多人、同团、跨团。\n"
        "按首次登场日期筛选，例如 /查留影卡 11月。查留影卡面须指定一个完整卡号。\n"
        "属性和获取分类与成员卡相同，稀有度为 R、SR、SSR、EX。\n"
        "可查延长、回血、转P、转GOOD、叠分、转J、扩判、保连、加分、保底、回槽。\n"
        "叠分J 限定 JUST 本身叠分，J 叠分 可跨技能满足。/查留影卡 id 看技能表。演出id1,6 可按编号查支援。"
    ),
}

ALIASES = {
    "查榜线": "event_cutoff", "榜线": "event_cutoff", "查榜線": "event_cutoff", "榜線": "event_cutoff",
    "查曲": "songs", "song": "songs", "songs": "songs", "曲": "songs", "楽曲": "songs",
    "查谱面": "chart", "查谱": "chart", "谱面": "chart", "chart": "chart", "譜面": "chart",
    "查卡": "cards", "查角色卡": "cards", "查卡面": "cards", "card": "cards", "cards": "cards", "カード": "cards",
    "查留影卡": "support_cards", "查留影卡面": "support_cards", "查支援卡": "support_cards", "查snap": "support_cards", "snap": "support_cards", "查支援卡面": "support_cards", "查snap卡面": "support_cards", "支援卡": "support_cards", "support": "support_cards",
    "supportcard": "support_cards", "supportcards": "support_cards", "サポート": "support_cards",
}
CANONICAL = {"songs": "/查曲", "chart": "/查谱面", "cards": "/查卡", "support_cards": "/查留影卡"}
_DATED_HEADS = tuple(sorted(
    {head for head, kind in ALIASES.items() if kind in CANONICAL} | {"查活动", "查卡池", "event", "イベント"},
    key=len, reverse=True,
))
CANONICAL_BY_LOCALE = {
    "zh": CANONICAL,
    "en": {"songs": "/song", "chart": "/chart", "cards": "/card", "support_cards": "/support"},
    "ja": {"songs": "/曲", "chart": "/譜面", "cards": "/カード", "support_cards": "/サポート"},
}
ENGLISH_COMMANDS = {"song", "songs", "chart", "card", "cards", "support", "supportcard", "supportcards", "help", "status", "language", "event", "gacha", "prediction"}
JAPANESE_COMMANDS = {"曲", "楽曲", "譜面", "カード", "サポート", "ヘルプ", "状態", "言語", "イベント", "ガチャ", "予想線"}
UNAVAILABLE_COMMANDS = {"ycx", "预测线", "查预测线", "gacha", "prediction", "ガチャ", "予想線"}
UNAVAILABLE_REPLY = "该功能暂未上线"
PAGE_SIZE = 16


def _clean_message(content: str) -> str:
    content = re.sub(r"<@!?\w+>", "", content)
    if re.match(r"^[/／]\d+(?:\s|$)", content.strip()):
        return content.strip()
    return split_dated_head(_split_info_input(content.strip().lstrip("/／").strip()), _DATED_HEADS)


_MULTI_COMMAND_SPLIT = re.compile(r"[\r\n]+")


def split_commands(content: str) -> list[str]:
    """Split one message into its individual commands, one per line.

    A single-line message yields exactly one entry, so ordinary
    single-command behaviour is untouched. Blank lines are dropped, and the
    mention/leading-slash cleanup is applied per line so a mention on the
    first line cannot leak into the query text of that line.
    """
    return [line for line in (_clean_message(part) for part in _MULTI_COMMAND_SPLIT.split(content)) if line]


def locale_for(content: str) -> str:
    text = _clean_message(content)
    first = text.split(None, 1)[0].casefold() if text else ""
    if first in ENGLISH_COMMANDS:
        return "en"
    if first in JAPANESE_COMMANDS:
        return "ja"
    return "zh"


def split_page(query: str) -> tuple[str, int]:
    match = re.search(r"(?:\s+|(?=第|页|ページ))(?:页\s*(\d+)|第\s*(\d+)\s*页|p(\d+)|page\s+(\d+)|ページ\s*(\d+))\s*$", query, re.I)
    if not match:
        return query, 1
    return query[:match.start()].strip(), int(next(value for value in match.groups() if value is not None))


# Historical internal entry point remains available to existing callers.
_split_page = split_page

def _song_name_matches(repository: SongRepository, term: str) -> list[Song]:
    if not term:
        return list(repository.songs)
    match = resolve_exact_alias("song", term, repository)
    if match.ambiguous:
        return []
    if match.entity:
        if match.entity.kind == "song":
            return [song for song in repository.songs if song.id == match.entity.value]
        return [song for song in repository.songs
                if normalize(song.band) == normalize(str(match.entity.value))]
    return repository.search(term, limit=len(repository.songs))


_RARITY_NUMBER = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百]+)"
_CARD_RARITY = re.compile(
    rf"(?:星级\s*=?|rarity\s*=|[★☆])\s*(?P<prefix>{_RARITY_NUMBER})"
    rf"|(?P<suffix>{_RARITY_NUMBER})\s*(?:星(?:级)?|[★☆]|-?stars?(?![A-Za-z]))"
    r"|(?P<stars>[★☆]+)|(?<![A-Za-z])(?P<grade>SSR|SR|R)(?![A-Za-z])", re.I,
)
CARD_RARITIES = {"SSR": 4, "SR": 3, "R": 2}
CARD_RARITY_HELP = {
    "zh": "请指定 SSR（四星）、SR（三星）或 R（二星），例如 /查卡 SSR 或 /查卡 高松灯 四星；暂不支持星级范围。",
    "en": "Choose SSR (4-star), SR (3-star), or R (2-star), e.g. /card SSR or /card tomori 4-star. Rarity ranges are not supported.",
    "ja": "SSR（星4）・SR（星3）・R（星2）から1つ指定してください。例：/カード SSR、/カード ともり ★4。範囲指定には対応していません。",
}
_CardT = TypeVar("_CardT", Card, SupportCard)


def split_card_rarity(query: str) -> tuple[str, int | None]:
    """Extract one explicit rarity; bare IDs and skill levels remain untouched."""
    text = unicodedata.normalize("NFKC", query)
    matches = list(_CARD_RARITY.finditer(text))
    if not matches:
        return text, None
    if len(matches) != 1:
        raise ValueError("expected one card rarity")
    match = matches[0]
    number = match.group("prefix") or match.group("suffix")
    rarity = (CARD_RARITIES[match.group("grade").upper()] if match.group("grade") else
              len(match.group("stars")) if number is None else
              int(number) if number.isdecimal() else
              {"二": 2, "两": 2, "三": 3, "四": 4}.get(number, 0))
    before, after = text[:match.start()], text[match.end():]
    if (rarity not in CARD_RARITIES.values()
            or re.search(r"(?:至少|至多|最多|不低于|不高于|超过|低于|高于|大于|小于|[<>≤≥=~～到至.\-])\s*$", before)
            or re.match(r"\s*(?:及?以上|及?以下|以内|起|[到至~～\-])", after)):
        raise ValueError("invalid or ranged card rarity")
    return (before + " " + after).strip(), rarity


def filter_card_rarity(cards: list[_CardT], rarity: int | None) -> list[_CardT]:
    return [card for card in cards if rarity is None or card.rarity == rarity]


def card_matches(repository: SongRepository, query: str) -> list[Card]:
    term, rarity = split_card_rarity(query)
    cards = list(repository.cards) if not term and rarity is not None else _card_name_matches(repository, term)
    return filter_card_rarity(sorted(cards, key=lambda card: (-card.rarity, card.id)), rarity)


def _card_name_matches(repository: SongRepository, query: str) -> list[Card]:
    """Use the same verified nickname match for text and QQ images."""
    built_in = resolve_character_alias(query)
    if built_in:
        cards = [card for card in repository.cards
                 if normalize(character_identity(card.character)) == normalize(built_in.display)]
        return sorted(cards, key=lambda card: (-card.rarity, card.id))
    match = resolve_exact_alias("card", query, repository)
    if match.ambiguous:
        return []
    if match.entity:
        entity = match.entity
        if entity.kind == "card":
            return [card for card in repository.cards if card.id == entity.value]
        if entity.kind == "character":
            cards = [card for card in repository.cards
                     if normalize(character_identity(card.character)) == normalize(str(entity.value))]
        else:
            cards = [card for card in repository.cards
                     if normalize(card.band) == normalize(str(entity.value))]
        return sorted(cards, key=lambda card: (-card.rarity, card.id))
    return repository.search_cards(query, limit=len(repository.cards))


def support_card_matches(repository: SongRepository, query: str) -> list[SupportCard]:
    term, rarity = split_card_rarity(query)
    cards = (list(repository.support_cards) if not term and rarity is not None
             else _support_card_name_matches(repository, term))
    return filter_card_rarity(sorted(cards, key=lambda card: (-card.rarity, card.id)), rarity)


def _support_card_name_matches(repository: SongRepository, query: str) -> list[SupportCard]:
    built_in = resolve_character_alias(query)
    if built_in:
        cards = [card for card in repository.support_cards if any(
            normalize(character_identity(name)) == normalize(built_in.display) for name in card.characters
        )]
        return sorted(cards, key=lambda card: (-card.rarity, card.id))
    match = resolve_exact_alias("support_card", query, repository)
    if match.ambiguous:
        return []
    if match.entity:
        if match.entity.kind == "support_card":
            return [card for card in repository.support_cards if card.id == match.entity.value]
        cards = [card for card in repository.support_cards if any(
            normalize(character_identity(name)) == normalize(str(match.entity.value))
            for name in card.characters
        )]
        return sorted(cards, key=lambda card: (-card.rarity, card.id))
    return repository.search_support_cards(query, limit=len(repository.support_cards))


def song_matches(repository: SongRepository, query: str, *, match_names=_song_name_matches) -> list[Song]:
    """Apply an optional trailing level filter after the title/band/ID search."""
    exact = exact_songs(repository, query)
    if exact:
        return list(exact)
    normalized = unicodedata.normalize("NFKC", query)
    level_range = re.search(
        r"(?:^|\s)lv\s*(>=|>|<=|<)\s*(\d+(?:\.\d+)?)"
        r"(?:\s+diff=(EASY|NORMAL|HARD|EXPERT))?\s*$", normalized, re.I,
    )
    if level_range:
        term = normalized[:level_range.start()].strip()
        matches = match_names(repository, term)
        operator, value, difficulty = level_range.groups()
        if '.' in value:
            return []
        level = int(value)
        compare = {
            ">=": lambda actual: actual >= level,
            ">": lambda actual: actual > level,
            "<=": lambda actual: actual <= level,
            "<": lambda actual: actual < level,
        }[operator]
        if difficulty:
            return [song for song in matches if any(
                chart.difficulty == difficulty.upper() and compare(chart.level)
                for chart in song.charts
            )]
        return [song for song in matches if song.charts and compare(
            max(chart.level for chart in song.charts)
        )]
    prefixed = re.search(r"(?:^|\s)lv\.?\s*(\d+(?:\.\d+)?)\s*$", normalized, re.I)
    level_match = prefixed or re.search(r"(?:^|\s)(\d+(?:\.\d+)?)\s*$", normalized)
    if level_match and not prefixed and normalized.strip() == level_match.group(1) and level_match.group(1).isdigit():
        exact_id = [song for song in repository.songs if song.id == int(level_match.group(1))]
        if exact_id:
            return exact_id
    term = normalized[:level_match.start()].strip() if level_match else query
    matches = match_names(repository, term)
    if not level_match:
        return matches
    level_text = level_match.group(1)
    if "." in level_text:
        return []
    level = int(level_text)
    return [song for song in matches if any(chart.level == level for chart in song.charts)]


def page_slice(items: list, page: int) -> list:
    return items[(page - 1) * PAGE_SIZE:page * PAGE_SIZE] if page >= 1 else []


def page_notice(kind: str, query: str, page: int, total: int, locale: str) -> str:
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    command = CANONICAL_BY_LOCALE[locale][kind]
    if not 1 <= page <= pages:
        first = f"{command} {query}"
        return {"zh": f"页码超出范围：共 {pages} 页。发送 {first} 查看首页。",
                "en": f"Page out of range: {pages} page(s). Use {first} for page 1.",
                "ja": f"ページは全{pages}ページです。{first} で1ページ目を表示します。"}[locale]
    unit = {"zh": {"songs": "首", "cards": "张", "support_cards": "张"},
            "en": {"songs": " songs", "cards": " cards", "support_cards": " support cards"},
            "ja": {"songs": "曲", "cards": "枚", "support_cards": "枚"}}[locale][kind]
    summary = {"zh": f"第 {page}/{pages} 页 · 共 {total}{unit}",
               "en": f"Page {page}/{pages} · {total}{unit}",
               "ja": f"{page}/{pages}ページ · 全{total}{unit}"}[locale]
    if page < pages:
        next_query = f"{command} {query} " + ({"zh": f"页{page + 1}", "en": f"page {page + 1}", "ja": f"ページ{page + 1}"}[locale])
        return summary + "\n" + {"zh": "下一页：", "en": "Next: ", "ja": "次："}[locale] + next_query
    return summary


def parse_query(content: str) -> tuple[str, str, str | int | None] | None:
    text = _clean_message(content)
    parts = text.split(None, 1)
    if len(parts) != 2:
        return None
    kind = ALIASES.get(parts[0].casefold())
    query = parts[1].strip()
    if not query:
        return None
    if kind == "songs":
        query, page = _split_page(query)
        return ("songs", query, page) if query else None
    if kind == "chart":
        try:
            chart = parse_chart_parameters(query)
        except ValueError:
            return None
        return "chart", chart.query, chart.difficulty or "EXPERT"
    if kind == "cards":
        query, page = _split_page(query)
        return ("cards", query, page) if query else None
    if kind == "support_cards":
        query, page = _split_page(query)
        return ("support_cards", query, page) if query else None
    return None


_INFO_HEADS = ('查活动', '查卡池', '查角色', 'event', 'イベント')
_INFO_ARGUMENT = re.compile(
    r'^(?:[#\d"“「]|id(?:[=<>≥≤\d]|$)|(?:活动|卡池)id|列表|全部|all$|当前|历史|最近|'
    r'乐队|角色|属性|颜色|类型|挑战|试炼|演出试炼|分类|成员卡|留影卡|即将开放|即将开始|开放中|进行中|已结束)', re.I)


def _info_argument(text: str, head: str) -> bool:
    if _INFO_ARGUMENT.match(text) or DATE_HINT.match(text):
        return True
    # Keep ambiguous prose such as 查活动时间 out of the command path.
    from .domain.attributes import attribute_id
    from .query.entity_lexicon import band_id, information_alias_targets
    from .query.gacha_query import CATEGORY_ALIASES, MODES
    if head == '查卡池' and text in MODES:
        return True
    first = text.split('+', 1)[0]
    if (normalize(first) in CATEGORY_ALIASES or attribute_id(first) is not None
            or resolve_character_alias(first) or band_id(first) or information_alias_targets(first)):
        return True
    suffix = re.search(r'(?:[红紅蓝藍绿綠黄黃紫]色?|试炼|挑战|星钻|票券|进行中|当前|历史)$', first)
    if suffix:
        prefix = first[:suffix.start()]
        return bool(prefix and (resolve_character_alias(prefix) or band_id(prefix)
                                or information_alias_targets(prefix) or normalize(prefix) in CATEGORY_ALIASES))
    return False


def _regional_argument(word: str, head: str) -> str:
    folded = unicodedata.normalize('NFKC', word).casefold()
    for region in REGION_ALIASES:
        if folded.startswith(region) and len(folded) > len(region) and _info_argument(folded[len(region):], head):
            return word[:len(region)] + ' ' + word[len(region):]
    return word


def split_joined_info_head(head: str) -> tuple[str, str] | None:
    if head.startswith("查角色卡"):
        return None
    for name in _INFO_HEADS:
        if head.casefold().startswith(name) and len(head) > len(name):
            term = head[len(name):]
            if name == '查角色':
                return name, term
            regional = _regional_argument(term, name)
            folded = unicodedata.normalize('NFKC', term).casefold()
            if regional != term or folded in REGION_ALIASES or _info_argument(folded, name):
                return name, regional
    return None


_JOINED_RANKING = re.compile(
    r'^(查激奏榜线|查榜线|查榜線|榜线|榜線)(?=\S)'
    r'(?=[tT]?\d|id\d|查[岗崗]|第\d+[期季]|总榜|總榜|单曲|單曲|榜单|单档|赛季|'
    r'(?:上|本|这|下|今|去|昨|明|前|后)(?:个)?[年天月日周季]|[qQ][1-4]|'
    + '|'.join(sorted(REGION_ALIASES, key=len, reverse=True)) + r')', re.I)


def _split_info_input(text: str) -> str:
    parts = text.split(None, 1)
    if not parts:
        return text
    first = parts[0]
    normalized = unicodedata.normalize('NFKC', first)
    if match := _JOINED_RANKING.match(normalized):
        text = text[:match.end()] + ' ' + text[match.end():]
    elif first.startswith('查激奏榜线') and first != '查激奏榜线':
        # Only split a confirmed band. Keep questions such as 频率是多少 out of the command path.
        prefix = normalized.removeprefix('查激奏榜线')
        band = re.split(r'[tT]\d|赛季|单档|榜单|前十竞速', prefix, maxsplit=1)[0]
        if date_hint := DATE_HINT.search(band):
            band = band[:date_hint.start()]
        if band and band_id(band) is not None:
            text = '查激奏榜线 ' + text[len('查激奏榜线'):]
    if text.partition(' ')[0] in RANKING_HEADS:
        return re.sub(r'^(\S+\s+查[岗崗])(?=[tT]?\d)', r'\1 ', text)
    if joined := split_joined_info_head(first):
        return ' '.join((*joined, *parts[1:]))
    if len(parts) > 1 and first.casefold() in _INFO_HEADS and first != '查角色':
        selector, *tail = parts[1].split(None, 1)
        if (selected := _regional_argument(selector, first)) != selector:
            return ' '.join((first, selected, *tail))
    return text


def _command_tip(content: str) -> str | None:
    text = _clean_message(content)
    if not text:
        return None
    locale = locale_for(content)
    helps = COMMAND_HELPS[locale]
    canonical = CANONICAL_BY_LOCALE[locale]
    parts = text.split(None, 1)
    first, rest = parts[0], parts[1] if len(parts) > 1 else ""
    if any(first.casefold().startswith(name) for name in UNAVAILABLE_COMMANDS):
        return tr(locale, "unavailable")
    kind = ALIASES.get(first.casefold())
    if kind in helps and not rest.strip():
        return helps[kind]

    # A pasted command with its argument joined directly to the name.
    for alias in sorted(ALIASES, key=len, reverse=True):
        if ALIASES[alias] in canonical and first.casefold().startswith(alias) and len(first) > len(alias):
            suffix = first[len(alias):]
            if suffix and not suffix.isalpha():
                tail = f" {rest.strip()}" if rest.strip() else ""
                return tr(locale, "missing_space", command=canonical[ALIASES[alias]], argument=suffix + tail) + "\n" + helps[ALIASES[alias]]
            if suffix and alias in {"查曲", "查谱面", "查卡", "查卡面", "查留影卡", "查留影卡面", "查支援卡", "支援卡"}:
                if suffix in {"角色"}:
                    return tr(locale, "unknown") + "\n" + HELP_TEXTS[locale]
                return tr(locale, "missing_space", command=canonical[ALIASES[alias]], argument=suffix) + "\n" + helps[ALIASES[alias]]

    candidates = {
        "zh": ("查曲", "查谱面", "查卡", "查留影卡", "查活动", "查卡池", "查角色", "ycx", "数据状态", "帮助"),
        "en": ("song", "chart", "card", "support", "event", "gacha", "ycx", "status", "help"),
        "ja": ("曲", "譜面", "カード", "サポート", "イベント", "ガチャ", "予想線", "状態", "ヘルプ"),
    }[locale]
    candidate = max(candidates, key=lambda name: SequenceMatcher(None, first, name).ratio())
    similarity = SequenceMatcher(None, first, candidate).ratio()
    if similarity >= 0.55 and (content.strip().startswith(("/", "／")) or first[:1] in {"查", "谱", "卡", "数", "帮"}):
        argument = f" {rest.strip()}" if rest.strip() else ""
        if candidate in UNAVAILABLE_COMMANDS:
            return tr(locale, "typo", typed=first, command=f"/{candidate}{argument}") + "\n" + tr(locale, "unavailable")
        return tr(locale, "typo", typed=first, command=f"/{candidate}{argument}") + "\n" + helps.get(ALIASES.get(candidate, ""), HELP_TEXTS[locale])
    if content.strip().startswith(("/", "／")):
        return tr(locale, "unknown") + "\n" + HELP_TEXTS[locale]
    return None


def _suggest(query: str, values: list[tuple[str, str]], locale: str) -> str:
    needle = normalize(query)
    if not needle or needle.isdigit():
        return ""
    ranked = []
    for name, label in values:
        score = SequenceMatcher(None, needle, normalize(name)).ratio()
        if score >= 0.5:
            ranked.append((score, label))
    ranked.sort(key=lambda item: -item[0])
    labels = list(dict.fromkeys(label for _, label in ranked[:3]))
    return tr(locale, "suggest", names=("、" if locale == "zh" else ", ").join(labels)) if labels else ""


def _format_charts(song: Song) -> str:
    from .data import note_text
    return "\n".join(
        f"{chart.difficulty:<6} Lv.{chart.level:g} · {note_text(chart.notes)}"
        for chart in song.charts
    ) or "暂无谱面数据"


_SKILL_LABELS = {
    "zh": {"leaderSkill": "队长技能", "liveSkill": "Live 技能", "gekisouSkill": "激奏技能",
           "supportSkill": "支援技能", "gekisouSupportSkill": "激奏支援技能", "skill": "技能"},
    "en": {"leaderSkill": "Leader skill", "liveSkill": "Live skill", "gekisouSkill": "Gekisou skill",
           "supportSkill": "Support skill", "gekisouSupportSkill": "Gekisou support", "skill": "Skill"},
    "ja": {"leaderSkill": "リーダースキル", "liveSkill": "ライブスキル", "gekisouSkill": "激奏スキル",
           "supportSkill": "サポートスキル", "gekisouSupportSkill": "激奏サポート", "skill": "スキル"},
}


def rarity_text(rarity: int) -> str:
    return {2: "R", 3: "SR", 4: "SSR"}.get(rarity, f"未知稀有度({rarity})")


def _skill_lines(skills: tuple[Skill, ...], locale: str) -> list[str]:
    labels = _SKILL_LABELS[locale]
    lines = []
    for skill in skills:
        label = labels.get(skill.kind, labels["skill"])
        line = f"{label}：{localized_text(skill, 'name', locale)}"
        description = localized_text(skill, "description", locale)
        lines.append(line + (f"\n效果（Lv.5）：{description}" if description else ""))
    return lines


def _format_card_detail(card: Card, locale: str) -> str:
    from .query.card_catalog import detail_text
    return detail_text(card, locale)


def _format_support_card_detail(card: SupportCard, locale: str) -> str:
    from .query.card_catalog import detail_text
    return detail_text(card, locale)


def _choose(repository: SongRepository, query: str, locale: str = "zh") -> tuple[Song | None, str | None]:
    from .query.song_identity import unique_candidates, candidate_text
    matches = unique_candidates(repository, query)
    if not matches:
        return None, tr(locale, "not_found_generic", query=query)
    from .query.song_identity import literal_song_match
    if len(matches) > 1 or (matches and not literal_song_match(repository, query, matches[0])):
        return None, candidate_text(matches)
    return matches[0], None


@dataclass(frozen=True)
class CommandResult:
    parsed: tuple[str, str, str | int | None]
    songs: tuple[Song, ...] = ()
    cards: tuple[Card, ...] = ()
    support_cards: tuple[SupportCard, ...] = ()
    hint: str | None = None
    catalog: CardAnswer | None = None
    song_selection: SongAnswer | None = None
    cutoff: CutoffAnswer | None = None
    status: str = "success"
    candidates: tuple[Song, ...] = ()
    query_spec: object | None = None
    activity: object | None = None
    info: InfoAnswer | None = None
    chart_mirror: bool = False
    chart_coverage: tuple[float, ...] = ()
    skill_table: SkillTable | None = None
    date_label: str = ""
    watch: WatchAnswer | None = None

    def __post_init__(self):
        for answer in (self.cutoff, self.catalog, self.song_selection, self.activity, self.info, self.skill_table, self.watch):
            if answer is not None:
                object.__setattr__(self, "status", answer.status)
                return
        if self.status == "success" and self.parsed[0] in {"songs", "cards", "support_cards"}:
            if not (self.songs or self.cards or self.support_cards):
                object.__setattr__(self, "status", "empty")


def is_watch_command(head: str, subcommand: str) -> bool:
    return (head == "查激奏榜线" or ALIASES.get(head) == "event_cutoff") and subcommand in {"查岗", "查崗"}


def resolve_command(content: str, repository: SongRepository, *,
                    direct_song_keywords=True, apply_ranking_region=True, calendar_lookup=False, date_region=None) -> CommandResult | None:
    """Select records once so text and image use the same request result."""
    text = _clean_message(content)
    parts = text.split(None, 1)
    head = parts[0].casefold() if parts else ""
    if head in RANKING_HEADS:
        arguments = parts[1] if len(parts) > 1 else ""
        subcommand = arguments.split(None, 1)
        if subcommand and is_watch_command(head, subcommand[0]):
            from .query.player_watch import execute_watch
            answer = execute_watch(subcommand[1] if len(subcommand) > 1 else "", repository,
                                   arena=head == "查激奏榜线",
                                   default=CURRENT_REGION.get().code)
            return CommandResult(("player_watch", "", None), watch=answer)
        if apply_ranking_region:
            arguments = ranking_arguments(arguments, CURRENT_REGION.get().code)
        if head in {"查榜线", "榜线", "查榜線", "榜線"}:
            answer = execute_cutoff(parse_cutoff(f"{head} {arguments}"), repository)
            if answer.choices:
                return CommandResult(("event_cutoff", "", None), info=answer.choices)
            return CommandResult(("event_cutoff", "", answer.request.rank), cutoff=answer)
        from .query.public_queries import execute_arena
        answer = (execute_arena(arguments, repository) if head == "查竞技场"
                  else execute_arena(arguments, repository, command=head))
        return CommandResult(("arena", text, None), info=answer)
    if head == "查角色":
        from .query.character_query import execute_character
        answer = execute_character(parts[1] if len(parts) > 1 else "", repository)
        return CommandResult(("character", text, None), info=answer)
    if head == "查卡池":
        from .query.gacha_query import execute_gacha
        answer = execute_gacha(parts[1] if len(parts) > 1 else "", repository)
        return CommandResult(("gacha", text, None), info=answer)
    if head in {"查活动", "event", "イベント"}:
        from .query.activity_query import execute_activity, HELP as activity_help
        query = parts[1] if len(parts) > 1 else ""
        if not calendar_lookup and any(word in {'日程', '日程开始', '下期'} for word in query.split()):
            answer = InfoAnswer(activity_help, 'invalid_arguments')
        else:
            answer = execute_activity(query, repository)
        return CommandResult(("activity", text, None), activity=answer)
    kind = ALIASES.get(head)
    if kind and len(parts) > 1 and date_region is None:
        from .domain.regions import catalog_arguments
        try:
            region, stripped = catalog_arguments(text)
        except ValueError as exc:
            return CommandResult((kind, parts[1], None), hint=str(exc), status="invalid_arguments")
        if stripped != text:
            parts, date_region = stripped.split(None, 1), region
    if kind in {"cards", "support_cards"} or head in {"查角色卡", "查snap", "snap", "查支援卡面", "查snap卡面"}:
        support = kind == "support_cards" or head in {"查snap", "snap", "查支援卡面", "查snap卡面"}
        query = parts[1] if len(parts) > 1 else ""
        art = head in {"查留影卡面", "查卡面", "查支援卡面", "查snap卡面"}
        if not art and unicodedata.normalize("NFKC", query).strip().casefold() == "id":
            table = skill_table(repository.capture_catalog(), support=support, locale=locale_for(content))
            return CommandResult(("skill_table", "id", None), skill_table=table)
        answer = query_cards(query, repository, support=support, art=art, direct_command=True, date_region=date_region)
        kind = "support_cards" if support else "cards"
        return CommandResult((kind, answer.request.query, answer.request.page),
                             cards=() if support else answer.cards,
                             support_cards=answer.cards if support else (), catalog=answer, date_label=answer.date_label)
    if kind == "songs" and direct_song_keywords and len(parts) > 1:
        query = parts[1].strip()
        parsed = ("songs", query, 1)
        try:
            release = release_query(query, repository.songs, date_region, protect_numbers=DECIMAL_LEVEL.finditer)
            if release:
                parsed = ("songs", release.description, 1)
            query = unquote_title(release.text if release else query)
            request = parse_filter(query, repository, direct_syntax=True) if query else SongFilter()
        except ValueError as exc:
            return CommandResult(parsed, hint=str(exc), status="invalid_arguments")
        answer = execute_song_filter(request, repository, direct_song_keywords=True, release=release)
        if release:
            return CommandResult(parsed, songs=answer.songs, song_selection=answer,
                                 candidates=answer.suggestions, date_label=release.label)
        if request.term and request.query == request.term and not answer.songs:
            if answer.suggestions:
                hint = song_suggestion_text(answer.suggestions, locale_for(content), answer.warning,
                                            limit=answer.suggestion_limit)
                return CommandResult(parsed, status="ambiguous", candidates=answer.suggestions, hint=hint)
            hint = tr(locale_for(content), "not_found_song", query=query)
            if answer.warning:
                hint += "\n" + answer.warning
            return CommandResult(parsed, hint=hint)
        return CommandResult(parsed, songs=answer.songs, song_selection=answer, candidates=answer.suggestions)
    if kind == "chart":
        return _chart_command(parts[1] if len(parts) > 1 else "", repository, locale_for(content), date_region)
    parsed = parse_query(content)
    if not parsed:
        return None
    kind, query, _ = parsed
    if kind == "songs":
        try:
            exact = exact_songs(repository, query)
            if exact:
                return CommandResult(parsed, songs=tuple({song.id: song for song in exact}.values()))
            has_conditions = re.search(r"颜色|属性|激奏|击奏|乐队=|\blv|[<>=]|(?:^|\s)(?:EX|HD|NM|EZ|EXPERT|HARD|NORMAL|EASY)(?:\s|$)", query, re.I)
            request = parse_filter(query, repository, force=bool(has_conditions), direct_syntax=direct_song_keywords)
            if request is not None:
                answer = execute_song_filter(request, repository, int(parsed[2]),
                                             direct_song_keywords=direct_song_keywords)
                return CommandResult(parsed, songs=answer.songs, song_selection=answer, candidates=answer.suggestions)
        except ValueError as exc:
            return CommandResult(parsed, hint=str(exc), status="invalid_arguments")
        return CommandResult(parsed, songs=tuple(song_matches(repository, query)))
    if kind in {"cards", "support_cards"}:
        try:
            if kind == "cards":
                return CommandResult(parsed, cards=tuple(card_matches(repository, query)))
            return CommandResult(parsed, support_cards=tuple(support_card_matches(repository, query)))
        except ValueError:
            return CommandResult(parsed, hint=CARD_RARITY_HELP[locale_for(content)])
    return None


def _chart_command(text: str, repository: SongRepository, locale: str, date_region=None) -> CommandResult:
    from .query.song_identity import candidate_text, SHORT_SONG_SUGGESTION_LIMIT
    from .structured_query import QuerySpec

    if not text:
        return CommandResult(("chart", "", None), hint=tr(locale, "chart_usage"), status="invalid_arguments")
    try:
        release = release_query(text, repository.songs, date_region, chart=True)
        options = parse_chart_parameters(unquote_title(release.text if release else text), repository, locale,
                                         allow_empty=bool(release))
    except ValueError as exc:
        return CommandResult(("chart", text, None), hint=str(exc), status="invalid_arguments")
    query, difficulty = options.query or " ".join(options.bands), options.difficulty or "EXPERT"
    parsed = ("chart", query, difficulty)
    matches, limit = direct_song_names(repository, options.query)
    if options.bands:
        matches = tuple(song for song in matches if song.band in options.bands)
    if release:
        days = release.matching(repository.capture_catalog(), "songs", matches, difficulty)
        matches = sorted((s for s in matches if s.id in days), key=lambda s: (-days[s.id].toordinal(), song_order(s)))
        query = release.description
    if not matches:
        return CommandResult(parsed, status="unknown_entity", hint=tr(locale, "not_found_chart", query=text))
    if limit:
        candidates = song_suggestions(matches, limit)
        hint = candidate_text(candidates, difficulty, mirror=options.mirror, coverage=options.coverage,
                              short_typo=limit == SHORT_SONG_SUGGESTION_LIMIT, locale=locale)
        return CommandResult(parsed, hint=hint, status="ambiguous", candidates=candidates,
                             chart_mirror=options.mirror, chart_coverage=options.coverage)
    if len(matches) > 1 or (not options.query and not release):
        spec = QuerySpec("chart", display_name=query, difficulty=difficulty, chart_mirror=options.mirror,
                         chart_coverage=options.coverage)
        return CommandResult(("songs", query, 1), songs=tuple(matches if release else sorted(matches, key=song_order)),
                             query_spec=spec, date_label=release.label if release else "")
    return CommandResult(parsed, songs=matches, chart_mirror=options.mirror, chart_coverage=options.coverage)


def _safe_sync_time(value: object, locale: str) -> str:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                beijing = timezone(timedelta(hours=8))
                return parsed.astimezone(beijing).strftime("%Y-%m-%d %H:%M UTC+08:00")
        except ValueError:
            pass
    return tr(locale, "unknown_time")


def _catalog_unknowns(catalog: CatalogView) -> dict[str, int]:
    """Count explicit unresolved fields, not inferred missing game content."""
    return {
        "notes": sum(chart.notes is None for song in catalog.songs for chart in song.charts),
        "traits": sum(not song.traits or not song.traits.color or not song.traits.missions
                      for song in catalog.songs),
        "member_skills": sum(card.catalog.get("skill_index_complete") is False for card in catalog.cards),
        "member_summaries": sum(card.catalog.get("compact_summary_complete",
                                                  card.catalog.get("member_summary_complete")) is False
                                for card in catalog.cards),
        "member_tags": sum(card.catalog.get("tags_complete") is False for card in catalog.cards),
        "support_skills": sum(card.catalog.get("skill_index_complete") is False
                              for card in catalog.support_cards),
        "activity_times": sum(item.start_at is None or item.end_at is None for item in catalog.activities),
        "gacha_times": sum(item.start_at is None or item.end_at is None for item in catalog.gachas),
    }


def _catalog_change_text(catalog: CatalogView, locale: str) -> str:
    summary = catalog.metadata.get("change_summary")
    if not isinstance(summary, dict) or not isinstance(summary.get("ids"), dict):
        return tr(locale, "changes_unavailable")
    names = {
        "songs": {item.id: localized_text(item, "title", locale) for item in catalog.songs},
        "cards": {item.id: localized_text(item, "title", locale) for item in catalog.cards},
        "support-cards": {item.id: localized_text(item, "title", locale) for item in catalog.support_cards},
        "characters": {item.id: item.names.get(locale) or item.name for item in catalog.characters},
        "gacha": {item.id: item.names.get(locale) or item.title for item in catalog.gachas},
        "events": {item.id: item.names.get(locale) or item.title for item in catalog.activities},
    }
    labels = {
        "zh": ("歌曲", "成员卡", "留影卡", "人物", "卡池", "活动"),
        "en": ("songs", "member cards", "support cards", "characters", "gachas", "events"),
        "ja": ("楽曲", "メンバーカード", "サポートカード", "キャラクター", "ガチャ", "イベント"),
    }[locale]
    rows = []
    for key, label in zip(names, labels):
        ids = summary["ids"].get(key, ())
        if not isinstance(ids, list) or not ids:
            continue
        examples = []
        for ident in ids[:3]:
            title = " ".join(str(names[key].get(ident, "")).split())[:36]
            examples.append(f"{ident} {title}".strip())
        rows.append(f"{label} {len(ids)}：{'、'.join(examples)}" + (f" 等" if len(ids) > 3 else ""))
    stamp = summary.get("at")
    when = _safe_sync_time(datetime.fromtimestamp(stamp, timezone.utc).isoformat(), locale) if type(stamp) in (int, float) and 0 < stamp < 253402300800 else tr(locale, "unknown_time")
    heading = "changes_unsaved" if catalog.metadata.get("change_summary_saved") is False else "changes_header"
    return tr(locale, heading, time=when) + "\n" + ("\n".join(rows) if rows else tr(locale, "changes_none"))


def handle_command(content: str, repository: SongRepository,
                   resolved: CommandResult | None = None) -> str | None:
    text = _clean_message(content)
    locale = locale_for(content)
    if text.casefold() in {"介绍", "about", "简介"}:
        return INTRO
    if not text:
        return HELP_TEXTS[locale]
    from .query.continuation import parse_operation, MISSING
    if parse_operation(text) is not None:
        return MISSING
    if text.startswith("帮助 "):
        topic = text.split(None, 1)[1].strip().lstrip("/／").casefold()
        words = topic.split()
        if len(words) == 2 and is_watch_command(*words):
            topic = words[0]
        key = "查活动" if topic in {"event", "イベント"} else ALIASES.get(topic, topic)
        return QUERY_GUIDES.get(key, HELP_TEXTS[locale])
    if text.casefold() in {"帮助", "help", "菜单", "指令", "ヘルプ"}:
        return HELP_TEXTS[locale]
    if text.casefold() in {"语言", "language", "言語"}:
        return tr(locale, "language")
    if text.split(None, 1)[0].casefold() in UNAVAILABLE_COMMANDS:
        return tr(locale, "unavailable")
    if text.casefold() == "调试数据":
        snapshot = QUERY_DEBUG_COUNTERS.snapshot()
        return (
            "AI 调试数据（本次进程启动后）\n"
            f"成功 API 调用：{snapshot.successful_api_calls} 次\n"
            f"产生实际检索内容的 AI 查询：{snapshot.useful_ai_queries} 次"
        )
    if text.casefold() in {"数据状态", "状态", "版本", "status", "状態"}:
        catalog = repository.capture_catalog()
        state = catalog.cache_state
        if state not in {"fresh", "cached", "stale", "unsaved"}:
            state = "unknown"
        status = tr(
            locale, "version", songs=len(catalog.songs), cards=len(catalog.cards),
            support_cards=len(catalog.support_cards),
            skill_index=f"{sum(bool(card.skills) for card in catalog.cards)}/{len(catalog.cards)}",
            time=_safe_sync_time(catalog.last_successful_sync_at, locale),
            cache=tr(locale, "cache_" + state),
        )
        traits = repository.song_traits
        saved = traits.saved
        main_catalog = getattr(repository, "data_source", "yume") == "haneoka"
        if main_catalog:
            status = status.replace("Project Yume", "Haneoka JP + INTL")
            saved = {"release": catalog.metadata.get("data_version", "未知"),
                     "fetched_at": catalog.metadata.get("cached_at")}
        count = sum(bool(s.traits and s.traits.color and s.traits.missions) for s in catalog.songs)
        history = repository.event_cutoffs.history
        history_text = "\n" + history.status_text() if history else "\n榜线历史：未配置"
        sampler = getattr(repository, "cutoff_sampler", None)
        history_text += "\n周期采样：" + (sampler.last_state if sampler else "未启动")
        catalog_text = ""
        if main_catalog:
            counts = _catalog_unknowns(catalog)
            labels = {
                "zh": ("谱面 Note", "歌曲属性／激奏", "成员卡技能", "成员卡摘要", "得意标签", "留影卡技能", "活动时间", "卡池时间"),
                "en": ("chart notes", "song traits", "member skills", "member summaries", "best-song tags", "support skills", "event times", "gacha times"),
                "ja": ("譜面ノーツ", "楽曲属性／激奏", "メンバースキル", "メンバー概要", "得意タグ", "サポートスキル", "イベント時刻", "ガチャ時刻"),
            }[locale]
            detail = "、".join(f"{label} {value}" for label, value in zip(labels, counts.values()) if value)
            catalog_text = "\n" + tr(locale, "unknown_catalog", count=sum(counts.values()), detail=detail or "0")
            catalog_text += "\n" + _catalog_change_text(catalog, locale)
        return (status + "\n" + tr(locale, "aliases_" + alias_status()) + tr(locale, "aliases_unverified", count=unverified_alias_count(repository)) + f"\n歌曲颜色／激奏：{count}/{len(catalog.songs)} · Haneoka · "
                + ("旧缓存" if (catalog.cache_state == "stale" if main_catalog else traits.stale) else "有效缓存" if saved else "等待后台获取")
                + (f"\n属性版本：{saved['release']}\n本机获取：{_safe_sync_time(saved['fetched_at'], locale)}" if saved else "") + catalog_text + history_text)

    selection = resolved if resolved is not None else resolve_command(content, repository)
    parsed = selection.parsed if selection else None
    if selection and selection.skill_table is not None:
        return selection.skill_table.text()
    if selection and selection.info is not None:
        return selection.info.public_text
    if selection and selection.activity is not None:
        return selection.activity.text
    if selection and selection.status in {"ambiguous", "invalid_arguments"} and selection.hint:
        return selection.hint
    if selection and selection.watch is not None:
        return selection.watch.text
    if selection and selection.cutoff is not None:
        return selection.cutoff.text
    if selection and selection.catalog is not None:
        return selection.catalog.text(locale)
    if selection and selection.song_selection is not None:
        return selection.song_selection.text(locale)
    if parsed and parsed[0] in {"songs", "cards", "support_cards"} and selection.hint:
        return selection.hint
    if parsed and parsed[0] == "songs":
        matches = selection.songs
        if getattr(selection.query_spec, "intent", "") == "chart":
            rows = [f"{i}. {localized_text(s, 'title', locale)} · {localized_text(s, 'band', locale)} · ID {s.id}"
                    for i, s in enumerate(matches, 1)]
            return "\n".join((*rows, tr(locale, "chart_list_actions")))
        if not matches:
            variants = [(title, f"{localized_text(song, 'title', locale)}（{song.id}）") for song in repository.songs
                        for title in (*song.titles, *song.localized.get("title", {}).values())]
            return tr(locale, "not_found_song", query=parsed[1]) + _suggest(parsed[1], variants, locale) + "\n" + COMMAND_HELPS[locale]["songs"]
        page = int(parsed[2])
        visible = page_slice(matches, page)
        if not visible:
            return page_notice("songs", parsed[1], page, len(matches), locale)
        return tr(locale, "songs") + "\n" + "\n".join(
            f"{index:02d}. ID {song.id}  {localized_text(song, 'title', locale)} · {localized_text(song, 'band', locale)}  " + " / ".join(f"{chart.level:g}" for chart in song.charts)
            + "\n" + describe_song(song) for index, song in enumerate(visible, 1)
        ) + "\n" + page_notice("songs", parsed[1], page, len(matches), locale) + "\n" + tr(locale, "song_list_actions")

    if parsed and parsed[0] == "chart":
        query = parsed[1]
        song = selection.songs[0] if selection.songs else None
        hint = selection.hint
        if not song:
            return hint or tr(locale, "not_found_chart", query=query)
        charts = song.charts if parsed[2] is None else tuple(c for c in song.charts if c.difficulty == parsed[2])
        from .data import note_text
        result = f"[{tr(locale, 'chart')}] {localized_text(song, 'title', locale)}（ID {song.id}）\n" + ("\n".join(f"{c.difficulty} Lv.{c.level:g} · {note_text(c.notes)}" for c in charts) or tr(locale, "no_charts"))
        result += "\n" + describe_song(song)
        return f"{result}\n{hint}" if hint else result

    if parsed and parsed[0] == "cards":
        matches = selection.cards
        if not matches:
            alias = resolve_character_alias(parsed[1])
            if alias:
                return tr(locale, "alias_card", query=parsed[1], name=alias.display)
            variants = [(value, f"{localized_text(card, 'character', locale)}（{card.id}）") for card in repository.cards
                        for value in (card.title, card.character, card.band, *(name for fields in card.localized.values() for name in fields.values()))]
            return tr(locale, "not_found_card", query=parsed[1]) + _suggest(parsed[1], variants, locale) + "\n" + COMMAND_HELPS[locale]["cards"]
        if parsed[1].isdigit() and matches[0].id == int(parsed[1]):
            return _format_card_detail(repository.card_with_detail(matches[0]), locale)
        page = int(parsed[2])
        visible = page_slice(matches, page)
        if not visible:
            return page_notice("cards", parsed[1], page, len(matches), locale)
        return tr(locale, "cards") + "\n" + "\n".join(f"{c.id}  {rarity_text(c.rarity)} {localized_text(c, 'character', locale)} · {localized_text(c, 'title', locale)}" for c in visible) + "\n" + page_notice("cards", parsed[1], page, len(matches), locale) + "\n" + tr(locale, "next_card")

    if parsed and parsed[0] == "support_cards":
        matches = selection.support_cards
        if not matches:
            variants = [(value, f"{localized_text(card, 'character', locale)}（{card.id}）")
                        for card in repository.support_cards
                        for value in (card.title, card.character, *card.characters,
                                      *(name for fields in card.localized.values() for name in fields.values()))]
            return tr(locale, "not_found_support_card", query=parsed[1]) + _suggest(parsed[1], variants, locale) + "\n" + COMMAND_HELPS[locale]["support_cards"]
        if parsed[1].isdigit() and matches[0].id == int(parsed[1]):
            return _format_support_card_detail(repository.support_card_with_detail(matches[0]), locale)
        page = int(parsed[2])
        visible = page_slice(matches, page)
        if not visible:
            return page_notice("support_cards", parsed[1], page, len(matches), locale)
        return tr(locale, "support_cards") + "\n" + "\n".join(
            f"{card.id}  {rarity_text(card.rarity)} {localized_text(card, 'character', locale)} · {localized_text(card, 'title', locale)}"
            for card in visible
        ) + "\n" + page_notice("support_cards", parsed[1], page, len(matches), locale) + "\n" + tr(locale, "next_support_card")

    return _command_tip(content)
