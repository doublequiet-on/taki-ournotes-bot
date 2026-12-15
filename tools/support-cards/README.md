# 三团留影卡详情

| 乐队 | 留影卡 | 关联卡池 |
| --- | --- | --- |
| Ave Mujica | [76 幽灵之眼](previews/card-76.png) | 16、17 |
| millsage | [66 为了你](previews/card-66.png) | 12 |
| 一家Dumb Rock! | [72 氧气必备！弱不禁风的奇旅](previews/card-72.png) | 14 |

上表链接指向审定的 3× 原图。这里是独立出图工具，QQ 查询入口保持原样。

## 本地出图

在本目录使用 Node.js 22+、pnpm、Python 3.10+ 和 Pillow。已安装 Chrome 或 Chromium 时，可把 `BROWSER_PATH` 设为可执行文件的路径，省去浏览器下载。

```sh
pnpm install --frozen-lockfile
python -m pip install Pillow
python prepare.py
pnpm exec playwright-core install chromium
pnpm run render
pnpm run verify
```

`prepare.py` 按[素材清单](examples/media.json)校验图片、字体和原始描边，生成横向 SSR 卡框。图片放在 `.cache/`，字体放在 `.cache/fonts/`。校验通过的文件可以离线复用。若历史版本已不可下载，需提供清单对应的原件。

三张样卡的 PNG 和测量报告写到 `out/`。验证包括字段归一化、去重和七组边界样例，输出在 `out/edge-checks/`。检查项目包括实际用字、元数据样式、表格对齐、越界和关联条数。更换浏览器版本或图形环境时，纹理和抗锯齿可能略有差异。

单张出图可直接运行

```sh
node render.cjs examples/card-66-millsage.json out/card-66.png --report out/card-66.json
```

## 输入与用词

以 `examples/` 中的 JSON 为准。乐队编号 2、4、5 分别对应 Ave Mujica、millsage、一家Dumb Rock!。换卡时按实际稀有度提供横框和稀有度图标，另备的图片可通过 `--media-dir` 指定。技能正文保留游戏用语，档位读数和单位取自输入。

卡名下方依次放 ID、获取分类和实装时间。常驻、限定说明卡本身的获取分类。「当期精选」只标在对应卡池旁。两处均使用次级文字，卡号和分类间隔 10 px。Ave Mujica 保留票根上的卡池 ID。加成活动和关联卡池缺失时收起相应区块。

## 来源

三张样卡沿用日服 `r-f8d4a155382ccbe87cfa` 和国际服 `r-ffea8b216d0a370900ef` 的冻结资料。卡面和图标通过 Haneoka 提供的游戏资源生成，具体素材版本、字体来源和摘要见清单及锁文件。素材权利归原权利人。

`art/` 只收录这三套主题所需的[成员卡设计素材和绘制脚本](https://github.com/doublequiet-on/taki-ournotes-bot/tree/5e6bc377d6b3487131730c8584e89fbb694524e4/tools/member-cards)。横框沿用[留影卡列表](https://github.com/doublequiet-on/taki-ournotes-bot/pull/291)的处理方式。
