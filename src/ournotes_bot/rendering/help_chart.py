# L3
# Input: A public help topic with localized examples.
# Output: One statechart. The directory and both art commands use text only.
# Pos: Rendering / Core. A slash command labels a transition, not a step per term.
# Effects: CPU and verified local artwork only. Bounded cache of public help images.
from functools import lru_cache

from ..domain.command_help import Guide
from .haneoka_theme import font
from .help_diagram import BAND, GOLD, ICE, MID, MINT, TRACK, Statechart
from .image_output import encode_image, reclaim_after_render
from .song_art import NIGHT, SOFT, TEXT


def _filters(c, g):
    if g.topic == '查角色':
        a, b = c.inputs(2)
        c.band(a)
        c.word(b, MID, 'Gt.', 86)
        return

    a, b, d = c.inputs(3)
    if g.topic == '查曲':
        c.band(a)
        c.attribute(b, 3)
        c.difficulty(d, MID - 42, 'EXPERT')
        c.word(d, MID + 43, '24', 70)
    elif g.topic == '查活动':
        c.band(a)
        c.boost_colors(b)
        c.word(d, MID, g.label('挑战', 'Challenge', 'チャレンジ'), 63, limit=232)
    elif g.topic == '查卡池':
        c.word(a, MID, 'HK', 79)
        c.word(b, MID, g.label('11月', 'Nov', '11月'), 66)
        c.portraits(d, 1, 2)
    else:
        support = g.topic == '查留影卡'
        if support:
            c.portraits(a, 1, 2)
        else:
            c.portraits(a, 1)
        if not c.art(b, MID, 'gacha/assets/game/RarityIconCenter_SSR.png', 193, 136):
            c.word(b, MID, 'SSR', 76, '#decfff')
        c.attribute(d, 1 if support else 4)


def _transition(c, top, bottom, command):
    y = (top + bottom) / 2
    c.draw.line((540, top, 540, y - 70), TRACK, 5)
    c.command(y, command, limit=868)
    c.edge(540, y + 70, 540, bottom - 2)


def _matches(c, g, unit):
    """The return path enters the filter state below its initial transition."""
    _transition(c, BAND, 473, g.examples[0])
    c.draw.polygon((509, 504, 540, 473, 571, 504, 540, 535), '#263a50', MINT, 5)
    empty, single, many = g.label((f'0 {unit}', f'1 {unit}', f'多{unit}'),
                                  ('0', '1', '2+'), ('0件', '1件', '複数'))
    c.edge(509, 504, 52, 504, 52, 181, 98, 181)
    c.word(252, 449, f'[{empty}]', 48, SOFT)
    for side, label in ((-1, single), (1, many)):
        x = 540 + side * 249
        end = 1057 if g.topic == '查谱面' and side == -1 else 718
        c.edge(540 + side * 16, 520, 540 + side * 76, 580, x, 580, x, end, color=MINT)
        c.word(x - side * 115, 647, f'[{label}]', 51, MINT, limit=180)


def _result(c, x, y, label, *, many):
    c.state(x, y, 430, 154)
    c.word(x + 47, y, label, 57, limit=304)
    x -= round(font(57, True, label.isascii()).getlength(label) / 2) + 16
    if many:
        for dy in (-24, 0, 24):
            c.draw.rounded_rectangle((x - 32, y + dy - 6, x - 20, y + dy + 6), 3, MINT)
            c.draw.rounded_rectangle((x - 10, y + dy - 4, x + 33, y + dy + 4), 3, SOFT)
    else:
        c.draw.rounded_rectangle((x - 29, y - 33, x + 29, y + 33), 6, outline=SOFT, width=5)
        c.draw.rectangle((x - 17, y - 20, x + 17, y + 1), MINT)
        c.draw.line((x - 17, y + 15, x + 17, y + 15), SOFT, 5)


def _catalog(g):
    units = {'查曲': '首', '查卡': '张', '查留影卡': '张', '查角色': '人', '查活动': '期', '查卡池': '个'}
    name = {'查曲': '歌曲', '查卡': '卡牌', '查留影卡': '卡牌'}.get(g.topic, g.topic[1:])
    c = Statechart(1024, g)
    _filters(c, g)
    _matches(c, g, units[g.topic])
    _result(c, 291, 798, g.label(name + '详情', 'Details', '詳細'), many=False)
    _result(c, 789, 798, g.label(name + '列表', 'List', '一覧'), many=True)
    c.edge(291, 875, 291, 962, 510, 962)
    c.edge(789, 875, 789, 962, 570, 962)
    c.final(540, 962)
    return c


def _lanes(c, x, direction):
    """A schematic reflection on twelve lanes, including the swipe direction."""
    y, step = 1164, 34
    c.draw.rectangle((x, y, x + 12 * step, y + 240), NIGHT)
    for i in range(13):
        at = x + i * step
        c.draw.line((at, y, at, y + 240), '#464e70' if i % 3 == 0 else '#2f3554', 2)
    for dy in (0, 60, 120, 180, 240):
        c.draw.line((x, y + dy, x + 12 * step, y + dy), '#404869', 2)

    def lane(i):
        return x + (6 + direction * (i - 6)) * step

    a, b = lane(3), lane(5)
    c.draw.polygon((a - 37, y + 195, b - 37, y + 65, b + 37, y + 65, a + 37, y + 195), '#31626d')
    for i, dy, color in ((3, 195, MINT), (5, 65, MINT), (9, 195, ICE), (8, 130, ICE), (9, 65, '#ff9a98')):
        at = lane(i)
        c.draw.rounded_rectangle((at - 47, y + dy - 10, at + 47, y + dy + 10), 6, color)
    c.edge(lane(8), y + 28, lane(10), y + 28, color='#ff9a98')


def _chart(g):
    c = Statechart(1552, g)
    a, b, d, e = c.inputs(4)
    c.word(a, MID, '迷星叫', 53, limit=166)
    c.difficulty(b, MID, 'HARD', 157)
    for side, color in ((-1, '#9388c3'), (1, '#d6c5ff')):
        c.draw.polygon((d + side * 13, 67, d + side * 13, 165, d + side * 67, 165), color)
    c.draw.line((d, 56, d, 176), SOFT, 3)
    c.word(e, MID, '6.5s', 68)
    _matches(c, g, '首')
    _result(c, 789, 798, g.label('候选列表', 'Song list', '候補一覧'), many=True)
    c.edge(789, 875, 789, 1057)
    c.command(961, g.examples[1], center=891, size=67, limit=145)
    c.state(540, 1244, 994, 368)
    c.word(279, 1116, g.label('原谱示意', 'Example', '通常の例'), 49)
    c.word(801, 1116, g.label('镜像', 'Mirrored', 'ミラー'), 49, MINT)
    _lanes(c, 75, 1)
    _lanes(c, 597, -1)
    c.edge(505, 1284, 575, 1284)
    c.edge(540, 1428, 540, 1467)
    c.final(540, 1498)
    return c


def _positions(c, x, y, rank, *, single=False):
    first, last = max(1, rank - 10), rank + 10
    for i in range(first, last + 1):
        dx = x - 195 + (i - first) * 390 / (last - first)
        color = GOLD if i == rank else '#444d6a' if single else ICE
        height = 78 if i == rank else 47 if i % 5 == 0 else 35
        c.draw.rounded_rectangle((dx - 6, y - height, dx + 6, y), 5, color)
        if i == rank or (not single and i in (first, last)):
            c.word(dx, y + 51, str(i), 49, GOLD if i == rank else SOFT)


def _alternatives(g):
    """Align mutually exclusive commands and their outcomes in the same columns."""
    t = g.label
    examples = g.examples[:2]
    if g.topic == '查榜线':
        initial = t('总榜名次', 'Overall ranks', '総合順位')
        results = ('', '')
    elif g.topic == '主服务器':
        initial = t('本会话主服', 'Default server', 'トークのサーバー')
        results = t(('默认日服', '恢复默认'), ('Use JP', 'Reset'), ('日本に設定', '設定を解除'))
    elif g.topic == '查竞技场':
        initial = t('竞技场', 'Arena', 'アリーナ')
        results = t(('舞台轮换', '激奏排名'), ('Rotation', 'Rankings'), ('ステージ予定', 'アリーナ順位'))
    elif g.topic == '一图流':
        initial = t('活动攻略', 'Event guide', 'イベント攻略')
        results = t(('主服攻略', '韩服攻略'), ('Your server', 'Korea'), ('既定サーバー', '韓国'))
    elif g.topic == '语言':
        initial = t('帮助语言', 'Help language', 'ヘルプの言語')
        examples = g.examples[1:]
        results = ('中文', 'English', '日本語')
    else:
        initial = t('候选中的第 2 首', 'Second song', '候補の2曲目')
        examples = g.examples[1:]
        results = t(('沿用设置', 'HARD 5 秒'), ('Keep settings', 'HARD 5s'), ('そのまま', 'HARD 5秒'))

    ranks = g.topic == '查榜线'
    step, height = (352, 202) if ranks else (310, 146)
    c = Statechart(BAND + step * len(examples) + 62, g)
    c.heading(initial)
    end = BAND + step * (len(examples) + 1) // 2 - height // 2
    for i, (example, label) in enumerate(zip(examples, results)):
        y = BAND + step * (i + 1) - height // 2
        x = 118 + 63 * (len(examples) - i - 1)
        c.edge(x, BAND, x, y, 321, y)
        c.command(BAND + step * i + 76, example, center=605, size=64, limit=805, gap=21)
        c.state(606, y, 562, height, label)
        if ranks:
            _positions(c, 606, y, 50, single=bool(i))
        if y == end:
            c.edge(887, y, 957, y)
        else:
            c.edge(887, y, 988, y, 988, end + (31 if y > end else -31))
    c.final(988, end)
    return c


def _direct(g):
    """A question, filter set or current state leads to a single reply."""
    t = g.label
    extended = not g.show_watch and g.topic in ('查激奏舞台', '查激奏榜线')
    box = 228 if extended else 162
    c = Statechart(626 + box, g)
    example = g.examples[0]
    if g.show_watch:
        a, b = c.inputs(2)
        if g.topic == '查激奏榜线':
            c.band(a)
        else:
            c.word(a, MID, t('活动歌榜', 'Event ranks', 'イベント曲'), 60, limit=347)
        c.word(b, MID, 'T10', 81)
        example = g.examples[-1]
        result = t('第 10 位玩家', 'Player in 10th', '10位のプレイヤー')
    elif g.topic in ('查激奏舞台', '查激奏榜线'):
        a, b = c.inputs(2)
        result = ''
        if g.topic == '查激奏舞台':
            c.word(a, MID, 'JP', 81)
            c.band(b)
        else:
            c.band(a)
            c.word(b, MID, 'T10', 81)
    elif g.topic == '查':
        a, b, d = c.inputs(3)
        c.word(a, MID, '迷星叫', 63)
        c.difficulty(b, MID, 'EXPERT')
        c.word(d, MID, 'Note?', 69)
        result = t('EX 谱面物量', 'EX note count', 'EXのノーツ数')
    else:
        title, result = {
            '继续': t(('还有回复未发完', '剩余结果'), ('Replies waiting', 'Next results'), ('続きあり', '残りの結果')),
            '介绍': t(('了解 Taki', '功能与资料来源'), ('About Taki', 'Features and sources'),
                      ('Takiについて', '機能と情報源')),
            '聊': t(('群里已开启聊天', '谱面分析'), ('Chat enabled', 'Chart analysis'), ('チャット有効', '譜面の分析')),
            '数据状态': t(('资料状态', '资料数量、同步时间和缓存'), ('Data status', 'Totals, last sync and cache'),
                        ('データの状態', '件数、最終同期とキャッシュ')),
            '调试数据': t(('本次启动以来', 'AI 调用次数和有效查询次数'), ('Since startup', 'AI calls and useful queries'),
                        ('起動後の集計', 'AI呼び出しと有効な検索の回数')),
        }[g.topic]
        if g.topic in ('介绍', '聊'):
            c.portraits(313, 5)
            c.word(704, MID, title, 68, limit=552)
        else:
            c.heading(title)

    _transition(c, BAND, 481, example)
    c.state(540, 481 + box // 2, 914, box, result)
    if g.topic == '查激奏舞台':
        c.word(313, 595, t('本轮', 'Now', '今回'), 60, MINT)
        c.edge(443, 595, 631, 595)
        c.word(764, 595, t('下轮', 'Next', '次回'), 60)
    elif g.topic == '查激奏榜线' and not g.show_watch:
        c.word(285, 595, t('附近排名', 'Ranks', '前後の順位'), 58)
        _positions(c, 710, 595, 10)
    c.edge(540, 481 + box, 540, c.height - 89)
    c.final(540, c.height - 58)
    return c


def _sequence(g):
    t = g.label
    if g.topic == '帮助':
        title, choice, answer = t(('群里先 @Taki', '指令目录', '查曲图解'),
                                  ('Mention Taki in groups', 'Command list', 'Song guide'),
                                  ('グループでTakiにメンション', 'コマンド一覧', '曲の使い方'))
    else:
        title, choice, answer = t(('一份候选列表', '已选第三项', '详细资料'),
                                  ('One list', 'Item 3 selected', 'Details'),
                                  ('候補一覧', '3件目を選択済み', '詳細表示'))
    c = Statechart(1134, g)
    c.heading(title)
    _transition(c, BAND, 459, g.examples[0])
    c.state(540, 530, 720, 142, choice)
    _transition(c, 601, 828, g.examples[1])
    c.state(540, 899, 720, 142, answer)
    c.edge(540, 970, 540, 1039)
    c.final(540, 1070)
    return c


_DRAW = {
    '查曲': _catalog, '查谱面': _chart, '查角色': _catalog, '查卡': _catalog,
    '查留影卡': _catalog, '查活动': _catalog, '查卡池': _catalog,
    '查榜线': _alternatives, '查激奏榜线': _direct, '查激奏舞台': _direct,
    '查竞技场': _alternatives, '一图流': _alternatives, '主服务器': _alternatives,
    '2': _alternatives, '语言': _alternatives,
    '详情': _sequence, '帮助': _sequence, '查': _direct,
    '继续': _direct, '聊': _direct, '介绍': _direct, '数据状态': _direct, '调试数据': _direct,
}


@lru_cache(maxsize=24)
@reclaim_after_render
def render_guide(guide: Guide) -> bytes:
    chart = _direct(guide) if guide.show_watch else _DRAW[guide.topic](guide)
    return encode_image(chart.image, close_input=True, preserve_size=True, strategy='png-first')
