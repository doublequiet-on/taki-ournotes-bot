# L2-2 Card Rendering

## Core Flow

QQ 从 `CardAnswer.request` 选列表/详情/原卡面 → visuals 兼容入口或 card_visuals → 成员/SNAP 绘制器 → Core 编码。
直接查卡只命中一张时展示详情。单独输入 `id` 时，[skill_table.py](skill_table.py) 用已捕获的技能资料绘制一张表。详情和技能表按技能类别与原槽位对应编号。
旧主来源的成员列表通过 Haneoka 身份匹配取得保守技能摘要，详情使用 Project Yume 完整字段；新 Haneoka Catalog 的摘要和详情随主快照捕获，绘图不重取版本，来源页脚对应实际来源。两类列表通过 [card_rows.py](card_rows.py) 读取同一份满级数值与技能分类。

## Dependencies

Data 卡牌/详情/成员摘要；Query 的卡类别标签；[Core](L2-2-Core.md) 主题、素材与编码。
Current 专用绘图器互相复用私有 helpers，且反向引用 card_visuals；这些是本子域内部实现回边。

## Boundary with sibling L2-2 modules

与 [Song](L2-2-Song.md) 只共享 Core。卡牌框/详情分区无需提升到全局 Core，也不应为了美观复制第二套主题。
Haneoka 结构指纹/身份校验仍归 Sources；support_summary 属于此处，因为它只服务 SNAP 视觉摘要。

## 当前实现与边界

五个卡牌文件整体位于 rendering/，根 visuals 的委托入口保留。member_list_visuals.render 仍调用 get_snapshot，可刷新辅助事实；列表图与文字共用选卡集合，不代表所有辅助事实构成原子快照。布局、技能摘要与私有 helper 复用不变。

向上阅读：[仓库 L1](../../../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

成员稀有度20（BD）采用粉紫到珊瑚红渐变框，列表和详情共享；SNAP不复用该映射。双效果激奏摘要增加一行条件空间，仍保留完整限制。

QQ 新入口为 [catalog_layout.py](catalog_layout.py)、[card_detail_layout.py](card_detail_layout.py)，捕获完整记录、三种技能与本排对齐；原卡面沿用旧入口。
Haneoka 列表用 [card_rows.py](card_rows.py) 统一分组和排序，[card_board.py](card_board.py) 测量全表。成员卡每名角色一行，留影卡按完整角色 ID 组合分组，跨团优先。同组不换行，头像与姓名居左。按六个分组一批准备素材，绘制后立即释放。卡号和属性位于框内，技能数值取自查询捕获时的投影。缺资料与旧缓存提示保留。见 [列表说明](../../../docs/CARD_LIST_REFERENCE.md)。

其他来源沿用原有绘制器。`catalog_layout` 的角色卡和 SNAP 列表按最大候选页准备解码素材（含续页人物头像），缩页编码重试复用该页结果及缺图结果，页作用域退出后全部关闭；不另建跨页解码缓存，沿用底层 32 MB 缓存返回的独立副本。五种稀有度图标字节在一次渲染开始时捕获，绘制只查准备映射，不再访问原素材加载器。分组、字号、编码、顺序与展示范围保持。该作用域约束解码素材工作集，不替代整次回复编码字节预算。

详情绘制先串行捕获整次渲染共用的主图、乐队标志、属性图与稀有度字节，再按最大候选页准备头像、技能图和关联素材；缩页复用该候选，退出即释放。绘制只查已准备映射，缺失键属于契约错误；字体、边框与图标缓存仍由主题层所有。
绘制完成后、编码接管画布前，复用 Core 的大图空闲页回收阈值归还临时绘制缓冲；候选素材仍由页作用域持有，编码缩页时继续复用。
