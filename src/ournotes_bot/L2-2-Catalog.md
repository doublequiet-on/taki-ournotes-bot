# L2-2 Catalog

## Core Flow

主资料由 `OURNOTES_DATA_SOURCE` 独立选择，默认 `haneoka`。`haneoka` 分支委托 Sources 的 CatalogRepository，完整验证后替换歌曲／成员／SNAP 与元数据。图鉴合并同次发布中 JP 与 intl 的可见记录。同类同 ID 优先使用所选版的完整记录，属性、摘要和详情沿用各条目的来源。活动和卡池通过 `regional_catalog()` 从本次查询中提取所选版的记录，避免跨服关联。新缓存独立，详情不跨源补全，失败只回退 Haneoka 快照。下述兼容主缓存及详情补全流程仍属于 Yume 分支。详见 [主资料说明](../../docs/HANEOKA_UNIFIED.md)。


`load` 检查主缓存有效性和扩展完整度，必要时 `refresh` 调 Sources 获取基础表及并发详情；仓库组合记录、附加已持有 traits，再保存兼容格式。
冷启动刷新前先完整解析并校验旧缓存，只有成功后才发布到内存以供详情故障回退；损坏或其他来源的旧缓存不阻止成功刷新，也不能提供部分旧技能。磁盘 schema 和旧读者行结构不变。
卡牌详情可在请求时按需补全并留内存缓存。
`event_cutoffs` 持有独立活动榜仓库，构造不联网也不创建缓存；查询时再按请求服获取当前活动及整榜，不参加主资料 `load/refresh` 事务。
`song_metrics` 独立检查当前身份，经 `SongRepository` 回调捕获 Haneoka 主目录中同版已发布原始资料以避免重复下载；Meta 仍自行校验完整性和预算，不修改主目录发布或持久化状态。请求视图共享同一个 Meta 仓库，来源规则见 [Sources](sources/L2-2.md)。
磁盘布局刻意保留旧读者兼容形状；traits 只关联到内存歌曲，不直接写入旧歌曲行。
歌曲 `catalog` 写入顶层 `song_catalog` 扩展，避免旧版 `Song` 构造器拒绝未知字段。新版仍接受早期构建的行内字段；旧版重写时可丢弃该扩展，再升级后以空字典加载，等待来源刷新补全。

## Dependencies

Data 来源适配器；基础标准库文件/锁/序列化；Query 与 Rendering 读取其结果。
`data → song_traits → data.normalize` 和 `data → yatta → data.领域类型` 是 Current 延迟回边，不是完成的单向层次。

## Boundary with sibling L2-2 modules

Catalog 决定聚合/主缓存兼容、何时补全详情；[Sources](sources/L2-2.md) 决定允许的响应、字段转换、来源身份和专项快照。
Project Yume 的并发详情调度位于 Catalog，不应按“网络相关”把整个 `refresh` 归给 Sources。

## 当前实现与边界

data.py 是唯一主体实现，类、名称规则、聚合仓库及缓存职责均保留。其来源引用指向 sources/；data 与来源的现有延迟回边保持，不新增 models/names/repository 文件或 re-export 空壳。字段和持久格式由代码维护，不随目录变化迁移缓存。

向上阅读：[仓库 L1](../../L1.md)。源码文件头提供唯一 L3，具体行为与字段以实现为准。

Haneoka 主资料准备由 `_catalog_refresh_lock` 串行化，HTTP、转换和写盘在 `_song_lock` 外完成；短发布锁同时替换记录、metadata、缓存状态和成功时间。`capture_catalog()` 在同一短锁内借用这些引用，读者在锁外做统计和哈希；旧记录不原地修改。该视图不深冻结，不扩展 Yume 刷新原子性。公开缓存冷启动复用本次校验生成的记录。歌曲名称和 ID 索引随 Haneoka 记录发布，由捕获该批歌曲的请求视图复用。测试 `test_catalog_concurrency.py`。

`RuntimeTasks` 将定时和手动目录同步串行交给同一条专用线程。[定时刷新](../../docs/HANEOKA_UNIFIED.md)与控制台普通同步可通过进程内摘要核验已写入的公开文件，强制同步始终完整拉取。完整刷新替换公开目录时，解除对旧目录及同版查询副本的额外引用，已借出的查询视图仍可用。
