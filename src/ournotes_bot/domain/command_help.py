# L3
# Input: 指令名、语言和固定示例。
# Output: 二级帮助目录，图文共用相同的指令示例。
# Pos: Domain / Command help.
# Effects: 不访问图鉴、网络或对话上下文。
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Guide:
    topic: str
    locale: str
    command: str
    examples: tuple[str, ...]
    hint: str
    show_watch: bool = False

    def text(self) -> str:
        if self.show_watch:
            return replace(self, show_watch=False).text()
        lines = [*self.examples, self.hint]
        options = self.options
        if options:
            lines.append(self.rule)
            lines.extend(f"{label}  {values}" for label, values in options)
        return "\n".join(lines)

    @property
    def rule(self):
        t = self.label
        if self.topic in ("查曲", "查谱面", "查卡", "查留影卡", "查角色", "查活动", "查卡池", "2"):
            return t("条件可乱序，英文不分大小写", "Any order, case-insensitive",
                     "条件は順不同、英字の大小は不問")
        if self.show_watch:
            return t("查岗紧跟指令名", "Put 查岗 after the command", "コマンドの直後に 查岗")
        return t("可选参数", "Options", "オプション")

    @property
    def options(self):
        """Examples in the right column are literal input, including Chinese keywords."""
        t = self.label
        server = (t("区服", "Server", "サーバー"), "jp    hk    kr    en")
        release = (t("首发日期", "Release", "初登場"), "11月    9月2日    jp 2026-11")
        colors = (t("属性", "Color", "属性"), t("红    蓝    绿    黄    紫", "red  blue  green  yellow  purple",
                                              "绯红   绀碧   翡翠   琉金   紫苑"))
        source = (t("获取", "Source", "入手"), "限定   常驻   活动   通行证")
        roster = (t("角色 / 团", "Cast", "メンバー"), "灯    tomori    MyGO")
        song = (t("歌曲", "Song", "楽曲"), "迷星叫    #100001    MyGO")
        difficulty = (t("难度", "Difficulty", "難易度"), "EZ    NM    HD    EX")
        mirror = (t("镜像", "Mirror", "ミラー"), "镜像    mirror    -m")
        seconds = (t("技能秒数", "Skill (s)", "スキル秒数"), "6.5    5/6.5/8/5/5")
        period = (t("开放时间", "Open", "開催期間"), "当前    历史    全部    11月")
        rank = (t("名次", "Ranks", "順位"), "T50    1-20    T1 T10 T50")
        watch = (t("查玩家", "Player", "プレイヤー"), "查岗 T10    查岗 T10 记录")
        if self.show_watch:
            return (server, (t("选手", "Player", "プレイヤー"), t("T10    玩家 ID", "T10    Player ID", "T10    プレイヤーID")),
                    (t("变动", "Changes", "変動"), "T10 记录"),
                    (t("战绩", "Results", "戦績"), "T10 历史 11月"))
        return {
            "查曲": (song, colors, (t("曲种", "Genre", "曲種"), "原创   翻唱   J-POP   动画"),
                     difficulty, (t("整数等级", "Level", "整数Lv"), "EX24    25-27    25以下"),
                     (t("激奏", "Arena", "激奏"), "JUST   COMBO   LUCK   J?L"), release),
            "查谱面": (song, release, difficulty, mirror, seconds),
            "2": (difficulty, mirror, seconds),
            "查角色": (roster, (t("编号", "ID", "ID"), "#2    ID=2"),
                      (t("担当", "Part", "パート"), "Vo   Gt   Ba   Dr   Key   DJ   MP")),
            "查卡": (roster, (t("卡牌", "Card", "カード"), "65    卡名=流星"),
                    (t("稀有度", "Rarity", "レア度"), "R    SR    SSR    BD"), colors, source, release,
                    (t("技能", "Skills", "スキル"), "队长 同色   150%   技能id1")),
            "查留影卡": ((t("任选", "Either", "いずれか"), "灯 爱音"),
                       (t("同框", "Together", "共演"), "灯+爱音    同团    跨团"),
                       (t("卡牌", "Card", "カード"), "51    卡名=流星"),
                       (t("稀有度", "Rarity", "レア度"), "R    SR    SSR    EX"),
                       colors, source, release, (t("支援", "Support", "サポート"), "延长   扩判   保连   技能id1")),
            "查活动": (server, period, (t("期数", "Event ID", "開催回"), "7    ID 2到5    5 2 7"),
                      (t("加成", "Boost", "ボーナス"), "MyGO    灯    红 蓝"),
                      (t("类型", "Type", "種類"), "挑战    试炼")),
            "查卡池": (server, period, (t("卡池", "Pool", "ガチャ"), "#30   星钻   票券   广告"),
                      (t("任选", "Either", "いずれか"), "灯 爱音"), (t("同池", "Both", "同時"), "灯+爱音"),
                      (t("UP 卡", "Pickup", "対象カード"), "成员卡86    留影卡89")),
            "查榜线": (server, (t("活动", "Event", "イベント"), "id7    id3-7    11月"),
                      (t("榜别", "Board", "対象"), "总榜    单曲"), rank, watch),
            "查激奏榜线": (server, (t("赛季", "Season", "シーズン"), "赛季=2    11月"),
                         rank, (t("走势", "Trend", "推移"), "单档 100    单档 100 历史"),
                         (t("竞速", "Race", "競争"), "前十竞速 30分 对比 T3"), watch),
            "查激奏舞台": (server, (t("乐队", "Band", "バンド"), "MyGO    Ave Mujica")),
            "查竞技场": (server, (t("模式", "Mode", "モード"), "总览    榜单")),
            "一图流": (server,), "主服务器": (server,),
        }.get(self.topic, ())

    def label(self, zh, en, ja):
        return {"zh": zh, "en": en, "ja": ja}[self.locale]


def _build(locale: str) -> tuple[str, dict[str, Guide | str]]:
    def t(zh, en, ja):
        return {"zh": zh, "en": en, "ja": ja}[locale]

    topics: dict[str, Guide | str] = {}

    def add(topic, command, hint, *examples):
        topics[topic] = Guide(topic, locale, command, examples or (command,), hint)

    song = t("/查曲", "/song", "/曲")
    chart = t("/查谱面", "/chart", "/譜面")
    card = t("/查卡", "/card", "/カード")
    snap = t("/查留影卡", "/support", "/サポート")
    event = t("/查活动", "/event", "/イベント")
    ask = t("/查", "/ask", "/查")
    status = t("/数据状态", "/status", "/状態")
    language = t("/语言", "/language", "/言語")
    help_cmd = t("/帮助", "/help", "/ヘルプ")
    about = t("/介绍", "/about", "/介绍")

    filters = f"{song} MyGO {t('绿', 'green', '翡翠')} EX24"
    add("查曲", song,
        t("空格隔开，条件同时生效。等级用整数。", "Combine filters with spaces. Use whole levels.",
          "空白区切りで条件を追加。レベルは整数です。"),
        filters, f"{song} ex24 {t('绿', 'green', '翡翠')} mygo", f"{song} 迷 叫")
    add("查谱面", chart,
        t("HARD 镜像，每段 6.5 秒。多首时用 /2 选第二首。", "Mirrored HARD, 6.5s per skill. After a list, /2 picks song 2.", "HARDのミラー、各6.5秒。候補一覧の後は /2 で2曲目。"),
        f"{chart} 迷星叫 HD {t('镜像', 'mirror', 'mirror')} 6.5", "/2")
    add("2", "/2",
        t("收到候选后单独发 /2 选第二首。", "Send /2 after the list to pick song 2.", "一覧が届いたら /2 で2曲目を選択。"),
        f"{chart} MyGO", "/2", "/2 HD 5")

    add("查角色", "/查角色",
        t("找 MyGO 的吉他手。", "Find the guitarists in MyGO.", "MyGOのギターを検索。"), "/查角色 MyGO 吉他")
    add("查卡", card,
        t("找灯的黄色 SSR。知道卡号也能直接查。", "Tomori’s yellow SSR cards, or a card by ID.", "燈の黄属性SSR。IDでも検索できます。"),
        f"{card} {t('灯', 'tomori', '燈')} SSR {t('黄', 'yellow', '琉金')}", f"{card} 51")
    add("查留影卡", snap,
        t("加号查同框，空格查任意一人。", "Use + for both, a space for either.", "共演は +、どちらかなら空白。"),
        f"{snap} {t('灯+爱音', 'tomori+anon', '燈+愛音')} SSR {t('红', 'red', '绯红')}", f"{snap} EX 延长")
    topics["查卡面"] = t("发 /查卡面 65，把 65 换成成员卡号。", "Send /查卡面 65 with the member card ID.", "/查卡面 65 の 65 をメンバーカードIDに変更。")
    topics["查留影卡面"] = t("发 /查留影卡面 51，把 51 换成留影卡号。", "Send /查留影卡面 51 with the support card ID.", "/查留影卡面 51 の 51 をサポートカードIDに変更。")

    add("查活动", event,
        t("找 MyGO 加成的挑战演出，红蓝任一即可。", "MyGO challenge events with red or blue boosts.",
          "MyGOと赤または青が対象のチャレンジ。"), f"{event} MyGO 红 蓝 挑战", event)
    add("查卡池", "/查卡池",
        t("加号查同池，空格查任意一人。", "Use + for both, a space for either.", "両方を含むなら +、どちらかなら空白。"),
        "/查卡池 港服 11月 灯+爱音")
    add("一图流", "/一图流",
        t("看主服活动攻略，加 kr 查韩服。", "Event guide on your server. Add kr for Korea.", "既定のイベント攻略。韓国なら kr を追加。"),
        "/一图流", "/一图流 kr")
    add("查榜线", "/查榜线",
        t("T50 看附近，单档只看一位。可加 jp、hk、kr 或 en。", "T50 includes neighbors. 单档 shows one rank. Use jp, hk, kr or en.",
          "T50 は前後も表示。单档 は1枠。jp・hk・kr・en に対応。"),
        "/查榜线 总榜 T50", "/查榜线 总榜 单档 50", "/查榜线 查岗 T10")
    add("查激奏舞台", "/查激奏舞台",
        t("看日服 MyGO 的舞台轮换。", "MyGO stage rotation on JP.", "日本のMyGOのステージ予定。"),
        "/查激奏舞台 jp MyGO")
    add("查竞技场", "/查竞技场",
        t("总览看轮换，榜单看排名。", "Use 总览 for rotations or 榜单 for ranks.", "総覧は 总览、順位は 榜单。"),
        "/查竞技场 MyGO 总览", "/查竞技场 MyGO 榜单")
    add("查激奏榜线", "/查激奏榜线",
        t("T10 看第 10 位附近，加查岗看玩家。", "T10 shows ranks near 10. Add 查岗 to see the player.",
          "T10 は10位付近。查岗 で個人成績を表示。"),
        "/查激奏榜线 MyGO T10", "/查激奏榜线 查岗 MyGO T10")

    add("主服务器", "/主服务器",
        t("单独发送，设置当前群或私聊的默认服。", "Send alone to set this chat’s default.", "このトークの既定を変更。単独で送信。"),
        "/主服务器 日服", "/主服务器 重置")
    add("查", ask,
        t("复杂问题可能转给 AI，请勿发送隐私信息。", "AI may process questions. Omit private data.", "AIに送る場合があります。個人情報は書かないで。"),
        f"{ask} 迷星叫 EX 多少 Note")
    add("聊", "/聊",
        t("群里开启聊天后，也能叫立希或 Taki。", "When enabled, call 立希 or Taki.", "チャット有効時は立希やTakiでも反応。"),
        "/聊 分析一下 KiLLKiSS EX")
    add("继续", "/继续",
        t("还有回复没发完时，单独发这一条。", "Send alone if more results are waiting.", "続きがあるときに単独で送信。"))
    add("详情", "/详情",
        t("选好一项后单独发 /详情。", "Choose one item, then send /详情.", "1件を選んでから /详情 を単独で送信。"),
        f"{ask} 第三个", "/详情")
    add("数据状态", status,
        t("看资料数量、同步时间和缓存状态。", "Check totals, last sync and cache.", "件数・最終同期・キャッシュを確認。"))
    add("调试数据", "/调试数据",
        t("查看本次启动以来的 AI 调用和有效查询次数。", "AI calls and useful queries since startup.", "起動後のAI呼び出しと有効な検索の回数。"))
    add("介绍", about,
        t("看 Taki 的功能和资料来源。", "See Taki’s features and sources.", "Takiの機能とデータ元を確認。"))
    add("语言", language,
        t("按指令选择本次帮助的语言。", "The help command chooses the language.", "ヘルプのコマンドで言語を選択。"),
        language, "/帮助 查曲", "/help song", "/ヘルプ 曲")
    add("帮助", help_cmd,
        t("把查曲换成想了解的指令名。", "Replace song with a command name.", "曲 を調べたいコマンド名に変更。"),
        help_cmd, f"{help_cmd} {song[1:]}")

    lines = [
        t("发 /帮助 查曲 看用法，查曲可换成下方任一指令名。", "Send /help song for a guide. Replace song with any command below.", "/ヘルプ 曲 で使い方を表示。曲 を下のコマンド名に変えてください。"),
        t("群里查资料请先 @机器人。", "Mention the bot in groups.", "グループではボットをメンションしてください。"),
        "",
        f"{t('歌曲', 'Music', '楽曲')}  {song}  {chart}  /2",
        f"{t('图鉴', 'Cards', '図鑑')}  /查角色  {card}  {snap}",
        f"{t('原画', 'Art', 'イラスト')}  /查卡面  /查留影卡面",
        f"{t('活动', 'Events', 'イベント')}  {event}  /一图流  /查卡池  /查榜线",
        f"{t('激奏', 'Arena', 'アリーナ')}  /查激奏舞台  /查激奏榜线  /查竞技场",
        f"{t('问答', 'Ask', '質問')}  {ask}  /聊  /详情  /继续",
        f"{t('设置', 'Settings', '設定')}  /主服务器  {language}  {status}  /调试数据",
        f"{t('关于', 'About', '案内')}  {about}  {help_cmd}",
    ]
    return "\n".join(lines), topics


HELP_TEXTS: dict[str, str] = {}
GUIDES: dict[str, dict[str, Guide | str]] = {}
for _locale in ("zh", "en", "ja"):
    HELP_TEXTS[_locale], GUIDES[_locale] = _build(_locale)
