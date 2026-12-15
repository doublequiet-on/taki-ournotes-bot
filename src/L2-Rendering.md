# L2 Rendering — 结果到图片字节

## Responsibilities

承接查询选择，绘制歌曲/谱面/效率和卡牌视图，共用布局原语、字体、素材加载与完整图片编码。保留未知、旧数据、分页和条件说明。

## Non-Responsibilities

不解析用户问题、不重做业务筛选、不调用 AI、不上传或发送 QQ。完整谱面数据获取属于 Data，由 QQ 回复准备调用。Current 成员列表会直接取得 Haneoka 摘要，这是明确例外，不描述为已完成的纯渲染层。

## Core Contracts

QQ 入口接收完整捕获结果。启用 `OURNOTES_HTML_SOCKET` 时，`application.replies` 通过 [html_sheet](ournotes_bot/rendering/html_sheet.py) 将类型化数据与按本次权限加载的素材交给[本地浏览器](../deploy/html-renderer/README.md)。截图在相同设备像素坐标下拼接，失败按查询文字回退。旧兼容入口仍接受已分页列表。`visuals._bytes → image_output.encode_image` 汇总编码预算。预算常量是项目保守策略，不宣称是 QQ 官方硬限制。

## Dependencies

QQ/离线预览 → Rendering → Query 结果和 Data 记录；业务绘图 → Core → Pillow/素材 I/O/路径工具。Current 还直接依赖来源常量与 Haneoka 摘要，并存在卡牌簇回边；目录分组不代表现有回边已消除。

## State / Side Effects

CPU/内存密集绘图、字体文件读取、素材缓存和允许来源的下载；成员列表还可能触发来源 JSON 刷新。

## Failure / Degradation Boundaries

用户可见的缺图和文字回退见[出图说明](../docs/IMAGE_OUTPUT.md)。上传结果由 QQ 接入层处理。成员摘要未知不能替换完整技能，不把缺失属性当作零或“不适用”。

## 当前实现与边界

新查询由 [卡牌](ournotes_bot/rendering/L2-2-Card.md)、[歌曲与榜线](ournotes_bot/rendering/L2-2-Song.md) 及 [info_layout](ournotes_bot/rendering/info_layout.py) 分派到对应模板。固定图案由 [night_assets](ournotes_bot/rendering/night_assets.py) 按摘要加载。旧版 visuals.py 委托入口仍可使用。

向上阅读：[仓库 L1](../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

QQ 新入口及单图优先规则见 [IMAGE_OUTPUT](../docs/IMAGE_OUTPUT.md)；旧 `visuals` 绘图接口保留兼容。
