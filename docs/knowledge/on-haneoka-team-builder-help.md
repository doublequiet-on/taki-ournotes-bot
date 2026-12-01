---
{
  "schema": "taki-knowledge/1",
  "id": "on-haneoka-team-builder-help",
  "title": "Haneoka 配队工具怎么用",
  "keywords": ["Haneoka", "配队工具", "卡库", "活动奖励", "冲榜", "平均分", "最高分", "限时搜索"],
  "aliases": ["配队器", "編成シミュレーター", "team builder", "配队页面"],
  "game": "bang-dream-our-notes",
  "servers": ["jp", "intl"],
  "applicability": {
    "mode": "current",
    "game_version": null,
    "valid_from": null,
    "valid_to": null,
    "scope_note": "2026-12-01 核对的 Haneoka 网页用法。具体可选卡牌、谱面和活动以网页所选区服为准。"
  },
  "sources": [
    {
      "source_id": "haneoka-team-builder-ui",
      "kind": "tool_ui",
      "uri": "https://haneoka.com/zh-CN/team-builder/",
      "locator": "顶部玩法、我的资料、目标、卡牌范围、乐曲和搜索时限",
      "accessed_at": "2026-12-01"
    },
    {
      "source_id": "haneoka-tool-overview",
      "kind": "tool_publisher",
      "uri": "https://haneoka.com/zh-CN/about/",
      "locator": "配队功能简介",
      "accessed_at": "2026-12-01"
    }
  ],
  "evidence_type": "source_data",
  "review_status": "draft",
  "reviewed_by": null,
  "reviewed_at": null,
  "limitations": ["依据网页公开功能说明；未验收每个输入组合的实机结果", "本条说明工具用法，不提供个人卡库求解或代操作"]
}
---

# Haneoka 配队工具怎么用

## 从哪里开始

打开 Haneoka 的「配队工具」，按玩法选择「自由演出」「激奏舞台」「激奏演出」或「活动」。要用自己的卡，先到「我的资料」录入成员卡和留影，再回到对应玩法，把「卡牌范围」设为「我的卡牌」。比较满培养的理论阵容时，选「全部卡牌，满培养」。需要指定谱面时，用「选择乐曲」选好曲目与难度，再设定目标并点「寻找队伍」。[source:haneoka-team-builder-ui]

## 选什么目标

平时想看比较稳定的单次演出水平，可先看「平均分」。要为指定谱面冲一次个人最高分，可看「单次最高分（冲榜）」。活动想比较奖励时进入「活动」，选正确的活动和玩法，再核对目标和加成。追求乐曲分数和追求活动奖励可能选出不同阵容。「最高综合力」是面板数值目标，乐曲分数还受谱面、技能与演奏设定影响。[source:haneoka-team-builder-ui] [source:haneoka-tool-overview]

## 结果为什么和游戏里不一样

先核对卡牌培养、所选谱面、演奏判定、活动规则和队长限制。选了「按满值计算」，工具会按满值处理未录入的培养。有限时间内显示的队伍，是在所选输入和搜索条件下找到的候选。页面明确证明最优时，最优也只适用于这次设置。想让某张成员卡或留影必定上场，可用「必选成员」或「必选留影」再重新搜索。[source:haneoka-team-builder-ui]
