<p align="center">
  <picture><source media="(max-width: 640px)" srcset="tools/readme/cover-small.png"><img src="tools/readme/cover.png" width="100%" alt="Taki　BanG Dream! Our Notes 非官方 QQ 机器人"></picture><br>
  <a href="#常用指令"><picture><source media="(max-width: 640px)" srcset="tools/readme/nav0-small.png"><img src="tools/readme/nav0.png" width="25%" alt="常用指令"></picture></a><a href="#查询手册"><picture><source media="(max-width: 640px)" srcset="tools/readme/nav1-small.png"><img src="tools/readme/nav1.png" width="25%" alt="查询手册"></picture></a><a href="#切换区服"><picture><source media="(max-width: 640px)" srcset="tools/readme/nav2-small.png"><img src="tools/readme/nav2.png" width="25%" alt="切换区服"></picture></a><a href="#部署与维护"><picture><source media="(max-width: 640px)" srcset="tools/readme/nav3-small.png"><img src="tools/readme/nav3.png" width="25%" alt="部署与维护"></picture></a>
</p>

**Taki** 是《BanG Dream! Our Notes》的非官方 QQ 查询机器人。[doublequiet-on](https://github.com/doublequiet-on) 负责项目开发和维护，并运营个人版 QQ 服务。

Taki 的代码托管在 [Haneoka 的 GitHub 组织](https://github.com/haneoka-gakuen)下。歌曲、卡牌和活动等资料主要来自 [Haneoka](https://haneoka.org/jp/zh-CN/)，Taki 将查询结果整理成文字和图片，在 QQ 里回复。

查这些资料无需登录 Haneoka。Taki 目前不支持绑定 Haneoka 账号。

<p align="center"><a href="https://haneoka.org/jp/zh-CN/songs/">Haneoka 曲库</a>&emsp;<a href="https://haneoka.org/zh-CN/team-builder/">配队工具</a></p>

<a name="现在能做什么"></a>

## 常用指令

群里先 @Taki，发 `/帮助` 查看分类目录。想学哪条指令，就把名字写在 `/帮助` 后面。例如发 `/帮助 查曲`，照着箭头上的整条指令发送。`/查曲 MyGO 绿 EX24` 会同时筛选乐队、属性和等级。英文可用 `/help song`，日文可用 `/ヘルプ 曲`。

`/帮助 查卡面` 和 `/帮助 查留影卡面` 直接回复一行卡号示例。查看帮助不会清掉原来的候选列表，也不会延长续查时间。例如查完 `/查谱面 MyGO`，可以先看 `/帮助 查谱面`，再单独发 `/2 HD 5` 选第二首。

<table>
  <tr>
    <td align="center" width="50%"><img src="tools/readme/song.png" width="100%" alt="迷星叫歌曲详情的上半部分，四档难度和 Note 数"><br><code>/查曲 迷星叫</code></td>
    <td align="center" width="50%"><img src="tools/readme/band.png" width="100%" alt="MyGO!!!!! 的五位成员、担当和角色编号"><br><code>/查角色 MyGO</code></td>
  </tr>
  <tr>
    <td align="center"><code>/查谱面 焚音打</code></td>
    <td align="center"><code>/查卡 高松灯</code></td>
  </tr>
  <tr>
    <td align="center"><code>/查卡面 65</code></td>
    <td align="center"><code>/查留影卡 扩判</code></td>
  </tr>
  <tr>
    <td align="center"><code>/查活动 当前</code></td>
    <td align="center"><code>/查卡池 当前</code></td>
  </tr>
  <tr>
    <td align="center"><code>/查榜线 T50</code></td>
    <td align="center"><code>/查激奏舞台</code></td>
  </tr>
  <tr>
    <td align="center"><code>/帮助</code></td>
    <td align="center"><code>/数据状态</code></td>
  </tr>
</table>

## 查询手册

### 按上线日期筛选

在查曲、查谱面、查卡、查留影卡时可以直接加日期。输入 `/查曲 MyGO 11月`、`/查谱面 2026-11 HARD`、`/查卡 爱音 10月 12月` 或 `/查留影卡 11月1日至15日` 试试。查卡面和查留影卡面仍需一张卡的完整 ID，例如 `/查卡面 64 10月`。

- 省略年份时使用当年。`11月至2月` 跨到下一年。也可写 `20261129`、`上个月`、`本周`、`去年下半年` 或 `Q4`。引号内的名称和已有的合法 ID 优先。
- `11月之前` 和 `11月之后` 不含 11 月，`截至11月` 和 `11月起` 包含 11 月。多个日期取并集，其他条件需同时满足。
- 歌曲按首次能玩的日期计算，含活动先行曲。谱面看对应难度，卡牌看首次登场。默认使用首发服的当地日期，指定服务器时只看该服。日期不明的内容只在按日期筛选时排除。
- 加日期后按上线日从新到旧排列，同一天保留原有排序。

<details>
<summary><picture><source media="(max-width: 640px)" srcset="tools/readme/notes-small.png"><img src="tools/readme/notes.png" width="93%" align="absmiddle" alt="歌曲与谱面"></picture></summary>

### 歌曲颜色与激奏组合

| 想找的歌 | 指令 |
| --- | --- |
| 只记得“迷”和“叫” | `/查曲 迷 叫` |
| MyGO!!!!! 的歌，至少有一段 JUST | `/查曲 MyGO JUST` |
| 三段都是 JUST | `/查曲 激奏=纯JUST` |
| 三段里至少有两种类型 | `/查曲 激奏=混合` |
| 先两段 JUST，再一段 COMBO | `/查曲 激奏=JUST/JUST/COMBO` |
| 同时有 JUST 和 COMBO，顺序不限 | `/查曲 激奏=包含全部JUST/COMBO` |
| 蓝色或绿色，EX 不超过 25 级 | `/查曲 颜色=蓝/绿 EX 25以下` |

只找到一首时显示详情。多首按游戏内顺序放在一张列表里。输入 `/查曲 #100001、100004` 可以按指定顺序看多首歌。请填完整 ID，单独的 `25` 表示等级。等级只接受整数。按月日查歌可写 `/查曲 9月2日`。

- `/查曲 春日影` 保留不同乐队的版本。加 `MyGO` 或 `CRYCHIC` 可以选版本。
- `/查曲 翻唱` 包含各类翻唱曲。也可以单查 `虚拟`、`J-POP`、`动画`、`游戏`、`其他`。查原创用 `原创`。
- 绯红、绀碧、翡翠、琉金、紫苑也可以写成红、蓝、绿、黄、紫。
- J、C、L 分别是 JUST、COMBO、LUCK。`JJ` 至少有两段 JUST。`J?L` 的中间一段不限。`CCC` 表示三段 COMBO。
- 等级只接受游戏内整数。`25` 和 `25-27` 查任意档，`25以下` 看最高档。`HD18 EX25` 要求两档都符合，`HD/EX 25` 只要其中一档是 25 级。

### 谱面怎么看

查《焚音打》的 EXPERT 用 `/查谱面 焚音打 EX`。

从**最左边谱道的底部**开始，向上读完一栏，再看右边一栏。镜像会翻转音符、长条和划键方向，阅读顺序不变。

```text
/查谱面 迷星叫 EX
/查谱面 迷星叫 EX 镜像
/查谱面 迷星叫 EX 5/6.5/8/5/5
```

- 不写难度时画 EXPERT。也可用蓝、绿、橙、红分别指定 EZ、NM、HD、EX。镜像可写成 `反转`、`mirror` 或 `-m`。
- 输入乐队或找到多首歌时，会列出候选。回复 `/2` 选第二首。回复 `/2 HD 5` 可以同时改难度和时长。
- 默认五段各 5 秒。写一个数会同时设置五段，也可以写 `覆盖=5/6.5/8/5/5`。每段最长到下一次发动，最后一段到谱面结束。超出时会提示段号和上限。
- 缺少曲封、BPM 或谱面时，歌曲详情和谱面查询会回复「暂无资料」。

</details>

<details>
<summary><picture><source media="(max-width: 640px)" srcset="tools/readme/cards-small.png"><img src="tools/readme/cards.png" width="93%" align="absmiddle" alt="成员卡与留影卡"></picture></summary>

### 卡牌稀有度与技能

**从列表看详情**　点开原图，看卡框左下角的编号。看到 `#65`，发 `/查卡 65` 看技能和加成，发 `/查卡面 65` 看原画。留影卡有自己的编号，用 `/查留影卡 51` 和 `/查留影卡面 51`。

查成员卡用 `/查卡`。查留影卡用 `/查留影卡`，也可以写 `/查支援卡` 或 `/查SNAP`。只找到一张时直接看详情，多张合在一张列表里。成员卡每人一行，留影卡按同框的成员组合分行。

| 想查什么 | 指令 |
| --- | --- |
| 高松灯的 SSR | `/查卡 高松灯 SSR` |
| 技能延长卡 | `/查留影卡 EX 延长` |
| MyGO!!!!! 的红色或蓝色 SSR | `/查卡 MyGO SSR 颜色=红色,蓝色` |
| 立希的黄色限定卡 | `/查卡 立希 黄 限定` |
| 卡名里有“流星”的成员卡 | `/查卡 卡名=流星` |
| 队长技能要求同色的卡 | `/查卡 队长 同色` |
| Lv.5 得分加成至少 150% 的 SSR | `/查卡 SSR 150以上` |
| 梦限大 MewType 的成员卡 | `/查卡 梦限大` 或 `/查卡 mewtype` |
| 灯和爱音同框的留影卡 | `/查留影卡 灯+爱音` |
| 能扩大 JUST 判定范围的留影卡 | `/查留影卡 扩判` |
| 只看 51 号留影卡的原画 | `/查留影卡面 51` |

**卡号和加分的区别**

| 写法 | 查的是什么 |
| --- | --- |
| `/查卡 150` | 编号 150 的成员卡 |
| `/查卡 ID=150 MyGO` | 编号 150 的卡，还要属于 MyGO!!!!! |
| `/查卡 MyGO 150%` | MyGO!!!!! 的卡，满级演出最高加分为 150% |
| `/查卡 演出120到155` | 任意乐队，Lv.5 演出加分在 120% 到 155% 之间 |

卡号 `65`、`#65` 和 `id65` 等价。查卡面只接受一个卡号。

**按技能找卡**　发 `/查卡 id` 或 `/查留影卡 id` 看技能表。每行列出技能原名、满级说明和对应的技能 ID。卡牌详情也能看到技能 ID。

- `/查留影卡 id1` 查 1 号留影卡，`/查留影卡 技能id1` 查带有 1 号支援技能的留影卡。
- `/查留影卡 演出id1,6,11 激奏id41` 要求演出支援命中前三个编号之一，激奏支援同时命中 41。
- `/查卡 队长id49` 只匹配队长技能。

**组合筛选**

同类可以多选，不同条件要同时满足。多个卡名关键词都要命中。卡名和参数重名时加引号，例如 `/查卡 "演出"`。成员卡也能用当前服务器的活动名或卡池名查找。

留影卡用空格表示任选，用 `+` 要求同框。`仅MyGO+Mujica` 只收录这两团共同出镜的卡。也可用 `同团`、`跨团`、`双人`、`合照`。

**成员卡技能**

- `150%` 筛满级最高加分，`基础145% 155P` 同时指定基础和最高加分。`分卡`、`纯P`、`条件P`、`血卡` 可分开查。`150血` 查加分，`血量900` 查触发门槛。
- 大分卡的最高加分需超过对应基准。R 为 70%，SR 为 100%，SSR 为 130%，BD 为 115%。
- `同色红` 要求队长技能给绯红成员加成。`红 同色` 要求卡自身是绯红，队长技能属于同色类。也可用 `同团MyGO`、`同技P`、`同激J`、`异色黄`、`Tec150`、`纯Vis`、`Pfm+Tec`、`All50`。
- `血J4` 要求血量型 JUST +4。`血 J4` 要求演出是血卡，激奏是任意 JUST +4。`L300` 查积累量，`L50pt` 查点数，`概率L87` 查最高概率。

**留影卡技能**

- 演出支援可以用 `延时`、`回血700`、`转P8次`、`转GOOD12`、`叠分240%`。基础值和最高值同时填写时必须来自同一项技能。
- 激奏支援可以用 `转J`、`扩判300`、`保连`、`加分`、`保底`、`回槽`。`J4` 查次数，`J40%` 查百分比。`叠分J` 要求 JUST 本身叠分，`J 叠分` 可以分别命中。

**稀有度和获取方式可以分开筛。** 两类卡都有 R、SR、SSR。生日卡 `BD` 属于成员卡，`EX` 属于留影卡。单写 `BD` 筛稀有度，`分类=BD` 筛生日限定。`限定` 包含普通期间限定、生日限定和 DreamFes。只看普通期间限定用 `期限`。

| 范围 | 可用参数 |
| --- | --- |
| 全部限定（期间限定、生日限定、DreamFes） | 限定、限定卡、期间限定 |
| 仅普通期间限定 | 期限、普通限定、limited、lim |
| 常驻 | 常驻、常驻卡、普池、普池卡、无期限、permanent、perm |
| 生日限定 | 生日限定、生日、生日卡、生限、birthday、分类=BD |
| 活动奖励 | 活动、活动卡、活动奖励、活动报酬、活卡、event |
| 通行证 | 通行证、通行证卡、pass |
| 赠送 | 赠送、赠送卡、赠卡、赠品、配布、gift |
| DreamFes（预留） | 梦限、梦祭、梦祭限定、梦幻Fes、Fes限定、DreamFes、DreamFestival、DFes、DF、Fes |
| 联动（预留） | 联动、联动卡、联动限定、合作卡、联名合作、collab、campaign |
| 分类未确认 | 未知、未分类、分类未确认、unknown |

获取方式也可以写成 `分类=`、`获取=` 或 `获取方式=`，例如 `/查留影卡 EX 分类=通行证,赠送`。没标获取方式的卡牌不会出现在这类结果里。

卡牌与歌曲共用五种属性名称。也可输入日文和英文全名，例如 `山吹` 或 `Amber`。

[成员卡详情](https://github.com/doublequiet-on/taki-ournotes-bot/pull/281)跟着乐队换风格。MyGO!!!!! 是手写歌词本，梦限大 MewType 是调音台，Ave Mujica 是剧场。下方两张是 millsage 的彩窗和一家Dumb Rock! 的挂历。[成员卡列表](https://github.com/doublequiet-on/taki-ournotes-bot/pull/282)把队长、演出和激奏技能并排放，方便横向比较。

<p align="center">
  <a href="tools/member-cards/previews/card-65.png"><img src="tools/member-cards/previews/card-65.png" width="40%" alt="成员卡 65 号「划破薄明」的详情样图，millsage 彩窗主题"></a>
  &nbsp;
  <a href="tools/member-cards/previews/card-69.png"><img src="tools/member-cards/previews/card-69.png" width="47.2%" alt="成员卡 69 号「火花初绽」的详情样图，一家Dumb Rock! 挂历主题"></a>
</p>

<p align="center">
  <code>/查卡 65</code> 和 <code>/查卡 69</code> 的详情样图
</p>

原画指令返回公开卡面，暂不能选择觉醒前后。更多说明见[图片输出](docs/IMAGE_OUTPUT.md)和[卡牌资料](docs/更新说明-成员卡与支援卡查询.md)。

</details>

<details>
<summary><picture><source media="(max-width: 640px)" srcset="tools/readme/events-small.png"><img src="tools/readme/events.png" width="93%" align="absmiddle" alt="活动、卡池与角色"></picture></summary>

### 活动、卡池与人物资料

`/查活动` 查看主服当前活动的加成档位、奖励、活动曲和关联卡池。有榜的活动可以用 `/查榜线` 看分数。

发 `/一图流` 看主服当前或最近一期已开场的活动。图里按顺序列出拿卡和道具门槛、奖励贴纸、活动曲、首档与满档加成、模拟配队、徽章兑换和关联卡池。遇到演出试炼，可以按推荐选曲表里的「试炼曲」和「激奏模式」分别打。模拟分算好后会补到图里。

临时切服可以发 `/一图流 港服`、`/一图流 韩服`、`/一图流 英服` 或 `/一图流 日服`。活动、用券、兑换和卡池的截止时间都按图头的时区显示。

| 想查什么 | 指令 |
| --- | --- |
| 以前办过哪些活动 | `/查活动 历史` |
| 第 7 期活动的加成 | `/查活动 日服 7` |
| MyGO!!!!! 有红色加成的活动 | `/查活动 MyGO 红色` |
| 第 2 到 5 期里，红色或蓝色加成的挑战演出 | `/查活动 ID 2到5 红,蓝 挑战演出` |
| 11 月开放过的星钻池 | `/查卡池 11月 星钻` |
| 同一期 UP 中有灯和爱音的池 | `/查卡池 灯+爱音` |
| 高松灯出镜的 UP 留影卡在哪些池 | `/查卡池 灯 留影卡` |
| 可以抽的池 | `/查卡池` |
| 日服 30 号池的 UP 卡和兑换期限 | `/查卡池 日服 30` |
| 哪些角色弹吉他 | `/查角色 担当=吉他` |
| 高松灯的档案 | `/查角色 高松灯` |

- `/查活动`（也可用 `/event`、`/イベント`）和 `/查卡池` 在空档期先看下次开放的活动或卡池，没有公开排期时看最近结束的一批。加 `列表`、`全部` 或 `all` 看所有可见记录，`历史` 只看已结束的。
- 名称可以写多个关键词，顺序不限。`5`、`#5`、`id5`、`ID=5` 都查同一个编号。多个编号按输入顺序去重，例如 `/查活动 5 2 7`。区间包含两端。其他列表按开始时间倒序排列。日期筛选按所查服的当地时间，只要开放时间有交集就会列出。
- 活动可以组合加成乐队、角色、颜色和活动类型，例如 `/查活动 MyGO 红 蓝 挑战`。同类条件命中任一项即可，不同类条件需要同时满足。
- 卡池可以按状态、分类、UP 乐队和角色筛选。`/查卡池 当前 星钻 MyGO` 同时查 UP 成员卡和出镜的 UP 留影卡。`灯 爱音` 查其中任意一人，`灯+爱音` 要求两人都在同一池。可以用 `成员卡86` 或 `留影卡89` 反查卡池，单独写数字查卡池 ID。
- 星钻池详情按类别列出卡牌构成和已核实的概率。券池可以看用券信息和兑换期限。只收录了目录、缺少详情时会回复「暂无资料」。
- `/查角色` 按乐队展示可用角色。可以组合姓名、昵称、角色 ID、乐队和担当，例如 `/查角色 MyGO 吉他` 或 `/查角色 灯 #2`。只命中一人就看游戏内档案，昵称和英文简称也能检索。要找对应卡牌，使用资料页给出的姓名指令，例如 `/查卡 角色=高松灯`。
- 查询时间用 `/查 这期活动结束了吗` 或 `/查 下一次活动什么时候开始`。时间以回复里标明的区服和时区为准。

</details>

<details>
<summary><picture><source media="(max-width: 640px)" srcset="tools/readme/score-small.png"><img src="tools/readme/score.png" width="93%" align="absmiddle" alt="活动榜与激奏榜"></picture></summary>

### 活动挑战歌曲榜线

发 `/查榜线`，先看综合榜，再按活动曲顺序看各首歌的榜。综合榜取游戏公布的综合分。想查活动 PT 奖励，用 `/查活动 当前` 或 `/一图流`。

| 想查什么 | 指令 |
| --- | --- |
| 总榜 T50 附近的分差 | `/查榜线 总榜 T50` |
| 只看综合榜 | `/查榜线 总榜` |
| 日服第 7 期综合榜 T100 | `/查榜线 jp id7 总榜 单档 100` |
| 港澳台服所有单曲榜 | `/查榜线 港服 单曲` |
| 日服第 7 期每首课题曲的前 20 位 | `/查榜线 jp 第7期 单曲 1-20` |
| 11 月开场的活动 | `/查榜线 11月` |
| 英服第 3 至 7 期的总榜 T50 附近 | `/查榜线 en id3-7 总榜 T50` |

默认看 T1、T2、T3、T10、T50、T100。`单曲` 一次列出本期全部课题曲。查往期可以写 `id7`、`第7期`、`id1,3,5-7` 或 `活动="完整活动名称"`。日期按活动开始日筛选。命中多期时先选活动，再看对应榜单。`/榜线` 和 `/查榜線` 也能用。

名次变化取所查服前一天最后一次有效观测。`NEW` 表示在已有记录中首次进入前百，`RE` 表示曾进入前百，掉出后又回来。前一天没有足够证据时留空。历史最高名次也只统计已观测到的记录。

每行最多 12 根涨分柱，同一榜内共用比例。平时每天一柱，最后 24 小时每两小时一柱，最后 6 小时每半小时一柱。如果没有可比较的相邻观测，就退回较长间隔。最近一次观测可能早于结算。

<a name="后续开发方向"></a>

`/一图流` 里的阵容按固定条件模拟。想用自己的卡算分，可以在 [Haneoka 配队工具](https://haneoka.org/zh-CN/team-builder/) 录入卡牌、选歌配队。QQ 里暂时还不能关联个人卡库。

### 激奏舞台与激奏榜线

- `/查激奏舞台` 看五队本轮和下轮的属性、激奏类型与时间。加上乐队名，如 `/查激奏舞台 MyGO`，最多能提前看到三轮。
- `/查激奏榜线` 同时看五团的 T1、T2、T3、T10、T50、T100、T200、T500、T1000。加 `MyGO` 看单团。小柱表示每小时的 AP 涨跌。查指定赛季可加 `赛季=2` 或开季日期。
- `/查激奏榜线 MyGO 单档 100` 看 T100 历史。T1、T10、T50、T100 优先读 Haneoka 已有的名次记录，新群首次查询也能看到。短期走势从该服昨天零点开始，有更早的观测时再画整季曲线。缺少的时段用可信的本地观测补充。只写 `T100` 则查看附近排名。
- `/查激奏榜线 MyGO 单档 800` 看 T800 的走势，也可用 `/查激奏榜线 MyGO T300 T800` 对比。开启定时采样后，即使此前没人查过，首次查询也能看到已积累的观测。只有一个点时还画不出线。
- `/查激奏榜线 MyGO 单档 100 历史` 按开季后的相同时间，对比不同赛季的 T100。
- `/查激奏榜线 MyGO 前十竞速 30分 对比 T3` 看结束时前十位玩家在这半小时各涨了多少 AP，以及他们与第三位的分差。没有起点记录的玩家不排净增名次。

`/查激奏榜线 MyGO 前十竞速` 默认看最近一小时，与上一位比较。时段也可以写 `3小时` 或 `12月12日 19:00-22:00`，按所查服的当地时间算。旧指令 `/查竞技场` 仍可查概览和榜单。

### 两种榜都能这样查

| 在指令后加 | 能看到什么 |
| --- | --- |
| `T50` 或 `50` | 第 50 位和前后各十位，每人和第 50 位差多少分 |
| `单档 50` | 只看第 50 个位置 |
| `T1 T10 T50` 或 `1 10 50` | 自选最多六个排名，自动去重并按名次排列 |
| `榜单` | 前 20 位 |
| `20-40` | 第 20 到 40 位，以及各自与上一位的分差 |
| `id1,3,5-7`、`11月` | 按活动或赛季编号、开始日筛选 |

T50 指榜上第 50 个位置。遇到并列，玩家的实际名次可能更靠前。旧参数 `仅数值` 会被忽略。详见[活动榜线规则](docs/EVENT_CUTOFFS.md)和[历史采样](docs/CUTOFF_HISTORY.md)。

### 查岗、记录与历届战绩

`查岗` 紧跟主命令，再写区服、名次或公开玩家 ID。按名次查时，分别锁定各榜该位置的玩家。昵称相同也按 ID 区分。

| 想查什么 | 指令 |
| --- | --- |
| 总榜和各曲第 10 位玩家的成绩、名次变化和编队 | `/查榜线 查岗 T10` |
| 第 7 期总榜第 10 位玩家的涨分和换卡记录 | `/查榜线 查岗 总榜 id7 T10 记录` |
| 按玩家 ID 查看指定几期成绩 | `/查榜线 查岗 55094686404 历史 id1,3,5-7` |
| 查看 MyGO 第 10 位玩家在 11 月开季的各季表现 | `/查激奏榜线 查岗 MyGO T10 历史 11月` |

按名次查[历届战绩](docs/PLAYER_WATCH.md)时，`历史` 前的期数确定玩家，后面的期数筛选战绩。激奏历史需要启用本地记录，只能回看已有观测。

</details>

<details>
<summary><picture><source media="(max-width: 640px)" srcset="tools/readme/talk-small.png"><img src="tools/readme/talk.png" width="93%" align="absmiddle" alt="连续查询与聊天"></picture></summary>

### 连续查询

一条消息里每行写一条指令，默认最多执行四条，按顺序回复。下面两条分别查 51 号成员卡和留影卡。

```text
/查卡 51
/查留影卡 51
```

- 每个查询结果发一张完整图。还有没发完的回复，单独发 `/继续`。
- 发 `/查 第三个` 选上一份列表的第三项。已选中一项时，可以发 `/详情`。查过谱面后，可以发 `/查 换成 HARD`。
- 一次查出多份列表时，无法接着选其中一项。请先单独查询。
- 续查只认你在当前群或私聊里收到的结果。超过 10 分钟没成功续查、机器人重启、资料或昵称表更新后，请重新查一次。

### 用自己的话问

`/查` 适合问一个具体问题。`/问` 和 `/ask` 写法相同。

```text
/查 迷星叫 EX 多少 Note
/查 MyGO 有多少首歌
/查 高松灯的生日是什么
/查 成员卡 1 LIVE技能
```

群聊开启后，可以用 `/聊` 提问，例如 `/聊 试炼的 EX 怎么解锁`。也可以在正文里叫“立希”或“Taki”。没 @ 时，只有 QQ 把消息转给 Taki 才能触发聊天。查资料时 Taki 会 @ 你，聊天时直接接话。

想找同级入门曲，可以问「Taki，你觉得哪首 28 最简单？」Taki 会比较平均每秒音符数、总音符数，并在有判定时间时指出最密的两秒。指定 `EX 28` 就只比游戏内 28 级的 EXPERT 谱面。想看网站实验性全连负荷估值，另问「那哪首最容易全连？」或「定数呢？」。估值会注明可信度，不能预测你能否全连。

使用聊天 Agent 的群可以直接问乐曲分析。默认日服，单曲和两曲对比没写难度时会先看 EXPERT。可以给歌名、用书名号标出完整标题，或用歌曲 ID。

- `/聊 分析一下 KiLLKiSS EX`，再问 `/聊 换成 HARD 呢`。
- `/聊 《KiLLKiSS》和《反照は背理》EX 哪首更好打`，再问 `/聊 那这两首的普通和激奏分数和效率呢`。
- `/聊 国际服 EX 28 哪首普通效率最高`，再问 `/聊 那激奏呢`。
- `/聊 KiLLKiSS EX 综合力120万 技能100/110/120/130/140 GREAT10% 间隔20秒 算分`。

普通平均分和每分钟分数默认按网站初始队伍估算，综合力 100 万、五人各加分 100%、每次 5 秒、全 PERFECT、局间 30 秒。也可以像上面那样手填数据。普通和激奏的倍率、效率各自按网站固定条件显示。激奏给出相对倍率、效率和有资料的五人房 SS 总分线，不推算个人结算分。详见[乐曲分析的数据口径](docs/QUERY_CHAT_PACKAGE2A.md)。

使用 Agent 的群还可以问 `/聊 Haneoka 配队工具怎么选曲？`，或把游戏问题和网站操作放在同一条里。问公开演出消息时，群设置和模型都支持联网才会查网页。可以在问题里说明「不要联网」或「不要剧透」。

群里开启看图功能后，还可以引用 Taki 刚发的图，点名问她。原图最多在内存里保留 5 分钟。

普通指令和常见问法在本地处理。复杂问题和聊天可能发给部署者配置的 AI 服务，请别在消息里放密码或私人资料。更多例子见[自然语言查询](docs/ON_LANGUAGE.md)。

`/介绍` 查看资料来源，`/语言` 查看英文和日文指令。QQ 彩蛋指令为 `/查卡 947`。

</details>

## 切换区服

<table>
  <tr>
    <td width="500" align="center">查看当前服<br><code>/主服务器</code></td>
    <td width="500" align="center">临时查日服<br><code>/查卡 日服 88</code></td>
  </tr>
  <tr>
    <td width="500" align="center">默认查日服<br><code>/主服务器 日服</code></td>
    <td width="500" align="center">跟随本群<br><code>/主服务器 重置</code></td>
  </tr>
</table>

<details>
<summary>区服简称、时区和资料范围</summary>

`/主服务器` 会显示当前区服、时区和设置来源。私聊和各群的偏好分开保存，未设置时默认查日服。

临时查日服卡池用 `/查卡池 日服 当前`，不会改变默认服。

| 区服 | 常用写法 | 当地时间 |
| --- | --- | --- |
| 日服 | `日服`、`jp` | UTC+9 |
| 港澳台服 | `港服`、`台服`、`hk`、`tw`、`国际服`、`intl` | UTC+8 |
| 韩服 | `韩服`、`kr` | UTC+9 |
| 英服 | `英服`、`en` | UTC |

### 区服与资料

**图鉴共用。** 歌曲、谱面、角色、成员卡、留影卡和卡面都能直接查。只要日版或国际版有本群可见的资料，`/查曲 歌名`、`/查谱面 歌名 EX` 就能找到。同类同编号只列一次，两版都有时优先显示当前服的资料。原来的 `/查卡 港服 88` 等写法仍可用。图鉴收录不代表当前服已开放。

**运营内容分服。** 活动、一图流、卡池、激奏舞台和两类榜线按服查询。可以临时指定区服，例如 `/查卡池 港服 当前`。接着发 `/继续` 或查看原列表的详情时，仍沿用原查询的设置。

群里优先用你这次写的区服，其次是你在本群的个人设置，再看群默认服。只有站点所有者能在控制台修改群默认服。切服不会改变群里的资料权限。用 `/查 这期活动什么时候结束` 可以看主服日程，临时换服可用 `/查 英服 这期活动什么时候结束`。

未公开资料仍由群设置控制。活动和卡池使用对应版本的日程，临时改期时优先显示同服、同一期已核实的公告时间。四服榜单各自独立。

`/切换服务器 日服`、`/服务器模式 日服`、`/日服模式` 都能设置个人主服。换成其他服名也可以。

</details>

<a name="快速开始"></a>

## 部署与维护

如果你用这份代码搭建自己的机器人，QQ 应用、功能设置和用户反馈由你负责。

[Koishi](koishi/README.md)　[Windows](LOCAL_QQ_TEST.md)　[Linux](deploy/LINUX_OFFLINE.md)　[更新日志](更新日志.md)

<details>
<summary>本地运行与 QQ 接入</summary>

### 先在本地查资料

准备好 **Python 3.10 或更高版本**，在项目根目录打开 PowerShell。先同步资料，再试着查一首歌。这个过程不用登录 QQ，也不用填 AI 密钥。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m ournotes_bot.main --help
.\.venv\Scripts\python.exe -m ournotes_bot.main sync
.\.venv\Scripts\python.exe -m ournotes_bot.main query 查曲 迷星叫
.\.venv\Scripts\python.exe -m ournotes_bot.main query 查卡 SSR
.\.venv\Scripts\python.exe -m ournotes_bot.main repl
```

首次 `sync` 需要联网，会下载资料并建立技能索引。`query` 查一次就退出，`repl` 可以连着问，输入 `exit` 退出。部分卡牌详情、图片和实时榜单仍需联网获取。

### 再连接 QQ

从模板创建 `.env`。如果已经有这个文件，下面的命令会直接打开它。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

填写 `QQ_APP_ID` 和 `QQ_APP_SECRET`，也可以使用已配置的环境变量。请勿提交 `.env` 或公开密钥。保存后启动。

```powershell
.\deploy\start-bot.ps1
```

启动脚本会检查已有的自动更新设置，避免重复启动。安装包名为 `taki-ournotes-bot`，命令名为 `ournotes-bot`，Python 模块名为 `ournotes_bot`。

确认运行版本支持相关指令后，可用 `ournotes-bot setup-menu` 同步单聊菜单和单聊、群聊快捷面板。这会修改 QQ 平台配置。直接发指令无需先安装菜单。

</details>

<a name="自然语言、数据与运行设置"></a>

<details>
<summary>数据、聊天与图片设置</summary>

### `/问` 的工作方式

`/查曲`、`/查卡` 等直接指令不调用模型。常见的筛选和字段问答也可以在本地完成。可选的模型配置如下。

```dotenv
AI_API_KEY=你的API密钥
AI_MODEL=deepseek-chat
AI_BASE_URL=https://api.deepseek.com
AI_DAILY_LIMIT=100
```

在 `legacy` 查询模式下，模型只负责把问题拆成查询条件，程序用本地资料核对后生成图文。单条查询最多调用模型三次、执行本地工具两次，其中只允许修正一次参数。没有结果、资料不全或遇到网络错误时，不会自行删条件重查。

额度按北京时间自然日计算，每发出一次模型请求计一次，失败也计入。重启不会清零。密钥缺失或额度用完后，直接指令和能在本地解析的问题照常可用。

- `/调试数据` 看本次启动以来成功的 API 调用次数和实际查到资料的 AI 查询次数。一个问题可能调用多次 API。
- `ai-metrics.v2.json` 按日记录查询路径、结果和服务商返回的 Token 用量，不保存问题原文、用户和群标识或完整模型回复。旧统计文件单独保留。

### Koishi 群聊

自部署默认使用 `legacy`。设置 `OURNOTES_CHAT_ENGINE=agent` 后，可按群管理聊天、主动接话和续聊。独立 Python 入口和命令行只做资料查询。

- **接着聊**　默认在 Taki 回复后的 3 分钟内，同一位群友可以不 @ 接着说。控制台可调整时长，或指定不主动搭话的用户。
- **接着比较乐曲**　群里刚比较过同级谱面或两首歌时，另一位群友也可以在 5 分钟内接着问“那最难的呢”“第二首的激奏效率呢”。Taki 会按原来的范围重新查。单曲练习和个人队伍参数不会转给其他人。没有点名时，仍要看本群是否允许主动接话、当前讨论是否适合加入。
- **比较资料**　例如先说“比较这两张卡的技能”，再说“第二张换成这张，只看 LIVE 技能”。任务按群和用户分开，最多保留 15 分钟。说“不用了”可以结束。
- **记录**　聊天触发片段和可见回复保存在独立的 `chat-v1.sqlite3`，最多 30 天。短期历史只使用成功送达的内容。重启会清空续聊窗口和进行中的任务。

联网、看图和知识检索取决于群设置和模型能力。参见[聊天设置与回退](docs/CHAT_AGENT_RUNBOOK.md)、[能力说明](docs/CHAT_AGENT_F1.md)和[验收记录](docs/CHAT_AGENT_ACCEPTANCE.md)。

### 缓存与昵称

发 `/数据状态` 查看上次成功同步的时间、最近新增的资料、未确认字段和昵称表状态。这里显示的是这台机器取得资料的时间。同一编号的内容修订不算新增。

- **主资料**　运行中的机器人在香港时间每个整点和半点尝试刷新。刷新失败会保留上次通过校验的同源资料。不同来源的资料分开缓存。
- **技能摘要**　随资料刷新重建。技能机制有变化时，按同版本的完整说明重新生成各等级简写。未确认的参数保留标记。
- **榜线**　活动榜和[激奏榜的定时采样](docs/CUTOFF_HISTORY.md#激奏榜线采样)分别开启。激奏采样默认每 5 分钟读取总览涉及的四页，其余六页分三轮读完，约 15 分钟覆盖 T1–1000。直查榜页缓存 60 秒。每个观测只记一次，缺测或相隔超过 1 小时会断开。来源限流或暂时不可用时会单独提示。
- **昵称**　例如 `/查卡 tmr`。新增昵称前请核对[别名来源](docs/ALIAS_SOURCES.md)和[词表维护规范](昵称词表维护规范.md)。

### 人工别名词库

[query_aliases.json](query_aliases.json) 按 `song`、`band`、`character`、`card`、`support_card` 分类，另有 `outside_catalog` 名称列表。成员卡和留影卡的编号分开核对。空目标、重复键、未知分类或同类名称冲突会阻止更新。进程会暂用内存中最后一次有效的词表，请在重启前修复文件。

### 图片输出

QQ 查询按每个结果一张完整图发送。体积超限时先保留原尺寸重新编码，必要时等比缩小。图片上传失败会退回文字。消息是否发出仍不确定时，不会自动重发。

随包提供 Noto Sans SC 和 Roboto 字体。部署端可以设置 `OURNOTES_HTML_SOCKET`，由隔离的 Chromium 渲染 HTML/CSS 模板。详见[图片输出说明](docs/IMAGE_OUTPUT.md)和[查询素材准备](deploy/LINUX_OFFLINE.md#查询素材准备)。

### 常用配置

完整模板见 [.env.example](.env.example)。修改设置后需重启生效。

**资料来源**

以下三项默认都用 `haneoka`。已有配置会保留，详见 [Haneoka 接入说明](docs/HANEOKA_UNIFIED.md)。

- `OURNOTES_DATA_SOURCE`　歌曲、卡牌、角色、活动和卡池
- `OURNOTES_CHART_SOURCE`　完整谱面
- `OURNOTES_CUTOFF_SOURCE`　活动单曲榜和总榜

**文件位置**

- `OURNOTES_CACHE_FILE` 在源码运行时默认为 `data/ournotes-cache.json`。
- `OURNOTES_CACHE_TTL_HOURS` 控制主缓存有效期，默认 0.5 小时。
- `OURNOTES_ALIAS_FILE` 可指定自己的昵称表。
- `OURNOTES_AI_QUOTA_FILE` 默认在缓存旁保存 `ai-quota.json`。
- `OURNOTES_AI_METRICS_FILE` 默认指向缓存旁的 `ai-metrics.json`。新版统计写入同目录的 `ai-metrics.v2.json`。
- `OURNOTES_HTML_SOCKET` 指向 HTML 渲染服务的套接字。

**QQ 收发**

- `OURNOTES_QUERY_CONCURRENCY` 和 `OURNOTES_QUERY_QUEUE_LIMIT` 默认允许同时准备 2 条回复，另有 4 条排队。
- `OURNOTES_MULTI_COMMAND_LIMIT` 默认每条消息最多执行 4 条指令。
- `OURNOTES_REPLY_ORDER` 默认按消息到达顺序发送。等候超过 60 秒的回复可以先发。
- `OURNOTES_QQ_GATEWAY_HOST` 默认用 `api.bot.qq.com` 替换旧网关域名，留空可关闭改写。
- `OURNOTES_UPDATE_NOTICES` 默认开启群通知，设为 `0` 可关闭。

同一条消息里的多条指令始终按书写顺序回复。日志会记录耗时、回复大小和发送结果。直接指令正文最多记录 60 字，`/问` 只记录字数。

源码运行时，配置和数据放在项目根目录。安装 Python 包后，从启动目录读取 `.env`。默认数据目录在 Windows 上是 `%LOCALAPPDATA%\ournotes-qq-bot`，在 Linux 和 macOS 上是用户数据目录。相对路径按配置目录解析。

</details>

<details>
<summary>更新通知与测试</summary>

### 自动更新与群通知

安装 Python 包不会自动开启更新。Windows 可单独安装[五分钟自动更新任务](自动更新说明.md)。Linux 的安装条件和流程见[离线发布与更新](deploy/LINUX_OFFLINE.md)。

1. 主分支通过检查后，CI 为该提交发布安装包。
2. 已启用更新的实例下载并校验新版本，在独立环境里准备依赖。校验、安装或兼容检查失败时会停止切换。
3. 新实例连上 QQ 后才算切换成功。失败时按更新流程恢复上一版本。新旧版本共用配置、缓存和 AI 额度，回退代码时这些数据会保留。

切换成功后，机器人用已配置的 DeepSeek 服务把公开提交标题、变动文件和新增的[更新日志](更新日志.md)整理成最多 120 字的群通知。同一版本共用一份通知，每群只尝试发送一次。没有密钥时只能使用已生成的通知。

已登记且允许主动消息的群才会收到通知。旧群可先 @Taki 发一次 `/数据状态` 登记。普通本地查询和手动启动不会触发广播。发送记录保存在缓存旁的 `update-notices.sqlite3`，排查漏发请看[更新通知机制](docs/更新通知机制.md)，请保留原记录。

### 验证与贡献

在项目根目录打开 PowerShell，使用不含真实凭据的测试环境。

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
```

CI 会检查 Python 3.10 和 3.12、构建 wheel 和源码包，并验证 Linux 离线安装。可用 `python scripts/check_release_artifact.py dist` 检查本地产物。

群里的 @ 触发、图片送达和手机可读性要在 QQ 客户端确认。具体步骤见 [QQ 验收清单](LOCAL_QQ_TEST.md#4-在-qq-中验收)。独立的 X 翻译机器人有自己的目录和进程，维护 Taki 时请分开操作。

</details>

<a name="文档与项目来源"></a>

<details>
<summary>开发文档与项目来源</summary>

Taki 基于 [NeriWST/ournotes-qq-bot](https://github.com/NeriWST/ournotes-qq-bot) 开发。早期原型的版权声明见 [LICENSE](LICENSE)，游戏素材和数据的使用范围见[第三方说明](THIRD_PARTY.md)。

Taki 默认从 [Haneoka](https://haneoka.org/jp/zh-CN/) 读取歌曲、卡牌、角色、活动、卡池和完整谱面。挑战曲单曲榜和活动总榜来自 Haneoka Game Records。

- **安装与运维**　[QQ 接入与验收](LOCAL_QQ_TEST.md)　[Linux 更新](deploy/LINUX_OFFLINE.md)　[自动更新与群通知](自动更新说明.md)
- **资料与查询**　[Haneoka 接入](docs/HANEOKA_UNIFIED.md)　[榜线规则](docs/EVENT_CUTOFFS.md)　[历史采样](docs/CUTOFF_HISTORY.md)　[昵称词表](昵称词表维护规范.md)
- **开发与维护**　[仓库地图](L1.md)　[开发导航](docs/DEV_GUIDE.md)　[开发约定](AGENTS.md)　[交接文档](交接文档.md)
- **版本记录**　[2026 年 9 月卡牌改版](docs/RELEASE_2026-09-28.md)

</details>

[上游项目](https://github.com/NeriWST/ournotes-qq-bot)　[MIT](LICENSE)

<a href="#常用指令"><img src="tools/readme/bottom.png" width="100%" alt="返回常用指令"></a>
