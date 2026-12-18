# Linux 离线发布与更新

本协议面向 Ubuntu 24.04、x86_64、CPython 3.12。仓库包含控制器源码供审核；合并应用代码不会自动替换 `/usr/local/lib/taki-updater` 中的受信控制器。服务器运行版本、控制器安装和四服采样验收须单独确认。

独立产品/空机首装的纯计划与恢复检查见 [任务10恢复接口](INSTANCE_RECOVERY.md)。现有 `check` 会执行更新，`recover` 可能启动服务；计划预检须使用独立入口。新入口不开放自动激活，不替代本协议既有事务、备份、迁移与单向格式保护。

## 发布包

`linux-cp312.lock` 固定直接、传递依赖及构建／安装工具版本和 wheel SHA256。`pyproject.toml` 保留跨平台支持范围；生产 Linux 安装必须使用锁文件。更新依赖时有意重新解析并审查锁的差异，不能在定时更新时解析浮动版本。

Checks 的 `offline-linux-bundle` 在 Ubuntu 24.04 / Python 3.12 从完整提交导出源码归档，在临时目录解包，使用归档内的依赖锁下载 wheel 并构建应用 wheel。构建不读取工作目录内的未跟踪源码或遗留构建产物。包内只有源码归档、完整安装锁、wheelhouse 和逐文件 SHA256 清单，不包含运行配置、私有审批策略或 `local-ops`。应用 wheel 与源码都来自该提交。

CI 设置 `TAKI_BUILD_STRIPJPEG=1`，使用 `libjpeg-turbo8-dev` 和 `liblz4-dev` 从[随仓源码](../native/stripjpeg.c)编译 `_taki_stripjpeg`。扩展包含在应用 wheel 的摘要内，离线安装检查会导入它并运行各档 JPEG 对照。普通安装不设置这个构建变量，继续生成纯 Python 包。

后端默认不开启[分条编码](../docs/IMAGE_OUTPUT.md)。宿主的 `libjpeg.so.8` 和 `liblz4.so.1` 独立于 Python 锁文件。启用前在已安装的环境运行 `python -I -c "from ournotes_bot.rendering.strip_sheet import _codec; raise SystemExit(_codec() is None)"`。退出码 0 表示扩展可用，且两种采样模式的样图与 Pillow 字节一致。后端首次处理符合条件的图片时也会做这项检查，失败则继续使用 Pillow。

按部署流程给后端设置 `OURNOTES_HTML_STRIPS=1` 并重启后端即可启用。撤去该变量并重启后端即可回退，无需重建浏览器镜像或迁移数据。

`check_offline_release.py` 在 `unshare --net` 环境中创建全新 venv，执行 `pip install --no-index --find-links ... --require-hashes --no-deps`、`pip check`、安装后资源检查及源码全量回归。Windows 本地通过不能替代这个 Linux 检查。

只有 main 的 push，且两种 Python 回归、架构、离线包、Koishi probe 与组合验证全部成功，才发布预发行资产：

- 标签：`linux-<40位提交号>`，直接指向该提交。
- 文件：`taki-linux-x86_64-cp312.zip`、`taki-koishi-linux-x64.zip`、`taki-knowledge-linux-x86_64-cp312.zip`。三者绑定同一提交；组合还绑定 Python 归档摘要。
- 重跑只接受相同标签及相同资产摘要，不覆盖已发布内容；这不是对 GitHub 仓库管理员的不可变性保证。
- PR 生成有保留期限的 CI artifact。向普通分支推送由 PR 触发检查，main 推送另外执行该提交的发布检查。

服务器校验 main 的精确 Checks、标签指向、GitHub 资产摘要、包内提交号／平台／逐文件摘要。下载首次成功后缓存；首次取得的摘要也会保留，用于拒绝同一提交的资产被替换。缓存损坏会拒绝更新，不以删除锁定摘要绕过检查。最多保留三个已验证归档；回退版本和环境由原有独立保留策略保护。

当精确 SHA 的 Actions 筛选列表为空，控制器从 Checks 最近十次运行查找候选。只有该提交恰有一套 GitHub Actions 检查、对应本仓 main 的 Checks 推送，才用运行详情中的当前尝试核对必需任务。任务核对后再次检查该套件和当前尝试。找不到候选、存在多个套件或核对期间发生重跑，就等待下一轮。

## 生产准备复用 CI 的断网回归

断网全量测试成功后，CI 用 Python 包和知识依赖包的 SHA256 生成 Actions artifact 名称。组合构建和发布任务从同一运行下载该 artifact。受信更新器核对精确提交的成功发布任务，并按实际校验过的两个下载包摘要查询同一运行的 artifact。仅在名称、运行、提交和有效期都吻合时复用全量回归，候选清单的 `offline_validation` 记录来源和运行编号。基础包单独安装，或者证据缺失、过期、查询失败、摘要不匹配时，服务器执行全量回归。

生产机仍执行断网安装、依赖和资源检查、包构建、兼容性和素材检查、Koishi probe、备份与双进程健康验收。提速需要单独审核并安装受信 `linux_backend.py`。应用发布仍通过既有事务切换和回退。

## 候选封存与切换

更新器在旧版在线时完成新候选的 Python 源码、虚拟环境及 Koishi 组合的内容校验。满足封存条件时，它在同一事务中暂存校验结果与文件身份。停止两个进程并完成共享数据备份后，激活入口复核封存树的 inode、权限、大小和时间戳。切换中其余检查复用这次内容校验，并继续检查候选根、清单、实际进程、QQ 握手及 20 秒健康窗口。候选身份或内容变动时按事务回退。旧版、非封存布局、控制器重启后的恢复和手动回退仍使用完整校验。

## 发布就绪唤醒与连续更新

可选的 `taki-release-ready.timer` 每两分钟观察一次 main 上已通过的 Checks。观察到不同提交时，先核对它仍是 main，且精确运行中的发布任务已通过，再唤醒既有 `taki-updater.service`。运行态回执对同一提交去重，原更新定时器仍处理退避、网络不可用和观察器未唤醒的情况。观察器不接入公网回调。

候选通过兼容检查、旧进程尚在运行时，更新器会再次核对 main。如果更晚的版本已成功发布，旧候选记录为被替代，更新器保存已清除事务的状态并执行既有保留清理，下一次检查准备新版。更晚版本的 CI 尚未结束、发布未确认、已被阻止或处于退避时，继续当前候选。迁移和手动回退仍遵守各自固定目标。

安装观察器前须单独审核受信控制器与两个 systemd 单元。观察器的网络访问需与现有更新器一致。开启观察器仍使用现行版本清理，独立保留任务需另行验收。

## 已审核知识依赖附加包

受信配置可显式选择 `"knowledge_bundle": {"mode":"release"}`，按候选提交获取正式 Release 的附加包。CI 按现有 `linux-knowledge-cp312.lock` 下载和打包，在断网环境安装、导入并运行回归；控制器再次核对可选依赖声明、基础锁兼容及逐 wheel 摘要。每次安装记录解析后的提交和摘要，不改写配置。旧的 `{commit,sha256}` 人工固定模式继续支持。

百科语义检索使用绑定应用完整提交号的独立离线附加包，基础发布包和默认安装行为保持原协议。`deploy/linux-knowledge-cp312.lock` 固定 Linux CPython 3.12 的24项直接及传递依赖和wheel哈希。准备匹配wheel后运行：

```text
python -B scripts/build_knowledge_bundle.py --commit <应用完整SHA> --wheelhouse <已有Linux wheels目录> --output <附加包.zip>
```

工具不联网、不安装；拒绝缺失/重复wheel、浮动版本和替代下载源。包内只有精确安装锁、wheel和清单，不含百科正文、批准状态或API配置。不能在安装时重新解析传递依赖替换已审核锁。

人工固定模式的 `knowledge_bundle` 对象字段为 `commit`（40位应用提交号）及 `sha256`（附加包摘要）。审核后的ZIP预先存入root管理的 `<state_dir>/knowledge-bundles/<commit>.zip`。没有该配置时沿用基础安装；配置存在而提交不匹配、包缺失或改动时拒绝候选，不能静默跳过。

控制器检查根所有权、路径、外层摘要、平台、提交、成员清单、锁与每个wheel的对应关系；三个直接依赖还必须与候选pyproject的knowledge声明一致；与基础锁重叠的分发名必须具有相同版本和wheel摘要，不能覆盖基础环境的既定版本。随后在原断网、非root、限资源沙箱执行 `pip install --no-index --find-links ... --require-hashes --no-deps`，导入并核定版本，继续安装检查、pip check、回归验收、兼容与素材门禁，最后才冻结环境，记录附加包身份和完整环境摘要。

ONNX Runtime初始化需要CPU信息。启用附加包的沙箱把宿主 `/proc` 替换为空的只读tmpfs，仅挂载控制器保存在root私有目录中的只读 `/proc/cpuinfo` 快照，不暴露宿主PID、environ、fd、maps或mountinfo。凭证隐藏、PrivateNetwork、User和资源限制保持原设置。未配置附加包时继续完整隐藏/proc。真实导入和进程信息不可见性需一起验收。

安装失败不生成prepared=true记录，旧版尚未停止；封存后依赖缺失或篡改仍由原environment_digest拒绝。回退读取原环境记录，不依赖当前附加包配置；不在正式venv上补装或重写摘要。本入口属于受信控制器变更，须单独审核安装；合并代码不代表线上已接入。后续提交仍需对应附加包；Release 模式自动解析该提交的已发布包，人工模式需更新固定配置，两者都不自动降级到基础环境。

## Koishi 自动暂存

受信配置 `"koishi_auto_stage": true` 启用配对包自动暂存，默认关闭。控制器只读取正式 Release 数据，不执行或安装归档中的控制器源码。固定标签、CI、首次摘要锁定、完整清单、文件类型、路径和展开大小检查通过后，暂存为 root 所有且应用不可写的完整目录，再原子发布到 `/opt/taki-combinations/<SHA>`。已有组合只校验，不覆盖。所有归档下载都在可恢复的 downloading 阶段完成，尚未停止旧实例；不完整暂存不会成为可启动组合。

启用前须单独审阅并安装 `linux_backend.py`、`offline_bundle.py` 与 `koishi_control.py`，备份控制器和配置、持有更新锁，并保留原 `linux_updater.py`、launcher 和兼容策略。合并源码不会更新受信控制器。缺少发布包时等待后续检查；摘要变化、组合错配和未审核的共享数据变化仍拒绝更新。自动暂存不自动批准兼容性指纹。

部署验收应核对：三个 Release 资产绑定同一 SHA、自动下载/暂存成功、候选断网安装与 probe、停止后的备份、双进程健康及稳定窗口，最后启用 `taki-updater.timer` 并确认下一次检查。只开启 timer 不等于完成这条链路。停用自动更新只需停止/禁用 timer；控制器回退需同时恢复旧配置，业务数据不随代码回退。

## 配对版本回收

`release_retention.py` 为 Python release、Koishi 展开目录及其清单生成统一回收计划。`python3 linux_backend.py cleanup-plan` 只读取状态、清单和 `/proc` 的 cwd/exe 引用，不停服务、不创建后端目录、不执行清理。输出每个版本的保护原因、拟删除路径和预计字节；这是一份观察，不能拿旧清单直接删除。

自动清理由既有更新事务在 `update.lock` 内调用：默认保留最近三个完整配对版本；Python 已准备但 Koishi 尚未发布的 stage 不占这个名额，另保护 current、previous、baseline、未完成事务的所有版本、`retention_pins` 配置中的完整 SHA 及活进程引用。进程引用不可确认时不回收版本。删除前重新计算计划，并在 `state_dir/cleanup-intents` 保存归属及目录身份；中途中断后只继续同一目录，不接管被替换的目录或意图生成后新增的路径/归属记录。清理失败沿用 `cleanup_failed` 记录，不回退健康版本。

新暂存的组合在 `state_dir/combinations` 留有 root 管理的所有权记录，覆盖展开前、rename 后及中断恢复。旧组合只有与受管 Python 清单配对、完整内容校验通过时才参与回收；没有证明的孤立组合或旧临时 stage 只报告。下载 ZIP 仍沿用其独立缓存策略，清理不改素材账本、业务数据或备份恢复语义。

本变更必须独立审阅并安装 `linux_backend.py`、`koishi_control.py`、`release_retention.py`；应用发布不会替换这些控制器文件。安装前备份控制器与配置，先审阅 dry-run，再在更新锁内启用。`retention_pins` 默认空列表，仅接受完整小写 SHA。解除固定保留是单独的运维决定。

### 素材账本两阶段门禁

素材 schema 2 启用前，将 `koishi/src/materials.ts` 及其实际拆分出的状态模块加入受信 `compatibility_paths` 和策略的同名路径集合。阶段 A 只批准旧版和双读兼容版的旧 `schema_contract`；A 读到 schema 2 后也必须保留所有未知事实并继续写 2。确认 A 的实际 current、双进程版本和空事务后，以实际编译 A/B 的读写回退证据更新受信策略，将 A/B 批准为新契约，旧版仍为旧契约。现有前后版本契约比较会在停服前拒绝旧版跳过 A 直达 B，不能仅靠两次发布间隔保证顺序。不得删除未知素材或放宽指纹审核来解除门禁。

## R7–R9 收尾发布前置条件

当前阶段为兼容 A；最低素材格式仍为 1。最终 A 通过普通合并整合性能切片、最新 main 与 #134，#136 只负责后续最低格式升为 2。代码、离线检查、控制器安装、生产 A、生产 B 分别记录结果；[性能入口](../docs/PERFORMANCE_FOUNDATION.md)保存原始测量的索引和解释。

自动更新保持启用。合并前先用完整受信路径集合检查现行旧版到最终候选确实返回 `compatibility_review_required`；只读指纹检查不调用会进入更新流程的 `check`。2026-10-28 读取的现行集合有 17 项，包含旧目录兼容项，尚无素材模块和用量账本模块；本次拟保留这 17 项并补入 `koishi/src/materials.ts`、`src/ournotes_bot/application/usage_ledger.py`，防止后续格式/索引变化绕过审核。配置与策略的路径集合须相同，重新计算各保留版本的完整指纹；局部演练策略不可覆盖生产策略。批准候选策略后，main 合并可能自动上线，因此合并授权必须同时覆盖这次自动部署。源码合并不能代替受信控制器安装审批。

2026-10-28 的只读准备记录（执行前重新测量）显示两类业务备份共 2,667,797,651 字节，已批总额 2,684,354,560 字节，仅余 16,556,909 字节；最近一份完整快照 251,048,996 字节。保留现有备份，建议将外层 `backup_budget_bytes` 和完整备份策略总预算同步批准为 5 GiB（5,368,709,120 字节）：现有占用加四份最多 512 MiB 的前置/后置 A/B 快照，再留一份 512 MiB 余量并向整 GiB 取整。单份 512 MiB、最小剩余空间 4 GiB 均不变。这是待审扩容方案，不表示已经修改；先保存旧配置、逐字段核对差异，再经授权执行新备份及独立恢复。

R7 用量索引改变 `data/delivery/usage-v1.sqlite3` 的精确结构摘要，`user_version` 仍为 0。隔离库按当前旧版结构重建并填入 52 条合成记录后，新增五个索引，旧版仍能读取全部记录和金额，备份副本完整性检查通过。该样本文件从 49,152 增至 69,632 字节，不作为生产容量预测。结构摘要变更为：

```text
旧：2565d654c5c8ac1dd8be10cc1003952194e14689d5be1ce0e50a30ed56253262
新：0cd1dda0104ea7b5c6a83df64b1c415e389e38c7deb74a918e0f85704caa8c34
```

保存旧策略与旧快照，前置备份仍按旧结构核验；新进程创建索引后，核对实际新结构，再授权只更新该库的备份契约，其他七个库保持原审批。执行后置备份和隔离恢复，分别保留旧、新策略对应的恢复命令。代码回退不会移除索引，也不回退额度或发送事实；不能为了通过旧策略而删除新索引。合成库演练不等于生产全量恢复已验收。

#134 安装包包括 `linux_backend.py`、`koishi_control.py` 和新增 `release_retention.py`；安装时保存原文件、配置、属主/权限与 SHA-256，并确认无活动事务。先从受审候选只读生成 `cleanup-plan`，核对 current、previous、baseline、活进程、事务及固定保留组合都受保护。验收不要求删除任何生产目录。授权安装后按现有更新锁和同文件系统暂存流程替换整组文件、验证导入，再回读摘要；短暂协调定时器只限已批准的安装窗口，完成后恢复此前启用状态。

上线 A 前完成该 main SHA 的三份正式产物、配对摘要、完整原生门禁、新备份和隔离恢复。A 实际双进程版本、健康、空事务和正常维护周期通过后，固定保留该组合，再将实际最终 A 正常合入 #136。复核 B 的应用净差异只有最低素材格式 1→2；重做编译 A/B 回退、完整指纹和配对产物验证，经授权将 A/B 批准为新契约后发布 B。B 写入格式 2 后，正常代码回退下限为已验证 A，保留未知素材、额度和交付账本，不强降格式。

## 失败与重试

main／CI 元数据的 HTTP 响应读取中断（含 IncompleteRead）由适配器归类为 `github_unavailable`，下次定时检查可重新读取 CI，不把网络中断记成该提交永久失败。真正 CI 失败、提交不匹配及兼容拒绝仍阻止更新；旧失败记录不因此自动解封。该适配器属于独立控制器，合并源码仍需单独安装受审文件。

下载先使用 Release 主线路，遇到连接故障、超时或 HTTP 408/500/502/503/504 时切换同一资产的 GitHub 官方 API；不使用第三方镜像、凭据或不同版本的安装包。官方 API 请求使用 `Accept: application/octet-stream`，接受直接二进制响应和官方 CDN 跳转。日志和更新状态不保存 CDN 签名。

每轮最多三个临时故障、总下载预算 180 秒、单次连接／读取超时最多 15 秒，故障间隔 2、4 秒；HTTP 429 或明确的 API 配额耗尽交给定时器退避。收到的数据保存为提交专属 `.part`，下轮按已收到的字节继续请求，不因断线或进程中断清空。服务端若不支持 Range，下轮可能重新下载完整文件。Range 起点、终点、总长及资产长度必须一致；最终整个包仍须通过已锁定的 SHA256 和归档清单校验，未验证的分段不能安装。普通权限错误、无效 Range、体积／摘要不符和归档结构错误直接拒绝，不用备用线路绕过。

事务会在下载开始前持久标记 `preparation_step=downloading`，在解包／离线安装前先改为 `offline_preparation`。只有仍处于下载阶段的中断能恢复为网络退避，旧进程和代码指针须仍匹配；安装／测试／兼容／备份期间的中断继续阻止目标版本。旧事务没有该标记时沿用保守恢复，不据猜测解封。

准备阶段仅 `bundle_network_unavailable`、`bundle_not_published`、`github_unavailable` 按 300、900、1800 秒退避，之后保持最多每 1800 秒一轮，由原定时器触发；这三类暂时故障不再在第三轮后永久阻止提交。v1 状态中的重试计数最多显示 3。其他准备阶段 Deferred 仍有三轮上限，安装／测试／兼容／启动失败仍阻止提交。已存在的失败记录（包括旧控制器的 `bundle_retry_exhausted`）不会被自动删除；必要时仅对已经查明的具体提交显式 `resume --retry-commit`。版本解析或 CI 尚未完成仍按原定时器等待，不执行候选代码。

网络下载和验证均在停止旧进程之前。候选安装与测试保持无网络、无真实凭据、独立数据目录、资源限制和非 root 用户。共享数据前向／回退兼容审批、停服前备份、进程健康检查与事务回退继续生效。代码回退不还原共享游戏缓存、额度或历史数据库。

备份大小预算分别约束本次代码／环境归档和停服后的共享数据归档，缺省每个文件最多2 GiB。受信控制器JSON可显式设置 `backup_file_budget_bytes`，只接受2–8 GiB（2147483648–8589934592）的整数，bool、字符串、浮点、null和越界值拒绝。历史归档不计入本次文件预算。备份前至少保留4 GiB可用空间，写入期间/结束后至少保留2 GiB。候选准备目录按整目录2 GiB计算。

`backup_keep_sets` 缺省保留两组，仅接受整数 `1` 或 `2`。每组含代码和环境归档、停服后的共享数据归档及清单。切换期间仍要容纳新旧两组。更新器持锁清理时，先按生成时间核对最新清单的目标版本及已记录的前一版本，并检查两份 tar 的成员路径和结束标记。候选失败、清单不匹配或归档异常时保留旧组。此检查不代替恢复演练。回退代码不自动恢复共享数据。

代码归档完成、服务停止之前，只读盘点共享data树：排除任意层级.env及根data/haneoka-asset-cache，不跟随链接，以文件有效载荷、512字节头/填充与tar记录计算下界。已知超过单份预算或下界加2 GiB空闲无法满足时，在backing_up阶段拒绝，不停旧服务。长路径扩展头和盘点后增长仍可能使实际归档更大；停服后仍可能因归档超限而失败。此盘点不是一致性快照。快照失败不公布data_archive，保留原业务数据/既有归档；普通事务按既有流程恢复旧代码并健康检查，forward_only迁移仍暂停，不重开旧数据读者。

2026-11-08部署阻塞的待执行配置差异仅为 `"backup_file_budget_bytes": 3221225472`：00盘点的4758文件/2213590033字节已超过缺省2 GiB。独立合成同规模GNU tar实测2216028160字节，3 GiB通过；这不替代上线前重测生产大小和剩余空间。此增量最小受信控制器安装文件仅linux_backend.py（安装路径/usr/local/lib/taki-updater/linux_backend.py），其他控制器/launcher/兼容策略不改。由00在审查合并后统一备份旧控制器和配置、持现有更新锁安装及回读摘要，本任务不自行操作生产、不删除旧备份。

## 固定谱面素材准备

依赖安装与完整离线验证通过后，`LinuxBackend.prepare` 自动执行 `scripts/prepare_note_assets.py`，在停旧实例、切换 current 之前完成固定 atlas/config 的下载和 SHA-256 校验。大 atlas 的准备下载使用固定 Git blob 的 GitHub 官方 API 原始媒体响应，避开已复现的 raw CDN 慢链路；URL 与 blob 固定在清单中，最终仍核对原来的 SHA-256，不接受可变分支、跳转或凭据。端点语义见 [GitHub Git blobs](https://docs.github.com/en/rest/git/blobs#get-a-blob)。

持久目录是启动器实际使用的 `<base>/data/game-assets`，不放进某次 release 或发行包；现存正确文件直接复用，新哈希文件原子写入，旧哈希保留，更新、回退和普通重启均可读本地素材。无需上线时人工导入。

该独立素材步骤允许匿名网络并以 ubuntu 运行，单文件下载预算 180 秒；只把候选目录和这一个游戏素材目录挂载可写，`ProtectHome=tmpfs` 继续隐藏其他共享数据，生产配置、日志、凭据仍明确不可访问。依赖安装、测试、打包及兼容验证维持断网。素材失败按既有准备失败路径拒绝候选，旧服务不停止；不清失败记录或放宽兼容门禁。步骤结束后再次检查候选源码摘要，防止准备程序改变待运行代码。

如需人工诊断仍可使用同一工具，但正常受管部署不依赖手动导入。控制器迁移仍按下文操作，禁止应用候选自行改写受信控制器；本改动的上线包括受审控制器的安装，不能只合并应用后声称已经启用。

## 只读查看进度

新版控制器安装后，在服务器终端执行：

```bash
sudo /usr/bin/python3 -E -s -B /usr/local/lib/taki-updater/linux_backend.py status --human
```

输出中文阶段、控制器记录的运行版本、观察目标、已收到／总字节和最早重试时间（UTC，实际执行由定时器触发）。命令不触发下载、状态写入、恢复或服务操作；`status` 不加 `--human` 仍输出 JSON，额外含经过筛选的下载摘要。缓存下的 `<SHA>.download.json` 保存格式版本、提交、时间、阶段、线路名和字节数，值班人员可据此核对下载到哪一步。

这里显示控制器的状态快照，不联网判断远端最新版，也不代替实际进程路径、当前启动日志和 QQ 功能验收。旧控制器不支持这个选项；仅合并源码不能让上述命令在线上生效。

## 现有服务器的控制器迁移

新增的 `linux_backend.py`、`linux_updater.py` 是此前独立 Linux 控制器源码的受审版本；保留线上安装步骤 1800 秒、其他步骤 900 秒的运行上限。原先只针对本地私有审批快照的测试改为构造审批样例检查，私有策略没有随源码提交。

基础控制器文件为 `linux_backend.py`、`linux_updater.py`、`offline_bundle.py`；本版配对回收还必须一并审核、备份和安装 `koishi_control.py`、`release_retention.py`。不要从应用候选代码中自动自更新控制器，不替换 launcher、systemd 单元或已审核夹具；素材两阶段涉及的受信兼容策略按上文单独审阅。

迁移前先核对线上文件摘要与已检查基线，确认更新器没有活动事务、旧机器人健康、备份可读。暂停更新定时器并取得现有控制器锁，在受信目录同文件系统中暂存和校验新文件，保留旧文件及回退清单，完成整组替换和导入检查后再恢复定时器。意外中断应保持定时器停止，恢复整组旧控制器后再恢复调度。不要中止正在切换版本的事务，也不要因安装控制器直接重启机器人。

先确认新 main 的精确 CI 和 Release 均完成，再让新控制器处理该提交；缺少发布包时应等待，不回退在线 pip。旧失败提交只在明确需要时单独恢复，不能批量清空失败列表。

## 新版验收与采样交接

1. 核对 `current`、运行进程使用的代码／venv、控制器状态记录三者均指向验收提交；确认新 PID 的 QQ ready、至少 20 秒稳定及无启动错误。CI 成功不代表服务器已经更新。
2. 确认 Note 来源修复、查询和资源验证通过。保留既有限制：旧版本完整刷新重写缓存后，新版必须重新获取来源，才能把零值确认成真实零；来源未恢复时显示未知，不补造零。
3. 新版验收通过后，按用户已授权范围启用四服 300 秒采样；配置合入现有环境，不覆盖密钥，不清历史数据。以实际进程环境、SQLite 四服观测及多轮时间戳作为证据，不把配置文件存在视为已启用。
4. 更新 QQ 控制台面板属于外部操作，需核对实际面板内容及回执；机器人上线不等于面板更新，也不等于消息已经送达。

离线包用法依据 [pip 可重复安装](https://pip.pypa.io/en/stable/topics/repeatable-installs/)；资产下载与摘要依据 [GitHub Release assets API](https://docs.github.com/en/rest/releases/assets)，分段语义依据 [HTTP Range 协议](https://www.rfc-editor.org/rfc/rfc9110.html#name-range)。

## 查询素材准备

同一候选准备阶段还执行 `scripts/prepare_query_assets.py`：取同版公开 Catalog，预下载角色立绘、卡面、缩略图、封面、活动/卡池及乐队图标，从同版活动／挑战索引补齐榜线小封面和章节横幅，同时校验全部固定游戏素材。只允许 release 固定的来源 URL；图片须完整解码且符合字节/像素预算。`prepared-artwork-v1.json` 保存来源身份及每张图片的 SHA-256，全部成功后原子发布；损坏或缺失文件重新获取，失败阻止候选完成准备，旧服务继续运行。

素材仍存于 `<base>/data/game-assets` 和 `<base>/data/haneoka-asset-cache`。该步骤只额外挂载这两个目录，不开放整个共享数据目录；候选 Catalog 保存在候选 `test-data` 中，不覆盖正在运行的资料快照。更新、回退和重启沿现有 URL 哈希缓存读取已准备素材。诊断可运行 `python -B scripts/prepare_query_assets.py --cache-dir <隔离数据目录> --catalog <隔离Catalog文件>`；`--snapshot` 固定使用指定已有 Catalog 快照，仍会按其 release 身份请求活动／挑战索引并下载缺失素材；它不是断网开关。榜线绘图读取同一持久图片缓存，不受独立榜线小时缓存是否为空影响。准备耗时应与首次查询、热缓存查询耗时分别记录。

受管理的 Koishi 后端由 `koishi_launcher.py --base <base> backend` 在启动时将 `OURNOTES_RUNTIME_DATA_DIR` 固定为 `<base>/data`，覆盖旧 EnvironmentFile 遗留值，保证预热和查询读取同一目录。直接运行 backend 的隔离目录配置不受影响。安装该启动器须单独核验并备份原文件；应用包更新不会自动安装控制器。上线检查应核对实际进程环境，而不只看 systemd 示例文件。旧运行目录不删除、不合并：其中可重建的成员／谱面缓存将按原刷新规则在新目录建立；必须保留管理模板中显式的 `OURNOTES_CACHE_FILE`，以及已有的额度、历史和统计路径配置，使业务数据继续从原路径读取。若省略主缓存配置，其默认路径和由它派生的业务路径也会随运行目录改变，应先核对并显式固定已有路径，再安装启动器；不自动搬迁数据。切换前检查两个目录的业务数据归属及 `<base>/data` 的写权限，按既有流程备份并先停旧实例。


## 单向存储迁移与向前恢复

`check` 仍要求新旧代码双向读写兼容。已明确批准的不可逆升级使用受信控制器的 `migrate --target-commit <完整 SHA>`；目标必须等于当次读取的 main，且通过对应 CI、隔离制品安装、内容指纹、冻结验证器和备份检查。普通更新、网页更新按钮和定时器不能自动启用此模式。

跨合同迁移需在 root 所有的兼容政策中增加 `forward_only_migration`：`previous` 和 `candidate` 是确切提交，`from_contract` / `to_contract` 对应两个已审核指纹记录的合同，`failure_mode` 固定为 `stop_and_repair_forward`，`evidence` 指向迁移、删除、回执及批准绑定的验证记录，`authorization` 记录用户选择。每个版本的兼容记录只证明在其自身合同内读写兼容，不能把不同合同伪写成同一合同。已审核模型/群能力绑定须保留原范围，不能通过迁移扩大批准。

先独立审核、备份并安装支持此命令的 `linux_backend.py`、`linux_updater.py` 与保护失败候选的 `release_retention.py`，再执行迁移。首次迁移把控制器日志升级为 v2；旧控制器会拒读，不能降级日志版本或只回退控制器代码。此标记保留到迁移完成之后，普通 v1 部署仍沿用 v1。应用代码合并不会自动安装受信控制器。

切换前停止网关和后端，并按原流程取得停服后的业务数据快照。保留 ChatStore、Ledger、UsageLedger、管理员授权代际和独立删除日志的对应关系；不要将运行中的逐库副本当成跨库一致备份。新进程负责既定迁移，已撤回的授权和删除事实不因备份而复活。

切换失败或断电恢复时停止服务，保留事务、费用、回执、删除事实及新库；不会激活原版本。普通 `resume` 拒绝解除迁移暂停。用 `status --human` 核对后，在修复配置或准备好已审核修复提交后再次执行 `migrate --target-commit <完整 SHA>`：同一已封存候选可重新验核启动；新提交仍需 main/CI、制品及原迁移源→修复版的明确迁移批准，并额外证明与失败候选的数据合同相同。修复准备中断保持停服，重试不清空旧失败记录，也不恢复旧库。`migrate` 除 `updated`/`up_to_date` 外返回非零退出码。

首次成功后不设置旧格式的 `previous`，因此不能直接 `rollback` 到迁移前版本。后续同合同普通升级仍可建立自己的兼容回退点。备份沿用既有保留规则，不能当成随意回退账本或撤销记录的许可。修复自身再次失败时仍按停服、向前修复处理；生产可用性、真实平台回执及客户端收到须分别验收。

采集器在已有定时任务中每五分钟记录一次后端 cgroup 当前内存、峰值、high 事件及 OOM kill 计数、服务 InvocationID、可用空间、单份备份预算及最近一次归档下限估算。最近一天的最多 288 个样本保存在 `/run/taki-ops/resources-v1.json`。跨服务重启按 InvocationID 区分，无法读取的观测记为 null。新版本图片准备会对下载内容与上次清单候选逐字节比较，相同内容可共用 inode，更新仍原子替换各自的 URL 路径。

## GitHub repository transfer

Keep the repository public and retain immutable GitHub repository ID `1388384844`.
Before transferring, review and install `linux_backend.py` and `offline_bundle.py`
together using the existing controller backup and update-lock procedure. A normal
application release does not replace either trusted controller file. Confirm both
old-name and new-name fixtures pass, then verify actual repository ID, main SHA,
checks and download metadata after the transfer. The publisher accepts either
approved name only for that repository ID. Update named consumers and remotes
afterward; do not recreate the old repository path.
