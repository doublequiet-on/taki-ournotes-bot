# 梦限大 MewType 留影详情

[62 号《苍蓝焰心》完整审阅图](previews/card-62.png) · [63 号《魔法露露・应援！》完整审阅图（3× PNG）](previews/card-63.png)

这个独立出图工具保存梦限大 MewType 的桌面双页设计。左页放成员全名、封面、原名、实装日期、基础值和培养档位。右页放两项支援的游戏图标、国际服简中技能名、Lv.5 原句与逐级读数，随后列出加成活动与关联卡池。

单人、多人共用一份模板。每个关联池各占一行，按输入顺序显示，重复 ID 只显示一次。卡号、常驻或限定、实装时间在卡名下方。每个池名下方并排放 ID 和「当期精选」等标记，单池和多池相同。整页随内容增高。QQ 的查询渲染器另行接入。

## 复现

进入 `tools/support-detail-mewtype`，使用 Node.js 22+、pnpm、Python 3.10+、Pillow 和 Chromium。

```sh
pnpm install --frozen-lockfile
python -m pip install Pillow
python prepare.py
pnpm exec playwright-core install chromium
node render.cjs examples/card-63.json out/card-63.png
node render.cjs examples/card-62.json out/card-62.png
```

使用已安装的 Chrome 或 Chromium 时，可设置 `BROWSER_PATH` 为其可执行文件路径，跳过浏览器下载。准备脚本按[素材清单](examples/media.json)核对图片、字体和原始描边，再生成横向卡框。已有同版本素材时，可将清单中同名文件放入 `.cache/` 后运行准备脚本，校验通过即可离线出图。上游历史资源无法访问时需提供对应原件。

## 换卡

[63 号](examples/card-63.json)是四人留影，[62 号](examples/card-62.json)是千石由乃单人留影。输入中的 `members` 按展示顺序列出成员全名，`skills` 按演出支援、激奏支援排列。每项 `description` 保留游戏内换行，`lowerLevels` 每行有一个条件以及 Lv.1–4 的四个读数。条件加成和次数上限可以各有一行。活动加成各行对应 `ranks`，`events`、`gachas` 可以为空。换用其他卡面、卡框或图标时，将相应图片放入素材缓存并在输入里引用文件名。

游戏简中名称和技能说明取自国际服 MasterText 的 `_simplifiedChinese`，结合该卡各等级的支援效果展开。核对的 MasterText 文件 SHA-256 为 `d0b8c2fa9418024b27f12b344c4a01a9177d44613cc7f8f823d19cbb17bd80ed`。日文原名、日期和活动／卡池关系按日服资料展示。两张样卡都是常驻卡，首发时在 10 号池当期精选，后续在 30、34 号池也有收录。

桌面窗框、丸君和标题笔触沿用[梦限大成员卡详情设计](https://github.com/doublequiet-on/taki-ournotes-bot/pull/281)，横卡框沿用[留影列表设计](https://github.com/doublequiet-on/taki-ournotes-bot/pull/291)。游戏美术由 Haneoka 提供的游戏资源生成，权利归原权利人。字体使用 Fontsource 的 Roboto、Noto Sans SC，以及站酷快乐体、霞鹜文楷，版本见锁文件与素材清单。
