# C2：同 profile 联网与资料工具接入

本批以 C1 `10d2194` 为基础，保留同一 Terra profile、旧直接命令和逐次许可。联网工具只在管理员提供匹配当前配置版本与 fingerprint 的能力证据后注册；缺省保持不可用，不能把模型别名或 OpenAI 文档当成本账号的实测结果。

`web_search(query)` 只发送最多 160 字的公开检索词。宿主以同一模型调用原生 `web_search`，使用 `search_context_size=low`、`max_tool_calls<=2`。命中已知身份、显示名、内部地址或参与记录中的长私有片段，会返回 `private_search_query`；当前公开问题的普通词仍可用于检索。不透明长标识即使在网页或提问中再次出现也受保护。联网请求单独许可并结算，占用同轮模型次数。

PIN、密码、口令、secret、token、验证码等明确标记的值也受保护，包括不足八字符的值。验收应另查未标记文本和语义改写可能带出的信息。

群友可从答复末尾打开本轮搜索实际返回的出处。供应商没有返回可用出处时，已有资料仍可用于回答。

在后端 state-dir 的 `chat-capabilities-v1.json` 登记：schema=`chat-capabilities/1`、config_version、fingerprint，以及 web_search 的 max_calls、unit_cost_micro、currency、evidence_ref。证据必须对应现有 profile 的真实能力测试，价格币种与当前加权账一致；配置变更使旧证据失效。工具费用单价由已核验配置提供，本批不猜测 Terra 别名的计费方式，也不自动生成批准记录。

联网按实际操作次数结算。次数未知时保留费用上界，迟到用量补齐缺口，超出预留的已知费用照实入账。对冲突账单和旧账恢复，按[运行手册](CHAT_AGENT_RUNBOOK.md)核对原记录。

离线验收包含：原生搜索响应／出处、内层请求只含公开词、三个独立许可、同 profile、额外费用预留及迟到结算、未知费用、能力证据失效及 C1／旧账回归。实际 API 兼容性和付费对照尚未执行；需要在全部批次统一审核时核对有效授权后运行，未批准前不宣称真实联网可用。

协议依据（2026-10-29核对）：[Responses web search](https://developers.openai.com/api/docs/guides/tools-web-search)、[max_tool_calls](https://developers.openai.com/api/reference/python/resources/responses/methods/create)。这些只证明 API 合同，不证明当前 Terra profile 已通过能力探测。

完成的 Responses 响应达到请求 max_tool_calls 后，未执行的 searching/search、open_page、find_in_page 均不作为实际操作；仍核对响应上限和唯一动作 ID。GPT-5.6/6 Responses 默认 30m 缓存写入按输入价 1.25 倍计入费用与预留。写入数量及请求边界放在独立增量表，旧 attempts 与 usage JSON 保持可读；新请求未知用量按实际边界保留，历史无边界记录继续采用通用上界。连接失败额外记录固定 transport_error 类别，不记录原始异常、URL 或凭据，不自动重放结果不明的 HTTP。
