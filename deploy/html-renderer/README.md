# Taki 本地 HTML 出图

启用后，Python 按本次查询的权限与资料版本取数和图片。浏览器只接收模板名、结构化数据和已取得的图片字节。每次渲染都用独立的浏览器上下文，结束后关闭。容器通过 Unix 套接字回传截图，整个过程无需 QQ 或资料站账号。

## 目录

- `templates/` 存放随代码审查的 HTML、CSS 和 JavaScript。每个目录有独立入口 `index.html`。修改样稿后须把相应改动同步到这里。
- `member-list` 的 `view=skill-table` 使用同一份字库，绘制成员卡和留影卡技能表。模板只负责排版，顺序、分栏、重复图标与编号由 Python 确定。
- `assets.sha256` 列出固定字库、图标和人物素材的相对路径及摘要。媒体由部署方从已核准的素材包提供，保留其中的字体授权文件。请勿把运行缓存、玩家图片或账号配置放入静态目录。
- 线上曲封、卡图、头像和活动图等按次传入。页面中的 `https://taki.invalid` 只作本地资源标识。浏览器只处理当前模板、其静态目录和本次的 `/live/` 图片。
- 原画、固定彩蛋和已发布的一图流直接读取图片。独立的自然语言统计图仍由原入口处理。

## 更新谱面音符

`templates/chart/sprites.js` 和外部素材 `assets/chart/notes.png` 须成对更新。只换模板会导致旧图集坐标失效。默认使用皮肤 1，在 384 像素的 24 格谱道上按 110% 绘制，双倍采样。镜像与自动位置在出图时计算。

重新制备时，按[第三方说明](../../THIRD_PARTY.md)中列出的提交检出三个公开仓库 `cassiopeia-plugin-our-notes`、`cassiopeia-ui-vue` 和 `cassiopeia-renderer-three`，放到同一个父目录。使用 Node 24 和本目录锁定的依赖，将 `BROWSER_PATH` 指向本地 Chromium，输出到新的空目录。

```sh
npm ci
node build-chart-atlas.cjs "$sources" "$output"
cmp "$output/sprites.js" templates/chart/sprites.js
grep '  chart/notes.png$' assets.sha256 | (cd "$output" && sha256sum -c -)
```

制备脚本会先校验源文件。若更换上游或浏览器版本，请复验 8 种图案的 24 种宽度，并用《焚音打》检查折返、长条渐变和镜像，再一起更新图集、坐标与摘要。部署不需要源码目录或制备工具。

## 准备

使用 Linux x86-64 和 Docker。在本目录构建，镜像只包含浏览器、固定版本的 Playwright 客户端和服务端脚本。镜像构建时需要访问软件源。运行时关闭网络。

```sh
docker build -t taki-render:local .
```

为每次上线设置独立的绝对目录 `release`。将本版 `templates/` 和外部素材目录 `assets/` 放在其中，按下列步骤核验。两个目录应由部署方持有，只读、无符号链接，不与可写缓存混放。将 `bot_uid` 和 `bot_gid` 设为 Taki 的非 root 数字用户和组，`name` 使用本次新实例的名字。以实际构建的镜像 ID 启动。

```sh
set -eu
: "${release:?}" "${bot_uid:?}" "${bot_gid:?}" "${name:?}"
test "$bot_uid" -gt 0
diff -qr templates "$release/templates"
test -z "$(find "$release/assets" "$release/templates" -type l -print -quit)"
manifest="$PWD/assets.sha256"
(cd "$release/assets" && sha256sum --strict --quiet -c "$manifest")
test ! -e "$release/ipc"
install -d -m 0700 -o "$bot_uid" -g "$bot_gid" "$release/ipc"
image=$(docker image inspect --format '{{.Id}}' taki-render:local)
docker run -d --init --name "$name" --pull never --network none \
  --user "$bot_uid:$bot_gid" --cap-drop ALL --security-opt no-new-privileges \
  --read-only --pids-limit 192 --memory 890m --memory-swap 890m --cpus 2 \
  --shm-size 160m --tmpfs /tmp:rw,noexec,nosuid,nodev,size=160m,mode=1777 \
  -e HOME=/tmp -e XDG_CACHE_HOME=/tmp/.cache \
  --log-opt max-size=2m --log-opt max-file=2 --restart unless-stopped \
  --mount "type=bind,src=$release/templates,dst=/opt/renderer/templates,readonly" \
  --mount "type=bind,src=$release/assets,dst=/opt/renderer/assets,readonly" \
  --mount "type=bind,src=$release/ipc,dst=/run/taki-render" "$image"
```

## 启用与回退

先检查容器仅有上述三处挂载，没有端口映射，网络为 `none`，日志出现 `ready 1`，套接字 `$release/ipc/render.sock` 仅供运行用户访问。准备独立缓存，在不带账号的测试进程设置 `OURNOTES_HTML_SOCKET` 为该套接字的绝对路径。至少核对两类全列表、五团详情、短图和超长图、普通和镜像谱面、活动与卡池、人物、激奏舞台和两类榜线。检查图尾、跨块接缝、格式、预算和容器内存，再随通过验证的 Taki 版本启用同一配置。渲染服务不需要监听 TCP。

输入协议为版本 1。单次 JSON 最多 16,000,000 字节，动态图片合计最多 96,000,000 字节。截图按设备像素对齐分块，谱面只绘制需要的区域，合并成一张完整图。详见[图片预算和预览规则](../../docs/IMAGE_OUTPUT.md)。

整图达到 32,000,000 个设备像素时，Chromium 用快速模式编码临时 PNG 分块，后端按原质量顺序合成 JPEG。较小的图继续使用原截图设置，避免分块大小改变最终图片格式。这个边界与 [Python 合图判断](../../src/ournotes_bot/rendering/html_sheet.py) 保持一致。更新 `server.cjs` 需要重建渲染镜像。旧镜像仍兼容协议 1，单独更新后端也能使用同批查询合并和编码优化。

设置了套接字但服务不可用、资源缺失或截图不完整时，查询按原有文字回退处理。没有设置套接字的安装保留本地兼容画法。回退时恢复原版本与原套接字设置，检查后端、网关和实际查询，再停用本次容器。目录、榜线和消息回执等共享数据须单独评估，避免覆盖切换期间的新记录。
