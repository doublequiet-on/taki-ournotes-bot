# L2-2 Song Rendering

`song_metrics_layout.py` 消费纯 `domain/meta_query.py::MetaResult`，使用既有主题与图片预算计算完整行分页，返回固定全局范围。业务查询和来源版本检查在绘图前完成；`song-meta/1` 页面交给包 1 快照复用。见 [包 2A](../../../docs/QUERY_CHAT_PACKAGE2A.md)。

## Core Flow

用歌曲身份区域保留标题/颜色/激奏信息 → 按列表、谱面时间线或榜线视图布局 → Core 统一编码。
QQ 活动榜由 [ranking_layout.py](ranking_layout.py) 生成总榜在前、单曲依次排列的完整长图。同一位置的玩家与五组卡牌按来源原槽位对齐。激奏舞台和激奏榜由 [arena_layout.py](arena_layout.py) 接收查询已选定的轮换与历史。两类榜共用 [night_board.py](night_board.py) 和 [night_plot.py](night_plot.py)，只连接查询层确认连续的真实观测。旧 [cutoff_trends.py](cutoff_trends.py) 仍供离线预览脚本使用。
完整谱面由 `qq._chart_image` 按独立来源配置准备；默认 `load_chart_score`，Haneoka 经 `load_chart_data` 返回相同 score 及来源状态。Haneoka 来源／旧缓存状态追加在原页脚，布局和图片预算保持；取不到时可绘制不含完整音符的资料图。

## Dependencies

Data 的 Song/Chart/traits、[Core](L2-2-Core.md) 画布/素材/编码。
Current 直接引用 song_traits 的显示常量；这属于领域表现依赖，不是独立来源刷新器。

## Boundary with sibling L2-2 modules

与 [Card](L2-2-Card.md) 共用 Core，但不共享卡牌模式分派或技能详情语义。歌曲激奏图标属于本子域业务表现，下载机制归 Core。
不把缺失谱面或分析数据用模型补成可视化内容。

## 当前实现与边界

歌曲/谱面主体仍在根 visuals.py；榜线视图独立位于 rendering/event_cutoff_visuals.py。visuals 同时服务 Core 与卡牌入口，只有一个文件头 L3。素材可按需读取，图片失败由 QQ 退捕获的文字；本域不发送替代消息。


向上阅读：[仓库 L1](../../../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

`visuals.py` 保留 `render_song_list/render_chart` 与歌曲身份／激奏辅助；完整谱面来源由 `sources/chart_data.py` 路由，条件由 `query/song_query.py` 解析。回归 `test_visuals.py`、`test_chart_data.py`。

QQ 新入口为 [song_layout.py](song_layout.py)、[song_detail_layout.py](song_detail_layout.py)、[chart_layout.py](chart_layout.py)、[ranking_layout.py](ranking_layout.py)。[note_skin.py](note_skin.py) 只消费注入的原版 atlas；数据获取在来源层。
查曲列表和谱面候选按选择顺序单列编号，保留四档难度位置，缺档留空。部分歌曲编号未命中时在图底标出。HTML 歌曲列表由 [song_html.py](song_html.py) 按 URL 去重，最多四路并发读取曲封。每路继承本次查询权限，复用本次任务内的连接，生成缩略图后按原曲序装入模板。缺图只影响对应曲封。Pillow 歌曲列表通过 `haneoka_theme.prepare_assets` 最多六路并发预取封面和属性图。来源校验和磁盘缓存由注入的加载器负责。回归见 `test_song_asset_reuse.py`。
歌曲详情按触发时刻展示技能覆盖，长条判定计数见 [chart_judgments.py](chart_judgments.py)。歌曲、谱面与等级筛选共用游戏内整数等级。缺曲封、BPM 或可用谱面时只答「暂无资料」。

[chart_layout.py](chart_layout.py) 将歌曲资料放在第一条轨道的左侧，用每四分音符拍 144 像素的间距排布音符。各栏由下往上读。镜像只改变音符和左右方向。技能窗口根据实际 BPM 分段计算，默认 5 秒。边长不超过 30,000 像素，整图不超过 9,600 万像素。相关回归见 `test_chart_annotations.py` 和 `test_visual_sample_fidelity.py`。

[ranking_layout.py](ranking_layout.py) 与 [cutoff_html.py](cutoff_html.py) 按位置配对活动榜的成员卡和留影卡。综合榜归档标明来源、观测时间和时段，只有分数的补点不附加玩家身份。[arena_stage.py](arena_stage.py) 和 [arena_layout.py](arena_layout.py) 负责激奏轮换和榜线，历史按真实采样时间绘制。缺失的观测不参与涨跌计算。
