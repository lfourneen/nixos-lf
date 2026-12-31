# 代理核心与权限

[English](../proxy.md) | 简体中文 | [文档目录](README_CN.md)

## 受控订阅来源

本机启用了 `controlledSources=true`、固定来源信任和阻断式内容审计。可以通过本机 WebUI 或 `mihomo-source` 管理订阅。新增、修改、切换和撤销订阅都需要管理员授权，刷新当前订阅沿用现有授权。

实际下载 HTTPS 订阅和已登记 provider 的是一个无特权 worker，它会校验证书并固定公网地址；渲染器把 provider 展开成内联节点，并套上 Nix 里声明的监听、DNS、TUN 和 geodata。每个来源的 ID 唯一，来源定义和通过验证的快照都保存在 root 私有的本机目录里，具体操作流程见[来源登记](operations_CN.md#来源登记)。

下载环节强制正常 TLS 主机名校验、固定公网 socket 地址和精确批准的 HTTPS 跳转，限制单响应最多 8 MiB、合计 32 MiB 并受 worker 时限约束。默认 User-Agent 是 `clash.meta`，每个端点可以登记最长 256 字符、单行 ASCII 的 `user-agent`（跨 origin 跳转后会永久清除自定义 UA 和凭据）。YAML 别名和重复键一律拒绝。

节点域名会固定地址并保留 TLS 身份；解析失败最多丢掉 `max(1, node_count // 5)` 个节点，但如果出现非公网答案或被规则引用的空组，仍会拒绝整个候选。渲染器支持 `select`、`url-test` 和 `fallback` 分组，成员必须明确列出或引用已登记 provider：

| 字段 | 接受的值 |
|---|---|
| `url` | 延迟测试地址：HTTPS 或默认端口 80 的 HTTP，不带凭据和片段 |
| `interval` | 1–86400 秒的整数 |
| `tolerance` | 0–60000 ms |
| `timeout` | 100–60000 ms |
| `max-failed-times` | 1–100 |
| `lazy` | 布尔值 |
| `expected-status` | HTTP 状态表达式 |

不支持 `load-balance`、动态 filter、`rule-providers` 以及 provider filter/override。受控来源要求节点的数据通道必须受保护：HTTP 和 SOCKS5 须启用认证 TLS 且仅限 TCP（SOCKS5 的 TLS 保护 TCP 上的 association 协商，原生 UDP 数据报仍是明文）；Shadowsocks 须用允许的 AEAD 算法和共享密钥；VMess 须用认证 TLS 或 VMess AEAD（`alterId: 0`、允许的算法及有效 UUID）；VLESS 须在受支持传输上用认证 TLS；Trojan、Hysteria2、TUIC 和 AnyTLS 使用各自受支持的认证传输。渲染器会剔除不受支持的变体，若删完后没有可用节点或破坏了必要路由/分组就拒绝候选；受管核心也会独立复核实际应用的配置（包括恢复出来的快照）。AnyTLS 既参与 `Rule` 路由，只要节点声明了 `udp: true` 也能拿来做固定出口——它会把应用的 UDP 装进 TCP/TLS 连接里转发，所以宿主传输策略只放行到该节点的 TCP。

需要查询 DNS 获取 ECH 配置的节点（含 TUIC）不能用作 `lf-remote`、`lf-dns`、固定出口或链式代理节点，以免节点建立连接时依赖自身承载的 DNS。渲染器会识别 `ECH_OPTS` 等大小写和下划线别名。普通订阅组仍能使用这些节点，由另一条 DNS 路径完成查询。内联了 `ech-opts.config` 的节点仍可入选。受管核心加载快照时会复查固定出口和链式节点。

私有 manifest 会记下来源 ID、版本、响应摘要、转换器、策略、生成的 YAML、丢弃节点数和 geodata，并一起算进快照摘要。登记、候选和批准保存在 root 私有的 `/var/lib/mihomo-source/sources/<id>` 下，由共享 `source.lock` 保护原子的 `selected` 指针。

已批准的快照跨切换和重启保留。下载失败保留原选择，解析、审计或健康失败则保留此前授权的运行快照——所以在检查跑完之前，`proxy-status` 里的 `Active source` 可能会暂时和请求的选择不一致。

队列里的更新会在校验前、提交前分别检查当前 **B** 的完整健康证明。遇到断连时先保留运行配置，放开操作锁，等健康恢复后复核请求。来源、修订、路由或授权代次已变的请求会作废。这样一次探测超时也不会把本可延后生效的改名升级为核心重启。

应用服务会先校验下载好的候选，再决定是否打断当前核心。原始响应只改了格式或注释，且来源、策略、出口、渲染结果和资源都与已授权基线一致时，已有连接会继续使用原核心。即使一次 HTTP 探测暂时失败，这种更新也不会触发重启。监督器仍要拿到完整的新健康证明才能续租，续租期间身份中继可以继续使用同一代已确认租约的剩余时间。

受控来源启用 `auto` 刷新和强制内容审计后，健康的 **B** 在 `rules` 下可以暂缓更新节点显示名。排队应用时，系统会对照已接受快照，核对源数据、渲染结果和核心的当前选择。如果只有节点一一改名、分组内同位置的引用随之更新，`proxy-status` 会显示 `checked · node name changes deferred`，界面和现有连接继续使用旧快照。其他更新仍要通过内容审计和相应的选择检查。重载前，核心会把核对过的手选组当前值写入缓存并读回确认，避免列表重排时连默认节点也跟着换掉。

被拒的候选可以保留符合条件的运行快照。真正导入新配置时，系统先进入 **C**，再重启核心并重跑启动检查。健康探测前，协调器按暂存快照摘要复核传输防火墙。在 `proxy-only` 下，此时会装入候选的固定端点，应用租约仍处于撤销状态。没有兼容回退就停在 **C**。路由事务若中途打断，系统会保留代理意图并把未完成路由恢复到可验证状态，用 `mihomo-on` 重试即可。

当配置了两个 mixed HTTP 目标且剩余预算充足时，只要首选目标过了两秒还没跑完，监督器就会顺手拉起备用目标。请求需要同时过 HTTP 和实际路由验证，一旦发现路由违规整轮直接判失败，DNS 和 TUN 检查也照样参与授权。

在 `rules` 下，严格入口和核心健康探测走 `lf-remote`，受管加密 DNS 走 `lf-dns`，普通应用依次匹配订阅规则，兜底走 `MATCH`。三个组可能共用同一节点。DNS 有缓存时，即使上游会话已经失败，本地查询仍可能立刻返回。反过来，DNS 会话可用也不能证明严格入口或普通应用能打开网页。

本机在健康的 **B** 下约每 30 秒检查一次 `lf-dns`，有新的刷新请求时会提前复查。每轮按剩余预算测当前节点和最多三个备选，轮流覆盖订阅的不同位置。首次切到 **B** 不等这项后台巡检。成功记录保留 30 分钟，失败记录保留一分钟，历史结果只影响顺序，试切前必须重新实测。

如果 mixed HTTP 失败，系统会分别检查受管验证器能否返回真实地址，以及通过候选节点能否与固定 DoH 端点建立 HTTPS 会话。在 **C** 中，两项检查可以并行，每批最多测当前节点和七个备选，每个 DoH 目标最多等 2.2 秒，共用原来的 18 秒健康预算。上一轮已确认解析正常时，优先检查严格入口。

后台换点要求当前会话失败、备选会话成功且试切后解析通过。验证器冷启动时，如果原会话已失败，**C** 可保留刚通过会话检查的替代节点，等实际解析恢复，期间应用仍被阻断。`rules` 在 **B** 远端降级时可用完原租约，只有完整检查通过才会续租。

本机开启了 `my.proxy.recoverStrictExit` 和 `my.proxy.recoverApplicationExit`，两项在可复用模块中默认关闭。单跳 `rules` 在 **B** 健康时分别记录严格入口和默认应用的出口。核心经所选节点向 [Cloudflare 诊断接口](https://developers.cloudflare.com/fundamentals/reference/cdn-cgi-endpoint/) `one.one.one.one` 发起 HTTPS 请求，IPv4 和 IPv6 各新建两次连接。Cloudflare 能看到节点出口地址和访问时间。核心用虚拟机里只读的 [DB-IP City Lite](https://db-ip.com/db/download/ip-to-city-lite) 核对每个地址的国家或地区，城市信息只留在内存里。每组约五分钟复查一次，基准十五分钟后失效。手动选择节点或重启核心都会清除基准，重新选择同一个节点也算。

连续失败后，系统先让当前节点和最多五个备选访问同一 HTTPS 目标。名称相近的节点优先接受检查，标签不参与城市判定。如果整批都失败且时间充足，严格入口还会用另一个已登记的目标复测。

每个地址族的两次定位都要稳定。IPv4 和 IPv6 可以落在不同城市，但两者的国家或地区须相同。只有两次 IPv6 都在建立 TLS 会话前拨号失败或连接被关闭时，才可以只用 IPv4 建立基准，状态显示 `ready-ipv4`。超时、证书错误、只有一次有效响应或缺少定位资料都不能据此判为仅支持 IPv4。

原节点失败时，每轮最多比较两个可用备选。优先选各地址族城市都没变的节点，也允许同一国家或地区内跨城市接替。已核实双栈的组不能降为单栈，只有 IPv4 基准的组换到双栈后须保持双栈。比对结果五秒后失效，只对刚检查的候选和本次选择有效。

- **C** 中，同一快照、策略和 `lf-remote` 选择连续两轮出现 mixed HTTP 故障时，即使受管 DNS 暂时失败，系统也可以经备选对固定地址做 HTTPS 出口比对。解析恢复后才会试切严格入口。只有 mixed 和 TUN 实际走同一备选，且 DNS 和路由检查都通过，才会恢复 **B**。
- 单跳 `rules` 的 **B** 就绪后，系统约每分钟以桌面用户身份检查系统 DNS、普通 HTTPS、严格 Unix 中继的 `CONNECT` 和严格 HTTPS，失败时加快复查。同一选择连续两次解析正常但普通 HTTPS 失败时，系统会检查默认应用出口。只有 `MATCH` 手选组和 `lf-remote` 共有的远程节点可以参加，跳过嵌套组和自动组。试切后，桌面用户还要重新通过系统解析和普通 HTTPS。手动运行 `proxy-application-check` 只查看四项结果，应用检查也不会续签内核租约。

启用桌面检查后，双跳在 **B** 就绪时遇到节点或透明 HTTP 告警，会在下一次定时检查时尝试补测。只接收 30 秒内同一路由和入口实例的告警，距上次桌面检查至少一分钟才触发。日志中的 `epoch` 和 `after` 表示路由代次和触发原因。结果只反映采样时的桌面路径，不会换点或授权放行。

试切失败或超时会自动回滚，手动选择优先。单跳 `proxy-only` 不参加这项轮换。双跳使用下文的逐跳比对。「路由与节点」页和 `proxy-status` 会显示有多少备选通过独立检查、为什么保留原选择，以及近期的切换时间。城市判断只反映测试当时该站点看到的出口。服务商可能对不同网站使用不同地址，同一节点的公网 IP 也可能随时间变化。订阅中更早匹配的规则和你选中的自动组仍可自行分流。

`mihomo-off` 会撤销运行授权并结束当前路由代次，**A** 下路由选择显示为 `inactive`，已接受的基线留给下次启动用。开启自动刷新时，下次 `mihomo-on` 会优先复用符合当前来源修订、受管策略和渲染参数的已接受快照（记录为 `restored`），恢复时照样重跑解析、内容审计和摘要检查，并等新鲜健康证明过了才开 **B**（共享黑名单路径稳定，已校验的名单更新不会让订阅基线失效）。如果恢复的旧快照在启动观察中持续健康失败，协调器会在 **C** 里用同来源的待用下载重试一次，跳过已经因健康或审计被拒的候选；只有允许启动时拉取时才会再下载一份新候选，整个过程仍受原来的解析、内容审计和健康门约束，命令行和 WebUI 的 `mihomo-on` 都走这套恢复。协调器会合并启动和定时更新请求（在 **C** 中先攒着），在 **B** 下于同一次启动、快照、策略和路由选择连续健康 90 秒后触发下载服务；定时刷新与手动刷新走同一道门控，而在 **A** 中则会直接下载备给下次代理启动用。**B** 下下载成功后会按候选摘要排队应用（如果正忙着导入或回滚，应用服务会先等它结束、重新核对选择和摘要再试），等待和下载期间前台核心可以继续启动，`mihomo-off` 则会清空排队的下载和应用请求。更新激活和回滚重启核心前会先释放控制锁，因此 `mihomo-off` 能先切断核心回到 **A**，自动激活也会在已请求直连时拒绝再拉起代理；宿主发往核心 `veth` 的 fake-IP 路由只在代理路由开启期间保留，切到 **A** 时会一并撤掉，避免旧的合成地址继续被送进已经停掉的核心。开启运行时路由时，也可以用显式命令在 **C** 中直接应用已有下载，或在短期内核租约下抓一份新候选（见[恢复已登记来源](operations_CN.md#恢复已登记来源)）。还没有已接受基线的首次导入使用已有候选并走正常健康观察期，停掉再重启也不会豁免结构检查。

系统会对照每个来源已接受的快照审计节点身份、认证和传输变化。本机允许自动批准 `node_identity`、`node_authentication` 和 `node_transport`。在 `rules` 下还会核对 `MATCH` 和 `lf-remote` 的选择。同一逻辑服务器可以更新已验证的地址或凭据。如果所选节点消失、逻辑对端改变或无法核实选择，系统会保留原快照并提示受影响的组。

启动恢复时如果读不到当前选择，系统会检查所有可能缓存的选择和默认项。如果候选仅因此被暂缓，回到健康的 **B** 后再应用同一候选时，可以用已核实的实时选择重新审查。解析、内容审计和健康验收仍要通过。核心重启后会重新建立出口基准。

可复用模块里的 `my.proxy.subscriptionAuditAutoApprove` 默认为 `[]`（关闭自动批准）。要开启它，必须同时启用受控来源、`profileRefreshPolicy="auto"`、`subscriptionAudit="enforce"` 且已有接受基线：所有 deny 类别都得落在配置列表里，且不能有未确定的审计结果。审计会跨节点名称比对权限——只是改名而权限没变的节点沿用原判定，没有等价基线的新节点则必须同时满足三类自动批准条件；至于私网/元数据地址、跳过证书验证、明文凭据、未经许可的 `hosts` 覆盖、受保护路由变化、敏感路由双向变化以及格式错误，照样一律阻断导入。自动批准记录有效期五分钟，绑定候选、基线、来源版本、受管策略、验证器策略和审计策略；实际导入时还会再跑一遍解析、批准校验和阻断审计，之后才进入健康接受或回滚。把选项改回 `[]` 就能关掉自动批准，旧记录的校验要求不会松动（见[来源登记](operations_CN.md#来源登记)）。

固定节点地址时，若两种地址族都没有可用结果且有临时解析错误，worker 会在总时限允许时使用同一份下载和同一个网关，仅重查受影响的主机一次。已通过的地址不会重查，非公开地址和不合规的结果仍受原来的检查约束。

来源下载和节点地址固定走 `127.0.0.1:1056` 上的过滤真实地址解析器，不受 **B** 的 fake-IP 影响（只有 `mihomo-fetch` 和 root 能直连这个端口）。worker 仍会拒绝非公网答案并校验 HTTPS 证书；订阅下载、固定节点端点和 **C** 下恢复都要求原生地址，拒绝 `nat64Prefixes` 下的合成地址，不过一个地址族不通时可以改用另一族的有效答案。下载前会先校验整组地址，再在同一截止时间内重试公网地址并保留主机名和证书校验。受控来源还能为 TCP 节点保留最多两个备用公网地址：首次拨号失败或超过 250 ms 就试下一个（同一次拨号最多并发两个），TLS 保留原节点身份和证书策略，固定出口在显式选中包含这些地址的节点身份后也能用上（既有单地址授权、WireGuard relay 和原生 UDP/QUIC 继续用固定端点）。网站 TCP 拨号也按这套节奏试经本地策略验证的地址，只往最终赢出的连接发应用数据。如果没有可用答案，刷新直接失败而不回退系统 DNS。`rules` 下的新查询走基础设施 Unbound 的 DoT 路径（`unboundDotInProxy=false` 时只返回符合条件的缓存或本地答案），运行时 `proxy-only` 则走核心应用验证器（见[解析路径](dns_CN.md#受限-socket-访客-dns)）。

## 可见信息与信任

| 参与方 | 能观察的信息 |
|---|---|
| 浏览器与目标网站 | 应用内容；网站还知道账号、Cookie 和出口地址 |
| 本机 HTTP 代理/核心 | CONNECT 名称、DNS 和路由信息、明文 HTTP 内容 |
| 接入网络/DNS 服务商 | 传输地址与时间特征；解析器知道自己处理的查询 |
| 入口/出口运营方 | 相邻地址与流量时间；出口知道目标信息及明文 HTTP |
| 串通的运营方 | 更多关联信息；本机健康探测不能证明其诚实 |

状态面板会把 `controlled-fetch`、`legacy-unverified` 或未知来源与模式、路由、可用性分开展示，并列出最近刷新结果、审计分类与计数，以及上次自动批准涉及的去重节点数和时间。HTTPS 证书校验只认证下载连接本身，由于没有接入发布者签名验证器，订阅内容的发布者签名是不校验的——自动内容检查只能拦下可判定的风险，没法确认轮换是谁发起的、也不能认证发布者身份（单看域名差异分不出运营方正常轮换还是恶意替换）。TLS 保护认证后的内容，而 ECH 和独立 profile 藏不住账号、目标 IP 或时间特征，运营方也依然可以记录或串通。

启动和故障切换记录可在 `mihomo`、`mihomo-entry`、`proxy-mode` 和 `mihomo-chain-watch` 的 journal 中查看。虚拟机内的进程输出不写入宿主日志。WebUI 展示脱敏后的健康和路由摘要。

## 组件与身份

| 组件 | 身份与权限 |
|---|---|
| `mihomo.service` | 在私有网络命名空间准备快照。宿主启动器和虚拟机进程均无 capability，核心 UID 仅在出口虚拟机内持有 `CAP_NET_ADMIN` 和 `CAP_NET_RAW` |
| `mihomo-validate` | 无网络 capability 的候选解析身份 |
| 桌面控制口转发器 | 使用桌面 UID，转发受保护 Unix socket |
| 来源 broker 和下载 worker | 系统 broker 核验请求身份，受限 worker 验证并下载来源 |
| 本机 WebUI | 桌面 UID 按需启动，认证后提交有限操作 |

受管服务的配置、授权快照、日志和可写缓存归系统管理。网页关闭或桌面退出后，核心仍按当前策略运行。详见[本机授权](operations_CN.md#webui-与本机授权)。

## 兼容配置导入

系统还保留了一条显式的兼容导入路径来测试旧版配置格式——它会读取有界的桌面文件、以独立身份解析候选并保留授权与资源校验，不过当前主机默认走受控来源。

### 刷新策略

`my.proxy.profileRefreshPolicy` 默认为 `strict`（desktop profile YAML 变了就得重新开 `mihomo-on` 窗口），本机设成了 `auto`，只要代理意图还在，改过的 YAML 过完输入、解析、内容审计和摘要检查就能自动导入。YAML 没变就走普通重启并复用已授权 geodata；桌面配置单独更新不会触发导入，受管 geodata 下载也始终关闭（缺失或损坏的数据库不能自己替换），`mihomo-off` 会撤销授权并阻止直连意图下的桌面配置更新重启核心。

通过校验的候选进入 `verifying`。`profile-refresh-verify.timer` 每 10 秒复核一次，至少观察 60 秒，并取得对应摘要的新鲜成功结果后才标记为 `accepted`。观察期内连续导入仍保留上次接受的基线。如果候选已经在 **B** 提供服务，验收恰逢首次短暂失败或 `rules` 远端降级，会保持待验并复查，最多等到观察起点后 90 秒。等待不会延长内核租约。

启动导入始终走满 60 秒观察期。后续导入已有可回退基线时，若同一候选和策略的完整健康检查连续至少两次失败，可在 `my.proxy.profileRefreshFailureGraceSeconds`（默认 20 秒，范围 20–60 秒）后提前回滚。回滚会恢复基线及授权、重启 `mihomo.service` 并记录 `rolled_back`。首次导入遇到 DNS 或控制器观测失败时仍待验，明确拒绝且无回退基线时清除快照指针和授权。服务就绪情况见 `proxy-status`。**C** 下桌面只能做受限的恢复会话检查。

在 `auto` 下开机遇到候选读取或校验失败，会留住完整且仍获授权的旧快照并记为 `fallback`（没有有效回退就以 exit 78 拒绝启动），启动器始终运行 effective 快照。被拒候选的摘要 pin 留一小时（普通重启复用拒绝但不续期，受控来源开了自动批准时会按当前策略重查审计拒绝）；本次启动内，受控来源的健康失败 pin 在 `mihomo-on` 和 `mihomo-off` 后保留剩余 TTL 以免再次批准同一坏候选（两个命令都会取消待健康检查，兼容导入还会清掉自身 pin）。`/run/proxy-mode/profile-refresh.json`（`0644`）原子发布策略、最近结果、截断为 12 位的摘要、固定失败原因、时间戳、审计分类、上次自动批准以及最多 20 条历史，不包含订阅 URL、凭据、节点名、私有路径或原始解析输出。

### 内容审计

`my.proxy.subscriptionAudit` 支持 `off`、`warn`（模块默认）和 `enforce`（本机启用），由无 capabilities 的 `mihomo-validate` worker 在 `-t` 与快照提交之间离线执行（`off` 只关这层附加检查，受管解析器和摘要检查始终生效）。

审计检查节点 server 地址、`skip-cert-verify`、空组、无效组引用、YAML 键结构、`hosts` 映射和 provider 配置变化，历史比对基准是最近 settled 的 YAML（`subscriptionAuditProtectedRoutes` 声明精确域名的预期路由，首次导入也查；`sensitiveDomains` 对照已接受配置比对后缀路由；可变 provider 沿用下面的独立信任模型）。Sops 加密的 `insecure_sources` 白名单（见 [Sops 白名单](../../system/secrets/whitelist.yaml)）决定是否在解析节点地址前提前删掉启用 `skip-cert-verify` 的节点——解析失败与回环 IP 占位节点合计最多丢掉 `floor(剩余节点数 / 5)` 个（至少 1 个）。白名单每行写一个已登记来源 ID（空行和重复 ID 没关系，但文件缺失/不可读、UTF-8 无效或任一 ID 格式不对会让所有来源的清洗授权失效，把节点留给后续检查）。有意使用非公网节点端点必须声明 `my.proxy.subscriptionAuditServerCidrs`（只放行审计，不授应用访问权，组播端点始终拒绝）。

本机启用的 `my.proxy.remoteOnlyCatchAll` 会让受控来源渲染器顺着最终兜底策略及其代理组引用把 `DIRECT` 等非代理成员清掉，支持任意订阅分组名并拒绝空组和循环引用（共享分组不再提供相应手动选择，显式 `DIRECT` 规则和无关分组保留，动态 provider 路由在 `enforce` 下仍须得到确定结论）。

每次导入（含首次）都会核对 root 显式 `hosts` 白名单 `my.proxy.subscriptionAuditAllowedHosts`（默认 `{}`，不允许订阅覆盖任何 hosts）：

```nix
my.proxy.subscriptionAuditAllowedHosts = {
  "service.internal" = "192.168.1.10";
};
```

`my.proxy.sensitiveDomains`（默认 `[]`）对选定后缀沿有序的 `DOMAIN`、`DOMAIN-SUFFIX`、`DOMAIN-KEYWORD` 和 `MATCH` 规则及可静态确定的代理组做定向检查，捕捉可证明的 `DIRECT` 转代理或拒绝变化（同一后缀下混合路由、`GEOSITE`、`GEOIP`、逻辑规则和动态组保守返回 `unknown`；它不等同完整 Mihomo 路由求值，基础设施目标也不会自动加进来）。`my.proxy.subscriptionAuditProtectedRoutes` 为精确域名声明预期 `direct`、`proxy` 或 `reject` 路由（健康和延迟探测域名默认 `proxy`，订阅和更新域名须在此声明）——候选必须独立证明每个受保护路由，规则或组无法确定就过不了合规。

在 `enforce` 下，任何 deny、worker 失败或敏感/受保护路由无法确定都会阻断导入（`blocked by audit` 或 `audit indeterminate`）；`warn` 则只记录不拦。结构性警告覆盖规则或节点数大幅波动、单一 host 集中、新增明文凭据节点和大类地理路由变化，公开结果只留固定分类与计数。

## 受管 profile 与控制 API

Nix 负责声明监听、mark、DNS、TUN 和目标守卫，由受管核心在启动时加载并核对这些策略，WebUI 则开放状态查看、选节点和测速等有限操作。


重启时，如果生成配置只有系统拥有的 `mode` 和 `tun` 字段不同，就直接复用已接受快照；其他改动仍需 `mihomo-on`。Root 策略还把共享域名过滤文件、附加名单和例外塞进来：核心在 hosts/缓存/fake-IP 前查 DNS，在 TCP/UDP 拨号前查应用目标，让 HTTP/SOCKS 代解析用上和系统 DNS 完全一样的名单（内部引导查询也过过滤，但传输和目标验证范围独立；split DNS、原生 MagicDNS 和字面 IP 边界见 [DNS](dns_CN.md)）。

| 控制操作 | 受管行为 |
|---|---|
| `GET` / `HEAD` / `OPTIONS` | 桌面可查版本、配置、规则、节点、分组和提供方。常规 DNS 查询和测延迟需要 **B** 授权 |
| `PUT` / `DELETE /proxies/<name>` | 单跳 `rules` 可选点或释放选择。固定出口与双跳通过系统服务换节点，直接写控制器返回 `403` |
| 连接列表、关闭连接、日志、实时流量和调试接口 | 桌面请求返回 `403`。系统健康检查可通过私有接口读取连接和日志 |
| `PATCH /configs` | 空补丁、`mode` 或 `tun` 返回 `204` 且不应用；含其它字段返回 `403` |
| `PUT /configs` | 返回 `204` 但不应用（桌面配置重载路径不能替换系统渲染配置） |
| 其它写操作 | 默认拒绝 |

核心固定使用 `rule` 模式。桌面接口默认拒绝未列出的操作。禁用规则、更换提供方数据、修改存储、重启和升级等操作在两个控制接口上都被禁止。系统通过 Unix 套接字的对端凭据区分 root 和桌面请求。单跳和双跳使用相同的权限检查，包括经虚拟机转发的请求。

桌面节点、分组和 provider 延迟测试都打向 `my.proxy.delayTestUrl` 指定的精确 HTTPS 端点（控制器把 Verge 内置回退 URL 映射到那里，单次拨号最多等 10 秒、批量调度最多 30 秒，只算 HTTP 成功响应，分组和 provider 批量请求跳过内置直连适配器）。桌面主动查 DNS 和常规延迟测试需要当前 **B** 授权，授权到期或撤回时控制器会取消在途请求（**C** 中仍可看状态并进行下述受限检查，root 经私有 Unix 入口发的恢复查询只用配置的探针域名）。受管核心使用统一延迟（能复用连接跑第二次请求时就报第二次耗时，恢复探针拿到首个成功响应就结束，新建应用连接的首包仍受冷 DNS、拨号和首次 TLS 握手影响）。本机延迟测试用 `https://www.gstatic.com/generate_204`，若同一轮监督器探测证明主站挂了而 `my.proxy.delayTestFallbackUrl` 经预期代理能通，桌面延迟测试可在该证明的 60 秒窗口内改用备用站（可用 `proxy-status` 看桌面延迟测试授权，等租约恢复后重测）。桌面延迟测试共用 64 个拨号槽位（每秒 64 次、突发 128 次，最多四个分组/provider 并行、每批最多 32 个拨号，所有批次共用 48 个槽位），自动延迟测试另用 10 个槽位（每秒 10 次），root 直连 Unix 控制器的健康探针有独立配额，固定出口延迟测试期间保留已选节点。

对受管代理组测延迟时，核心会保留 `url-test` 和 `fallback` 组的手动选择及缓存值，即使客户端省略 `keep-fixed` 或传入 `false` 也不会清空。

`rules` 的 **C** 有独立的恢复延迟检查。控制器核验当前阻断策略、代理意图和核心代次，只通过已批准的远程节点连接固定 IP 的 DoH 端点。每秒最多启动 32 次，最多同时 32 次，单个组批次最多 24 个并行任务，批次上限 35 秒。结果表示建立会话并收到首次响应的耗时，不写入普通延迟历史，不能授权应用联网。切换代次或撤销代理意图会取消检查。

WebUI 的上下行测速经受管节点访问固定的 HTTPS 目标 `speed.cloudflare.com`。规则模式由核心直接使用指定的远程节点，固定出口模式则由独立进程临时获准连接一个已审核候选。测速保留证书和目标地址检查，不跟随重定向。下载要收足预定字节，上传只发送临时生成的随机数据并等待成功响应。测速不改变选路，也不写入延迟历史或授权证明。配对失效、授权到期、切换来源或路由时停止测试。[操作说明和流量预算](operations_CN.md)列出了单节点和批量样本大小。


启动时，如果多个 `url-test` 或 `fallback` 组按相同顺序使用同一批静态节点，且测试地址、超时和成功条件一致，各组会共用每个节点的首次成功结果。比如两个组都含 120 个节点，首测全部成功时只会调用 120 次节点延迟测试。首测失败的节点仍由另一组复测，两个组各自选路，后续按各自的周期和懒加载设置运行。重新加载策略会取消旧的共享测试。手动测速、会话诊断和健康授权探测各自发起请求。

## 兼容模式的订阅信任

`my.proxy.subscriptionTrust="source"` 把 proxy provider 当作可信的可更新来源，`"fixed"` 则禁用 provider 让内联节点全部进授权 YAML 快照。预检会统计内联节点数、provider 数、来源主机和证书校验选项而不暴露订阅 URL 和凭据（启用受控来源时跑 `sudo proxy-control preflight` 读取 root 所有的来源状态）。

受控来源之外的兼容导入由全局 merge 脚本过滤掉启用 `skip-cert-verify` 的内联节点及分组引用（没了 provider 成员的空组直接终止生成），核心在跑完 per-profile 扩展和 provider override 后也会拒绝绕过证书校验。请给节点配好可信证书或 CA（可变 provider 配 `remoteTargetGrants` 还要开 `allowDynamicRemoteGrants=true`）。预检核对配置、资源和受管解析器，provider 内容则由核心在加载和刷新时校验，快照里的 `proxies/` 链接指向可写的 `/var/lib/mihomo-core/proxies/`（HTTP provider 先读缓存、被拒再拉远端，刷新被拒就留住上次节点和缓存，初始化失败保留 fallback payload，正间隔自动重试）。快照快速检查会比对文件身份、权限、大小和 `ctime`/`mtime`，授权变化、元数据变化、每 60 秒间隔、启动/导入以及看不到启动身份的沙箱都会触发完整 SHA-256 校验，快照文件和验证记录只有 root 能写。

## 路由策略

本机启用了 `my.proxy.runtimeRouting=true`，不用重建系统就能在两个 **B** 路由子模式间切换：

```sh
mihomo-routing rules
mihomo-routing proxy-only APPROVED_NODE_ID
```

从 **A** 出发时，先运行 `mihomo-on` 授权启动代理。切换 `rules` 和 `proxy-only`、开关双跳、切换身份入口或出口的跟随设置都需要系统授权。控制服务先核对当前路由，授权后重新检查会话和选点。路由不变时，换节点、编辑备用列表和自动接替都无需管理员确认。**B** 和保留代理意图的 **C** 下，同一桌面账号中的其他程序也能提交可用节点选择，切换可能中断现有连接。

CLI 会输出生效模式或失败原因。`proxy-status` 会显示路由选择、事务代次、核心模式和协议覆盖。两种路由都会把核心设成 `mode: rule`，由 Mihomo 执行渲染后的规则表。

`rules` 保留订阅分流（国内 `DIRECT`、profile `REJECT` 和受管探针规则），而运行时 `proxy-only` 会把所有受支持的应用流量——原生 TCP/UDP、显式代理、严格 Firefox 和两个 DNS 验证器传输——全部绑死到已接受来源远程兜底组里的唯一一个固定叶节点（自动测速、fallback 和规则分组选择都换不掉它，最终适配器仍拒 `DIRECT`/`COMPATIBLE`，原规则、分组和所有固定节点另行保存以便切回 `rules` 时恢复）。

用 `mihomo-node list --fixed` 列出候选，再用列表里的完整 ID 执行 `mihomo-node use APPROVED_NODE_ID --fixed`（底层是 `sudo proxy-control egress list` 和 `sudo proxy-control egress APPROVED_NODE_ID`）。首次进入严格模式时显式选定已接受的出口。换出口会经过 **C**、关掉旧 TCP 流和 UDP association 并要求新的完整健康与授权证明（重选已就绪的同一 ID 幂等，节点挂掉则停在 **C** 而不自动换节点）。出口 ID 绑定完整的固定节点定义（连同 `egress_requested` 和 `egress_epoch`），在本次启动的 off/on 和切回 `rules` 后都会保留，重启清除。来源改了所选节点的地址、凭据或传输后，得先在 `rules` 里接受更新再选新 ID；同样地，如果系统重建换掉了当前策略或健康产物导致旧代次选择滞留，跑一下 `mihomo-routing rules` 开启新事务，再用 `mihomo-node list --fixed` 重选即可。

`proxy-status --json` 在严格选择下报 `capabilities.egress="fixed-leaf"`，`capabilities.udp_declared` 显示所选适配器的 UDP 声明（不支持为 `unsupported`，否则为 `not-probed`；IPv6 仍看节点，不支持的请求不会转到别的叶子或 `DIRECT`）。需要主动测 UDP 的话，可以把 `my.proxy.udpHealth.address` 和 `my.proxy.udpHealth.port` 设成已批准的公网字面 UDP 回显端点：透明 `proxy-only` 就绪后每两分钟以普通桌面进程身份发一个随机数据报，在 `capabilities.udp` 里报 `verified`、`no-reply` 或 `error`（150 秒过期，只供诊断，不影响租约、自动刷新和选点）。`capabilities.remote_nat="not-measured"` 提醒你同一节点对 TCP/UDP 或不同目标仍可能用不同的 NAT 地址。

每次切换都会先进入 **C** 并撤销 **B** 授权，关闭旧核心和中继连接，再用选定的策略重建命名空间。核心通过解析、内容审计、监听、路由、DNS 和 TUN 检查并取得新 **B** 授权后，事务就会返回。Gost 和宿主 DNS 各自恢复，需要等两者均可用时可以执行 `proxy-control wait proxy`。核心失败时保留所求模式并停在 **C**，已就绪且快照仍匹配时重复选择会复用正在运行的核心。 [就绪状态与诊断](operations_CN.md#状态与定位)

未启用双跳时，`mihomo-off` 切到 **A** 并保留路由选择，供下次 `mihomo-on` 使用。已启用双跳时，`mihomo-off` 会清除双跳选择并把路由重置为 `rules`。重启会把路由选择重置为 `rules`，由 `bootMode` 决定开机进入 **A** 还是请求代理。

`proxy-only` 要求当前来源修订已有本地接受快照且节点地址已固定为字面 IP，新修订得先在 `rules` 跑通健康接受再离线进严格模式。切换和严格启动都不需要直连 DNS 或拉订阅（应用和 worker DNS 都经远程加密传输拿本地验证结果，见 [DNS](dns_CN.md#b受管-mihomo-dns)），同时禁用 LAN、组播、时间同步、Tailscale 和入站服务回复，只留限定的 DHCP、NDP 和必要传输错误（见[严格出口](egress_CN.md#proxy-only-出口)）。可复用模块里 `runtimeRouting` 默认为 `false`（启用它要求受控来源、隔离 TUN、本地 DNSSEC、严格加密 DNS 和内核授权租约，且使用时保持旧构建期 `proxyOnly=false`）。

### 隔离后端

规则路由和仅代理都使用 MicroVM，要求 x86-64 宿主支持 KVM 和 TUN。**A** 下两台虚拟机都停止。单跳只启动出口，分配 2 个 vCPU 和 768 MiB 内存。双跳再启动入口，分配 1 个 vCPU 和 512 MiB 内存。这是客体配置额度，宿主进程、探测和缓存还有额外开销。

宿主负责路由策略、防火墙、外部健康检查和授权租约。每台虚拟机有独立内核和网络命名空间。出口运行 Mihomo、TUN 和本地 DNSSEC 验证器，入口只提供配置指定的 TCP 隧道。各自只收到本角色的密封配置，不挂载宿主目录。仅单跳出口使用单独的 64 MiB 缓存盘。候选节点探测和测速的短时进程仍在宿主受限网络命名空间内运行。两条浏览器路径共用出口虚拟机。

双跳只接受具备传输保护的节点。使用 AnyTLS 时，出口虚拟机与远端出口节点建立 TLS 会话，入口转发这条会话的字节流。虚拟机之间没有额外的加密隧道。入口能获知远端出口地址、流量大小和时序。出口虚拟机只接收入口对已有连接的回包，宿主管理使用另一条专用链路。宿主及其管理员属于信任边界，有权限的宿主进程可以观察或中断传输。访问网站仍应使用 HTTPS，匹配 `DIRECT` 的流量按规则直连。

在 `proxy-status --json` 的 `isolation_backend` 字段或 WebUI 的「路由与节点」面板查看隔离方式。虚拟机故障时保持阻断，直到路径重新通过健康检查。在 **B** 或 **C** 执行 `mihomo-off` 可恢复直连和网络门户。

升级前先执行 `mihomo-off`，确认进入 **A**，保留一个已验证的 NixOS 系统代次供回退。在仓库中运行 `sudo nixos-rebuild boot --flake .#lfour` 并重启。重启后从 **A** 开始，路由选择重置为 `rules`。重新选择需要的路由并等健康检查通过。

### 订阅双跳

在 WebUI 的「路由与节点」页用同一个面板设置路由模式和跳数。先选「规则路由」或「仅代理」。不勾选「链式代理」时，规则路由沿用订阅规则，仅代理需要选一个固定出口。勾选后，两种模式都可以指定入口、出口和各自的备用节点。顶部显示当前状态，底部会预览待应用的更改，确认后才切换。

从已审核的本地订阅中选择两个不同的 TCP 节点。当前订阅提供路由规则，其他订阅可以提供节点，前提是当前登记版本已在本机通过健康验收。终端用 `--chain list` 列出的完整 ID，可以在同一条命令里指定路由模式、两跳和 `--identity-exit IDENTITY_ID`。省略路由模式就沿用当前选择。

```sh
mihomo-routing --chain list
mihomo-routing rules --chain on ENTRY_ID EXIT_ID
mihomo-routing proxy-only --entry-backup ENTRY_B --exit-backup EXIT_B --exit-backup EXIT_C
mihomo-routing --identity-exit IDENTITY_ID --identity-backup IDENTITY_B
mihomo-routing --identity-entry PRIVATE_ENTRY_ID --identity-entry-backup PRIVATE_ENTRY_B
mihomo-routing --identity-entry follow
mihomo-routing --exit-backup none
mihomo-routing --identity-exit follow
mihomo-routing rules
```

**返回单跳并保留代理。** 取消勾选「链式代理」，选择模式后点「返回规则路由」或「返回固定出口」。终端用 `mihomo-routing --chain off` 沿用当前模式，回到仅代理时会复用之前仍有效的单跳出口。也可以用以下任一命令同时指定模式。固定出口的 ID 从 `mihomo-node list --fixed` 获取。

```sh
mihomo-routing rules --chain off
mihomo-routing proxy-only SINGLE_ID --chain off
```

宿主将入口流量限制在 `lf-mihomo-entry` 内，仅可连接每条链获准的入口节点。`lf-mihomo-core` 中的出口路径通过私有 TCP 中继连接选定的第二个节点。开启双跳后，`rules` 仍保留明确的直连和拒绝规则，兜底组沿用单跳的 `remoteOnlyCatchAll` 设置。应用该策略后，如果规则引用的组仍混合直连和代理，系统会拒绝启用双跳。两种模式都会阻断需要代理的 UDP，`proxy-only` 下应用和受管 DNS 都走双跳。两个节点可能属于同一运营方，也可能共用公网 IP。

Firefox Identity 默认跟随系统链。勾选「Firefox Identity 独立出口」可共用系统入口，再勾选「身份浏览器使用独立入口」可单独指定身份链的两跳。终端可以在同一条命令里提供 `--identity-entry` 和 `--identity-exit`。`--identity-entry follow` 恢复共用入口，`--identity-exit follow` 恢复完全跟随。

两条链共用两台虚拟机，每条链有自己的固定 TCP 中继和出口连接。独立模式下，两条链分别使用自己的入口、出口凭据和 DNS 路径。身份浏览器还需要独立的 HTTPS 证明。运行 `proxy-status --json` 可核对 `chain` 和 `identity_ready`。仅身份链故障时，身份浏览器断网，系统链仍可使用有效授权。共用入口或系统链失效时，**C** 会同时阻断两者。

**先测再选。** 在已配对且 **B** 就绪或 **C** 阻断策略已确认时，勾选「链式代理」，点「浏览节点」或向下滚动到「双跳节点」。选择测试位置后，直接点任一行的「测延迟」或「测速」。入口可以先测再选，每个被测入口都能看到本机公网 IP。当前出口、原始出口和备用出口受保护。测试出口前，先选好这条链的入口。独立身份出口会经对应的身份入口测试。选好节点后仍需在上方应用更改。

「全部测延迟」和「全部测速」并行测试列表中符合条件的节点。控制台可并发发起 4 个请求，每个延迟请求最多包含 12 条路径，测速最多同时传输 3 个节点的样本。可以先按名称、订阅、协议或城市筛选，确认框会列出测试数量和测速流量上限。点「停止测试」保留已完成的结果。主节点和手选备用旁边也能单独测试。

双跳延迟测的是沿所选路径建立 HTTPS 会话并收到受管 DoH 端点首次响应的时间。首选失败时，若配置了备用目标，系统会沿同一路径再试一次。每个目标单测最多等 4.5 秒，分组测最多等 2.5 秒。「备用 DNS 目标」的耗时只计成功的那次尝试，旁边保留主目标失败原因。

在 **B** 下可以直接点「网页复测」。它沿同一路径向配置的网页目标发送 HTTPS HEAD，本机默认访问 `www.gstatic.com/generate_204`。解析使用当前受管 DNS，之后最多等 8 秒，只接受 2xx，不跟随重定向。网页和 DoH 会话的结果并列显示，两项都不会触发换点或放行。**C** 下仍可测 DoH 会话延迟和上下行速率。

测速会访问 `speed.cloudflare.com`，最多下载 1 MiB、上传 0.5 MiB，另有协议开销。结果按入口和出口组合显示，核心或订阅更换后要重新测。测试不会提交路由，自动接替仍须验证已核实的地址族和 DNS。

**C** 中连续五轮失败且没有合格接替路径时，监督器可按原线路重启虚拟机。当前故障须是节点无响应，双跳也接受同轮出现 mixed HTTP 和验证器解析失败的情况。两次重试至少间隔十分钟，手动测试持有探测锁时会推迟。没有有效基准就保留原选择，完整健康检查通过后才放行应用。

**定位故障。** 面板顶部显示最近一次逐跳检查及时间。入口无响应时，下游可能只显示「受入口影响」。入口正常时，系统出口和身份出口会分别显示 IPv4、IPv6 或 DNS 问题。发生故障后，即使备用已接替，「上次异常」仍能查到已定位的节点。

「身份出口 · IPv6 探测超时」表示经入口和身份出口的 IPv6 观测未在时限内完成，IPv4 观测成功。探测失败不会改走直连，单凭超时也无法判断真实 IP 是否泄露。Firefox Identity 当前是否放行看它自己的状态行。

`proxy-status --json` 中的 `chain_checks` 和 `chain_fault` 分别对应逐跳检查和最近一次可定位的故障。用 `journalctl -b -u mihomo-chain-watch -g 'chain diagnosis'` 查看故障时的角色和检查类别。日志中的 `entry` 和 `exit` 对应系统链，`identity_entry` 和 `identity` 对应独立身份入口和出口。日志不记录节点名和公网 IP。

**自动切换和手选备用。** 每个角色都以首次手选的节点为准。系统先试同一已审核订阅中服务器同城的节点，再试同一国家或地区的其他城市，最后按添加顺序试符合条件的手选备用。不同角色不能共用端点。系统会核对原始域名、固定地址和备用地址，跨订阅也一样。不同端口可以共用一个 IP。

在 WebUI 的每个角色下添加或移除备用，也可以在终端重复使用对应的 `--entry-backup`、`--exit-backup`、`--identity-entry-backup` 或 `--identity-backup` 选项。提交的列表会替换该角色原有的备用列表，传 `none` 清空。更换主节点时请重新指定备用。单独切换路由模式或自动接替会保留原来的基准和备用顺序。

**城市怎样判定。** `mihomo-routing --chain list` 和「路由与节点」页分别显示服务器城市和首次实测的 IPv4 出口城市。两者可能相隔很远。系统用本地 [DB-IP City Lite](https://db-ip.com/db/download/ip-to-city-lite) 分别比较候选服务器与原服务器、实测出口与原出口。每一对都必须在同一国家或地区，香港按全港处理。定位资料缺失时，节点名称不能代替实测。

在健康的 **B** 下，每个角色都通过自己的路径连接 Cloudflare 的 HTTPS trace 服务。每个地址族的两次新连接须看到稳定的地址，国家或地区代码须与本地定位一致。IPv4 和 IPv6 同一国家或地区但城市不同会显示 `family-mismatch`，仍可建立基准。仅核实 IPv4 的条件与单跳相同，已有双栈基准不能降级。正常每五分钟复核一次，十五分钟后须重新取样。原始地址只在内存中比较，关闭双跳会清除运行目录中的定位基准。

后台复核当前系统出口和身份出口时，定位和受管 DoH 会话同时开始，共用 4 秒。主端点成功就跳过备用端点，定位失败则取消未完成的会话。两项都通过才能更新基准。日志里的 `dns_reason` 只说明这次会话探测失败的原因，应用解析是否正常可用 `proxy-application-check` 复测。候选试测和 **C** 中的复验仍先检查出口地址，再联系 DoH 上游。

**故障时的检查。** 自动候选和手选备用都要覆盖已经核实的地址族。入口候选会看到本机公网 IP。系统入口在 **C** 中试测。只有独立身份入口故障时，身份链保持阻断，系统链可凭有效的 **B** 授权继续工作，探测进程临时获准测试候选入口。每次换入口前须经它验证所有依赖该入口的出口，换出口前须经对应入口检查候选。每条出口路径还须与受管 DoH 上游建立 TLS 会话。重建链路后，系统在 **C** 再次核对试测地址和国家代码，常规健康检查通过后才恢复 **B**。

`proxy-status --json` 的 `chain_recovery` 显示上次比对时间 `at`、角色和结果。`unavailable` 表示观测不完整，`unknown-city` 表示无法确认城市。无法建立基准或用完候选后，重试从 30 秒逐步延长至五分钟，`next_retry` 给出下次尝试时间。进入 **C** 或身份链失效时会提前复查。

用 `journalctl -b -u mihomo-chain-watch -g 'chain probe'` 查看地址族、DNS 会话和比对结果。`phase=candidate` 表示自动候选，`phase=reserve` 表示手选备用。日志省略地址、城市、国家代码和凭据，五分钟内相同的结果只记一次。

如果双跳启动前就被拒绝，运行 `journalctl -b -g 'mihomo chain preflight'` 查看桌面预检结果。`ambiguous-chain-rules` 表示存在无法确定唯一动作的规则组。`overlapping-chain-endpoints` 表示所选节点共用服务器地址和端口，需要换一个节点。

导入或刷新订阅、切换规则来源或进行单跳批量测速前先关闭双跳。撤销运行中任一跳的来源会阻断流量并停止两侧服务。双跳和 WireGuard 出口不能同时启用。

**退出代理。** 在 **B** 或 **C** 执行 `mihomo-off` 并完成系统授权。系统先保持阻断，停止两侧服务，撤销旧授权，清理临时凭据、专用链路和 TUN 路由，再恢复 **A** 的直连及网络门户访问。双跳选择随退出代理或重启清除，路由恢复为 `rules`。单独执行 `mihomo-routing --chain off` 会保留代理服务。

### 包含真实 ping 的 WireGuard 出口

配好 `my.proxy.ipTunnel` 后，运行时 `proxy-only` 会切到受控的 WireGuard 出口：系统 DNS 返回本地验证过的真实地址，`ping 域名` 和 `ping IP` 都能发原生 ICMP echo，核心和严格 Firefox 则共用同一 WireGuard 对端上的固定 SOCKS5 relay（由对端在 IP 层转 ICMP 并发起代理 TCP/UDP）。切换前先把两端配好：

1. 在远端为客户端配好 IPv4 和 IPv6 两条隧道主机路由、开启双栈转发并放行相关 ICMP 错误（包括 IPv4 需要分片和 IPv6 Packet Too Big），让远端转发的 echo 和 SOCKS5 relay 在每个地址族用同一个公网源地址。
2. SOCKS5 relay 绑在隧道内可达的公网字面地址上（可以和 WireGuard 外层端点共用地址），远端防火墙只放行 WireGuard 接口和客户端地址访问它，SOCKS5 UDP association 须返回配置里的 relay 地址和固定端口；把该节点以 `udp: true` 登记进来源的远程兜底组（仅作 WireGuard 出口固定叶子用，兜底组里还得留另一个可达节点用来做首次来源接受和 `rules` 模式）。
3. 在客户端声明外层端点、对端公钥、客户端地址、relay 以及远端之后的两个受控公网 echo 目标，客户端私钥放在仅 root 可读的运行时文件（比如 sops 密钥）里：

```nix
my.proxy.ipTunnel = {
  endpointAddress = "<对端公网地址>";
  endpointPort = 51820;
  listenPort = 51821;
  publicKey = "<对端 WireGuard 公钥>";
  privateKeyFile = config.sops.secrets."wireguard-exit-key".path;
  clientIpv4 = "172.31.77.2";
  clientIpv6 = "fd42:77::2";
  relayAddress = "<relay 公网地址>";
  relayPort = 1080;
  probeIpv4 = "<受控 IPv4 echo 目标>";
  probeIpv6 = "<受控 IPv6 echo 目标>";
  mtu = 1380;
};
```

应用配置后跑 `mihomo-routing proxy-only APPROVED_NODE_ID`（`mihomo-node list --fixed` 会列出该 relay 上兼容的叶子）。内核路由、双栈 echo 以及原有应用和 DNS 检查全过后，`proxy-status --json` 会报 `capabilities.icmp="verified-dual-stack"`（隧道挂了就停在 **C**，`mihomo-routing rules` 和 `mihomo-off` 会删掉 WireGuard 接口和路由）。状态里会按地址族显示当前的 WireGuard 健康阶段（双栈都挂时还会报近期是否有握手），每个地址族在同一预算内可重试一次，双栈全过才发或续租；如果旧策略还处于选中状态，先跑 `mihomo-routing rules` 恢复事务再选新出口。

## 域名目标

受管核心在两种模式下都关闭嗅探，缓存的桌面配置也遵守这一设置。域名路由使用显式目标和 fake-IP 映射，ECH 掩护 SNI 不能替代拨号目标。字面 IP 走 IP 规则，除非 `rules` 从[真实地址应答](dns_CN.md#b受管-mihomo-dns)还原了域名。详见[浏览器 ECH 发现](browser_CN.md#ech-发现与代理兼容)。

[target_guard.go](../../system/programs/mihomo/mihomo/guard/target_guard.go) 在 TCP/UDP 出站前校验应用目标。公网域名必须在核心本地解析出非空、全部为公网的答案（解析报错可重试一次）。TCP 会在选中的叶节点交错试最多 8 个已验证 IPv4/IPv6 候选（单次上限 2 秒、总截止 6 秒），每个候选都得过该叶子的出站授权——节点只收固定 IP、自己不解析域名，UDP 则为整个 association 固定单一目标。`privateTargetDomains` 里的内部后缀和已认证 MagicDNS 后缀允许拿私网答案，但照样得走本地解析、固定地址和出口授权（后缀本身既不建解析路由也不绕过共享过滤）。拨号报错就试下一候选，直到连上交付连接（乐观确认或单向代理协议以隧道建立为成功点，回退到此结束）。

### 本地与远程授权

授权在实际选中的叶节点执行（覆盖嵌套、fallback 和负载均衡组）。就算把远程适配器起名叫 `DIRECT`，也不会拿到直连权限；受管解析器把核心钉在 `rule`（WebUI 开不了 Global 或 Direct），`proxyOnly` 也会独立拒绝应用 `DIRECT`。

| 到达核心的目标 | 本地 DIRECT | 远程代理 |
|---|---|---|
| 公网字面 IP 或已验证公网域名 | 允许（但 `proxyOnly` 可拒绝 `DIRECT`） | 允许 |
| 私网/CGNAT/loopback/ULA/链路本地字面地址，或已批准内部后缀的私网答案 | 必须匹配 `localTargetCidrs` 且来自宿主入口 | 必须匹配 `remoteTargetGrants` |
| 清单内元数据端点、未指定、组播、选定保留/过渡地址或原始 fake-IP | 拒绝 | 拒绝（授权条目也不能放行） |
| 已知 NAT64 翻译地址 | 内嵌 IPv4 必须通过公网地址检查 | 同左（不能授权内嵌私网目标） |

`localTargetCidrs` 默认包含共享本地/私网范围，对应宿主入口（`HTTP`、`HTTPS`、`SOCKS4`、`SOCKS5`、`REDIR` 和 `TUN`；访客 `TPROXY` 没有默认本地权限）。设为 `[]` 可以去掉这项核心权限，但不影响原生宿主防火墙、访客转发或 **A** 的 Gost 直连透传。

远程授权默认为空。确实要访问节点所在网络里的服务时，写明精确叶节点名、规范 CIDR、核心入口、传输协议和端口：

```nix
my.proxy.remoteTargetGrants = [{
  proxy = "Office node";
  cidr = "10.20.30.40/32";
  inlets = [ "SOCKS5" ];
  network = "tcp";
  ports = [ 443 ];
}];
```

这条授权针对实际选中节点网络里的该 IP。如果要用域名，先声明内部后缀，再通过已授权的 `hosts` 或核心解析器提供答案。入口要按核心实际收到的流量填写，Gost 转发的 `CONNECT` 会进入 `HTTPS`，从 Gost 透明入口进来的连接也一样。

对已登记来源发放授权时，可以把 `binding.source` 设为来源 ID，把 `binding.peer` 设为已审阅的对端指纹。`mihomo-diff` 会列出各条授权对应的已接受和候选对端、配置的绑定及不匹配原因。支持内联 VLESS、VMess 和 Trojan 的普通 TCP Reality 或 TLS 叶证书固定，以及带 TLS 叶证书固定的 TCP HTTP 和 SOCKS5。核心在发送私网目标数据前核验对端。认证对端相同的地址轮换可以继续使用授权，来源或对端变更时暂停该条授权，快照能否接受仍由原有订阅审计判定。`binding` 默认取 `null`，授权按叶节点名匹配。

复用 UDP association 时，每个新目标都要核对该 association 的实际叶节点和已验证身份。已有映射也会逐包核对入口、目标端口和出口授权。修改授权后重建并重启核心，新连接会应用新的策略。

### 地址类别与模式

IPv4-mapped 地址在授权前会规范成 IPv4，带 zone 的 IPv6 字面地址直接拒绝，不可授权的元数据清单包括 `169.254.169.254`、`169.254.170.2`、`100.100.100.200` 和 `fd00:ec2::254`。系统始终识别 `64:ff9b::/96`，`nat64Prefixes` 可声明额外的 [RFC 6052](https://www.rfc-editor.org/rfc/rfc6052.html) 翻译前缀（长度限 32、40、48、56、64、96，重叠取更精确前缀）——内嵌公网 IPv4 可用，私网、元数据和合成目标直接拒绝，本地用途 `64:ff9b:1::/48` 除非显式声明否则也拒绝。fake-IP 池只是路由身份，绝不能成为实际出站目标：必须先靠有效映射还原出域名，再走过滤、解析和授权（缺失映射或真实 DNS 答案里混进合成目标一律拒绝，自定义池也受此约束）。

这些规则管的是到达核心的应用流量（通常在 **B** 下）。**A** 下的 Gost 和原生 socket 走 **A** 的防火墙策略并保留字面 HTTP 门户访问；**C** 则在核心前面就把普通应用拦下了，本地和远程授权都放行不了。内部引导、代理端点传输和已认证 MagicDNS 各有独立的基础设施权限，按规则路由的 DNS 不继承它们，原生 LAN 和访客转发也各有各的策略；核心只管自己的私有网络命名空间，宿主机归 root 服务管。

## Gost 生命周期

[relay.nix](../../system/programs/gost/relay.nix) 跟随模式的原子状态，绑定前回收旧进程、不用 `SO_REUSEPORT`、要求每端点唯一监听并限制文件描述符、内存和任务数。**B** 下它信任监督器健康结论并用被动 socket 观测（加自连接检测兜底）核对 mixed 监听身份，而不去主动连透明入口。relay 还兼容带有效端口的裸数字 IPv6 CONNECT，同时保留 Go HTTP framing 和缓冲中的隧道数据（客户端尽量还是用标准 `[IPv6]:port`）。Gost 仅通过 store 绝对路径调用，不放进系统 `PATH` 或 `initrd`，源码和打包定制见[维护手册](maintenance_CN.md)。
