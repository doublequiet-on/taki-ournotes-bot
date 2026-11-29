# L2 Platform / QQ — 消息接入与交付

旧 Python 入口保留原交付序列，在 on_ready 启动独立的每秒上下文／解析缓存清理任务；读取与 ACK 不延长旧正文期限。Koishi 后端 2.0 的独立话题交付及执行许可见 [包 1](../docs/QUERY_CHAT_PACKAGE1.md)。

M2 起，回复准备、QueryGate、分页与 DeliveryCursor 的实现移到 [共享 replies](ournotes_bot/application/replies.py)；qq.py 保留原名称导出和实际上传/发送、续查协调、后台任务。下文旧 `_prepare_reply` 等名称在 QQ 中为兼容导出；实现继续阅读 [Application](L2-Application.md)。[候选本机后端](../docs/KOISHI_BACKEND_V1.md) 尚未接管生产。

## Purpose

把 QQ 事件接入已有查询能力，并按 QQ 的身份、时限、顺序、媒体和消息序号规则交付。SDK 与真实消息生命周期构成明确的系统边界。

## Responsibilities

事件归一化、群触发/去重、有限并发准备、批内顺序和可配置的批间排序；对同一结果选图，上传与被动发送；运行数据刷新和通知任务的接线；显式菜单管理入口。

## Non-Responsibilities

不实现资料 schema、查询业务或模型校验，不管理部署事务/通知账本。启动通知任务和转发群事件属于接线，通知机制归跨目录运维专题 [更新通知机制](../docs/更新通知机制.md)；公告模块自己使用 QQ SDK，不经过本模块的被动回复发送函数。

## Inputs / Outputs

输入为 QQ 事件、Settings、SongRepository；内部 `PreparedReply(text, image)` 输出文字及可选图片字节；外部输出为被动回复或显式菜单变更。群标识、消息 ID 和 `msg_seq` 不进入 Query 事实模型。
`PreparedReply.pages` 保存完整结果；`_expand_replies` 按被动回复容量发送当前批次，`DeliveryCursor` 保存剩余编码结果供 `/继续`，不重新查询。上传失败退文字，长文字保留续发；媒体发送不确定时阻止自动重发。QueryGate／ReplySequencer 与平台上限保持不变。

QQ 旧入口和 Koishi 后端将实际会话身份交给 [未公开卡入口](ournotes_bot/application/restricted_cards.py)。
启用方式见 [Haneoka 运行说明](../docs/HANEOKA_UNIFIED.md#qq-未公开卡)。

## Core Contracts

`run_bot` 在实际 QQ SDK 构造前确保可用事件循环；同步下载调用 `asyncio.run()` 后或当前循环已关闭时新建，退出时仅关闭自身创建的循环。`test_reply_pipeline.py::SDKStartupLoopTests` 保留真实 SDK 构造器并阻止登录，验证冷启动及循环所有权。


[qq.py](ournotes_bot/platforms/qq/qq.py) 中：
`QueryGate` 管容量，取消请求后仍等待后台线程释放容量；
`ReplySequencer` 管批间次序，等待超时可退化为无序；
`_prepare_reply` 优先将完整 `/查卡 947`（含既有去斜线／@清理及空白兼容）路由到固定图片彩蛋，不访问资料、AI 或续查选择；图片位于 `ournotes_bot/platforms/qq/assets/card-947.jpg`，随包携带；缺图退明确文字，其余命令沿原流程捕获文字/图片；
`_deliver_reply` 区分上传失败与发送不确定性。
`_refresh_catalog` 在后台刷新后读取 `capture_catalog()`，与状态命令共用已发布的 `fresh/cached/stale/unsaved/unknown` 事实；来源回退不记为刷新成功，保存失败保留“资料可用、未落盘”含义。半小时调度不变，验证见 `test_refresh_observability.py` 与 `test_reply_pipeline.py`。
`DeliveryOutcome` 只有有效消息 ID 的平台回执才为 success；异常或缺失回执为 uncertain，明确错误码为 failure。`reply_commands` 提取普通身份键，串行处理同用户续查，并在发送确认后提交 `PreparedReply.context`。新完整查询立即清除旧上下文，批内多列表不建立默认上下文；取消和迟到代次不提交。
[menu.py](ournotes_bot/platforms/qq/menu.py) 的 `setup_menu` 是独立管理入口。

群聊交付由 `_deliver_reply` 保留原消息 `msg_id`，使用 QQ 被动回复的原生发送者 @；不在正文或图片附文中手工拼接 @ 标签。用户实图中原生 `@昵称` 已存在，而 `<qqbot-at-user>` 被原样显示，因此移除额外标签，不替换为另一种标签。无附文的媒体消息保留一个空格作为 `content`，符合发送接口要求。包括续发与失败回退，消息序号、回执和防重复语义保持。`test_qq_mentions.py` 通过真实 SDK 捕获请求验证原消息目标与序号，不代替客户端展示验收。独立翻页、选择和难度命令已移除；详情按 ID 查询，待发结果用 `/继续`。菜单定义同步，安装远端菜单仍为显式管理动作。

## Internal Subsystems

内部可按事件/调度、准备、交付、后台接线、菜单定向阅读，但暂不设 L2-2：它们共用一次 QQ 连接和一条回复生命周期，现有符号与测试可直接定位。文件长不是新增文档层的充分理由。

## Dependencies

`main` 动态进入 `run_bot/setup_menu`；QQ 调 Query、Rendering、Data 的谱面/刷新入口，并组装 [运行时通知](../docs/更新通知机制.md#入口与依赖)。核心业务不反向导入 QQ。受测试隔离的核心范围排除了 `qq/menu/update_notice`，不能把该测试扩写成“所有非 qq.py 文件无 SDK”。

## State / Side Effects

连接、后台任务、队列/信号量、排序票号和进程内群消息去重；网络上传/发送和菜单写入。主资料及显式旧资料源的歌曲属性刷新由当前 QQ 运行时调度；主资料对齐香港时间整点／半点，刷新结束后重新对齐，错过时点不补跑。没有已实现的独立通用后台调度服务。

## Failure / Degradation Boundaries

准备失败返回安全文本；绘图失败保留文字；上传失败或缺上传回执可发一次文字；媒体发送已经发起但结果不明时终止，不再退文字重发。群发现不授权主动通知。排序超时语义与严格顺序保证不同。

## Navigation to L2-2 / L3

直接进入 [qq.py 文件头 L3](ournotes_bot/platforms/qq/qq.py) 和 [menu.py 文件头 L3](ournotes_bot/platforms/qq/menu.py)，再查上述符号。本域当前源码仅这两个文件；`bot_info.py` 由 Query 管理，[update_notice.py 文件头 L3](ournotes_bot/update_notice.py) 属于跨目录运维通知主题，机制见 [更新通知机制](../docs/更新通知机制.md)。QQ 只负责群事件与后台任务接线，不把通知源码并入本域清单；运维任务入口见 [DEV_GUIDE 的 Windows 更新、回退、群通知导航](../docs/DEV_GUIDE.md#任务导航)。

## Relevant Tests

- [test_reply_pipeline.py](../tests/test_reply_pipeline.py)：同源选择、固定图片彩蛋隔离、回退、不盲重发、通知重连接线及主资料定点刷新（耗时、跨日、失败后继续）。
- [test_multi_command.py](../tests/test_multi_command.py)、[test_reply_order.py](../tests/test_reply_order.py)、[test_stage5_limits.py](../tests/test_stage5_limits.py)：容量、顺序、超时与取消。
- [test_media.py](../tests/test_media.py)、[test_menu.py](../tests/test_menu.py)、[test_observability.py](../tests/test_observability.py)：事件/菜单/日志隐私。
- [test_platform_boundary.py](../tests/test_platform_boundary.py)：核心独立性。

人工操作只参考 [LOCAL_QQ_TEST](../LOCAL_QQ_TEST.md)。

## 当前实现与边界

实现为 platforms/qq/qq.py 与 platforms/qq/menu.py，文件名和生命周期不变；platforms 只提供命名空间。main 仍延迟导入实际入口。QQ logger 显式保持 ournotes_bot.qq，更新器据此捕获“已上线”；不按目录变化改变运行日志协议。

向上阅读：[仓库 L1](../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

歌曲／谱面入口只判断适用条件并接线；资料捕获与文案由 [reply_preparation.py](ournotes_bot/application/reply_preparation.py) 提供，同次捕获用于绘图和上传失败回退。
