# 网络操作与诊断

[English](../operations.md) | 简体中文 | [文档目录](README_CN.md)

## WebUI 与本机授权

在活动且未锁屏的本地桌面会话里运行 `mihomo-ui`，就会拉起 WebUI 和托盘图标、自动打开默认浏览器，并在终端打出回环地址和一次性配对码（如果浏览器没自己弹出来，复制终端里的地址打开就行，配对码两分钟内有效）。`mihomo-on` 会在管理员授权并成功拉起代理后打开同一个 WebUI，只想纯终端启动可以加 `--no-ui`。每次用这两个命令显式打开 WebUI 都会签发新码，同时作废之前的配对码和令牌。

配对成功后，托盘图标和本机 HTTP 服务会从配对时刻起常驻 6 小时，关掉浏览器也不影响——在 Noctalia 托盘里右键 **Mihomo WebUI** 点 **Open WebUI**，用同一个已配对的默认浏览器就能靠保存好的令牌直接进页面，重开或轮询都沿用原来的 6 小时截止时间。因为 WebUI 跑在 systemd 用户服务里，关掉启动它的终端也照样在线（万一 `logind` 暂时查不到，需认证的请求会提示稍后重试，已配对令牌仍保留原截止时间；退出记录可以用 `journalctl --user -u 'mihomo-webui-*.service'` 看）。

点 **Exit** 或者跑 `mihomo-ui --revoke` 会立刻作废配对码和令牌，关掉本机监听并收起托盘图标；配对码过期未用、配对满 6 小时、锁屏或切走桌面会话时，WebUI 也会自动退出。退出后想再进就重新跑一遍 `mihomo-ui` 或 `mihomo-on` 配对，期间代理本身继续按当前系统模式跑着。

Noctalia 会显示授权对话框，在其中输入管理员密码即可。概览页显示 `rules` 下最后一条 `MATCH` 规则所选组的当前节点与延迟，或者 `proxy-only` 下的固定出口；点右上角的 **刷新状态** 会从本地服务重新读取当前模式、订阅状态、活动节点和最近一次延迟，并提示结果或报错。

在单跳 `rules` 下给普通应用换节点时，打开「路由与节点」页，确认组名旁标着 **默认应用出口**。页面会优先选中概览里 `MATCH` 指向的可手选组，刷新时保留你手动选的组，换订阅后重新判断。如果末条规则指向自动组、单个节点或暂时读不到，页面会先列出可测速的节点。点 **选择** 或 **仅此组** 只改当前组。已有连接可能沿用旧节点，命中更早规则的请求仍按对应规则走。终端里用 `mihomo-node list` 查原始组名，再运行 `mihomo-node use 'GROUP' 'NODE'`。

在 `rules` 下，系统[分别检查三条路径](proxy_CN.md)。`lf-dns` 可以单独换点恢复加密 DNS。严格 Firefox（`lf-remote`）和普通应用（`MATCH`）各自记录出口基准，优先同城，也允许同一国家或地区内跨城市接替。已核实双栈的组会继续要求双栈，`ready-ipv4` 表示只核实了 IPv4。切换可能改变公网 IP。

单跳规则分流进入 **C** 后，打开「路由与节点」的 **默认应用出口**。如果目标节点也能用于严格入口，点 **切换并恢复** 会依次选择默认应用组和 `lf-remote` 的节点，保留 `lf-dns`。如果只想修复严格入口，可以单独切换 `lf-remote`。完整验证通过后系统自动回到 **B**。

核心无法响应时，点概览里的 **重试当前线路** 或执行 `mihomo-on --no-ui`，在保护下重新启动并验证当前线路。需要恢复直连和网络门户时使用 `mihomo-off`。

在 **C** 中，核心仍在运行且阻断策略已确认时，打开「路由与节点」，点 **三路检查** 可同时查看这三个组的当前节点，共用节点只测一次。也可以测单个节点或整组，终端用 `mihomo-node delay 'NAME' --recovery`。这里测的是到固定 DoH 端点的会话耗时。超时、认证被拒、证书错误和批次内未测完会分别提示，结果最多保留两分钟。可以单独复测，也可以在检查期间切换节点。

单跳时，在「路由与节点」页点击 **测延迟** 返回毫秒数，**全部测延迟** 覆盖当前规则组或已审核的固定出口。左边的 **测速** 分别估算下载、上传速度（Mbps），另列建连时间。单节点每个方向先测一小段（下载 256 KiB、上传 128 KiB），时间充足时继续测到下载 4 MiB、上传 2 MiB。每个方向最多等 20 秒。如果第二段超时或传输中断，页面会标明第一段的样本大小和原因，未完成的字节不计入速率。上传计时包括等待服务端响应。失败原因按方向显示，结果只保留在当前页面。

单跳的 **全部测速** 并行测试当前订阅已加载的全部可测远程节点，固定出口模式下则测所有已审核候选。分组和搜索框不会缩小范围。每个节点下载 1 MiB、上传 0.5 MiB，120 个节点最多约 180 MiB 有效数据，另有协议开销。确认前会显示总量。[Cloudflare 测速站](https://github.com/cloudflare/speedtest)能看到出口 IP。配对后，**B** 就绪或 **C** 阻断策略已确认时可测。**C** 的规则分流只测受管远端节点。测速进程经候选节点向指定 DoH 服务查询测速站，普通应用仍被阻断。最多 3 个节点共用带宽，每个方向的批量传输上限为 6 秒，下载超时或建连失败时可能跳过上传。需要更准确的估计时请单独复测。中途取消会保留已完成的结果，切源或更换核心后会清空。

勾选「链式代理」后，在「双跳节点」列表选择测试位置。入口测单跳，系统出口和身份出口经各自的入口测双跳。可以按名称、订阅、协议或城市筛选，再点「全部测延迟」或「全部测速」。在 **B** 下可直接点「网页复测」，对照同一路径的网页延迟和 DoH 会话。若只有 DoH 失败，网页仍可能可用。结合[逐跳检查](proxy_CN.md#订阅双跳)判断哪一段需要调整。

“设置”页可以选择 **谷地黄 / 武陵青** 配色、**亮色 / 暗色** 外观和 **English / 中文**。在 **背景** 中可切换 **等高线** 或 **宇宙**。初始偏好为谷地黄、暗色、宇宙和英文。背景选项独立保存，切换外观时会沿用所选背景。选中“宇宙”后，每次重新加载页面都会在七种场景中轮换。

点击页首的 **宇宙预览** 可以看完整画面。用画面下方的箭头或键盘左右方向键切换场景。在 WebGL 黑洞预览里，拖动 **仰角** 滑块可以从不同角度观察吸积盘。按 **Esc** 返回控制台，当前场景就会留作背景。浏览器在本地用 WebGL 2 绘制画面，无法使用时自动改用 Canvas 2D。切到其他标签页时动画会暂停，开启系统的“减少动态效果”后画面会保持静止。

WebUI 以 `0600` 权限将偏好保存到 `$XDG_STATE_HOME/mihomo-ui/preferences.json`，依次回退到 `~/.local/state/mihomo-ui/` 和运行时目录。点底部的 **重新加载界面** 会重读当前系统配置中的静态资源。服务检测到 `console.py` 更新后会退出。重新运行 `mihomo-ui` 会启动新版服务，并替换仍在旧 Nix store 路径运行的监听进程。

## 来源登记

订阅 URL、凭据和通过验证的快照都保存在 root 私有的 `/persist/var/lib/mihomo-source` 里。新的订阅地址既可以在 WebUI 里粘贴，也能从终端导入。

### 添加与切换来源

```sh
mihomo-source import SOURCE_ID
mihomo-source list
mihomo-source use SOURCE_ID
mihomo-source refresh
```

导入、修改、切换和撤销来源都需要系统授权。终端输入 URL 时会关闭回显。刷新当前订阅无需再次授权。终端与 WebUI 共用同一套校验。**A** 下选来源是为下次启动做准备。**B** 下候选过审后按当前路由策略应用。**C** 下先选择来源再显式恢复。验证完成前，请求的来源和当前活动来源可能暂时不同。

如果新候选没改变转发行为且当前快照依然有效、健康，现有连接会继续保持；真有配置变动时会先切到 **C** 再重启核心并重跑健康证明。候选失败的话会留住兼容且仍获授权的回退快照，或者继续阻断流量。

### 恢复已登记来源

在 **C** 下切换订阅会先更新所选来源。要让它生效，可以应用兼容的本地下载，包含另一来源已接受且仍符合策略的快照。若要在阻断期间联网拉新候选，需管理员批准一条限时恢复租约。终端命令如下。

```sh
sudo proxy-control recover --cached
sudo proxy-control recover
```

### 只读查看订阅变化

想看脱敏后的下载、验证和回退结果，直接跑 `proxy-status --json`；管理员还可以用 `mihomo-diff` 把本地候选和已接受基线做比对（只读本地数据并隐藏认证值）。

### 门户登录

开机默认直连时，**A** 的防火墙策略通过校验后就能运行 `firefox-portal 192.168.1.1`，无需等 DNS 就绪。只输入 IP 会直接用 HTTP 打开，显式输入 HTTPS 网址则保留 HTTPS。如果当前是 **B** 或 **C**，先用 `mihomo-off` 切回 **A**。如果网关跳转到公网 IPv4 登录页，命令里一直填网关 IP 即可。临时中继每次会话重新识别登录 IP，只允许访问入口和登录地址的 80、443 端口，最多维持 15 分钟。

## 模式切换

```sh
mihomo-on
mihomo-routing proxy-only EXIT_ID
mihomo-routing rules
mihomo-off
```

`mihomo-on` 负责启动代理，路由模式在 WebUI 的「路由与节点」页选择。`rules` 按订阅规则分流并允许 `DIRECT`，`proxy-only` 让所有受管应用和 DNS 都走代理。两种模式都能勾选「链式代理」来[设置双跳](proxy_CN.md#订阅双跳)。展开「路由详情」可对照请求和生效的策略。

从 **A** 出发时，先跑 `mihomo-on` 授权启动代理，再用 `mihomo-node list --fixed` 查好出口 ID 切到 `proxy-only`（如果列表开着期间来源或路由变了，记得刷新后再选）。要从单跳固定出口切回分流，在「路由与节点」页选「规则路由」并应用，也可以在终端运行 `mihomo-routing rules`。

固定出口列表只显示当前订阅中已通过审核、可从兜底规则到达的节点。使用其他订阅前，先在订阅页切换来源并等待验证。切换路由模式、开关双跳、改变身份入口或出口的跟随设置和执行 `mihomo-off` 都要系统授权。保持这些设置不变时，换节点和调整备用列表无需管理员确认。换固定出口会先撤销当前 **B** 授权，再等待新的健康检查通过。

终端里常用的几个诊断命令各有侧重：`proxy-status --json` 看模式、DNS、就绪状态、探针失败层、应用健康和订阅结果，`proxy-inspect` 查服务和监听身份，`proxy-policy` 看已生效策略，`proxy-application-check` 在健康 **B** 下按需验证桌面 DNS、HTTPS 和严格中继，root 还能跑 `proxy-control preflight` 只读检查来源是否就绪。

## 远程桌面

Sunshine 登录后默认关闭。在桌面的 Brush 终端运行 `sunshine-on`，就能把当前会话作为 **Desktop** 串流。用 `sunshine-status` 查看状态，`sunshine-off` 停止串流。退出图形会话时服务也会停止。其他 shell 可用 `systemctl --user start sunshine.service` 启动，把 `start` 换成 `status` 或 `stop` 即可查看状态或停止服务。

首次配对时，启动 Sunshine 后在电脑本机打开 `https://localhost:47990` 设置凭据。手机和电脑登录同一获准 tailnet，在 Moonlight 里手动填入电脑的 Tailscale IP，再到本机管理界面批准配对 PIN。默认 `trustedLanCidrs` 为空，无法通过物理 LAN 地址串流。

手机需要同时开代理和串流时，在 FlClash 中开启内置的 Tailscale 并登录同一个 tailnet，无需扩展脚本。FlClash 和官方 Tailscale 客户端各有一组 IPv4 和 IPv6 地址。在 Tailscale 管理后台为需要串流的客户端分别配置 grants，只允许访问电脑的 TCP 47984、47989、48010 和 UDP 47998、47999、48000、48002、48010。[Matrix HTTPS](hermes-matrix_CN.md#同一部手机切换-vpn) 另行授权，管理端口 47990 只供本机使用。

如果已确认 PIN 但 Moonlight 反复要求配对，先检查 Sunshine 日志。出现 `Client certificate identity is not enabled` 时检查是否停用了客户端或重复保存了同一证书。确认设备后只撤销该客户端的旧配对，再配对一次。若鼠标卡在外屏最左侧，用 `wlr-randr` 检查屏幕位置。[双屏配置](../../home/config/noctalia/umbriel.nix)将左侧外屏放在 (0, 0)，内屏紧接在右侧。调整后重新连接串流。

Sunshine 已关闭 UPnP，主机防火墙按 [options.nix](../../system/config/network/options.nix) 里的 tailnet TCP 和 UDP 端口列表放行串流。清空某个协议的列表会关闭该协议的全部入站，删掉一个端口则会切断对端在该端口上的已有连接，不影响其他服务和主动出站。**A** 和健康 **B** 允许远控，**C** 会立刻切断会话（包括既有 UDP 流和已解密 tailnet 入站），需要直连就在本机跑 `mihomo-off`。

[sunshine.nix](../../system/programs/sunshine.nix) 选了 CUDA 构建变体，`https://cache.nixos-cuda.org` 提供与 lock 匹配的缓存（可用 `nix build --max-jobs 0 --no-link .#nixosConfigurations.lfour.config.services.sunshine.package` 验证缓存命中而不本地编译）。凭据和配对状态留在用户的 Sunshine 目录，Desktop 入口和服务设置由 Nix 声明，部署后在图形会话里检查硬件捕获/编码和手机串流：

```sh
systemctl --user status sunshine.service
journalctl --user -b -u sunshine.service
sudo tailscale netcheck
sudo tailscale ping <手机的-tailnet-名称或-IP>
```

可选受限 **B**（保留协商后的 Sunshine 媒体）、Unbound DoT 开关和时间目标限制见[直连例外](egress_CN.md)（**C** 始终切断远控）。如果 Tailscale 打标失败，**B** 会阻断未打标的 root UDP——核对服务权限和 socket mark，或本机跑 `mihomo-off` 切直连（升级检查见[维护手册](maintenance_CN.md#验证)，专用访客账户保留独立边界）。

## 状态与定位

| 文件 | 含义 |
|---|---|
| `/run/proxy-mode/state.json` | 原子模式、原因、策略代次、revision 和更新时间 |
| `/run/proxy-mode/routing.json`、`routing-active` | 绑定本次启动的请求/实际子模式、epoch、不可变策略摘要及阶段；选定的策略/健康/审计文件 |
| `/run/proxy-mode/routing-firewall.json` | 仅 root 可读的外层防火墙预期模型及选定传输脚本摘要 |
| `/run/proxy-mode/health.json` | 探针覆盖范围、完整结论、HTTP/路由/DNS/TUN 独立诊断、证明来源与分层耗时 |
| `/run/proxy-mode/heartbeat.json` | 最近成功监督轮次 |
| `/run/netsec/state.json` | 共用验证结论、所验证代次、新鲜度及 `paths` 中的各链路观测 |
| `/run/dns-upstream/state.json` | DNS 模式/原因、加密策略、会话、预算、截止和 override |
| `/run/dns-policy/state.json` | Broker 租约状态与应用代次 |
| `/run/gost-relay/state.json` | Relay 观测与应用代次 |
| `/run/netsec/alerts/*.json` | 各服务的告警，`/run/netsec/failed` 汇总共用策略告警，`/run/netsec/dns-failed` 汇总 DNS 可用性告警 |
| `/run/proxy-mode/intent`、`core-seen` | 单次开机意图和崩溃检测标记 |
| `/run/proxy-mode/authorized-config`、`config-digest`、`authorize-window` | root 私有快照授权与一次性导入凭据 |
| `/run/proxy-mode/profile-refresh.json` | 最近刷新结果、digest、固定原因、审计计数、上次自动批准和 20 条历史，权限 `0644` |
| `/run/proxy-mode/profile-refresh-pin.json` | 被拒候选 digest、健康失败标记与一小时 TTL，权限 `0644` |
| `/run/proxy-mode/source-fetch.json` | 绑定本次启动的下载结果、固定失败分类与可用的 HTTP 状态码，权限 `0644` |
| `/run/proxy-mode/profile-refresh-verifying.json` | root 私有待验证事务及上一快照路径 |
| `/run/proxy-mode/profile-refresh-settled.json`、`profile-refresh-commit.json`、`profile-refresh-restart.json` | root 私有 settled 授权、提交中断恢复和待完成内核恢复 |
| `/run/proxy-mode/effective-config.json`、`boot-id` | 绑定共享 boot identity 的 effective YAML 摘要（`effective-config-sha256` 是兼容镜像） |
| `/run/proxy-mode/health-observations.json` | 本次启动最近 20 次完整探测结果，包含脱敏阶段、分层耗时和快照摘要 |
| `/run/proxy-mode/health-failure.json` | 最近失败探针的固定原因、可用的脱敏 `failure_stage`、分层耗时、boot identity 与快照摘要，恢复后仍保留 |

消费者读取原子 JSON（独立的 `status`、`reason`、`version`、`result`、`verified-version` 是兼容镜像）；仅原因变化更新 `revision`，内核策略提交更新 `policy_version`（`version`），跨新代次的检查结果直接丢弃。

`proxy-status --json` 的 `paths` 会为 `core`、`transparent`、`relay`、`dns`、`strict`、`loopback` 和 `full` 分别给出 `ready` 和 `reasons`。各链路都要求当前策略已验证且没有共用告警。**B** 的远程链路在启用内核授权时还须有有效租约。Gost、公共 DNS 和严格入口各有独立检查，等待 **B** 就绪时回环链路也可以可用。访客 DNS 和中继的状态由验证器单独记录。

`proxy-control wait` 和 `proxy-control status` 默认检查 `full`，包括 Gost 和公共 DNS。DNS 要求 broker 已应用租约且上游模式匹配，**B** 要求 `proxy`，严格 DNS 下的 **A** 接受 `dot` 或 `dot-priming`。全部检查通过时验证结论为 `ok`，共用策略检查通过但链路或观测有告警时为 `degraded`。消费者默认有效期 120 秒，验证有效期 420 秒。启动标识、策略代次和单调时间戳共同校验记录的有效性。

| 原因 | 定位方向 |
|---|---|
| `request`、`reload` | 转换中等待核心健康与验证 |
| `unauthorized-core`、`core-gone` | 意图、Mihomo 启动器 与核心 cgroup |
| `no-tun`、`tun` | 设备、受管表/规则、实际选路与 fake-IP HTTP |
| `config` | 快照摘要、受管 API 和 TCP/UDP 监听身份 |
| `route` | 日志实际叶子为 `DIRECT`/`REJECT` 或与选择图不符 |
| `obs`、`obs:1/3`、`obs:2/3`、`obs:3/3` | HTTP 完成、精确源端口日志和选择观测 |
| `mixed-request`、`validator-dns` | 分别看 `last_proxy_health` 下的 `data_plane_ok` 和 `managed_dns_ok`。前者是 mixed HTTP 结果，后者是验证器的真实地址查询结果 |
| `dns_recovery` | `no-session` 表示备选未建立 DoH 会话，`cold-validator` 表示已在 **C** 换到有响应的节点，仍在等真实解析。看 `dns_candidates_ok` 区分 DNS 备选和全部会话计数 |
| `operator authorization required` | 查看 `profile_refresh.selection_issues` 里的受影响组和原因。在线更新暂缓时看 `source_fetch.selection_issues`。即使下载成功，旧快照也可能继续生效 |
| `chain_recovery` | 查看上次观测 `at`、受影响角色和下次重试 `next_retry`。双栈城市不同但国家或地区一致时仍可显示 `ready` |
| `resolver-error`、`split-error` | DNS 身份或批准 Wi-Fi profile 和租约 |
| DNS `proxy-priming`、`degraded-proxy` | **B** 正在确认选定的核心解析器或探测已失败；检查核心 DNS 监听及选定的 DoH 路径 |
| DNS `degraded-dot-only` | 检查 **A** 的已认证 DoT 上游及 DNSSEC 探测结果 |

```sh
journalctl -b -u proxy-mode -u dns-upstream -u gost-relay -u mihomo
cat /run/proxy-mode/health.json
cat /run/dns-upstream/state.json
cat /var/lib/dns-upstream/history.log
```

部分日志和授权文件需要 `sudo`，贴诊断输出时别把快照或带订阅的配置发出去。

### 拒绝计数器

`sudo proxy-inspect --drops`（普通 `proxy-inspect` 也会在 `drops` 字段带上）只读本地状态和 `inet lf_filter` 里现有的拒绝计数器，不改规则、不清零计数也不发探测：

```sh
sudo proxy-inspect --drops | jq '{available,error,policy,state_consistent,groups:[.groups[] | select((.packets // 0) > 0)]}'
```

每组给出稳定的 `reason`、`role`（路由访客用配置的接口名）、`chain`、包/字节计数以及观测模式、原因和代次（`state_consistent=false` 代表状态不可读或采集中变了，这个视图不证明就绪）。

| 原因 | 计数的拒绝 |
|---|---|
| `mode-c-output`、`mode-c-input` | **C** 的输出或回复/入站 guard |
| `guest-source-policy` | 访客源地址超出声明范围，包括未声明的地址族 |
| `guest-target-policy` | 路由访客的受保护或不支持目标 |
| `dns-client-policy` | 应用访问内部解析器入口 |
| `dns-listener-identity`、`proxy-listener-identity` | 未授权本地 socket UID 的回复 |
| `proxy-inlet-access` | 对受保护本地代理端口的显式访问 |

计数只涵盖列出链中带 counter 的 drop（`uncounted_rules` 报没计数的 drop，`installed=false` 且计数为 `null` 代表链不存在，零计数不证明入口启用或健康；读取/解析失败返回 `available=false`、固定错误类别如 `permission-denied`、空 groups 并退出 `1`）。计数从每条规则最近一次安装或 flush 算起（重载、修复和模式切换可能重置部分计数），历史总量也不能把某次连接或原始/NAT 目标归因到当前模式。输出组数按角色固定，不含逐包日志、目标地址或原始规则。

### 刷新状态

`proxy-status` 把更新信息拆到 `Auto update`（调度）、`Profile refresh`/`Update result`（最近刷新）和 `Profile vs runtime`（显式配置兼容导入时比对摘要），`proxy-policy` 带 `profile_refresh`，`proxy-inspect` 则提供最多 20 条脱敏历史。

要确认受控订阅何时能刷新，可以看控制台概览的「自动刷新」或 `proxy-status --json` 的 `auto_update.schedule`。双跳期间会暂停自动刷新（`paused-chain`），切回单跳后恢复调度。没有待下载的请求时显示 `scheduled`，排队后显示 `queued`，或用 `waiting-stable`、`waiting-health`、`waiting-protection` 说明正在等代理稳定、健康检查通过或解除阻断。

`source_fetch` 保留最近一次下载记录，其中的 `deferred` 只说明当时因网络保护暂缓下载，可能早于这次路由切换。暂缓下载不会触发失败通知。实际下载结果显示在 `Subscription download`，双跳期间这行改名为 `Last download`。

自动下载最多尝试三次，间隔 15 秒。`retrying` 表示正在重试，只有整轮失败才产生下载失败提醒。`pin-addresses` 表示下载已经完成，失败发生在解析或校验节点地址时。保护条件变化导致的 `discarded` 会在间隔至少一分钟后重新参加调度，仍需满足健康条件。

下载成功后还要核对导入结果。`Content audit` 只报告内容审核，`verifying` 表示还在等健康检查，`restored` 表示启动时复用了已验收的快照。若候选被拒，`fallback` 表示沿用旧快照，`rolled_back` 表示已恢复授权并请求更换核心，实际恢复情况看就绪字段。

最近一次更新失败时仍能看到上次验收时间。订阅年龄按已验收的来源记录计算，单凭摘要不同无法判断新旧。切换订阅沿用同一套 root 策略，不会扩大 `subscriptionAuditAllowedHosts`。如果仍无法确定受保护路由，`enforce` 会保留旧快照，方便你先看审计分类再调整策略。

用户通知 timer 每五分钟读一次本地文件，把更新和健康失败合并成每轮一条消息（刷新失败按结果和完整摘要去重，下载失败按尝试时间去重，健康失败按状态迁移提醒），状态私有存在 `$XDG_STATE_HOME/mihomo/refresh-notified.json` 且发送成功后才推进，不下载订阅，也不因成功更新、恢复、审计警告、订阅年龄弹窗。 对短暂的节点、解析或观测波动，第一次失败先留在状态里。配置和路由等明确故障仍会在下一次通知检查时报告。

### 订阅连通性

用 `mihomo-source refresh` 请求刷新已登记来源。用 `proxy-status --json` 查看下载阶段、HTTP 状态及验证结果。

## 协调与防火墙恢复

Socket 目录事件、TUN 链路变化、`nft` 策略变化、NetworkManager dispatcher 和 `dhcpcd` hook 会唤醒监督器。自适应轮询用于兜底，转换中每两秒检查一次，执行模式和直连模式最长分别等 5 秒和 60 秒，模式监督器另有 90 秒 watchdog。普通唤醒安排下一轮检查，授权绑定变化或确认故障才会废弃正在运行的探针。测速租约更新期间，监督器按现有节奏运行。

构建期[预期规则](../../system/config/network/proxy/coordinator.nix)在 LKL 用户态内核里用同版 `nft` 生成。Verifier 比对所属表、hook、priority、policy 和完整有序表达式（仅规范化 handle、counter、集合元素顺序和受严控的 DNS 租约；读取/解析错误算失败，正确安装的 **C** 哪怕没有核心也能过）。`nftables-verify` 报出失败和告警后仍退出 `0` 让修复/重建继续，所以要看 JSON 结论别只看 unit 退出码（各组件只清自己的告警，忙碌轮次保留排队验证请求）。

```sh
sudo systemctl restart nftables.service
sudo systemctl start nftables-verify.service
```

Restart/reload 原子重装所属静态策略和安全模式（代理意图先过 **C** 再由健康门开 **B**，主表丢失时 `inet lf_policy_guard` 继续阻断代理意图下的流量——若要热回滚到引入 `inet lf_policy_guard` 之前的代次，先 `mihomo-off` 切进 **A** 清掉逐包要求）。停掉 `nftables` 会保留已装规则，`nftables-verify-repair.service` 显式修复并复验，`nftables-recover` 重试失败的 `nftables` unit 并拉起首启时因防火墙依赖被取消的网络和时间服务。别清空全局 ruleset。

## 核心命名空间恢复

宿主的 `Mihomo` 接口是受管 `veth`。用 `proxy-status --json` 查看 [MicroVM 部署](proxy_CN.md#隔离后端)，用 `proxy-control status proxy --check` 核对完整就绪状态。`sudo ip -n lf-mihomo-core link` 可查看宿主 TAP，TUN 和 `auto-redirect` 表位于出口虚拟机内。

需要新运行实例时，`mihomo-on` 会重启核心并重建私有命名空间，保留来源授权并断开已有核心连接。监督器会修复任一地址族缺失的受管宿主规则和路由。若有外部条目冲突，日志会指出冲突位置，受影响的代理策略阻断至冲突消失。实际选路切换或休眠唤醒也会触发自动重启并重新获取授权。 [核心网络命名空间](network_CN.md#核心网络命名空间)

如果 LAN 或 VPN 和内部链路重叠，通过 `my.proxy.coreLink` 换一组空闲私有 `/30` 和 `/64`，并一并调整各子网的宿主和核心端点。内部 MAC 是独立的本地单播地址，物理网卡仍可以独立使用 MAC 随机化。激活前记得留好上一代系统。

要退回使用宿主 TUN 的旧代次：

1. 执行 `sudo proxy-control off` 并等 **A** 就绪。
2. 停掉 `mihomo-core-network.service`，清理该服务自己的命名空间、`veth` 和记录的宿主选路条目。
3. 激活选定代次，按正常 `mihomo-on` 流程启动。

## 配置入口

| 来源 | 设置 |
|---|---|
| [machine.nix](../../system/config/machine.nix) | 用户、接口及匹配键、UID、端口、mark、网段和上游 |
| [options.nix](../../system/config/network/proxy/options.nix) | TUN、表 2022、fake-IP、探针、开机意图、`proxyOnly`、`dnsEncryption`、共享域名过滤、访客、split DNS 和新鲜度 |
| [profile.nix](../../system/config/network/proxy/profile.nix) | root 受管 DNS/TUN/profile 约定 |
| [routing.nix](../../system/config/network/proxy/routing.nix) | `runtimeRouting`、不可变 rules/proxy-only 策略及 `proxyOnlyDnsUpstreams` |
| [options.nix](../../system/config/network/options.nix) | 宿主/访客私网、逐接口访客信任/源地址、独立 socket 访客账户、宿主端口、热点、tailnet 和 Wi-Fi MAC |
| [source_worker.py](../../system/programs/mihomo/service/source_worker.py) | 受控来源下载、校验和渲染 |
| [firefox.nix](../../home/programs/firefox/firefox.nix)、[options.nix](../../home/programs/firefox/options.nix) | 原生浏览器、`networkPath`、`nvidiaAcceleration`、隐私、策略、字体和外层沙箱 |

TUN 默认值（`Mihomo`、表 2022、规则优先级 9000、内部 mark 8227/8228、fallback 优先级 32768、fd 0）由 parser、模板和健康检查共用；`tunMode=false` 切到 HTTP-only/`redir-host` 不再要 TUN，fake-IP 网络从 `fakeIpRange` 推导，别单独改消费者。

`runtimeRouting` 模块默认 `false`、本机已开，要求受控来源、本地 DNSSEC、严格加密 DNS、隔离 TUN、内核授权租约和作为 `rules` 开机默认的 `proxyOnly=false`（旧 `proxyOnly` 留给不开运行时切换的配置）。`proxyOnlyDnsUpstreams` 接认证字面地址 HTTPS 解析器且始终走远程组。已接受快照分存在 `approved/rules` 和 `approved/proxy-only` 下，带着探测参数变化时本地重渲染所需的原始 `Rule` 数据和固定节点。若缺少原始数据，请刷新来源并导入新下载的配置。

核心内部服务访问由[目标授权](proxy_CN.md#域名目标)独立管理（`localTargetCidrs` 管本地 `DIRECT`，`remoteTargetGrants` 按叶节点、核心入口、协议和端口授权远程内部地址，`nat64Prefixes` 声明已知翻译前缀；内部后缀只放行本地解析私网答案，不授节点代解析或拨号；Gost CONNECT 在核心里是 `HTTPS`，改完策略需重建并重启核心；**A** 留字面门户，**C** 阻断，原生[直连授权](egress_CN.md)各自独立）。

需要不同访客信任级别时，显式把开发网桥设为可信、只给其他访客授权必需私网服务，宿主 socket 后端则另配空闲 UID 和不重叠 subordinate 范围的独立固定账户：

```nix
my.hardening = {
  guestNetworks.virbr0.trust = "trusted";
  guestPrivateExceptions = [{
    interface = "waydroid0";
    cidr = "192.168.1.20/32";
    tcpPorts = [ 443 ];
  }];
  socketGuestUsers = [ "guestnet" ];
  socketGuestPrivateExceptions = [{
    user = "guestnet";
    interface = "ens1";
    cidr = "192.168.1.20/32";
    tcpPorts = [ 443 ];
  }];
};
users.users.guestnet = {
  isNormalUser = true;
  uid = 1100;
};
```

替换示例地址：内建网桥源地址/网关来自 `my.machine`，额外 `guestInterfaces` 须有规范且互不重叠的 `guestNetworks` 源 CIDR，仅需开放宿主服务时才加 `hostTcpPorts`/`hostUdpPorts`（限定于声明网关），IPv6 需显式 ULA 源/网关（访客公网 IPv6 仍拒），热点只有显式改 trust 才可信。先装好完整 `nft` 策略再以 `guestnet` 起 `pasta` 或 rootless Docker（Docker 用户单元会清掉受限账户继承的代理环境变量），改动身份或 UID 映射前停旧后端，撤销运行中后端的私网访问时保持身份声明、删授权并重载防火墙以切断双向跟踪流量。光改 `socketGuestUsers` 不会迁移桌面容器，这些账户走独立真实地址 DNS 路径、没有明文/split DNS 后备（见[访客边界](network_CN.md#访客与容器)）。

Wi-Fi profile 显式设的克隆 MAC 优先于 `my.hardening.wifi.clonedMacAddress`（默认 `stable-ssid` 同 SSID 保同 MAC，`permanent` 用硬件地址，`preserve` 保持当前地址）；需要协同变更时声明 `my.hardening.wifi.identities`，用 `network-identity plan UUID` 检查，关自动连接并断开后再 `apply` 或 `restore`（完整步骤、有线策略和 DHCP 状态准备见[链路身份](identity_CN.md)）。

## Hermes 容器

[`system/programs/hermes/`](../../system/programs/hermes) 集中放着 agent 配置、技能、邮件 CLI 和容器后端。后端在专用账户 user manager 里跑 `hermes-docker.service`，通过 `hermes-containers.socket`/`.service` 向 Hermes 暴露固定 Unix 字节流，私有 runtime 和数据目录保持独立权限。

| 资源 | 默认位置 |
|---|---|
| Hermes agent 数据与工作区 | `/var/lib/hermes` |
| 受限后端 HOME / Docker 数据 | `/var/lib/hermes-containers` / `/var/lib/hermes-containers/docker` |
| Hermes Docker API | `unix:///run/hermes-containers/docker.sock` |

网关和 Hermes 登录 shell 把 `DOCKER_HOST` 指到这个 `0660` socket（仅后端账户和 `hermes-container-clients` 成员可访），桌面留用自己的 Docker 入口，直接以 Hermes 跑的本地 terminal、MCP 和浏览器工具仍用宿主代理策略。后端会清掉继承代理变量并走过滤后的真实地址 DNS。**A** 允许公网 IPv4 直连，**B** 按宿主公网策略过受管核心，**C** 切断应用流量，私网/元数据/fake-IP 和宿主代理入口默认无授权，默认 Docker 网桥没有外部 IPv6 路径（其他受支持原生后端保留 UID 守卫的双栈检查）。

```sh
sudo systemctl status hermes-containers.socket hermes-containers.service
sudo systemctl --user --machine=hermes-containers@.host status hermes-docker.service
sudo -u hermes env DOCKER_HOST=unix:///run/hermes-containers/docker.sock docker info --format '{{.DockerRootDir}}'
```

全局 Docker 用户服务排除 Hermes 和专用后端账户。专用后端继承 `user.slice` 的保留端口绑定限制。

## Hermes 浏览器与终端

Hermes 用 Playwright MCP 浏览网页。`hermes-playwright.socket` 只接受 `hermes` 账户的连接，每条连接按需启动一个 `hermes-playwright@.service` 实例。每个实例都使用临时浏览器配置和 Chromium 自身的沙箱，外层的 Bubblewrap 只把 `/var/lib/hermes/workspace` 作为可读写的持久目录。浏览器沿用宿主机的网络策略，无法直接读取网关的密钥、会话、技能或 Matrix 设备库。

需要在网站上上传手机附件时，让 Hermes 把选中的文件复制到工作区。截图等文件也可以从工作区发回手机。默认生成的页面快照等文件会保留在工作区的 `.playwright-mcp` 下，结束浏览器会话时不会随临时配置一起删除。

终端仍以 `hermes` 身份在宿主运行，可以使用 `nix-shell -p` 临时加载工具。服务默认使用仓库锁定的 nixpkgs。通过终端另行启动的程序，包括浏览器，不受 Playwright 这层隔离约束。直接收发 Matrix 文件和使用 Pandoc 等本机工具不需要经过浏览器。

启动网关时，systemd 清除继承的代理和 CA 覆盖设置，并指定系统 CA 证书包。兼容模式会为网关恢复受管的 Gost 代理。联网 MCP 和浏览器工具各自使用声明的设置。`proxy-inspect --posture` 显示启动时的环境。Hermes 启动后还会加载个人配置目录下的 `.env`，其中的设置可能覆盖启动值。

## Hermes time MCP

`time` MCP 保留 stdio 接口并用 NixOS 配置的时区：stdio 桥接清掉环境后连 `/run/hermes-time/mcp.sock`（仅 root 和 `hermes-time-clients` 可访），每条连接在 `untrusted.slice` 下以 `hermes-time` 账户拉起一个 `hermes-time@.service` 实例，只能看到只读 Nix store、临时 `/work` 和仅限 Unix socket 的私有网络命名空间。

```sh
systemctl status hermes-time.socket
systemctl list-units 'hermes-time@*.service'
```

## 离线恢复

想走直连就跑 `mihomo-off`。默认 `dnsEncryption="opportunistic"` 下，**A** 中门户/DNS 恢复先看 DNS 状态和历史，确实需要时再开有界续租 override：

```sh
sudo touch /run/dns-upstream/force-plaintext
# 恢复后删除，重启也会清除。
sudo rm /run/dns-upstream/force-plaintext
```

这会放行明文 DNS 并继续扣会话预算，但越不过 **C** 的出站 guard（范围见 [DNS](dns_CN.md)）。在 `my.proxy.dnsEncryption="strict"` 下，override 会被忽略且不给明文后备（`mihomo-off` 仍切到带加密 DNS 的 **A**）——试试字面 HTTP 门户地址、换个上行，或修好 DoT 配置；若门户非得靠不可用的公网 DNS，就得事先留一个预构建好的 `opportunistic` generation 离线切过去（出差依赖严格模式前先备好，私网 split DNS 和 MagicDNS 仍按各自批准和模式运行）。

遇到系统 generation 故障起不来时按顺序恢复：

1. 从 `systemd-boot` 菜单挑旧条目（菜单保留 8 个 generation）。
2. 菜单里没有就去 `/nix/var/nix/profiles/system-*-link` 找，以 root 设回路径并装回启动项：

   ```sh
   nix-env -p /nix/var/nix/profiles/system --set /nix/store/<nixos-system-path>
   /nix/var/nix/profiles/system/bin/switch-to-configuration boot
   ```

3. 全都起不来时用 NixOS ISO 解锁挂载根目录和 ESP，再 `nixos-enter --root /mnt` 进去修。

## 配置检查

配置和依赖变更需要跑的检查都在[维护手册](maintenance_CN.md#验证)里。
