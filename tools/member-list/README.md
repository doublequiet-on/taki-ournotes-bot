# 成员卡列表网页样稿

每位成员占一行，左侧显示头像与姓名。艺名与中文名分行显示，均为 17 px。所有人物行共用一张白色底板，跨团处以细线分隔。每张卡保留游戏属性角标和稀有度框。卡面宽 166 px，相邻两卡间隔 8 px。画布随卡数最多的一行加宽，同一成员的卡保持在一行。

卡面下方依次显示队长、演出和激奏技能的 Lv.5 读数，下一行显示卡片 ID。三列宽度比例为 0.94∶0.94∶1.24，为激奏的 `+50pt`、`+200%` 等读数留出空间。每个 16 px 技能图标与下方的 16.5 px 数字居中对齐，各行沿用同一列宽，方便上下比较。

本工具独立生成设计评审用的三倍 PNG。线上 `/查卡` 继续走既有回复链。列表读取已确定的分组、顺序、技能读数与单位。详细条件见卡牌详情。

## 复现

需要 Node.js 22+、pnpm、Python 3.10+、Pillow 和 Chromium。复现定稿图还需评审资料中的 `member-list-original-media.zip`（117114 字节，SHA-256 为 `cacc0aba4cacb1785c453f255991f1fd1982c81b5f8c034b181adb7fcdd9f4e2`）。从仓库根目录执行以下命令，将压缩包路径换成本机实际位置。

```sh
cd tools/member-list
python -m pip install Pillow
pnpm install --frozen-lockfile --ignore-scripts
pnpm exec playwright-core install chromium
python -m zipfile -e "/path/to/member-list-original-media.zip" out/original-media
python prepare.py --media-dir out/original-media
node render.mjs pair out/pair.png
node render.mjs taki out/taki.png
node render.mjs blue out/blue.png
node render.mjs birthday out/birthday.png
node render.mjs yellow-ssr out/yellow-ssr.png
node render.mjs all out/all.png
```

已有 Chrome 或 Chromium 时，可跳过浏览器安装，将 `BROWSER_PATH` 设置为可执行文件的绝对路径。准备脚本从 [Haneoka 的公开镜像](https://github.com/doublequiet-on/haneoka/tree/b0bf8aff023095f2a6693c71b88b5fde5a8cc796) 下载固定提交中的 35 个文件。128 张素材均按原清单校验 SHA-256，再从游戏描边和渐变生成四种卡框。出图只读取本地文件，等卡面、卡框和字体加载、技能列对齐后截取整张列表。

原版日服素材地址目前会返回新版图像。评审包保留已变更的 7 张原件：`FormationSupportCardOutline.png`、蓝紫红黄四张 `attr-*.png`、`icon_skill_parameter_mujica_1.png` 和 `icon_skill_parameter_mujica_3.png`。如果已有这一版的原始 PNG，可以直接把所在目录传给 `--media-dir`。其余 121 张由脚本下载。拿到源码但没有评审包或这七张原件时，无法仅凭当前公开素材服务重现原图。评审包由样图提供方随本地交付单独提供，游戏原图不随源码分发。

| 样例 | 内容 | 成员 / 卡数 |
|---|---|---:|
| `pair` | 椎名立希、Doloris / 三角初华，含 `+50pt` 和 `+200%` | 2 / 9 |
| `taki` | 椎名立希 | 1 / 4 |
| `blue` | MyGO!!!!! 蓝色成员卡 | 3 / 4 |
| `birthday` | 生日稀有度 | 1 / 1 |
| `yellow-ssr` | 黄色 SSR | 7 / 7 |
| `all` | 该版本全部成员卡 | 25 / 81 |

换用其他查询结果时可运行 `node render.mjs CASE out/list.png LISTS.json`。样本中的 `cases[CASE].people[].ids` 给出每行的卡及顺序，`cards` 按 ID 给出卡面、属性、稀有度和三项读数。新卡引用的 PNG 需放入 `.cache/media/`，文件名可以包含中文和空格。损坏的卡框会阻止导出并报告文件名，重新运行准备命令可重建。整表原图用于检查完整性。进入生产回复链时还需验证手机分图与每图字节预算。[查看样本](examples/lists.json)

## 来源

展示使用 Haneoka 的 `cardTile`、`tileMedia` 和 `LazyImages`。准备脚本按[源码清单](examples/haneoka.json)读取提交 `b0bf8aff023095f2a6693c71b88b5fde5a8cc796` 的文件及 MPL-2.0 许可证。角色、卡面和技能来自日服公开版本 `r-c7a12eb078c437aee966` 的冻结设计样本。图片路径、摘要及稀有度颜色见[素材清单](examples/media.json)。游戏美术与数据权利归原权利方。字体使用 Fontsource 提供的 Roboto Variable 和 Noto Sans SC Variable，版本见锁文件。
