# L3
# Input: A public help topic with localized examples.
# Output: One short statechart. The directory and both art commands use text only.
# Pos: Rendering / Core. A slash command labels a transition, not a separate step per term.
# Effects: CPU and verified local artwork only. Bounded cache of public help images.
from functools import lru_cache

from ..domain.command_help import Guide
from .help_diagram import BLUE, CORAL, GOLD, MINT, MUTED, TRACK, VIOLET, WHITE, Statechart
from .image_output import encode_image, reclaim_after_render


def _pair(c, x):
    c.face(x - 61, 327, 1, 91)
    c.word(x, 327, '+', 40, WHITE)
    c.face(x + 61, 327, 2, 91)


def _filters(c, g):
    t = g.label
    title = t('编辑指令 · 条件同时生效', 'Combine filters in one query', '複数条件をまとめて入力')
    if g.topic == '查角色':
        a, b = c.inputs(title, 2)
        c.band(a, 327)
        c.word(b, 323, 'Gt.', 88, GOLD)
        return BLUE, GOLD

    if g.topic == '查留影卡':
        title = t('编辑指令 · 加号查同框', 'Use + for both members', '共演は + で指定')
    elif g.topic == '查卡池':
        title = t('编辑指令 · 加号查同池', 'Use + for the same banner', '同じガチャは + で指定')
    a, b, d = c.inputs(title, 3)
    if g.topic == '查曲':
        c.band(a, 327)
        c.attribute(b, 327, 3)
        c.difficulty(d, 287, 'EXPERT', 168)
        c.word(d, 362, '24', 65)
        return BLUE, MINT, CORAL
    if g.topic == '查活动':
        c.band(a, 327)
        c.attribute(b - 74, 327, 1, 84)
        c.word(b, 327, t('或', 'or', 'or'), 44, MUTED)
        c.attribute(b + 74, 327, 2, 84)
        c.word(d, 327, t('挑战', 'Challenge', 'チャレンジ'), 57, GOLD, limit=231)
        return BLUE, CORAL, BLUE, GOLD
    if g.topic == '查卡池':
        c.word(a, 327, 'HK', 77, BLUE)
        c.calendar(b, 327, t('11月', 'Nov', '11月'))
        _pair(c, d)
        return BLUE, GOLD, VIOLET

    support = g.topic == '查留影卡'
    if support:
        _pair(c, a)
    else:
        c.face(a, 327, 1)
    kind = 'support' if support else 'member'
    w, h = (205, 115) if support else (123, 151)
    if not c.art(b, 327, f'{kind}-list/media/frame-SSR.png', w, h):
        c.draw.rectangle((b - w / 2, 327 - h / 2, b + w / 2, 327 + h / 2), outline=VIOLET, width=5)
    c.word(b, 327, 'SSR', 52, VIOLET, limit=w - 18)
    c.attribute(d, 327, 1 if support else 4)
    return BLUE, VIOLET, CORAL if support else GOLD


def _matches(c, g, colors, unit, *, select_song=False):
    """The zero-match branch loops back to the same input state."""
    c.edge(232, 420, 232, 642)
    c.command(516, g.examples[0], colors, size=74, center=650, limit=760, gap=24)
    c.choice(232, 677)
    c.edge(197, 677, 45, 677, 45, 188, 101, 188)
    empty, one, many = g.label((f'0 {unit}', f'1 {unit}', f'多{unit}'), ('0', '1', '2+'), ('0件', '1件', '複数'))
    c.word(119, 732, f'[ {empty} ]', 45, GOLD, limit=180)
    if select_song:
        c.word(453, 632, f'[ {many} ]', 45, GOLD)
        c.word(358, 798, f'[ {one} ]', 45, GOLD)
    else:
        c.word(453, 632, f'[ {one} ]', 45, GOLD)
        c.word(453, 840, f'[ {many} ]', 45, GOLD)


def _catalog(g):
    units = {'查曲': '首', '查卡': '张', '查留影卡': '张', '查角色': '人', '查活动': '期', '查卡池': '个'}
    c = Statechart(1002)
    _matches(c, g, _filters(c, g), units[g.topic])
    c.edge(267, 677, 646, 677)
    c.edge(232, 712, 232, 885, 646, 885)
    name = {'查曲': '歌曲', '查卡': '卡牌', '查留影卡': '卡牌'}.get(g.topic, g.topic[1:])
    c.state(797, 677, 302, 133, g.label(name + '详情', 'Details', '詳細'), result=True)
    c.state(797, 885, 302, 133, g.label(name + '列表', 'List', '一覧'), result=True)
    c.edge(948, 677, 1010, 677, 1010, 752)
    c.edge(948, 885, 1010, 885, 1010, 810)
    c.final(1010, 781)
    return c


def _lane(c, x, y, mirrored):
    """Sample notes on a twelve-lane grid. Invert both lane positions and flick direction."""
    w, h = 420, 280
    lane = w / 12
    c.draw.rectangle((x, y, x + w, y + h), fill='#13172b')
    for i in range(13):
        at = x + i * lane
        c.line((at, y, at, y + h), '#475173' if i % 3 == 0 else '#272e4b', 3 if i % 3 == 0 else 2)
    for i in range(5):
        at = y + i * h / 4
        c.line((x, at, x + w, at), '#475173' if i % 4 == 0 else '#343c58')

    def pos(n):
        return x + (12 - n if mirrored else n) * lane

    a, b, wide = pos(3.5), pos(5.5), lane * 1.1
    c.draw.polygon(((a - wide, y + 219), (a + wide, y + 219), (b + wide, y + 78), (b - wide, y + 78)), '#28535f')
    for side in (-wide, wide):
        c.line((a + side, y + 219, b + side, y + 78), '#47a4a5', 4)
    for n, dy, color in ((3.5, 219, MINT), (5.5, 78, MINT), (9.5, 219, BLUE), (8.5, 153, BLUE), (9.5, 78, CORAL)):
        left = pos(n) - lane * 1.5
        c.draw.rounded_rectangle((left, y + dy - 11, left + lane * 3, y + dy + 11), 7, color, WHITE, 3)
    sign = -1 if mirrored else 1
    for step in (-1, 0, 1):
        r = pos(9.5) + step * 24
        c.line((r - sign * 10, y + 19, r + sign * 6, y + 37, r - sign * 10, y + 55), CORAL, 10)


def _chart(g):
    t = g.label
    c = Statechart(1432)
    a, b, d, e = c.inputs(t('编辑指令', 'Compose a query', 'コマンド入力'), 4)
    c.word(a, 327, '迷星叫', 51, BLUE)
    c.difficulty(b, 327, 'HARD', 143)
    for side, color in ((-1, '#7866a8'), (1, VIOLET)):
        c.draw.polygon(((d + side * 14, 281), (d + side * 14, 373), (d + side * 67, 373)), color)
    for y in range(269, 386, 25):
        c.line((d, y, d, y + 14), WHITE, 4)
    c.timer(e, 332, '6.5s')
    _matches(c, g, (BLUE, GOLD, VIOLET, MINT), '首', select_song=True)
    c.edge(267, 677, 646, 677)
    c.state(797, 677, 302, 133, t('候选列表', 'Song list', '候補一覧'))
    c.edge(232, 712, 232, 890)
    c.edge(797, 743, 797, 890)
    c.command(812, g.examples[1], center=889, size=63, limit=146)
    c.state(540, 1092, 996, 404, result=True)
    c.word(275, 946, t('原谱示意', 'Example', '通常の例'), 45)
    c.word(803, 946, t('镜像', 'Mirrored', 'ミラー'), 45, VIOLET)
    _lane(c, 71, 988, False)
    _lane(c, 589, 988, True)
    c.edge(507, 1128, 573, 1128)
    c.edge(540, 1294, 540, 1349)
    c.final(540, 1378)
    return c


def _transition(c, x, top, bottom, command, colors=(), *, limit=958, size=71, gap=24):
    # Break the line behind the label so the command is legible at phone width.
    mid = (top + bottom) / 2
    c.line((x, top, x, mid - 53), TRACK, 5)
    c.command(mid, command, colors, center=x, limit=limit, size=size, gap=gap)
    c.edge(x, mid + 53, x, bottom)


def _positions(c, x, y, target, *, single=False):
    first = max(1, target - 10)
    last = target + 10
    for i in range(first, last + 1):
        dx = x - 187 + (i - first) * 374 / (last - first)
        pivot = i == target
        color = GOLD if pivot else '#486472' if single else BLUE
        top = y - (51 if pivot else 28)
        c.draw.rounded_rectangle((dx - 6, top, dx + 6, y + 14), 5, color)
        if pivot or i in (first, last):
            c.word(dx, y + 65, str(i), 45, GOLD if pivot else MUTED)


def _alternatives(g):
    """Two different messages leaving the same state. No guard or extra user action."""
    t = g.label
    c = Statechart(898)
    colors = ((BLUE,), (MINT,))
    examples = g.examples[:2]
    if g.topic == '查榜线':
        title = t('选择总榜范围', 'Select overall ranks', '総合順位を指定')
        results = ('', '')
        colors = ((BLUE, GOLD), (BLUE, GOLD, GOLD))
    elif g.topic == '主服务器':
        title = t('设置本会话主服', 'Default server for this chat', 'このトークのサーバー設定')
        results = t(('默认日服', '恢复默认'), ('Use JP', 'Reset'), ('日本に設定', '設定を解除'))
    elif g.topic == '查竞技场':
        title = t('选择查询内容', 'Choose a view', '表示を選択')
        results = t(('舞台轮换', '激奏排名'), ('Rotation', 'Rankings'), ('ステージ予定', 'アリーナ順位'))
        colors = ((BLUE, MINT), (BLUE, GOLD))
    elif g.topic == '一图流':
        title = t('选择攻略区服', 'Choose a server', 'サーバーを選択')
        results = t(('主服攻略', '韩服攻略'), ('Your server', 'Korea'), ('既定サーバー', '韓国'))
    else:
        title = t('选择第 2 首谱面', 'Pick chart 2', '2曲目の譜面を選択')
        examples = g.examples[1:]
        results = t(('沿用设置', 'HARD · 5 秒'), ('Keep settings', 'HARD · 5s'), ('そのまま', 'HARD・5秒'))
        colors = ((), (GOLD, MINT))
    c.state(540, 222, 826, 188, title)
    for i, x in enumerate((277, 803)):
        _transition(c, x, 316, 544, examples[i], colors[i], limit=488, size=62, gap=14)
        c.state(x, 644, 474, 200, results[i], result=True)
        if g.topic == '查榜线':
            _positions(c, x, 621, 50, single=bool(i))
        c.edge(x, 744, x, 838, 511 if i == 0 else 569, 838)
    c.final(540, 838)
    return c


def _arena(g):
    t = g.label
    c = Statechart(970)
    rotation = g.topic == '查激奏舞台'
    a, b = c.inputs(t('编辑指令', 'Compose a query', 'コマンド入力'), 2)
    if rotation:
        c.word(a, 327, 'JP', 77, BLUE)
        c.band(b, 327)
    else:
        c.band(a, 327)
        c.word(b, 327, 'T10', 82, GOLD)
    _transition(c, 540, 420, 644, g.examples[0], (BLUE, MINT if rotation else GOLD))
    c.state(540, 743, 872, 198, result=True)
    if rotation:
        c.word(334, 743, t('本轮', 'Now', '今回'), 54, MINT)
        c.edge(455, 743, 620, 743)
        c.word(746, 743, t('下轮', 'Next', '次回'), 54)
    else:
        c.word(313, 743, t('附近排名', 'Ranks', '前後の順位'), 49)
        _positions(c, 704, 719, 10)
    c.edge(540, 842, 540, 893)
    c.final(540, 922)
    return c


def _watch(g):
    """Use the parent's player example when the user specifically asks about 查岗."""
    t = g.label
    c = Statechart(909)
    a, b = c.inputs(t('按名次找玩家', 'Find a player by rank', '順位からプレイヤーを検索'), 2)
    arena = g.topic == '查激奏榜线'
    if arena:
        c.band(a, 327)
        colors = (MINT, BLUE, GOLD)
    else:
        c.word(a, 327, t('活动歌榜', 'Event ranks', 'イベント曲'), 53, BLUE)
        colors = (MINT, GOLD)
    c.word(b, 327, 'T10', 80, GOLD)
    _transition(c, 540, 420, 632, g.examples[-1], colors)
    c.state(540, 705, 815, 146, t('第 10 位玩家', 'Player in 10th', '10位のプレイヤー'), result=True)
    c.edge(540, 778, 540, 825)
    c.final(540, 854)
    return c


def _sequence(g):
    t = g.label
    c = Statechart(1064)
    if g.topic == '帮助':
        labels = t(('群里先 @Taki', '指令目录', '查曲图解'), ('Mention Taki in groups', 'Command list', 'Song guide'),
                   ('グループでTakiにメンション', 'コマンド一覧', '曲の使い方'))
    else:
        labels = t(('一份候选列表', '已选第三项', '详细资料'), ('One list', 'Item 3 selected', 'Details'),
                   ('候補一覧', '3件目を選択済み', '詳細表示'))
    for i, label in enumerate(labels):
        top = 128 + i * 324
        c.state(540, top + 77, 736, 154, label, result=i == 2)
        if i < 2:
            _transition(c, 540, top + 154, top + 324, g.examples[i], size=60)
    c.edge(540, 930, 540, 982)
    c.final(540, 1011)
    return c


def _ask(g):
    t = g.label
    c = Statechart(977)
    a, b, d = c.inputs(t('编辑问题', 'Ask a question', '質問を入力'), 3)
    c.word(a, 327, '迷星叫', 62, BLUE)
    c.difficulty(b, 327, 'EXPERT', 201)
    c.word(d, 327, 'Note?', 66, MINT)
    _transition(c, 540, 420, 643, g.examples[0], (BLUE, CORAL, MINT, MINT))
    c.state(540, 742, 807, 198, t('EX 谱面物量', 'EX note count', 'EXのノーツ数'), result=True)
    c.edge(540, 841, 540, 895)
    c.final(540, 924)
    return c


def _language(g):
    t = g.label
    c = Statechart(775)
    c.state(540, 210, 820, 164, t('选择帮助语言', 'Choose a language', '言語を選択'))
    for i, (name, command) in enumerate(zip(('中文', 'English', '日本語'), g.examples[1:])):
        x = 196 + 344 * i
        _transition(c, x, 292, 499, command, limit=319, size=61, gap=14)
        c.state(x, 565, 302, 132, name, result=True)
    c.edge(196, 631, 196, 720, 511, 720)
    c.edge(884, 631, 884, 720, 569, 720)
    c.edge(540, 631, 540, 691)
    c.final(540, 720)
    return c


def _direct(g):
    t = g.label
    c = Statechart(827)
    initial, result = {
        '继续': t(('还有未发完的回复', '剩余结果'), ('More replies waiting', 'Next results'), ('続きあり', '残りの結果')),
        '介绍': t(('了解 Taki', '功能与资料来源'), ('About Taki', 'Features and sources'), ('Takiについて', '機能と情報源')),
        '聊': t(('群里已开启聊天', '谱面分析'), ('Chat enabled', 'Chart analysis'), ('チャット有効', '譜面の分析')),
        '数据状态': t(('查看资料状态', '资料数量 · 同步时间 · 缓存'), ('Check data', 'Totals · Last sync · Cache'),
                    ('データ確認', '件数・最終同期・キャッシュ')),
        '调试数据': t(('本次启动以来', 'AI 调用次数 · 有效查询次数'), ('Since startup', 'AI calls · Useful queries'),
                    ('起動後の集計', 'AI呼び出し・有効な検索')),
    }[g.topic]
    if g.topic in ('介绍', '聊'):
        c.state(540, 236, 859, 216)
        c.face(245, 236, 5, 148)
        c.word(651, 236, initial, 55, limit=566)
    else:
        c.state(540, 236, 859, 216, initial)
    _transition(c, 540, 344, 558, g.examples[0], (WHITE, BLUE, CORAL))
    c.state(540, 625, 856, 134, result, result=True)
    c.edge(540, 692, 540, 746)
    c.final(540, 775)
    return c


_DRAW = {
    '查曲': _catalog, '查谱面': _chart, '查角色': _catalog, '查卡': _catalog,
    '查留影卡': _catalog, '查活动': _catalog, '查卡池': _catalog,
    '查榜线': _alternatives, '查激奏榜线': _arena, '查激奏舞台': _arena,
    '查竞技场': _alternatives, '一图流': _alternatives, '主服务器': _alternatives,
    '2': _alternatives,
    '详情': _sequence, '帮助': _sequence, '语言': _language, '查': _ask,
    '继续': _direct, '聊': _direct, '介绍': _direct, '数据状态': _direct, '调试数据': _direct,
}


@lru_cache(maxsize=24)
@reclaim_after_render
def render_guide(guide: Guide) -> bytes:
    chart = _watch(guide) if guide.show_watch else _DRAW[guide.topic](guide)
    return encode_image(chart.image, close_input=True, preserve_size=True, strategy='png-first')
