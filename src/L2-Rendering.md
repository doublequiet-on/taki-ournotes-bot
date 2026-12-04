# L2 Rendering — 结果到图片字节

## Responsibilities

承接查询选择，绘制歌曲/谱面/效率和卡牌视图，共用布局原语、字体、素材加载与完整图片编码。保留未知、旧数据、分页和条件说明。

## Non-Responsibilities

不解析用户问题、不重做业务筛选、不调用 AI、不上传或发送 QQ。完整谱面数据获取属于 Data，由 QQ 回复准备调用。Current 成员列表会直接取得 Haneoka 摘要，这是明确例外，不描述为已完成的纯渲染层。

## Core Contracts

QQ 新卡牌／歌曲入口接收完整捕获结果；旧兼容入口仍接受已分页列表。`visuals._bytes → image_output.encode_image` 汇总编码预算。预算常量是项目保守策略，不宣称是 QQ 官方硬限制。

## Dependencies

QQ/离线预览 → Rendering → Query 结果和 Data 记录；业务绘图 → Core → Pillow/素材 I/O/路径工具。Current 还直接依赖来源常量与 Haneoka 摘要，并存在卡牌簇回边；目录分组不代表现有回边已消除。

## State / Side Effects

CPU/内存密集绘图、字体文件读取、素材缓存和允许来源的下载；成员列表还可能触发来源 JSON 刷新。输出字节只属于当前请求，不采用跨请求共享输出文件。

## Failure / Degradation Boundaries

缺素材可占位或退文字图标；原卡面缺失可无图；编码或绘图失败由 QQ 退文字。绘图器不决定上传后的重试。成员摘要未知不能替换完整技能，不把缺失属性当作零或“不适用”。

## 当前实现与边界

visuals.py 的主体实现原位保留；六个既有独立绘图文件位于 rendering/。Core、Song、Card 是职责切面，不创建空 core/song 子目录，不拆主题或歌曲绘制。成员摘要的绘图时读取及共享 helper 回边保留。

向上阅读：[仓库 L1](../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

QQ 新入口及单图优先规则见 [IMAGE_OUTPUT](../docs/IMAGE_OUTPUT.md)；旧 `visuals` 绘图接口保留兼容。
