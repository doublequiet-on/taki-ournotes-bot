# L2 Application Runtime — 启动与运行支撑

[replies.py](ournotes_bot/application/replies.py) 在查询图鉴前处理帮助。图解和上传失败后的文字共用指令示例。[conversation_state.py](ournotes_bot/application/conversation_state.py) 保留帮助消息的显式引用，单独的帮助回复不参与后续未引用消息的候选选择。

`backend_bootstrap.build_backend` 保持个人入口；`build_query_backend` 是显式开发验证组合根，使用 `natural_query.parser.LocalQueryParser` 和 [query_runtime.py](ournotes_bot/application/query_runtime.py)，不初始化聊天、模型用量账、知识服务或公告。它不是已批准的定制发行入口。个人初始化移至 [personal_runtime.py](ournotes_bot/application/personal_runtime.py)；ModelRuntime 委托同一 QueryRuntime 完成当前目录详情与双重有效性检查。共享 `ReadOnlyContext` 位于 [domain/query_context.py](ournotes_bot/domain/query_context.py)，conversation_state 保留兼容导出。新组合证据及物理裁剪剩余项见 [任务08集成](../docs/TASK08_INTEGRATION.md)。

[主服解析](ournotes_bot/domain/regions.py) 用于个人设置、资料直查、榜线和激奏舞台。网关可给群命令及首行是问句的多行群消息附加 `policy.group_region`。后端逐行解析临时选择和主服，按本次权限捕获目录后再选服，续查保留原服。缺少该服资料就返回缺失状态。单发、有效的主服查看、设置或重置在 `/v1/classify` 返回 `region_preference: true`，网关无需未公开资料授权即可发送回执。后端在受理时以消息的实例、应用、平台、会话类型、会话 ID 和发送者 ID 摘要为键，在投递账本的 `personal_regions` 表中读写个人主服。变更和首次受理同事务，重试不重复写。榜线和舞台续查按发起人隔离，翻页沿用确认过的快照。

原生模型的 transport 阶段、耗时和受限上游请求 ID 由 model_runtime 按 request／attempt 关联到既有诊断库及运行日志；不保存请求/响应正文，不更改模型调用次数与费用收口。字段及阶段边界见[运行说明](../docs/CHAT_AGENT_RUNBOOK.md#模型传输诊断)。

[chat_recovery.py](ournotes_bot/application/chat_recovery.py) 协调最终候选暂存、首回执后的幂等历史投影及撤权清理；不恢复发送或接续资格。存储升级与回退门见 [运行说明](../docs/CHAT_AGENT_RUNBOOK.md#a0-回执恢复与批准代际)。

ChatStore 启动会删除缺少投影来源证明的旧回复、派生摘要及审计副本；保留可识别的人类参与消息、有效候选和新投影。来源清理与 schema 4 升级同事务完成，旧版不得绕过这一迁移。

`/查`（兼容 `/问`、`/ask`）固定走查询；`/聊`、点名普通文本与正文名字触发走可选聊天，模式控制 Plan 的回复 @策略，见 [聊天架构](../docs/CHAT_AGENT_ARCHITECTURE.md)。

可选聊天由 [application/chat_agent.py](ournotes_bot/application/chat_agent.py) 编排，复用 ModelRuntime 许可与结算；[chat_context.py](ournotes_bot/application/chat_context.py) 恢复有界参与片段和成功 ACK 回复；[chat_store.py](ournotes_bot/application/chat_store.py) 独占 30 日记忆、派生关系与删除墓碑。预算、规范化消息、人格 v0 和已确认的社区用语说明在 [domain/chat.py](ournotes_bot/domain/chat.py)；连续群聊的输入保留与用语边界见[聊天基线](../docs/CHAT_AGENT_BASELINE.md#连续群聊与社区用语)。旧 persona 话题卡仅用于 legacy，以下 U2/U3 保留该范围；协议 2.2 与现状见 [聊天架构](../docs/CHAT_AGENT_ARCHITECTURE.md)。

[chat_tasks.py](ournotes_bot/application/chat_tasks.py) 保存按群及发言者隔离、15 分钟有效的研究任务对象与要求，依照工具字段证据计算完成情况，成功 ACK 后提交跨轮状态；旧事实不自动成为新一轮证据。[model_admin.py](ournotes_bot/application/model_admin.py) 持久保存群交流设置与不主动搭话名单，并提供带版本保护的设置读写和任务／日志投影；管理路由在 [backend.py](ournotes_bot/application/backend.py)。续聊使用用户聊天模型与额度，独立于群主动服务开关；平台能力和每次发送许可沿用原链路。

[diagnostics.py](ournotes_bot/application/diagnostics.py) 保存有界请求诊断和未受理交流事件，按群组合展示控制决定、任务进度、资料补查耗时与结果。`conversation_events` 不建立交付请求，日志不授予发送许可；元数据字段白名单与 24 小时清理适用于该通道。中止原因／阶段和按持久账本校准内存费用的前后数值也沿用该通道，不授予发送许可。

[story_service.py](ournotes_bot/application/story_service.py)／[story_cli.py](ournotes_bot/application/story_cli.py) 拥有本地版本化剧情发布、撤回与独立人格批准；[chat_capabilities.py](ournotes_bot/application/chat_capabilities.py) 绑定模型能力证据；[chat_admin.py](ournotes_bot/application/chat_admin.py) 只读投影主模型、备用及独立主动参与模型的能力批准与群服务上限，不返回对话正文或写入批准；[chat_jobs.py](ournotes_bot/application/chat_jobs.py) 拥有群服务批准、小时／北京时间日预算与摘要材料（有日上限的美元主动服务按开始发送日归属费用，小时及日内释放独立于累计待核风险）；[proactive_chat.py](ournotes_bot/application/proactive_chat.py) 是无 IO 观察控制器，[chat_proactive_runtime.py](ournotes_bot/application/chat_proactive_runtime.py) 接宿主许可、候选、已送达历史和 ACK，并按后端群名单限制纯文本轻量候选，[chat_followup.py](ournotes_bot/application/chat_followup.py) 保管有界的短时接续机会。主动图片选择由 chat_agent 编排；判断元数据由 diagnostics 保存，backend 定期清理，见 [G1](../docs/CHAT_PROACTIVE_G1.md#主动判断诊断日志)。配置与验证边界见 [F1](../docs/CHAT_AGENT_F1.md)。

## Responsibilities

CLI 模式与组合、配置根/数据路径、包身份；为多个系统域提供无业务反向依赖的 AI 传输和文案查找叶子。组合根与共享叶子的调用方向必须分开描述。

## Non-Responsibilities

不拥有游戏领域事实、查询语义、渲染原语或发布通知。版本化模型用量账属于请求编排，旧查询次数账仍在 Natural。业务兼容入口仍归原域；`bot_info.py` 只被直接命令使用，归 Query。没有独立“Shared Boundary” L2 或通用服务容器。

## Core Contracts

- [model_calls.py](ournotes_bot/domain/model_calls.py) 定义原生模型、可信用量与精确价格纯类型；新版调用由 `application/model_runtime.py` 编排，传输由 `sources/model_provider.py` 提供，详见[包 3](../docs/QUERY_CHAT_PACKAGE3.md)。
- [main.py](ournotes_bot/main.py)：`build_parser/main`；命令入口由 [pyproject.toml](../pyproject.toml) 声明。
- [config.py](ournotes_bot/config.py)：`Settings.from_env`、`CONFIG_ROOT/SOURCE_ROOT/runtime_data_dir`；配置项只以代码和 [.env.example](../.env.example) 为准。
- [ai_client.py](ournotes_bot/ai_client.py)：`AIClient.request → ModelResponse` 与客户端异常；调用策略分别归 Query 和 [运行时通知专题](../docs/更新通知机制.md)。
- [i18n.py](ournotes_bot/i18n.py)：`tr`，支持已有语言表，缺 locale 退中文。
- [__init__.py](ournotes_bot/__init__.py)：包版本身份。

- [application/reply_preparation.py](ournotes_bot/application/reply_preparation.py)：捕获同次歌曲／谱面资料与原回退文字；结果仅含领域对象、绘图输入及文案，不含 QQ 身份或交付状态。测试见 [test_reply_preparation.py](../tests/test_reply_preparation.py)。
- [application/replies.py](ournotes_bot/application/replies.py)：共享只读命令识别、完整回复准备、QueryGate、分页和 DeliveryCursor；旧 QQ 导出兼容名称，后端直接调用公开入口，不导入 botpy。图文与备用文字复用同次结果；日志在后端模式隐藏正文。
- [application/backend.py](ournotes_bot/application/backend.py)、[backend_bootstrap.py](ournotes_bot/application/backend_bootstrap.py)：M2/M3 常驻实例、loopback HTTP、代次撤销与卸载 ACK 门禁、接纳高水位、准备到 ACK 的续查租约。[backend_protocol.py](ournotes_bot/application/backend_protocol.py) 校验线协议，[delivery_ledger.py](ournotes_bot/application/delivery_ledger.py) 负责独占 SQLite 意图/回执事实。直查按请求作用域选择[激奏历史库](ournotes_bot/sources/arena_store.py)。[arena_sampling.py](ournotes_bot/application/arena_sampling.py) 由 `runtime_tasks.py` 按独立开关读取四服当季各队公开榜页。总览四页每轮读取，另六页分三轮覆盖。[激奏历史与采样](../docs/CUTOFF_HISTORY.md#激奏榜线采样)默认关闭。详见 [后端协议与阶段边界](../docs/KOISHI_BACKEND_V1.md)。


- [application/notice_deadline.py](ournotes_bot/application/notice_deadline.py)：定位被引用的任务或紧接同一位群友的任务提醒，仅从对应公告小节的期间与时区提取截止时间。`chat_agent.py` 负责查证、缺项反馈和来源时效。

- [application/chat_agent.py](ournotes_bot/application/chat_agent.py) 为点名和主动聊天解析直接查询，保留相邻群聊与已送达问答。主动接话由 [chat_proactive_runtime.py](ournotes_bot/application/chat_proactive_runtime.py) 执行准入、预算检查和发言决策，确认参与后再走相同的乐曲分析、活动时间和公开导航。混合问题的 `song_analysis` 工具只接受已确认歌曲。[chat_tasks.py](ournotes_bot/application/chat_tasks.py) 在送达后保留个人追问条件和短时群内公开比较范围，数值每轮重查。见[群聊里的乐曲分析](../docs/QUERY_CHAT_PACKAGE2A.md#群聊里的乐曲分析)。

- [application/chat_topics.py](ournotes_bot/application/chat_topics.py) 识别独立子问题、角色资料、公开场次、首播调档、群内指代和防剧透等约束，调用 [site_guide.py](ournotes_bot/application/site_guide.py) 按区服和用途提供本地菜单概览、相关页面与操作指引。两者均无读写副作用。取证、额度、来源有效期与送达由 [chat_agent.py](ournotes_bot/application/chat_agent.py) 处理。

## Dependencies

`main → Query/Data/QQ`；其他域可依赖 config/ai_client/i18n 叶子，但不导入 main。
因此域级缩略图可能画出双向箭头，不能误判为模块循环，也不能把整个 Application 包作为下层服务依赖。
共享工具不反向引用业务域。

## State / Side Effects


菜单发布会更新 QQ 端的命令配置。[启动分流](ournotes_bot/main.py)
旧 Python 机器人在 [qq.py](ournotes_bot/platforms/qq/qq.py) 组装，Koishi 后端从 [backend_bootstrap.py](ournotes_bot/application/backend_bootstrap.py) 启动。

## Failure / Degradation Boundaries

[各入口的启动失败和退出码](../tests/test_menu.py)。配置缺 AI 不等于本地查询不可用。客户端只检查传输/JSON，业务 schema/实体验证在 Query，发布摘要验证见 [更新通知机制](../docs/更新通知机制.md#触发条件与处理流程)。

## 当前实现与边界

五个文件均保留包根；业务门面按各自业务域导航。config 的 CONFIG_ROOT/SOURCE_ROOT 与 update_notice 的 RELEASE_SOURCE 原位保留。CLI 名称和 main 入口不变；新增的非空 application 包仅负责歌曲／谱面回复准备，不扩展通用容器。

向上阅读：[仓库 L1](../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

- M4 运行叶子：`application/runtime_tasks.py` 管理后台任务，`data_owner.py` 在写入前锁定业务目录，`notice_reports.py` 复用原报告/账本，`notice_gateway.py` 实现群版本与主动领取/意图/ACK。旧 QQ 通知模块保留运输适配，后台不导入 botpy。
- Console 管理读取：`application/admin.py` 投影既有账本事实；`diagnostics.py` 独立、有界、可降级地观察元数据和单调耗时，不授予发送许可。运行与组合构建共用 `backend_sources.py` 摘要清单。接口、隐私及缺失口径见 [Console 契约](../docs/koishi/CONSOLE_V1.md)。
- `application/persona.py` 保存共用语气、主观偏好、整句快路径和一般聊天提示；`model_runtime.py` 编排 U2 语义聊天、局部澄清与具体资料缺口，仍拥有权限、额度与证据检查。聊天追问只继承 ACK 后的同话题最近 6 条历史，绝对期限不续期；来源与边界见 [Taki 性格说明](../docs/TAKI_PERSONALITY.md)。

## Haneoka 单档案接口（离线）

[HaneokaLink](ournotes_bot/application/haneoka_link.py) 只供进程内联调。线上没有注册对应的 QQ 命令、HTTP 路由或数据源。普通查询保持免登录。服务重建后，配对、关联和待撤销记录都会消失。

[Haneoka 开放平台](https://docs.haneoka.org/guides/team-data/)的 `games:read` 可以读取游戏账号列表。这里约定由用户设备选好一份档案，Taki 只接收该份摘要。下表是 Taki 自己的接口。现有开放平台是否能为机器人单独授权和撤销一份档案，仍需对接确认。

在同一个事件循环中，用预先配置的本人私聊 `Request.context_id` 和可信的 `SummarySource` 创建实例。不要拿首条消息自动认领。网关负责验明身份、去重并识别明确的用户操作。服务只核对已解析的请求身份和上下文，不解释消息正文。配对编号通过可信适配器传递，不要求用户在聊天中粘贴口令、令牌或存档。

| 调用 | 约定 |
| --- | --- |
| `begin(request, mode)` | 本人在私聊明确选择 `Mode.ONCE` 或 `Mode.REMEMBER`，生成 5 分钟有效的配对请求。已有请求或绑定时先解除。 |
| `select(pairing_id, grant)` | 仅可信设备适配器可调用。用户在设备上确认档案、用途和期限。适配器为本次授权与选中档案分别生成随机 UUID，传入区服、原模式及到期毫秒时间戳。只接受一次选择。 |
| `await confirm(request, pairing_id)` | 从原私聊用另一条请求确认。来源须核对配对、授权、档案、区服、模式和期限。单次授权最晚随配对到期，长期授权确认后按自己的期限失效。 |
| `await status(request)` | 仅本人可查。返回空闲、待选择、待确认、单次可用、已绑定或撤销待确认。来源不可用时报告 `source_unavailable`。 |
| `await query(request, deliver)` | 读取前和交给私聊回调前分别核对授权。单次模式消耗一次尝试，包括取消、失败和送达未知。回调只接收 `Summary`，不得排入普通回复、历史、日志、共享缓存或模型上下文。 |
| `await unlink(request)` | 先停用本地关联，正在读取的结果也作废。来源未确认时返回 `State.REVOKING`。再次调用只重试撤销。 |

来源的 `active` 须核对完整授权，配对期还须核对配对编号。撤销、档案消失或身份变化时返回 `False`。不能确定时抛出 `OSError` 或 `TimeoutError`。`revoke` 按授权编号幂等执行。编号本身没有读取权限，不得用 QQ 标识、站点 UID 或游戏 UID 代替随机代号。

`read` 每次只交回一个字典。必填的 `grant_id`、`game_ref` 和 `region` 必须与授权相符。可选的 `level`、`rating`、`updated_at_ms` 缺失或为空时显示“未同步”。时间按该档案区服显示。额外字段和账号列表都会被拒绝。同服多档不能按顺序或主服猜选。

[离线用例](../tests/test_platform_boundary.py)使用虚构身份和模拟来源。在仓库根目录设置 `PYTHONPATH=src`，运行 `python -B -m unittest discover -s tests -p test_platform_boundary.py -k PrivateHaneokaBoundaryTests`。真实设备授权、私聊收发隔离、跨重启撤销和持久化都未接入。

### 群聊确认

[HaneokaGroupLink](ournotes_bot/application/haneoka_group_link.py) 只记录一项关联。预先指定允许的 `Request.context_id`，它同时限定实例、应用、平台、群聊类型、群和发送者。每个允许的身份单独建实例，网关先验明身份、检查使用范围并去重。普通查询、私聊读取和群聊关联各自独立。

1. 原群里的 `@Taki /关联` 由 `begin(request)` 生成有效期 5 分钟的公开请求号。只把 `GroupInvitation` 的请求标识、公开请求号和到期时间交给[发送器](../koishi/README.md#群聊关联按钮)。不得把 QQ 身份或内部配对编号放在链接里。
2. 站内适配器用 `resolve(reference)` 查配对，打开页面不会占用名额。登录者在站内核对自己发起的请求、选定一份档案并明确同意用途和期限。站点用独立的随机 UUID 代表这次选择，通过 `offer(pairing_id, GroupApproval)` 传入该编号和期限。每份授权各有一个公开回执号，同一次授权重复提交返回原回执。每笔请求最多暂存 16 份候选。
3. 本人用另一条原群消息发送站内显示的 `@Taki /确认关联 H…`。只使用自己页面的回执，不转发他人的确认指令。`await confirm(request)` 核对原身份和回执，再由 `ApprovalSource.active` 核对本次配对、站内身份、选择和期限。仅明确有效时保留该项关联，其余回执一起失效。群友复制回执、本人换群、过期、站点离线或站内撤回都不能完成关联。群里统一提示回站内查看结果。
4. 仅由已核验站内身份的适配器按本人的授权编号调用 `status` 查询本地状态，或在站内取消、解绑后调用 `withdrawn` 通知 Taki。确认后按授权期限到期。请求号和回执号均可公开，单独持有它们没有读取、分享或管理权限。

以上站内交互是接口约定。站点仍需实现登录确认、单档案选择、撤销通知和独立过期处理。群聊接口不接收档案内容、游戏账号、区服或站点凭证，也不能通过原来的私聊接口读档。服务重建后内存状态丢失。离线验证可运行 `python -B -m unittest discover -s tests -p test_platform_boundary.py -k GroupHaneokaBoundaryTests`。

## 管理任务

Backend 的 operations.py 拥有独立有界运维任务库与单执行器；与发送/通知账本隔离。Admin 提供脱敏导出。Console RPC 与网关管理审计契约见 [运维控制台](../docs/koishi/OPERATIONS.md)。
`operations_sources.py` 管理快照绑定的资料／素材任务；`operations_runtime.py` 提供固定的任务恢复、活动、采样和连接检查。`runtime_tasks.py` 统一手动／定时资源锁与进程内观测，不提供系统进程控制。

U3 站内回答只陈述当前字段和匹配方式；来源由程序统一追加，移除模型独立来源段。明确以“告诉我／给我歌名”等请求结尾且已读到歌曲详情时直接输出名称字段，不再追加生成；多个候选或关联完整性未知时标为部分完成，不宣称完整列表。明确读取任意网址的请求直接说明可查目录／公告范围，不发起模型或外部读取。

公告证据的单调时钟截止时间随 PreparedReply 传递，分块／图片回退不得延长；发送许可与 ACK 主题快照共同校验，过期 ACK 仍记账但不恢复上下文。关联详情单独暴露来源完整性和返回截断，未知／部分关联不能等同确认空列表。


知识管理由 [application/library_admin.py](ournotes_bot/application/library_admin.py) 提供分页来源元数据、整库差异预览及一次性版本保护的发布计划，调用既有宿主 owner。`knowledge_service.import_confirmed(expected=...)` 核对预览时的内容／批准版本；`withdraw_document` 先持久化禁止使用下限再写原撤回清单。`story_service.import_value/withdraw(expected=...)` 在原发布锁内比较来源与撤回版本。管理接口不生成审核材料，不批准人格；协议与限制见 [Console 契约](../docs/koishi/CONSOLE_V1.md#知识资料管理)。本地剧情维护可用 [coverage](../docs/STORY_ENGINE.md#本地工具接口) 查看指定范围的来源和章节计数。

规则查询的终局 unknown 撤销整条 volatile 话题，ACK 事实先于游标/锚点提交。状态、错误与输出接纳边界见 [查询投递安全合同](../docs/QUERY_DELIVERY_SAFETY.md)。
