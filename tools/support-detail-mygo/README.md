# MyGO!!!!! 留影详情

双页笔记本沿用 MyGO 成员卡的手写字、五线谱、水彩伞和石头速写。点击样图可以看完整一页。

| 52 号《牵手，向前迈进》 | 75 号《突然袭击的入镜》 |
| --- | --- |
| [![52 号常驻留影](previews/card-52.png)](previews/card-52.png) | [![75 号限定留影](previews/card-75.png)](previews/card-75.png) |
| 灯、爱音；常驻标在 ID 旁。 | 爽世、爱音；右页展示加成活动及两个精选卡池。 |

## 本地出图

在本目录使用 Node.js 22 或更高版本、pnpm、Python 3.10 或更高版本以及 Pillow。先准备样卡素材，再运行独立的 Chromium 出图工具。

```sh
pnpm install --frozen-lockfile
python -m pip install Pillow
python prepare.py
pnpm exec playwright-core install chromium
node render.cjs examples/card-52.json
node render.cjs examples/card-75.json
```

已有 Chrome 或 Chromium 时，可以设置 `BROWSER_PATH` 指向其可执行文件。每次运行会在 `out/` 生成一张 3× 原图和一张同内容的预览图。渲染器会检查图片解码、实际绘制文字使用的字体及表格宽度。这是供设计审阅使用的独立入口，QQ 查询接入另行实施。

## 样卡与字体

简中卡名、技能名和技能正文采用国际服原文。正文展示 Lv.5 原文，下方按触发条件排列各级读数；能从原文确定满级数值时列出 Lv.5。日文原名、等级属性、培养数据、活动和精选关系按日服资料核对。本次样卡的数据版本为日服 `r-f8d4a155382ccbe87cfa` 和国际服 `r-ffea8b216d0a370900ef`。52 号属于开服常驻，其主数据起始值早于开服，图中使用日服实际开服日。[官方上线公告](https://www.fromtyo.jp/news/20260924)

卡面、技能图标、活动和卡池横幅按版本下载至 `.cache/`，清单记录来源、尺寸和像素摘要。卡框由游戏描边和 SSR 渐变重建。游戏素材权利归原权利人。[素材清单](examples/media.json)

手绘正文字体在成员卡版本的 589 个码位上增加 79 个字形，常规和中等两个字重各有 668 个码位。字表核对范围是这批数据中含 MyGO 成员的 15 张留影，包含跨团的 61 号，覆盖中日文标题以及 30 项技能的简中名称和五级正文。大字标题、正文和数字分别沿用原有笔画与字重；新卡可以沿用相同的笔画源稿补字。[成员卡设计与原字库](https://github.com/doublequiet-on/taki-ournotes-bot/pull/281)

如需重建随附的正文字体，可将输出放在独立目录中比对。

```sh
python -m pip install fonttools==4.68.0
python -B assets/lyric-source/build-font.py --out out/fonts
```
