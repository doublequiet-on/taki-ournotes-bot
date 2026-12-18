# L2-2 Rendering Core

## Core Flow

[help_chart.py](help_chart.py) 使用 [Guide](../domain/command_help.py) 的固定示例绘制指令状态图。[help_diagram.py](help_diagram.py) 沿用 Our Notes 卡牌列表的深蓝底、浅紫栏和游戏图标。输入状态列出常用参数和对应写法，标明可乱序与大小写规则。能同时使用的条件放在同一状态，冰蓝色指令名与白色参数标在转移路径上。按数量分支时，零条沿左边返回，一条和多条并排。互斥的指令上下对照。只读随包字体和校验过的本地素材，成组图标缺少一项时整组改用对应语言的名称。出图成功时只发图，图内外都不附加说明小字或装饰性分隔点。缓存只保存公开的帮助图片，目录与两种卡面用法直接回复文字。

创建主题画布 → 业务绘图消费字体/素材/通用原语 → `_bytes` 接管画布并调统一 `encode_image` → 整图缩放/编码直到满足预算 → 关闭临时图像和最终画布。
字节输出的绘图入口使用 `reclaim_after_render`：大图编码后记录需要回收，等待整个绘图函数退出、绘图句柄释放，再尝试归还 Linux 分配器空闲页。嵌套调用仅在最外层回收，各线程独立。缺少原生接口时降级，回收失败不覆盖编码结果或原始异常。
素材缓存与业务 JSON 缓存不同；缺图产生占位或无素材结果。编码优先保留内容完整性，不删除业务行来压缩图片。
素材完整解码成功后才通过独立临时文件原子发布；旧坏文件每次调用最多沿既有下载路径重取一次，不把 HTML／截断内容固化为可复用缓存。合法旧素材继续复用，尺寸及透明度语义不变。固定CardType/激奏图标使用禁重定向、限量读取的专用opener，拒绝后不走旧回退；受控区域素材仍由Application注入来源校验下载器，随包字体优先保留。

## Dependencies

Pillow、字体文件、Application `runtime_data_dir`、允许来源的素材端点和网络客户端。

## Boundary with sibling L2-2 modules

[Song](L2-2-Song.md) 和 [Card](L2-2-Card.md) 决定业务画面；Core 不选择歌曲、不辨识卡牌模式。
`_song_heading/_mission_chip` 等歌曲语义归 Song；稀有度框、详情区块等即使被多种卡图使用，仍归 Card，不机械提升为 Core。

## 当前实现与边界

image_output 位于 rendering/，主题、素材、通用原语及 _bytes 仍在根 visuals.py。素材允许表与来源常量、文件/网络副作用均保留。公开 bytes API 和编码策略不变；编码器 logger 继续使用 ournotes_bot.image_output。

向上阅读：[仓库 L1](../../../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

[haneoka_theme.py](haneoka_theme.py) 提供字体与有界素材缓存。[image_output.py](image_output.py) 在分配大画布前通过 `canvas_budget` 共享长图工作时段。大图先以原像素逐档尝试 JPEG，再按相同比例缩小。固定图案使用 [night_assets.py](night_assets.py) 的本地摘要索引。旧版 [readable_pages.py](readable_pages.py) 继续用于兼容视图。
主题的 `prepare_assets` 使用同一捕获的注入加载器，以六路并发准备去重的卡面／UI 素材；不自行访问网络或查询游戏资料。

[labels.py](labels.py) 仅翻译固定布局标签；原始角色/歌曲资料保持来源译文。可读分页保留字形尺寸和 4:4:4 色彩采样，超预算继续拆页；卡面入口保留来源分辨率。卡牌、歌曲列表和榜线按单图优先，直接受平台像素、边长和字节预算约束；单个完整业务块仍参与分页。`Canvas.rarity_badge` 按各稀有度图标裁切、缩放后的实际宽高对齐可见右下角，避免窄图标在统一外框中左偏。

`readable_pages.render_parts` 的可选 `page_scope(start, max_stop)` 在每页最大候选确定后进入一次，覆盖该页缩行重试并在下一页准备前退出。仅编码器的 `ImageBudgetError` 触发缩页；准备／绘制错误直接传播，painter 负责关闭未交给编码器的画布。未传作用域的调用者无需调整调用参数。
