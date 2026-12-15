# 留影卡列表样稿

跨团组合排在表头，随后依乐队顺序排列。每团先列同团多人组合，再列各成员的单人卡。相同成员组合共用一行，每张卡显示两项满级技能摘要。成员列宽 150 px，组内依次按 SSR、EX、SR、R、属性和卡号排序。单人行使用角色色，同团组合使用乐队色，跨团组合使用 EX 框薄荷色。

所有组合共用白色底板，人物栏用淡色区分组合，跨团处用细线和 3 px 留白分隔。每张横卡宽 220 px，卡间距为 8 px。两项支援的图标、读数及上限紧贴卡面下方，下一行显示卡号。

## 生成样图

在本目录使用 Node 22+、pnpm、Python 3.10+、Pillow 和 Chromium。默认使用 Playwright 安装的 Chromium，也可以用 BROWSER_PATH 指定浏览器，用 PYTHON 指定 Python 解释器。

~~~sh
pnpm install --frozen-lockfile
pnpm exec playwright-core install chromium
python prepare.py
node render.cjs
node render.cjs --mewtype
~~~

全表含 88 张、43 组，梦限大 MewType 样本含 21 张、11 组。两次运行分别生成 `out/all.png`（3246 × 24282）和 `out/mewtype.png`（3246 × 6228）的 3× 原图，以及各自的单页预览。全表按视口分段截图后合成。两种导出均检查卡号、完整姓名、读数、字号和边界。

样本使用日服冻结版本 r-e776f6e0b933cde5bff0。examples/media.json 保存游戏素材的 URL 与 SHA-256。上游素材可能更新；若校验失败，用 python prepare.py --media-dir 路径 提供同名原件（卡面、头像和技能图标按清单中的摘要命名）。成员卡列表 #282 使用的属性角标与原始描边也可沿用该版的评审素材包。游戏美术归原权利方。Haneoka 的卡片组件与许可证按 examples/haneoka.json 中的固定提交和摘要准备。

本目录用于设计评审。QQ 查询入口仍使用现有渲染器。
