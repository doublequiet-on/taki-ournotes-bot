# K1 场景资料与人格发布工程

本模块提供本地来源清单、场景原文导入、日中词法检索、相邻场景读取、版本回退、撤回和独立人工人格发布。它不获取账号、不调用模型、不下载语料，也不宣称拥有完整 BanG Dream! 剧情。剧情资料与现有 ON 机制审核库分别维护；格式校验不是事实审核。

入口为 `application/story_service.py::StoryService(root)`。Python 查询层只接收纯 `StoryBundle`，不读取文件、访问来源或平台。来源文件适配在 `sources/story_files.py`，纯记录在 `domain/story.py`。公开工具接线、配置、源码摘要和发布清单由主集成批次维护。

## 本地工具接口

- `import_bundle(path, allow_fixture=False)`：读取一个最多 32 MiB 的 UTF-8 JSON bundle，校验来源、哈希、场景顺序与双向邻接、派生来源及人格稿，再原子发布。导入只接受 draft 或 withdrawn 人格，`approved` 导入会被拒绝。
- `status()`：当前发布 revision、每份来源的覆盖状态／场景数量／撤回状态、可读场景数量及当前人工批准人格。没有当前版本时 `not_available`。
- `coverage(work=None, source_kind=None, source_id=None, chapter=None)` 按指定范围查看当前资料的来源元数据和分章场景计数。过滤值按 NFKC 和大小写归一后精确匹配。未指定章节时，保留 `missing_source` 等无场景的来源记录；指定章节时，只返回该章有场景的来源，因为来源记录本身没有章节字段。读取结果包含 `source_revision` 和 `revocation_revision`，已撤回的来源不出现在结果中。当前没有发布返回 `not_available`，当前有发布但范围无记录时返回 `ok` 和空列表。
- `search(query, filters=None, limit=6)`：最多 300 字查询；可选精确 `work/source_kind/character/source_id/chapter` 过滤，最多返回 10 个场景且候选条目的 UTF-8 投影合计不超过 12,000 字节，参与者摘要最多八名，超限标记截断。显式剧情补章另用宿主提供的 `pinned_source_id` 和 `required_participants` 在排名前约束精确来源 ID 与完整参与者。结果含 `query_rewrites`、改写后检索词、完整 revision、结果 handle、来源层级、原始 URI／定位、哈希与原文短片段。零匹配表示本次查询没有命中。
- `read(handle, before=1, after=1)`：完整保留目标场景和出处。每侧最多附带两场，加入相邻场景后各场投影合计须在 24,000 字节内。目标自身超过此值时只返回目标，仍可用相邻句柄继续读取。读取结果包含原文发言顺序、说话者、日文文本、独立可选译文、出处、版本、故事内时间、截断状态及 previous_handle／next_handle。handle 绑定发布 revision 与撤回账摘要；版本或撤回发生变化后明确 `stale`，不能猜文件或 URL。
- `withdraw(source_id, reason)`：独立持久来源撤回标记。每次检索／读取／人格读取复核，旧发布 rollback 不清除撤回。
- `valid(source_revision, revocation_revision)`：生成和交付宿主复核本次工具读到的快照；版本或撤回修订变化返回 false，来源状态损坏仍明确报错。工具可见返回不能代替发送前重验。
- `rollback(revision)`：切回本地已验证的版本指针；不复活已撤回来源或人格。
- `approve_persona(persona_id, reviewer, confirmation_ref, revision=...)`：仅供本地可信 operator 的独立人工批准动作。必须绑定当前 revision、已审核的派生依据及未撤回的非合成来源，写入单独批准指针。运行 `persona()` 不信导入文件的 approved 标签，不自动选择 draft。
- `withdraw_persona(persona_id, reason)`：独立人格撤回标记，回退也不恢复该 persona_id。需要重新发布时使用新的版本化 persona_id，重新人工批准。

显式聊天检索剧情后，若附上常规工具列表会超出本轮剩余输入预算，聊天入口会尝试只提供已有的剧情检索和读取工具。模型可以按候选句柄读正文、换词再查，或直接说明依据不足。若只能容纳读取工具，仍可选读候选或直接收束。缩小后的工具列表仍须满足原有预算和撤回检查。

所有 handle 与来源标签均是材料，不授予任意网络、文件或系统访问权限。源 URI 只作出处，不会被本模块抓取。`source_revision` 是 bundle 的 SHA-256；不是上游实时版本或事实日期。

覆盖目录供本地维护使用。场景计数包括原文摘句、官方简介、译文和分析等来源层级，按 `source_kind` 可分别查看。目录中的 `collected` 只表示哈希绑定的场景已导入，完整性需结合 `coverage_note` 和逐章审核记录判断。空范围表示当前版本在该范围内没有可见记录；它不能判定上游是否存在剧情。需要证据时用 `search` 和 `read` 回查；需要继续使用已取到的目录时通过 `valid` 复核版本。

## Bundle 合同

顶层必须精确包含：

```json
{"schema":"taki-story-bundle/1","sources":[],"scenes":[],"claims":[],"personas":[],"aliases":{}}
```

所有记录字段见对应冻结 dataclass；未知字段拒绝，JSON 重复键和非有限数拒绝。ID 以 ASCII 字母或数字开头，其后可使用 ASCII 字母、数字和 `_.:-`，最多 100 字；场景最多 10000 个、来源最多 1000 份。每个场景最多 300 条、每条正文最多 4000 字，完整场景记录的 UTF-8 投影不超过 16,000 字节；长场景在导入准备阶段按自然交流片段分块，并用相邻 ID 保持同章上下文，不随机逐句打散。这些是资源上限，不证明全系列已覆盖。

| 记录 | 必需字段与含义 |
|---|---|
| SourceDocument | source_id、work、medium、language、uri、acquisition、source_kind、version、content_sha256、coverage、published_at、acquired_at、use_scope、coverage_note。未知时间／哈希保持 null；只有 collected 来源可以包含场景。 |
| Scene | scene_id、source_id、title、chapter、locator、participants、story_time、previous_scene、next_scene、utterances。故事内时间允许未知或非日历描述；不得用发布时间替代。邻接须同来源、双向一致且无环。 |
| Utterance | order 从 1 连续递增；speaker 必须在本场参与者内；text_ja 为原文，translation 是可空的独立译文；locator 保存原始行号／时间码。 |
| DerivedClaim | claim_id、text、kind、source_scene_ids、review_status、reviewed_by、reviewed_at、confirmation_ref。kind 区分 original_fact 与 analysis；原作事实只能引用 official_original，玩家分析不能升格原作。 |
| PersonaRelease | persona_id、prompt、source_claim_ids、covers_until、review_status、reviewed_by、reviewed_at、confirmation_ref。研究稿须可追溯至场景；运行发布由独立 operator 批准记录决定。 |

`coverage` 取 `collected/missing_source/pending_validation/unavailable`，来源清单可以逐项记录缺来源或待核验而没有场景，不补造“已收录”。`source_kind` 取 `official_original/official_summary/translation/fan_analysis/synthetic_fixture`。`use_scope` 取 `public_reference/permitted_local/licensed_reuse/fixture_only`，用于记录获准使用范围，不能把公开可见自动当作原文全集再发行许可。

`content_sha256` 绑定本来源已导入的场景投影，不冒称整个上游全集哈希：对该来源 `scenes` 原始顺序，以 `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)` 序列化完整场景记录（含发言与译文），UTF-8 后 SHA-256。工具函数 `source_content_hash(scenes)` 产生同一结果。collected 必须包含至少一个场景，哈希必须一致；其他覆盖状态不进入检索。

检索先 NFKC 规范化，再按显式 `aliases` 将中文昵称／中文关键词替换为登记的日文名称／术语，输出改写轨迹；随后使用包含假名与汉字的词／二元组词法匹配，以整场为检索单位。译文只辅助命中，回答仍能回到日文原文及前后文；未引入中文向量模型或运行时下载依赖。

单次改写最多 16 项、改写后最多 1200 字，异常扩张返回 `story_query_too_complex`，不会无限展开同义词。读取／检索截断后通过句柄或更明确过滤继续，不把截断资料当全集。

## 发布与恢复

文件布局为 `releases/<revision>.json`、`current.json`、独立 `revocations.json`、独立 `persona.json` 与进程间 advisory lock。先完整校验 bundle，写入不可变哈希版本，再原子替换当前指针；失败保留旧指针。文件大小、路径名、符号链接和哈希在读取处验证。撤回账损坏时相关读取明确失败，不能退回无撤回信息的旧版本。

`StoryService` 仅缓存一个已验证的不可变发布包，身份包含剧情版本及文件设备、inode、大小、修改/变更时间；当前指针和撤回账仍逐次读取。文件身份变化后重新完整解析，加载结束复查发布文件与指针，加载期间切换/替换指针时以 `story_pointer_changed` 拒绝本次读取，后续调用重新加载；损坏或删除不能回退旧缓存。发布文件须沿用不可变版本和原子替换约定，不支持原地修改后伪造回原文件元数据。冷加载仍同步执行，缓存收益不能替代首次加载的事件循环延迟测量。

导入合成资料必须显式 `allow_fixture=True`，仅在隔离验收目录使用；该材料永远不能批准人格。真人资料、用户聊天、模型密钥与语料全集不提交到仓库或打入公开制品。备份恢复必须一并保留最新撤回账，先核对撤回再提供检索；本地模块不自动管理异地冷备份。

```powershell
$env:PYTHONPATH='src'
python -B -m ournotes_bot.application.story_cli validate --root runtime/story-fixture --bundle runtime/source-bundle.json --allow-fixture
python -B -m ournotes_bot.application.story_cli import --root runtime/story-fixture --bundle runtime/source-bundle.json --allow-fixture
python -B -m ournotes_bot.application.story_cli coverage --root runtime/story-fixture --work 'BanG Dream! Our Notes' --source-kind official_original
python -B -m ournotes_bot.application.story_cli search --root runtime/story-fixture --query '立希 练习'
python -B -m ournotes_bot.application.story_cli status --root runtime/story-fixture
```

### 更新剧情包后恢复已审核人格

人格批准绑定整个剧情包的 SHA-256。即使只改 `aliases`，导入后检索会使用新别名，聊天会回到 `taki-v0/legacy-derived`。此时 `status` 的 `persona` 为 `null`，已开启的请求诊断会记录 `revision_mismatch`。回切到原批准版本可以恢复当时的人格，前提是批准指针仍指向该版，且来源与人格均未撤回。

1. 对配置的 `OURNOTES_STORY_DIR` 运行 `story_cli status`，记下当前 `source_revision`。对照上次批准包与该版本的完整差异，由内容负责人复核人格稿、引用的结论、场景和来源，确认撤回状态。
2. 内容负责人同意在该版本使用该人格后，保存真实审核记录。可信操作员将下列变量替换为实际目录、人格 ID、**已审核的完整版本**、审核者和记录编号，再执行一次批准。采集或发布脚本不得代填人工确认。

   ```powershell
   python -B -m ournotes_bot.application.story_cli approve-persona --root $storyRoot --persona-id $personaId --revision $reviewedRevision --reviewer $reviewer --approval-ref $approvalRef --confirm-human-review
   python -B -m ournotes_bot.application.story_cli status --root $storyRoot
   ```

3. 核对 `persona.persona_id`、`persona.source_revision` 和 `persona.confirmation_ref` 与审核记录一致。若批准时返回 `story_revision_mismatch`，重新检查当前版本的差异，再由内容负责人决定是否批准。

现有请求诊断开启时，每次聊天选定人格会按请求 ID 记录 `persona` 事件，可在请求详情的「交流处理记录 → 技术记录」查看。默认人格版本为 `taki-v0/legacy-derived`。原因码包括 `story_not_configured`（未配置 Story）、`approval_missing`（没有审批）、`current_missing`（没有当前包）、`revision_mismatch`（审批与当前包版本不符）、`source_withdrawn`（依赖来源已撤回）和 `persona_withdrawn`（人格已撤回）。来源与人格同时撤回时记录来源撤回。使用已批准人格时记录 `approved` 和批准档案的 SHA-256 版本。

事件只保存原因码和版本，沿用既有诊断权限、请求关联和保留周期。审批文件损坏、哈希不符和读盘失败仍返回 `story_persona_unavailable`，不记为默认人格。旧请求缺少事件时，无法从历史 `legacy-derived` 版本反推原因。

实际调用模型时，还会按尝试记录 `provider_chat`。可用它核对点名、续聊、主动接话、轻量接话或主动看图用到的模型及配置、提示模板版本，以及送出了多少条当轮消息、历史、群观察、引用和图片。它区分只判断、只生成和一次完成判断与正文。记录裁剪原因和是否经 Hermes 调度，无正文、图片数据或密钥。受控的合成回放可查看完整请求形状。

## 验收与边界

`tests/test_platform_boundary.py::StoryPublicationTests` 使用纯合成临时 bundle，覆盖日中改写、原文与邻接读取、默认拒绝合成发布、合成人格拒绝、原文哈希、缺来源清单、分析分层、人工批准版本绑定、撤回后回退、错误元数据和脱离游戏／QQ 的 CLI。带 official_original 标签的单元夹具也仍是合成合同测试，不是已采集官方原文或真实审核。

本批提供导入／检索／发布工程，真实来源覆盖表、可核实真材及人格研究内容由资料任务收集。全系列语料获取、真实检索质量、人格人工判断和模型对照分别记录，不把这些结构测试写成已收齐剧情或已经学会原作人格。
