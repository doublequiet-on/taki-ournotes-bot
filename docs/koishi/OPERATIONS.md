# Taki 运维控制台

起点：main `124176052a7977b7ba15718687e6f3a8ea90a25a`，设计 PR #106 head `b237775c0df5cecb3205884f6f162f4f229115a0`。#106 保持草稿，运维分支叠加交付。运输协议保持 1.1，独立管理能力 `ops_v1`。

## 字段与所有权

| 内容 | 来源 | 行为与缺失 |
|---|---|---|
| 查询与交付事实 | 现有 Admin 投影、发送账本 | 只读；partial/uncertain 不变成成功 |
| 来源与同步 | 已发布 Catalog 快照、实际刷新观测 | 读取不联网；历史不反推 |
| 修复任务 | Backend operations-v1.sqlite3 | 实例绑定；7 日、200 条；重启中断、不重放 |
| 管理审计 | 网关 console-state/operations.v1.json | 30 日、1000 条；意图先落盘、结果回读 |
| 运行身份 | 网关健康、后端启动摘要、组合清单 | 不使用 current 链接替代进程身份 |
| 主机与备份 | 单独审阅安装的只读采集器 | 未安装、陈旧和缺乏恢复证据分别显示 |
| 通知 | 通知、领取、群许可的只读投影 | 不领取、不重发；旧时间未知 |

浏览器只使用 authority 5 的 Console RPC，不获得后端令牌。新增 ops/jobs/list、ops/jobs/detail、ops/jobs/start、ops/export、ops/audit；Python 对应 /v1/admin/ops/jobs、/jobs/{id}、/export[/{request_id}]。提交另需活跃网关 epoch。

提交体固定为 operation_id（32 位小写十六进制）、action 和受限 params。同 ID 不同参数冲突；同类正在执行的操作合并。一次只执行一个重型任务，队列最多 8 项，提交别名最多 2000 项。读取预算沿用 2 秒，执行不占用 Console 请求。

状态为 queued/running/succeeded/partial/failed/interrupted。列表显示最近 25 项摘要，详情包含有界结果。存储故障只禁用对应管理能力，不改业务账本或发送许可。关闭网页不取消任务。
网关审计记录逐项校验，损坏成员不使 Console／网关启动失败。结果落盘失败时保持未确认并禁用后续管理写入，不从内存中的变更结果伪报持久成功；重新启动后只读核对已经保存的意图，不重放操作。

### 资料与素材动作

通知目标读取在网关叠加当前全局和分群策略；待处理或已领取但尚未发送的目标受限时显示“策略已暂停”。原后端阶段、账本、领取及发送不确定事实保留，发送中和已确认结果不被策略覆盖。策略每次读取重新计算，不修改共享读取缓存或业务账本。

Haneoka 实例提供 catalog_sync/catalog_reload/assets_verify/assets_repair/assets_retry。请求参数为空，由服务端在受理时捕获 JP/intl 版本；原操作 ID 重试复用原快照，快照变化不会重绑或覆盖较新资料。普通同步以小型身份读取比较两个版本，完整重新获取复用既有下载与验证预算。

结果区分 upstream_unchanged/synchronized/updated_unsaved/refresh_failed_cached/no_available_data，并分别返回本次发布、持久保存、资料可用性及本次新增数量。未保存的同版本快照可以重试保存，不伪报同步成功。

素材任务范围为捕获的 Catalog 快照引用和内置游戏素材；不声称覆盖未收集的其他来源、谱面或历史版本。逐文件解码／摘要检查，最多两个下载线程，20 分钟后停止发起新文件；有效文件保留，文件原子替换。修复清除对应运行时图片和固定素材的负缓存；本地文件核验有效并复用时也清除旧失败记录，保留已加载的有效图片。失败项按同快照重试，清单保存失败单独报告，不掩盖已经修复的文件。

### 主机采集与恢复证据

单独审阅安装 deploy/ops_snapshot.py 到受信控制器目录，并安装 taki-ops-snapshot.service/timer 模板；不能从应用自动安装。该 timer 与自动更新 timer 独立，不恢复自动更新。oneshot 不依赖、不启动或重启机器人，只执行固定 systemctl show、控制器 status 投影和有界文件统计；不读环境凭据，不联网，不调用 check/recover/resume/rollback。

输出 /run/taki-ops/host-v1.json，root:ubuntu、0640，目录 0750 不允许应用写入。30 秒采集，超过 90 秒标记陈旧，未来时间标记时钟变化。目录大小最多每 10 分钟统计，扫描限 2 秒；complete=false 的字节数只是已扫描部分。business_data 包含 assets，不可相加。磁盘门槛按 releases 和 backups 所在文件系统分别报告。

安装准备：从已通过组合哈希／兼容门禁的产物取 `controller/ops_snapshot.py` 与 `controller/service-templates/taki-ops-snapshot.*.example`，先核对受信控制器已提供配套的 `status_document` 和 `Engine(..., backend=None)`；不同版本不能盲目覆盖。模板使用现有 ubuntu 应用组，其他实例须先核对组与固定目录。本轮只交付文件，以下操作需另行批准后由运维执行：

```sh
# 在核验后的组合包 controller 目录内执行；不更新任何机器人代码或服务。
sudo install -o root -g root -m 0644 ops_snapshot.py /usr/local/lib/taki-updater/ops_snapshot.py
sudo install -o root -g root -m 0644 service-templates/taki-ops-snapshot.service.example /etc/systemd/system/taki-ops-snapshot.service
sudo install -o root -g root -m 0644 service-templates/taki-ops-snapshot.timer.example /etc/systemd/system/taki-ops-snapshot.timer
sudo systemd-analyze verify /etc/systemd/system/taki-ops-snapshot.service /etc/systemd/system/taki-ops-snapshot.timer
sudo systemctl daemon-reload
sudo systemctl enable --now taki-ops-snapshot.timer
systemctl show taki-ops-snapshot.timer -p ActiveState -p UnitFileState
stat -c '%U:%G %a %n' /run/taki-ops /run/taki-ops/host-v1.json
```

验收需检查采集时间持续更新、应用不可写、未含凭据，且 `taki-updater.timer` 仍暂停；网页只读该文件。撤除时仅停用 `taki-ops-snapshot.timer`，不启动更新器、不删除应用设置或业务库。真实主机采集、systemd 启用及恢复演练均不由离线测试替代。

控制器记录、进程 cwd 线索和网关/后端启动身份分开显示。cwd 不等于模块摘要；控制器目标只代表最近观察，非实时 main。仅在采集代次和 PID 对得上时比较运行版本。

现有备份清单只能证明相应归档存在，不能证明摘要或恢复成功。可读取独立批准流程产生、root 所有的 /var/lib/taki-updater/ops-recovery-proof.v1.json：schema=1，objects 以 code_environment/business_data/console_settings/trusted_configuration/isolated_restore/offsite_copy 为键，每项包含 artifact_sha256、verified_at，可选 restore_verified。页面标注为外部受信记录，不声称本采集器执行了核验，也不据此推断归档当前存在。

### 通知只读投影

既有 notices 列表保留插入窗口分页，额外返回最多当前 limit 个已观察目标和候选总数。单群通过 ops/notice-target（Python /v1/admin/ops/notice-targets/{group_id}）读取，合并当前已发布通知目标、许可、领取及账本状态。读取不执行 claims、pending 或报告生成；策略限制仍由网关有效规则解释。

新增时间放在独立 operations 库的 notice_observations 表，仅记录 claimed/sending/ack 等实际处理时的服务器观测。通知路径只入有界队列（256），独立任务每批最多 32 条落盘；写入失败与丢弃只影响观测，不改变许可或 ACK。保留 24 小时、最多 16384 条，历史、丢失和未覆盖时间保持未知，不作为客户端送达时间。

导出包含实例摘要或单条请求，不含密码、令牌、原问句、用户或平台消息标识、完整配置及日志。每份导出使用临时群代号；实例导出最多含前 25 条需要关注记录，不代表完整消息流量。

### 后台恢复、采样与可逆设置

tasks_recover 只重建配置允许且已退出／缺失的 catalog、traits 和可选 sampling 任务；存活任务保持原实例。手动资料同步与定时刷新共用 catalog 锁。进程内观测提供最近尝试、成功、连续失败及下次计划；进程重启前的时间保持缺失。

events_check 使用配置的服务器与现有来源缓存；upstream_check 只读主资料的 JP/intl 身份，不发布资料。sample_once 仅在采样已配置时开放，与周期采样共用非阻塞锁、前台让位、发现退避和时钟隔离。结果分别统计实际获取路径、历史写入返回值和新增有效观测，不把缓存命中或重复记录算成新历史。

`activity_infographic_rebuild` 是个人 Haneoka 实例的空参数操作。它与周期生成共用锁，按四服各自当前或最近已开场的活动重做图片。后台每轮完成后间隔一分钟检查，单服失败不阻止其他服生成。部分结果以 `partial` 和分服状态返回。模拟配队或主要图片暂缺时先保留可读图，约 15 分钟后再尝试补全，手动重建可提前重试。结束时间修订时，后台先写入按新时间保存的完整图，再切换当前记录。`tasks_recover` 可以恢复一图流任务。图片和已核验的 Haneoka WASM 位于 `OURNOTES_RUNTIME_DATA_DIR/activity-infographic/`。配队用本机 Node，受管组合复用其 Node，独立运行从 PATH 查找或以 `OURNOTES_INFOGRAPHIC_NODE` 指定绝对路径。首次下载使用源码固定的公开地址并核验 SHA256。下载请求失败时可复用已核验摘要的上一版本地引擎。新文件摘要不符时不执行它，后台稍后重试。

网关 ops/controls、ops/controls/start、ops/controls/restore 采用全局 epoch/revision；群操作另需群 revision。maintenance 只暂停 queriesEnabled/notificationsEnabled，不取消已接纳任务或 ACK。local 只把选中群当前有效的 model 收紧为 local，原 off/local 保持不变；原继承值也保存供恢复，不设置自动恢复倒计时。

管理结果可在独立审计中回查。操作 ID 重试复用原结果。活动恢复记录保留原字段，普通已完成审计只保留字段名、摘要和保存版本；会话使用随机标识，不保存管理员密码。记录不可写时禁止对应管理操作，业务与 ACK 不受影响。

恢复同时比较当前字段和写入后的文件身份（摘要、文件标识、时间和长度），以检测改回相同值的中间修改；后续任何保存都可能使恢复保守地报告冲突。正常进程重启后可恢复；写入配置后、结果记录前崩溃时，能核对已生效状态但缺少写后文件证据，自动恢复被阻止，原设置保留供人工核对。恢复不会覆盖冲突或自动恢复模型权限。

活动恢复记录不因 30 日审计清理而丢失；有界存储达到上限且无法清理时拒绝新管理动作。升级／代码回退不删除独立 operations 库、审计、设置或群策略；旧版忽略运维记录，保留已经收紧的设置。恢复新版后仍须核对保存证据。既有不支持群策略的旧版冻结门禁继续适用。

Astro 中的后台检查、维护和 local 均只修改本次页面内存，演示标识始终保留，不连接后端。

## 批次验收矩阵

| 批次 | 必需检查 |
|---|---|
| 0–1 | 认证、非法参数、重复提交、冲突、中断、损坏存储隔离、导出脱敏、草稿并发、正式包五页 |
| 2 | JP/intl 版本变化、无更新、旧缓存、无缓存、保存失败、坏图、部分失败、负缓存失效 |
| 3 | 采集缺失/过期、进程版本不一致、备份分层、通知未知/未决、读取无副作用 |
| 4–5 | 后台任务去重、采样退避、维护及 local 冲突恢复、跨重启、原业务回归、安装包及性能 |

每批记录适用提交、实际命令、结果及证据。离线夹具、CI、生产与真实 QQ 验收分别报告。自动更新继续暂停；网页不执行任意系统命令、回退或主机备份。新增的固定重启／代码更新只经独立受信控制器，默认未安装不可用，协议及审查范围见 [包 4](../QUERY_CHAT_PACKAGE4.md)。


## 独立运行维护页与完整业务恢复证据

运行维护页集中原有维护、受信更新／重启入口和管理记录，分别显示后端进程目录版本、网关运行版本、控制器记录和观察目标。目录版本不能替代模块摘要核验。

受信采集器 `deploy/ops_snapshot.py` 只读 `/var/lib/taki-ops/backup-latest.json`、`restore-latest.json` 的完整业务备份 v2 回执；核对格式、备份 ID、运行 SHA、数据库数量、检查时间与恢复成功字段。匹配清单时仅投影已知的十类数据库名称和是否列入，不传输配置内容、任意路径或凭据。清单表示归档包含项；摘要与恢复验证来自独立程序的回执，采集器不再次执行备份或恢复。

主机 DTO 增加 `business_recovery`，原 `backup_coverage` 兼容保留。旧采集器不提供字段时显示未采集；备份超过 36 小时、恢复记录超过 9 天、回执不匹配或主机快照过期均分别呈现。新增两个备份／恢复 timer 的只读状态。采集器仍需按既有流程独立安装，发布前端不会更新 root 所有的脚本或启用任何服务。


## 模型与预算统一管理

主备模型、自由填写的模型 ID、分服务商推理强度、个人／群加权额度和每日美元预算统一放在“模型与费用”；“设置”只管理查询、通知和群范围。DeepSeek 关闭思考仅显示一个选项；OpenAI Responses 保留独立档位，Chat Completions 不发送不支持的推理参数。保存配置本身不发起付费调用，模型支持性仍以明确确认的探测或实际调用为准。

每日主模型美元预算通过 `taki/model/budget/save` → `/v1/admin/model/budget` 保存，需管理员会话、有效网关 epoch、后台 epoch／预算 revision 及唯一操作 ID。金额为非负美元字符串、最多六位小数；0 表示普通账号走备用模型。预算随成功审计保存在 `model-admin-v1.sqlite3`；后台重启恢复该值，首次未保存时沿用环境默认值。保存不会重置用量，也不会取消服务器个人豁免。旧版忽略此表并恢复按其环境预算运行，回退须核对实际生效上限。

主备配置若共用组可写目录（例如0775），均会被安全写入门禁拒绝。只读服务挂载也会阻止原子替换。发布时将可写模型配置安置在实例已有可写数据目录下的专用私有子目录（owner为后端服务用户、0700，文件0600），保留原文件的保护副本，并更新主／备配置路径；不要将整个凭据目录开放给应用写入或放宽配置安全校验。新设置投影返回 editable/write_reason，前端明确区分配置内容有效与可以安全写入。


### 模型调参与批准绑定

保存推理强度、输入／输出预算、个人／群额度与频率时，仅在服务商、模型 ID、接口、密钥、计价合同和能力读取参数均不变的情况下，将当前有效的能力证据与群服务绑定更新到新配置版本。批准的群、服务身份、证据、费用、调用上限和开关原样保留；已关闭的联网搜索保留可恢复批准，保存本身不调用模型。更换模型身份或计价合同仍须重新验收，过期或不匹配的旧批准不自动恢复。

模型保存成功后若批准更新被磁盘或文件冲突中断，返回 `model_approval_rebind_unconfirmed`，审计保留失败记录，页面提示模型已保存而部分批准未确认；未匹配的新版本继续停用相关能力。保存后刷新主动参与限额；已有未保存限额保留草稿并提示冲突，干净表单载入新绑定。

保存类操作重放同一操作 ID 时，仅已成功审计的操作返回当前设置；失败、未知和中断记录继续返回原错误或未确认状态，避免将未完成保存显示为成功。付费探测仍沿用既有只读回执，不重复调用。
