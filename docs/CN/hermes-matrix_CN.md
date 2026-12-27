# 用 Matrix 访问 Hermes

[English](../hermes-matrix.md) | 简体中文 | [网络文档](README_CN.md)

手机连上 Tailscale 后，就能用 Element X 在专属的加密房间里和电脑上的 Hermes 聊天。第一次搭建时按[首次部署](#首次部署)创建账号和房间。

电脑只在 **B 模式**下接收消息。用平时的代理开关进入 B，再用 `proxy-control status` 确认代理可用。网关会等两份数据库都就绪后再启动。如果切回直连 A、进入保护状态 C、读不到有效状态或本次开机的代理授权过期，入口就会关闭。

## 主网关与权限

`hermes-agent.service` 使用 `hermes` 账号、`/var/lib/hermes/.hermes` 和 `/var/lib/hermes/workspace`。启动时从 SOPS 加载 `SOUL.md`。长期记忆、用户资料、历史会话和技能沿用主目录。Matrix 房间有自己的会话标识，旧平台的聊天不会自动接到当前上下文。离开 B 会停止消息网关及其内置调度，本机 CLI 仍可用。

**手机可调用主网关的终端、文件读写和 MCP 工具。** 只在核对身份和设备后使用这个双人加密房间。**端到端加密止于 bot**。Hermes 可在本机保存聊天和附件，也可能把解密后的内容、记忆和工具结果交给模型提供商。请勿发送凭据或让它执行来源不明的附件。

## 在电脑上管理手机入口

想暂时断开手机时，在电脑的 Brush 里运行 `matrix-off`。即使 Tailscale 协调服务失联，这条命令仍能关闭本机的 Matrix HTTPS 入口并断开已经接入的手机请求。关闭状态会跨重启和代理模式切换保留。B 授权有效时，本机网关和调度继续运行，已经交给 Hermes 的任务也会继续。需要停掉网关时再退出 B。

| Brush 命令 | 用途 |
| --- | --- |
| `matrix-status` | 查看 B 授权、手机入口开关、服务状态和协调连接。 |
| `matrix-doctor` | 额外核对登录身份和设备地址，显示手机在线与活动状态、HTTPS 映射和 Funnel。 |
| `matrix-off` | 在本机关闭手机入口，保留其他 Tailscale 服务和设备授权。 |
| `matrix-on` | 在 B 授权有效、协调在线且设备匹配时恢复入口。用 `matrix-doctor` 确认 HTTPS 已就绪、Funnel 关闭。 |

其他 shell 可运行 `hermes-matrix status` 或 `sudo hermes-matrix doctor`、`sudo hermes-matrix off`、`sudo hermes-matrix on`。手机休眠时仍可恢复入口，只要本机网络映射中有匹配的设备。

手机显示活动时，双方仍可能在使用[缓存的访问规则](https://tailscale.com/docs/reference/coordination-server-down)。协调在线也无法证明某次撤权已生效。需要撤权时，先运行 `matrix-off`，再撤销 Tailscale 设备和 Element 会话。核对新策略及旧设备拒绝结果后再开放入口。

## 本机入口限制

[Matrix 模块](../../system/programs/hermes/matrix/matrix.nix)把 Conduit 服务器放在独立的网络命名空间里，只监听其中的 `127.0.0.1:6167`。手机通过 Tailscale Serve 访问时，入口会核对登录身份、设备地址和 HTTPS 主机名。电脑上的同一回环地址只接受版本查询和通过认证的机器人请求。

手机只能在指定的双人房间收发和撤回加密聊天消息，不能撤回加密设置或权限变更。注册、联邦、公开目录、邀请和新建房间均已关闭。附件只通过本机媒体库传输，单件上限 **20 MiB**，文件名和原始类型随加密消息传递。Matrix 禁用了推送网关、远端媒体和网址预览，Hermes 自己的联网工具仍可用。

## 更换 Hermes 昵称和头像

等 B 模式就绪后，在电脑上以普通用户打开终端，按需要选一条命令。可以只改昵称或头像，另一项会保持原样。

```sh
sudo hermes-matrix-profile --picture "$HOME/Pictures/hermes.png"
sudo hermes-matrix-profile --name "小赫"
sudo hermes-matrix-profile --name "小赫" --picture "$HOME/Pictures/hermes.png"
```

命令通过专用本机套接字修改 Hermes 账号资料，保留账号 ID、设备、房间和 SOUL。

- 昵称支持中文、日文和韩文，按 NFC 规范化后最多 **32 个 Unicode 码点**，每个普通汉字算一个。
- 图片须为当前用户可读的本地静态 PNG、JPEG 或 WebP，最大 **20 MiB、3600 万像素**。程序以调用者身份读取图片，校正方向、去除元数据，并按比例生成最长边不超过 512 像素的 PNG。
- 输入超限时，终端用英文提示重新输入有问题的那一项。重输图片路径时可用 `~/`，无需引号。直接回车可取消整次操作。在非交互式脚本中，参数无效时命令返回错误，不等待输入。

Conduit 将昵称和处理后的头像副本保存在 `/persist/var/lib/matrix-conduit`。成功后可以移走源图，后续修改无需重建系统或重启服务。打开 Element X 原房间等待同步即可。昵称和头像属于服务端可读的账号资料，旧头像可能仍留在媒体库和备份中。

## 首次部署

1. 在 [Tailscale DNS](https://login.tailscale.com/admin/dns) 启用 MagicDNS 和 HTTPS。签发证书会将完整机器域名写入[公开证书透明度日志](https://tailscale.com/docs/how-to/set-up-https-certificates)。选定不敏感的机器名后保持稳定，Matrix 身份与这个名字绑定。确认 `tailscale serve status` 及 `tailscale funnel status` 均无原有配置。已占用时先审查，不要执行 `reset`。
2. 在管理控制台用 [grants](https://tailscale.com/docs/reference/syntax/grants) 仅允许指定手机的 Tailscale IPv4、IPv6 访问工作站的 TCP 443。检查已有的全放行规则，授权会累加。保留其他必要服务各自的访问规则。这里依赖 Serve 提供用户身份，不要把手机改为没有用户身份的标签节点。禁止 Funnel，不开放宿主公网 443 或 6167。
3. `system/secrets/matrix-secrets.yaml` 由 SOPS 加密。已有初始数据时跳过创建。仅为全新的独立部署，用部署用户、当前 Hermes Python 环境和锁定的 Conduit 执行 [bootstrap.py](../../system/programs/hermes/matrix/bootstrap.py)。先不带 `--create` 测试，再在 B 和 HTTPS 可用时用 `--create` 生成密文。若同账号有多台 Android 设备，每台要授权的设备各传一次 `--phone <MagicDNS 短名>`。省略时必须只有一个符合条件的设备。脚本拒绝覆盖已有文件。初始化只在断网的私有命名空间和临时内存盘上进行，先建立独立管理员，再创建普通用户和 bot。
4. 在仓库运行 `nixos-rebuild build --flake .#lfour --max-jobs 1 --cores 2`。检查构建结果，按[正常部署流程](operations_CN.md)确认并切换系统。**首次切换后**确认 `proxy-control status` 显示 B 且已就绪，再运行以下命令。初始化只接受空的状态目录，日后重启或升级不要重跑。

```sh
sudo systemctl start matrix-seed-conduit.service matrix-seed-hermes.service
sudo systemctl start matrix-mode-gate.service
```

若仅一项初始化失败，确认对应的数据库目录尚未创建或仍为空，再单独启动对应服务。不要清空已有数据库来消除报错。路径监视器负责模式变化，每 30 秒还有一次复核。

## 同一部手机切换 VPN

手机只需访问 tailnet 时，可以直接用官方 Tailscale 客户端。要同时使用代理，先断开官方客户端的 VPN，然后打开 FlClash 的[「工具 → 高级配置 → Tailscale」](https://github.com/concord-net/FlClash/issues/3270)，启用 Tailscale 并登录同一个 tailnet，无需给订阅添加扩展脚本。

两个客户端在 Tailscale 中各有一个设备身份。要在两者之间切换，请在 Tailscale 的 grants 中分别允许这两个设备的 IPv4 和 IPv6 地址访问电脑的 TCP 443，并在 Matrix 中登记两个身份。之后切换客户端就能沿用原来的 Element X 会话。

已有部署用 SOPS 编辑 `matrix_policy`。将登录名和完整地址列表按设备分别放进 `devices` 数组，每项包含 `login` 和 `addresses`。保留其余字段。旧版顶层 `login`、`addresses` 仍可单独使用，不能与 `devices` 并存。切换系统后确认 `matrix-ingress` 已重新加载凭据。`matrix-doctor` 按策略顺序报告每台设备。只要其中一个未过期的身份在网络映射中完整匹配，协调在线且 B 授权有效，就可用 `matrix-on` 恢复入口。`matrix-off` 同时关闭两条路径。Moonlight 的[串流端口](operations_CN.md#远程桌面)单独授权。

## 手机配对与检查

在手机登录同一个 tailnet，打开 VPN。用电脑的 `tailscale status --json | jq -r '.Self.DNSName | rtrimstr(".")'` 查本机域名。在手机浏览器打开该域名的 HTTPS 地址并追加 `/_matrix/client/versions`，应收到 JSON。证书警告要先排查，勿跳过验证。

在 Element X 选择更换主服务器，填入相同的 HTTPS 根地址。通过可信的本地密码管理流程使用 SOPS 的 `matrix_owner` 和 `matrix_owner_password` 登录。打开已有的两人房间，对照 `matrix_room`、成员列表及加密标识。请勿新建 DM 或邀请其他用户。检查 `matrix_user_id` 对应的 `HERMES01` 设备，独立核对 `matrix_fingerprint`。设备自签名和双方完成验证是两个步骤。若客户端要求双方确认表情，而 bot 没有回应，就保留未验证状态，勿降低安全设置。确认身份后发送 `ping`，检查往返消息的加密标识。

```sh
proxy-control status
systemctl status matrix-conduit matrix-ingress matrix-serve hermes-agent
tailscale serve status
tailscale funnel status
ss -tlnp '( sport = :443 or sport = :6167 )'
sudo -u hermes jq -er --arg pid "$(systemctl show hermes-agent -p MainPID --value)" 'select((.pid|tostring) == $pid) | .platforms.matrix.state' /var/lib/hermes/.hermes/gateway_state.json
```

最后一条命令会核对进程编号。B 模式下应看到 `connected`，如果没有输出，先检查网关和数据库状态。Serve 应仅对你的 Tailscale 网络开放，Funnel 不得有公开映射。用 `ss` 检查时，6167 只应监听 `127.0.0.1`，在用户空间运行的 Serve 则可能不会显示。

断开手机的 Tailscale 连接，或换一台未授权的设备，再试一次版本查询，两种情况下都应无法取得版本信息。如果收到 HTTP 403，说明连接仍能到达应用，需要复查 Tailscale 的授权规则。

## 设备密钥续期与换机

每月及离开电脑前在 [Machines](https://login.tailscale.com/admin/machines) 检查电脑和手机的到期日，建议提前两周安排重新认证。下面的时间由 Tailscale 返回，带 `Z` 的时间为 UTC。空字段需回到控制台确认。

```sh
tailscale status --json | jq '[.Self, (.Peer[] | select(.OS=="android"))] | map({HostName,Online,KeyExpiry})'
```

- **电脑。** 在本机终端按 [Key expiry](https://tailscale.com/docs/features/access-control/key-expiry) 执行 `sudo tailscale up --force-reauth` 并完成登录。这会中断远程连接，不要在仅靠 Tailscale 的会话里执行。若客户端要求保留现有参数，核对原有配置再继续，勿用 `--reset`。
- **手机。** 在 Tailscale App 重新认证原账号，再连 VPN。逐台处理，每次都确认 `KeyExpiry` 更新、域名和地址未变、版本查询恢复。保留设备过期策略。设备过期只需恢复 Tailscale 身份，不要重新初始化 Matrix 或生成新的 bot 密钥。
- **换机或丢失。** 先撤销旧手机上每个 Tailscale 节点的权限和旧 Element 会话。核对新设备的登录身份、IPv4 和 IPv6，更新 grants 和 SOPS 中 `matrix_policy.devices` 对应的条目。保留其余字段。构建、确认、切换后重新启动 `matrix-ingress` 并让门禁复核，验证旧设备失效。切勿只改 `matrix_domain` 来迁移服务器。
- **证书。** [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) 管理 HTTPS 证书。证书告警时检查系统时钟、MagicDNS、HTTPS 和域名，勿手动复制私钥或关闭证书校验。

## 备份与恢复

先用平时的代理开关退出 B，确认上述 Matrix 服务和套接字全部停止。暂停本机命令行写入，成对加密备份 `/var/lib/matrix-conduit`（数据库和媒体）与 `/var/lib/hermes`（含 `.hermes/platforms/matrix/store/crypto.db`、记忆和工作区），保留权限、所有者和 SQLite 附属文件。另存 SOPS 密文、离线 Age 身份和个人 Element 恢复密钥。bot 的 `matrix_recovery_key` 用于交叉签名，无法单独恢复全部历史消息。初始密文只包含首次建房时的数据。

在隔离环境试恢复。停服后还原同一时间点的两份目录、对应的 SOPS 版本和原服务器名，确认 `/var/lib/hermes` 为 `root:hermes 0750`，其 `.hermes` 子目录为 `hermes:hermes 0700`。恢复 B 后核对设备指纹并试读历史密文。若怀疑 bot 凭据泄漏，先撤销设备、关闭入口，在受控本地环境用新设备重新完成密钥和身份验证，更新令牌、设备标识、指纹、恢复密钥及 `matrix_policy.token_hash`。保持入口关闭直至验证通过。不要向聊天、日志或命令参数复制密码和令牌。
