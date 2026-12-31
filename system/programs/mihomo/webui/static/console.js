"use strict";

const titles = {
  overview: "网络概览",
  sources: "订阅管理",
  routes: "路由与节点",
  settings: "界面设置",
};

const terms = {
  rules: "规则路由",
  "proxy-only": "固定出口",
  applied: "已应用",
  activated: "已应用",
  accepted: "已接受",
  registered: "已登记",
  selected: "已选择",
  queued: "已排队",
  scheduled: "按计划检查",
  "paused-chain": "双跳期间暂停",
  "waiting-stable": "等待代理稳定",
  "waiting-health": "等待代理通过健康检查",
  "waiting-protection": "等待解除网络阻断",
  pending: "待验证",
  staged: "已暂存",
  ready: "就绪",
  protected: "受保护",
  preparing: "准备中",
  verifying: "验证中",
  downloading: "下载中",
  fetching: "正在获取订阅",
  retrying: "暂时失败，正在重试",
  downloaded: "已下载",
  discarded: "请求条件已改变，已丢弃",
  deferred: "已推迟",
  "names-deferred": "仅名称变化，沿用当前连接",
  "exit-deferred": "更新可能改变出口，保留当前配置",
  fallback: "保留原配置",
  restored: "已恢复通过验收的配置",
  "authorization-required": "上次导入需要管理员授权",
  "choice-missing": "原选择不在候选中",
  "peer-changed": "逻辑对端已改变",
  "group-unconfirmed": "无法确认原分组",
  "group-changed": "分组已改变",
  "members-changed": "无法保留全部缓存选择，组成员有变",
  "default-changed": "默认选择已改变",
  "selection-unconfirmed": "无法确认原选择",
  "cache-unconfirmed": "无法确认选择已保存",
  "pin-addresses": "节点地址解析与校验",
  "validator-dns": "受管 DNS 解析失败",
  "application-dns": "系统 DNS 解析失败",
  "remote-outage": "远端链路异常",
  "target-unavailable": "探测目标不可用",
  "session-unavailable": "DoH 会话未建立",
  "node-auth": "节点认证被拒绝",
  failed: "失败",
  refused: "已拒绝",
  rejected: "已拒绝",
  rolledback: "已回退",
  "rolled-back": "已回退",
  skipped: "已跳过",
  unchanged: "无变更",
  proxy: "代理解析",
  direct: "直连解析",
  blocked: "已阻断",
  ok: "已验证",
  degraded: "有预警",
  unknown: "暂无结果",
  "leaf-unavailable": "节点不可达",
  "mixed-request": "混合请求失败",
  "selection-changed": "严格入口已切换，正在重新验证",
  node: "节点不可用",
  obs: "健康观察失败",
  tun: "TUN 不可用",
  dns: "DNS 验证失败",
  route: "路由不可用",
  "controller-unavailable": "核心控制器不可用",
  "core-gone": "未找到与当前配置匹配的核心进程",
  application: "应用路径失败",
  "local-dnssec": "本机 DNSSEC",
  "encrypted-core": "核心加密解析",
  "mode-a-local": "直连本机解析",
  eligible: "可尝试恢复",
};

const errors = {
  "invalid-pairing-code": "配对码无效或已被使用。请在终端重新运行 mihomo-ui。",
  "pair-rate-limit": "尝试次数过多，请稍后再试。",
  "session-required": "会话已过期。请重新配对。",
  "session-check-unavailable": "暂时无法确认桌面会话，请稍后重试。",
  "broker-unavailable": "系统代理管理服务暂时不可用。",
  "status-unavailable": "暂时无法读取网络状态。",
  "controller-unavailable": "核心控制接口当前不可用。检查代理是否已启动。",
  "controller-busy": "有测试正在进行，请稍后重试。",
  "speed-cancelled": "测速已停止。",
  "controller-denied": "核心拒绝了此请求。请检查路由模式和代理租约。",
  "authorization-denied": "系统未授权此操作，或授权窗口已被取消。",
  "authorization-cancelled": "系统授权已取消。",
  "authorization-timeout": "系统授权已超时。",
  "authentication-agent-unavailable": "没有可用的系统授权窗口。请在本机终端使用对应的 mihomo 命令。",
  "local-session-required": "当前进程无法请求桌面授权。请在本机终端执行对应的 mihomo 命令。",
  "authorization-required": "请通过本机系统认证窗口确认操作。",
  "backend-timeout": "后端未及时返回。请刷新状态后确认操作结果。",
  "source-changed": "订阅已在另一处发生变更。刷新后再试。",
  "chain-source-in-use": "链式代理正在使用本地快照。请先关闭链式代理，再更改或刷新订阅。",
  "node-not-in-group": "该规则组的节点列表已更新。请重新读取。",
  "egress-required": "请先选择一个已审核的出口。",
  "egress-selection-changed": "来源或路由已更新，请从刷新后的列表重新选择出口。",
  "chain-catalog-changed": "订阅或路由已更新，请从刷新后的列表重新选择双跳节点。",
  "invalid-chain-backup": "备用节点须来自同一订阅，服务器与原选择在同一国家或地区，且不与其他角色重复。",
  "chain-node-unavailable": "所选双跳节点已不可用，请重新选择。",
  "overlapping-chain-endpoints": "所选节点共用服务器地址和端口，请换一个节点。",
  "ambiguous-chain-rules": "分流规则组无法确定唯一动作。请检查订阅规则，或选择仅代理模式。",
  "single-egress-required": "关闭双跳前，请为仅代理模式选择一个可用的单跳出口。",
  "incompatible-chain-transport": "当前传输方式不支持双跳，请检查出口隧道配置。",
  "chain-preflight-failed": "双跳预检失败。请检查已审核的本地订阅和当前路由。",
  "proxy-enable-required": "请先在概览页授权启动代理。",
  "invalid-request": "请检查填写的内容。",
  "invalid-request-length": "来源定义超出控制台允许的大小。",
  "preferences-unavailable": "界面偏好暂时无法保存。",
};

const englishErrors = {
  "invalid-pairing-code": "The pairing code is invalid or already used. Run mihomo-ui in the terminal again.",
  "pair-rate-limit": "Too many attempts. Try again later.",
  "session-required": "The session expired. Pair again.",
  "session-check-unavailable": "The desktop session could not be checked. Try again shortly.",
  "broker-unavailable": "The system proxy manager is temporarily unavailable.",
  "status-unavailable": "The network status is temporarily unavailable.",
  "controller-unavailable": "The core controller is unavailable. Check whether the proxy is running.",
  "controller-busy": "A test is already running. Try again later.",
  "speed-cancelled": "Speed test stopped.",
  "controller-denied": "The core rejected the request. Check the routing mode and proxy lease.",
  "authorization-denied": "The system denied this operation or the authorization window was cancelled.",
  "authorization-cancelled": "System authorization was cancelled.",
  "authorization-timeout": "System authorization timed out.",
  "authentication-agent-unavailable": "No system authorization window is available. Use the matching mihomo command in a local terminal.",
  "local-session-required": "This process cannot request desktop authorization. Use the matching mihomo command in a local terminal.",
  "authorization-required": "Confirm the operation in the local system authentication window.",
  "backend-timeout": "The backend did not answer in time. Refresh the status before assuming the result.",
  "source-changed": "The source changed elsewhere. Refresh and try again.",
  "chain-source-in-use": "The chain uses accepted local snapshots. Disable it before changing or refreshing the subscription.",
  "node-not-in-group": "The rule-group node list changed. Reload it.",
  "egress-required": "Choose a reviewed egress first.",
  "egress-selection-changed": "The source or route changed. Choose an exit from the refreshed list.",
  "chain-catalog-changed": "The subscription or route changed. Select both hops again from the refreshed list.",
  "invalid-chain-backup": "Choose distinct reserves from the same subscription and country or region as the original server.",
  "chain-node-unavailable": "A selected hop is no longer available. Choose another node.",
  "overlapping-chain-endpoints": "The selected nodes share a server address and port. Choose a different node.",
  "ambiguous-chain-rules": "A rule group has no unambiguous action. Check the subscription rules or choose Proxy only.",
  "single-egress-required": "Choose an available single exit before turning off the chain in Proxy only mode.",
  "incompatible-chain-transport": "The current transport cannot use a proxy chain. Check the exit tunnel settings.",
  "chain-preflight-failed": "The chain preflight failed. Check the accepted local subscription and routing policy.",
  "proxy-enable-required": "Start the proxy from Overview and authorize it first.",
  "invalid-request": "Check the submitted values.",
  "invalid-request-length": "The source definition exceeds the console limit.",
  "preferences-unavailable": "Interface preferences could not be saved.",
};

const english = {
  "链式代理": "Proxy chain",
  "入口": "Entry",
  "系统出口": "System exit",
  "上次异常": "Last issue",
  "双栈观测": "Dual-stack check",
  "发生故障时": "During failure",
  "本机服务": "Local service",
  "入口服务未运行": "Entry service offline",
  "核心服务未运行": "Core service offline",
  "探测无响应": "Probe failed",
  "双栈响应": "Both families responded",
  "IPv4 观测失败": "IPv4 probe failed",
  "IPv6 观测失败": "IPv6 probe failed",
  "IPv4 探测超时": "IPv4 probe timed out",
  "IPv6 探测超时": "IPv6 probe timed out",
  "探针未能确认出口地址。探测失败不会改走直连。": "The probe could not verify the exit address. It never retries over a direct connection.",
  "当前已放行": "Traffic allowed",
  "节点不可用": "Node unavailable",
  "端点冲突": "Endpoint conflict",
  "受入口影响": "Entry unavailable",
  "观测不完整": "Inconclusive",
  "故障位置待确认": "Fault not yet isolated",
  "测入口单跳": "Test entry only",
  "测双跳路径": "Test both hops",
  "双跳节点": "Chain nodes",
  "浏览节点": "Browse nodes",
  "测试位置": "Test as",
  "选作入口": "Select entry",
  "选作身份出口": "Select identity exit",
  "入口单跳测试。正在使用或已选作出口的节点不参与入口测试。": "Test one hop. Entries exclude active and selected exits.",
  "经 {entry} 测试双跳。测试后可选作出口，应用前不会切换路由。": "Test both hops via {entry}. Select an exit after testing. Your route only changes when you apply it.",
  "先选一个入口，再经该入口测试各出口。": "Choose an entry first to test exits through it.",
  "显示 {count} 个节点，{eligible} 个可测。批量测试只测列表中可测的节点。": "Showing {count} nodes, {eligible} testable. Batch tests use only eligible nodes in this list.",
  "搜索节点、订阅、协议或城市": "Search name, source, protocol or city",
  "测试 {count} 个入口，每个入口都能看到本机公网 IP。": "Test {count} entries. Each entry will see your public IP.",
  "通过 {entry} 测试 {count} 个出口。只有该入口能看到本机公网 IP。": "Test {count} exits through {entry}. Only this entry sees your public IP.",
  "下载和上传合计最多 {mib} MiB，另有协议开销。speed.cloudflare.com 可见测试路径的出口 IP。": "Downloads and uploads use up to {mib} MiB plus protocol overhead. The test site speed.cloudflare.com sees each path’s exit IP.",
  "测试不会切换当前路由。": "Testing keeps your current route in place.",
  "测试完成，{done}/{count} 个节点成功。": "Finished testing. {done}/{count} nodes passed.",
  "已停止测试，保留已完成的数据。": "Testing stopped. Completed results are retained.",
  "该入口会看到本机公网 IP。测试不会切换当前路由。": "The entry will see your public IP. Testing keeps your current route in place.",
  "延迟只测到受管 DoH 端点的 HTTPS 会话。每个目标单测限时 4.5 秒，批测 2.5 秒，主目标无响应时沿原路再试备用目标。": "Latency tests measure HTTPS sessions to managed DoH endpoints. Allow 4.5 s per target for one path or 2.5 s in a batch. If the primary fails to respond, the test retries on the same path with a backup target.",
  "DoH 会话未建立": "DoH session failed",
  "节点拒绝认证": "Node rejected authentication",
  "本轮未测，请单独重试": "Skipped due to time limit. Retry individually",
  "已建立 {done}/{count} 个 DoH 会话。": "Established {done}/{count} DoH sessions.",
  "本轮未测 {count} 个，请单独重试。": "Skipped {count} due to the time limit. Retry individually.",
  "主 DNS 目标": "Primary DNS target",
  "网页复测": "Web check",
  "通过所选路径向 {host} 发送 HTTPS HEAD，连接和响应限时 8 秒，另计解析时间。目标可见路径出口 IP。结果不参与放行或换点。": "Send an HTTPS HEAD to {host} over this path. Allow 8 s for connection and response after DNS. The site sees the exit IP. This check cannot authorize traffic or trigger a switch.",
  "网页目标解析失败": "Web target DNS failed",
  "拨号失败": "Dial failed",
  "网页响应非 2xx": "Web response outside 2xx",
  "点「网页复测」可单独测试同一路径的网页延迟。": "Use Web check to measure web latency separately on the same path.",
  "网页目标 {host}，单测 4.5 秒，批测 2.2 秒。": "Web target {host}. Allow 4.5 s for individual tests and 2.2 s in a batch.",
  "备用 DNS 目标": "Backup DNS target",
  "HTTPS 会话超时": "HTTPS session timed out",
  "HTTPS 连接失败": "HTTPS connection failed",
  "证书验证失败": "Certificate verification failed",
  "测试目标未获授权": "Test target not authorized",
  "测试进程失败": "Probe failed",
  "入口测单跳，出口经所选入口测双跳。测速结果只适用于本次组合。": "Entry tests use one hop. Exit tests go through the selected entry. Results apply to that path only.",
  "重试当前线路": "Retry current route",
  "保留当前路由和节点，重新启动代理并验证。验证通过前应用流量保持阻断。": "Restart and verify the current route and nodes. Apps stay blocked until verification passes.",
  "等待受保护的测试通道就绪。": "Waiting for the protected test channel.",
  "停止测试": "Cancel test",
  "测试中…": "Testing…",
  "代理 1（入口）": "Proxy 1 (entry)",
  "代理 2（出口）": "Proxy 2 (exit)",
  "Firefox Identity 独立出口": "Separate Firefox Identity exit",
  "身份出口": "Identity exit",
  "身份浏览器使用独立入口": "Use a separate Firefox Identity entry",
  "身份入口": "Identity entry",
  "选作身份入口": "Select identity entry",
  "应用更改": "Apply changes",
  "选择已审核节点": "Choose an approved node",
  "已生效": "Active",
  "未放行": "Blocked",
  "双跳期间暂停自动刷新。切回单跳后可刷新、切换订阅或恢复缓存。": "Automatic refresh is paused. Switch to a single hop to refresh, change sources or restore a cached download.",
  "自动刷新 · {state}": "Automatic refresh · {state}",
  "上次下载": "Last download",
  "需要已审核的本地订阅": "An approved local subscription is required",
  "关闭双跳后，身份浏览器将恢复原严格入口。": "Disabling the chain restores the original strict inlet for Firefox Identity.",
  "已提交路由更改。": "Routing changes submitted.",
  "系统从同一订阅中先试同城服务器，再试同一国家或地区的其他服务器，最后按顺序尝试手选备用。各地址族的实测出口须与原基准在同一国家或地区。": "Recovery tries servers in the same subscription and city first, then others in the same country or region, then your reserves in order. Each verified IP family must exit in the original country or region.",
  "手选备用（按添加顺序）": "Reserves in order of addition",
  "添加同一国家或地区的备用节点": "Add a reserve in the same country or region",
  "暂无符合条件的备用节点": "No eligible reserves available",
  "城市未知，无法自动切换": "Unknown city, automatic recovery unavailable",
  "无法核实出口位置，未切换": "Exit location unverified, selection unchanged",
  "IPv4 城市未知": "IPv4 city unknown",
  "IPv6 城市未知": "IPv6 city unknown",
  "双栈城市未知": "City unknown for both families",
  "国家或地区与观测不符": "Country or region differs from the observation",
  "IPv4 与 IPv6 城市不一致": "IPv4 and IPv6 cities differ",
  "与首次实测的国家或地区不同": "Country or region differs from the original observation",
  "服务器": "Server",
  "首次实测": "Original observation",
  "首次手选": "Original choice",
  "手选备用": "Manual reserves",
  "已清空": "Cleared",
  "探测备用入口时，该入口能看到本机公网 IP。": "An entry candidate can see your public IP when probed.",
  "移除备用": "Remove reserve",
  "自动切换": "Automatic recovery",
  "已记录双栈出口基准": "Dual-stack exit references ready",
  "已记录出口基准，部分路径仅核实 IPv4": "Exit references ready, some paths verified over IPv4 only",
  "仅 IPv4 已核实": "IPv4 only verified",
  "下次重试 {time}": "Next retry at {time}",
  "缺少有效基准，未切换": "No fresh reference, selection unchanged",
  "观测不完整，未切换": "Incomplete observations, selection unchanged",
  "国家或地区不同，未切换": "Country or region mismatch, selection unchanged",
  "没有符合条件的备选节点": "No eligible standby",
  "候选比对通过，等待整链验证": "Candidate matched, waiting for full verification",
  "当前节点仍有响应，未切换": "Current node responded, selection unchanged",
  "双跳验证未通过。可在路由与节点页重试、更换节点或取消勾选链式代理并应用。": "Chain verification failed. In Routes & nodes, retry, change nodes, or uncheck Proxy chain and apply.",
  "搜索节点": "Search nodes",
  "单跳固定出口": "Single-hop fixed exit",
  "当前订阅": "Current source",
  "仅代理": "Proxy-only",
  "单跳": "Single hop",
  "双跳": "Two hops",
  "将应用": "Next",
  "路由详情": "Routing details",
  "已验证": "Verified",
  "服务器与首次实测": "Server and original observation",
  "先选择主节点": "Choose a primary first",
  "启用双跳": "Enable proxy chain",
  "应用双跳更改": "Apply chain changes",
  "订阅规则决定哪些流量走代理。命中 DIRECT 的流量会直连。": "Subscription rules choose which traffic uses the proxy. DIRECT traffic connects locally.",
  "所有受管流量和 DNS 都走代理，忽略 DIRECT 规则。": "All managed traffic and DNS use the proxy. DIRECT rules are ignored.",
  "单跳 · 勾选后通过入口和出口两个节点。": "Single hop. Enable to use an entry and an exit.",
  "双跳 · 仅支持 TCP。取消勾选可返回单跳。": "Two hops over TCP. Uncheck to return to a single hop.",
  "切换时先进入保护模式 C，验证通过后恢复联网。": "Protected mode C blocks traffic until verification succeeds.",
  "请为每一跳选择不同的节点。": "Select a different node for each hop.",
  "切换至单跳后，代理服务继续运行。": "The proxy stays on when you return to a single hop.",
  "需要重新读取路由和节点列表。": "Refresh the route and node list before applying.",
  "返回规则路由": "Return to Rule routing",
  "返回固定出口": "Return to Fixed egress",
  "远端连接异常": "Remote connection degraded",
  "系统正在复查远端连接，完整检查通过后自动续租。": "Remote connectivity is being rechecked. A successful full check renews the lease.",
  "DNS 节点会话失败，缓存仍可能回答查询。": "The DNS node session failed. Cached answers may still be available.",
  "三路检查": "Test current paths",
  "{time} 已自动切换 lf-dns。": "lf-dns switched automatically at {time}.",
  "检查缓存": "Check cache",
  "已选订阅，请使用缓存或授权重新下载。": "Source selected. Use the cache or authorize a download.",
  "严格入口未响应，系统会复测 lf-remote。": "The strict inlet did not respond. The system will recheck lf-remote.",
  "受管 DNS 查询失败，系统会检查 lf-dns 和备选节点。": "Managed DNS lookup failed. The system will check lf-dns and its alternatives.",
  "本轮没有备选节点建立 DoH 会话。": "No alternative established a DoH session in this sample.",
  "本轮有 {count} 个 DNS 备选节点建立了 DoH 会话。": "DNS alternatives with a working DoH session this round: {count}.",
  "DoH 会话抽查尚未完成。": "DoH session sampling is incomplete.",
  "DoH 会话已建立，正在等待本地验证器解析。": "DoH session established. Waiting for the local validator to resolve the name.",
  "本地验证器已确认解析结果。": "The local validator confirmed the DNS answer.",
  "保留原 DNS 节点。": "Kept the current DNS node.",
  "本轮 DNS 恢复时间不足。": "The DNS recovery time limit was reached.",
  "已恢复原 DNS 节点。": "Restored the previous DNS node.",
  "多个路径使用同一节点。": "Several paths share a node.",
  "系统会自动复查，验证通过后恢复联网。也可在“路由与节点”查看三路检查结果或直接切换节点。": "Automatic checks continue. Service resumes after verification. You can also test current paths or switch nodes under Routes & nodes.",
  "保护模式下，切换只会选择订阅。请使用可用缓存或授权重新下载，验证后才会启用。": "In protected mode, switching selects the source. Use an eligible cache or authorize a download to verify and activate it.",
  "模式 C 可测试受管远端节点并切换节点。测试成功仅表示测试目标可达，完整验证通过后才会放行应用。": "In Mode C you can test and switch managed remote nodes. Tests verify the test target only. Apps stay blocked until full verification passes.",
  "严格入口 HTTP": "Strict HTTP",
  "受管 DNS": "Managed DNS",
  "系统 DNS": "System DNS",
  "近期 DNS 候选已测 {tested}/{total}，可用 {ok}": "Recent DNS sessions · {tested}/{total} sampled, {ok} passed",
  "{time} 已自动切换 lf-remote，出口国家或地区一致。": "lf-remote switched automatically at {time} after verifying the exit country or region.",
  "{time} 已自动切换默认应用节点，出口国家或地区一致。": "The default application node switched automatically at {time} after verifying the exit country or region.",
  "{group} 有 {count} 个备选通过独立 HTTPS 检查。": "{count} alternatives passed the independent HTTPS check for {group}.",
  "{group} 出口国家或地区不同，保留原选择。": "{group} kept its selection because the exit countries or regions differ.",
  "{group} 仅核实了 IPv4 出口城市，IPv6 未建立会话。": "{group} verified the exit city over IPv4 only. No IPv6 session was established.",
  "{group} 无法核实 IPv4 出口，保留原选择。": "{group} kept its selection because the IPv4 exit could not be verified.",
  "{group} 无法核实 IPv6 出口，保留原选择。": "{group} kept its selection because the IPv6 exit could not be verified.",
  "{group} 无法核实出口位置，保留原选择。": "{group} kept its selection because the exit location is uncertain.",
  "{group} 缺少有效的出口基准，保留原选择。": "{group} kept its selection because there is no fresh exit reference.",
  "{group} 无法核实双栈出口，保留原选择。": "{group} kept its selection because both exit addresses could not be verified.",
  "未响应": "No response",
  "跳过主内容": "Skip to main content",
  "控制台导航": "Console navigation",
  "Mihomo 概览": "Mihomo overview",
  "页面": "Pages",
  "概览": "Overview",
  "订阅": "Sources",
  "节点": "Nodes",
  "路由": "Routes",
  "设置": "Settings",
  "本机管理": "Local admin",
  "刷新状态": "Refresh status",
  "正在刷新…": "Refreshing…",
  "状态已刷新。": "Status refreshed.",
  "状态刷新失败。{error}": "Status refresh failed. {error}",
  "部分状态未能更新。{errors}": "Some status details could not be updated. {errors}",
  "无法读取当前节点和延迟。": "Could not read the current node and latency.",
  "连接本机会话": "Connect to the local session",
  "在终端运行": "Run",
  "，再输入显示的一次性配对码。": ", then enter the one-time pairing code shown there.",
  "配对码": "Pairing code",
  "连接": "Connect",
  "粘贴终端中的配对码": "Paste pairing code",
  "系统网络模式": "System network mode",
  "读取中": "Reading",
  "启动代理": "Start proxy",
  "关闭代理": "Stop proxy",
  "路由与节点": "Routes & nodes",
  "当前出口": "Current egress",
  "已应用策略": "Applied policy",
  "链路健康": "Link health",
  "防火墙": "Firewall",
  "授权租约": "Authorization lease",
  "订阅状态": "Source status",
  "当前请求": "Requested source",
  "运行来源": "Running source",
  "自动刷新": "Auto refresh",
  "最近验收": "Last profile check",
  "请求的来源未通过健康验证，系统仍在使用运行来源。可在“路由与节点”中选择该来源的固定出口重试。": "The requested source did not pass health verification, so the running source remains active. Choose a fixed egress from the requested source under Routes & nodes and retry.",
  "管理订阅": "Manage sources",
  "网络诊断": "Network diagnostics",
  "解析模式": "Resolver mode",
  "路由阶段": "Routing phase",
  "查看路由详情": "View routing details",
  "已登记来源": "Registered sources",
  "切换成功后，运行来源才会更新。": "The running source updates only after a successful switch.",
  "刷新当前订阅": "Refresh current source",
  "导入订阅": "Import source",
  "规则组": "Rule group",
  "默认应用出口": "Default app egress",
  "严格入口与健康探测": "Strict inlet and health checks",
  "高级选项": "Advanced options",
  "DNS 自动恢复": "DNS with automatic recovery",
  "未命中其他规则的新连接走这个组。健康探测通过时，应用请求仍可能失败。": "New connections use this group when no earlier rule matches. Apps can still fail when health checks pass.",
  "切换这个组会影响严格入口和健康探测，普通应用仍按订阅规则分流。": "Changing this group affects the strict inlet and health checks. Apps still follow the subscription rules.",
  "这个组负责受管 DNS。解析失败时，系统会自动尝试其他节点，验证通过后才切换。": "This group carries managed DNS. If lookups fail, the system automatically tries other nodes and switches only after verification.",
  "默认出口「{target}」无法直接手选。可以测速，也可以手动选择其他规则组。": "Default egress “{target}” has no manual selector. You can test nodes or choose another rule group.",
  "未能确认默认应用出口。可以重新读取或手动选择规则组。": "Could not identify the default app egress. Reload the list or choose a group manually.",
  "请选择规则组": "Choose a rule group",
  "核心探测": "Core probe",
  "上次检查 {time}": "Last checked {time}",
  "桌面 HTTPS": "Desktop HTTPS",
  "严格入口 HTTPS": "Strict HTTPS",
  "在规则组内切换节点、测速或测延迟。": "Select a node in a group or test speed and latency.",
  "重新读取": "Reload",
  "筛选节点": "Filter nodes",
  "搜索名称或协议": "Search name or protocol",
  "路由模式": "Routing modes",
  "规则路由": "Rule routing",
  "固定出口": "Fixed egress",
  "已应用": "Applied",
  "已审核出口": "Reviewed egress",
  "应用固定出口": "Apply fixed egress",
  "请求策略": "Requested policy",
  "生效策略": "Applied policy",
  "事务阶段": "Transaction phase",
  "恢复被阻断的代理": "Recover blocked proxy",
  "可以尝试使用缓存，或请求管理员授权重新下载。": "Try the cached profile, or request administrator authorization to download again.",
  "使用缓存": "Use cache",
  "重新下载": "Download again",
  "界面设置": "Interface settings",
  "界面偏好保存在本机。": "Preferences are saved on this device.",
  "配色": "Palette",
  "界面和点云模型的强调色会一起切换。": "The interface and point clouds share the same accent color.",
  "谷地黄": "Valley Yellow",
  "武陵青": "Wuling Cyan",
  "外观": "Appearance",
  "亮色适合阅读，暗色适合夜间。": "Light for reading. Dark for night.",
  "亮色": "Light",
  "暗色": "Dark",
  "背景": "Background",
  "重新加载页面时，宇宙背景会切换到另一个场景。": "Reload the page to see another space scene.",
  "等高线": "Terrain",
  "宇宙": "Space",
  "宇宙预览": "Preview space",
  "关闭预览": "Close preview",
  "上一场景": "Previous scene",
  "仰角": "Elevation",
  "下一场景": "Next scene",
  "语言": "Language",
  "切换界面文案，不改变系统代理行为。": "Choose the interface language.",
  "中文": "Chinese",
  "简体中文": "Simplified Chinese",
  "界面偏好只保存在运行 WebUI 的本机账户里，不会写入订阅，也不会影响代理行为。": "Interface preferences are stored only under the local account running the WebUI. They are not written to subscriptions and do not affect proxy behavior.",
  "登记或修改来源需要在系统窗口中确认。": "Registering or editing a source requires confirmation in a system window.",
  "来源 ID": "Source ID",
  "例如 office": "e.g. office",
  "HTTPS 订阅地址": "HTTPS subscription URL",
  "使用来源定义 JSON": "Use a source definition JSON",
  "来源定义": "Source definition",
  "取消": "Cancel",
  "登记订阅": "Register source",
  "继续": "Continue",
  "会话已配对": "Session paired",
  "待配对": "Not paired",
  "选择固定出口": "Choose a fixed egress",
  "暂无可用出口": "No available egress",
  "代理运行中": "Proxy running",
  "代理验证中": "Verifying proxy",
  "正在验证代理配置": "Verifying proxy configuration",
  "系统正在启动核心并检查 TUN、DNS 和出口，完成后会自动更新。": "The system is starting the core and checking TUN, DNS, and egress. This view updates automatically.",
  "正在确认代理状态": "Confirming proxy state",
  "正在读取最终的路由和健康结果，完成后会自动更新。": "Reading the final routing and health result. This view updates automatically.",
  "正在关闭代理": "Stopping proxy",
  "系统正在停止核心并恢复直连，完成后会自动更新。": "The system is stopping the core and restoring direct routing. This view updates automatically.",
  "验证中": "Verifying",
  "确认中": "Confirming",
  "关闭中": "Stopping",
  "代理验证未通过。失败原因：{reason}。请在“路由与节点”中选择一个固定出口并应用，验证通过后会恢复代理。": "Proxy verification failed. Failure reason: {reason}. Choose a fixed egress under Routes & nodes and apply it; proxying resumes after verification.",
  "代理已开启。": "Proxy is running.",
  "代理未通过验证：": "Proxy verification failed: ",
  "代理未通过验证，已停在保护模式 C。": "Proxy verification failed; the system remains in protected Mode C.",
  "直连模式": "Direct mode",
  "流量已阻断": "Traffic blocked",
  "状态待确认": "Status unconfirmed",
  "策略验证、TUN 和 DNS 状态由系统服务维护。": "Policy verification, TUN and DNS state are maintained by the system service.",
  "本机流量按系统直连策略发送。": "Local traffic follows the system direct policy.",
  "系统处于保护状态。请在“路由与节点”中选择一个固定出口并应用。验证通过后会恢复代理。": "The system is in a protected state. Choose a fixed egress under Routes & nodes and apply it. Proxying resumes after verification.",
  "系统暂未确认代理策略。": "The system has not confirmed the proxy policy.",
  "出站方式": "Egress type",
  "规则默认出口": "Rule default egress",
  "系统直连": "System direct",
  "已审核节点": "Reviewed node",
  "规则分流": "Rule-based routing",
  "不经过代理核心": "Bypasses the proxy core",
  "未读取到规则默认出口": "No rule default egress was read",
  "延迟未测": "Latency not tested",
  "暂无登记来源，请先导入订阅。": "No sources are registered. Import a subscription first.",
  "已有通过验证的快照": "Has a verified snapshot",
  "等待可用快照": "Waiting for an available snapshot",
  "运行中": "Running",
  "已请求": "Requested",
  "切换": "Switch",
  "修改": "Edit",
  "撤销": "Revoke",
  "切换订阅": "Switch source",
  "更换来源后，代理会重新验证新配置。当前连接可能短暂中断。": "After switching sources, the proxy verifies the new configuration. The current connection may drop briefly.",
  "撤销来源": "Revoke source",
  "系统窗口将请求管理员确认。若撤销当前运行来源，系统会进入保护模式。": "A system window will ask an administrator to confirm. Revoking the running source puts the system into protected mode.",
  "规则组节点": "Rule-group nodes",
  "当前订阅没有可用的固定出口。请确认订阅已通过验证，或到“订阅”页切换来源。": "The current source has no usable fixed egress. Confirm that the source passed verification, or switch sources on the Sources page.",
  "暂无可选择的规则组。": "No selectable rule group.",
  "没有匹配的节点。": "No matching nodes.",
  "已选": "Selected",
  "测速": "Speed",
  "全部测速": "Test all speeds",
  "测延迟": "Latency",
  "全部测延迟": "Test all latencies",
  "取消测速": "Cancel test",
  "全部可测节点": "All testable nodes",
  "下载": "Download",
  "上传": "Upload",
  "未测": "Untested",
  "排队中": "Queued",
  "进行中": "Testing",
  "超时": "Timed out",
  "失败": "Failed",
  "已取消": "Cancelled",
  "建连 {ms} ms": "Setup {ms} ms",
  "连接失败": "Connection failed",
  "TLS 握手失败": "TLS handshake failed",
  "测速站拒绝访问": "Test site denied access",
  "测速站限流": "Test site rate limit",
  "测速站响应异常": "Unexpected HTTP status",
  "样本无效": "Invalid sample",
  "传输中断": "Transfer interrupted",
  "节点不支持测速": "Unsupported node",
  "测速服务不可用": "Test service unavailable",
  "时间预算有限": "Time budget reached",
  "短样本 {kib} KiB · {reason}": "Short sample {kib} KiB · {reason}",
  "下载 · {down}　上传 · {up}": "Download · {down}   Upload · {up}",
  "成功": "Succeeded",
  "测量全部 {count} 个节点": "Test all {count} nodes",
  "依次测下载和上传，最多传输 {mib} MiB 有效数据，另有协议开销。speed.cloudflare.com 可见各节点的出口 IP。短样本仅供估算。": "Each node downloads and then uploads. Up to {mib} MiB of payload, plus protocol overhead. speed.cloudflare.com can see each exit IP. Short samples give estimates.",
  "{index}/{count} · {name} · {direction}": "{index}/{count} · {name} · {direction}",
  "测速结束，{done}/{count} 个方向成功。": "Speed test complete. {done} of {count} transfers succeeded.",
  "上下行速率为短样本估计值。单节点最多 6 MiB，测速站可见出口 IP。": "Rates are short-sample estimates. A single test uses up to 6 MiB and exposes the exit IP to the test site.",
  "正在测量「{group}」的节点延迟。": "Measuring node latency in {group}.",
  "「{group}」延迟测试完成，{count}/{total} 个节点返回延迟。": "Latency tests in {group} finished. {count} of {total} nodes returned a result.",
  "选作出口": "Select exit",
  "选择": "Choose",
  "仅此组": "This group only",
  "切换并恢复": "Switch & recover",
  "“切换并恢复”将默认应用组和 lf-remote 一起切到该节点。仅切换应用组无法修复严格入口。": "Switch & recover selects this node for both the default application group and lf-remote. Changing just the application group leaves the strict inlet unchanged.",
  "已为默认应用和严格入口选择「{name}」。完整验证通过后会自动恢复。": "Selected “{name}” for applications and the strict inlet. Traffic will resume after full verification.",
  "默认应用组已切换，严格入口尚未确认。请检查 lf-remote。": "The default application group changed. Check lf-remote because the strict selection is unconfirmed.",
  "所有受管应用和 DNS 将只通过该节点出网，规则中的 DIRECT 不再生效。系统会先进入保护模式 C，验证失败会停在 C。": "All managed apps and DNS will egress only through this node; DIRECT entries no longer apply. The system enters protected mode C first and stays in C if verification fails.",
  "「{group}」已切换到「{name}」。已有连接可能继续使用原节点。": "Switched “{group}” to “{name}”. Existing connections may keep using the previous node.",
  "已通过": "Passed",
  "未通过": "Failed",
  "未检测": "Not tested",
  "正在执行。若出现系统授权窗口，请在桌面中完成确认。": "Working. If a system authorization window appears, confirm it on the desktop.",
  "系统未应用该请求。请刷新状态并查看运行来源或当前路由。": "The system did not apply the request. Refresh the status and check the running source or current routing.",
  "正在测量节点延迟。": "Measuring node latency.",
  "该节点未返回有效延迟。": "The node returned no valid latency.",
  "已更新节点延迟。": "Node latency updated.",
  "已提交代理启用请求。": "Proxy start submitted.",
  "已提交关闭代理请求。": "Proxy stop submitted.",
  "关闭代理": "Stop proxy",
  "系统将恢复直连。该操作需要管理员授权。": "The system will return to direct mode. This requires administrator authorization.",
  "应用规则路由": "Apply rule routing",
  "已尝试从缓存恢复。": "Attempted recovery from the cache.",
  "已提交重新下载请求。": "Download request submitted.",
  "重新下载订阅": "Download subscription again",
  "恢复时会临时授权受限下载。请在系统窗口中确认。": "Recovery grants temporary restricted download authorization. Confirm it in the system window.",
  "请输入有效的来源定义 JSON 对象。": "Enter a valid source definition JSON object.",
  "订阅地址必须以 https:// 开头。": "The subscription URL must start with https://.",
  "订阅已登记，可以从列表切换。": "Source registered. You can switch to it from the list.",
  "正在保存界面偏好…": "Saving interface preferences…",
  "界面偏好已保存。": "Interface preferences saved.",
  "界面已切换，但保存失败：": "The interface changed, but saving failed: ",
  "已提交来源切换。": "Source switch submitted.",
  "已撤销来源。": "Source revoked.",
  "已处理刷新请求。": "Refresh request processed.",
  "无法连接本机控制台。请先刷新页面。如果仍然失败，再检查 mihomo-ui 是否在运行。": "Cannot reach the local console. Refresh the page first. If the problem persists, check whether mihomo-ui is running.",
  "操作请求中断，正在确认系统状态…": "The action request was interrupted; checking the system state…",
  "控制台返回了无法识别的数据。": "The console returned unrecognized data.",
  "请求未完成。请查看状态或通过终端重试。": "The request did not complete. Check the status or retry from the terminal.",
  "Mihomo 控制台": "Mihomo Console",
  "网络概览": "Network overview",
  "订阅管理": "Source management",
  "跳到主内容": "Skip to main content",
  "模式 A": "Mode A",
  "模式 B": "Mode B",
  "模式 C": "Mode C",
  "未授权": "Not authorized",
  "订阅 {source} · ": "Source {source} · ",
  "仅显示该订阅中已审核、可用于固定出口的节点。如需使用其他订阅，请到“订阅”页切换。": "Only reviewed nodes from this subscription that are eligible for fixed egress are shown. To use another source, switch to it on the Sources page.",
  "可先测速，再选择要应用的出口。": " Test speeds before choosing an exit.",
  "修改订阅": "Edit source",
  "保存修改": "Save changes",
  "更新界面": "Update interface",
  "修改系统配置或界面资源后，请重新加载本页。后台服务会自动读取当前系统配置中的最新静态资源。": "After changing system configuration or interface assets, reload this page. The background service will load the latest static assets from the current system configuration.",
  "重新加载界面": "Reload interface",
  "正在重新加载界面…": "Reloading the interface…",
};

const englishTerms = {
  rules: "rule routing",
  "proxy-only": "fixed egress",
  applied: "applied",
  activated: "applied",
  accepted: "accepted",
  registered: "registered",
  selected: "selected",
  queued: "queued",
  scheduled: "Scheduled",
  "paused-chain": "Paused while chaining",
  "waiting-stable": "Waiting for a stable proxy",
  "waiting-health": "Waiting for proxy health checks",
  "waiting-protection": "Waiting for network protection to clear",
  pending: "pending verification",
  staged: "staged",
  ready: "ready",
  protected: "protected",
  preparing: "preparing",
  verifying: "verifying",
  downloading: "downloading",
  fetching: "fetching subscription",
  retrying: "retrying after a failed attempt",
  downloaded: "downloaded",
  discarded: "request changed, discarded",
  deferred: "deferred",
  "names-deferred": "only names changed, keeping connections",
  "exit-deferred": "update could change the exit, keeping the current profile",
  fallback: "previous profile retained",
  restored: "restored accepted profile",
  "authorization-required": "the last import requires operator authorization",
  "choice-missing": "selected member absent",
  "peer-changed": "logical peer changed",
  "group-unconfirmed": "group not verified",
  "group-changed": "group changed",
  "members-changed": "group membership changed, could not preserve all cached choices",
  "default-changed": "default selection changed",
  "selection-unconfirmed": "selection not verified",
  "cache-unconfirmed": "could not verify saved choices",
  "pin-addresses": "node address resolution and validation",
  "validator-dns": "managed DNS lookup failed",
  "application-dns": "system DNS lookup failed",
  "remote-outage": "remote path unavailable",
  "target-unavailable": "probe target unavailable",
  "session-unavailable": "DoH session failed",
  "node-auth": "node authentication rejected",
  failed: "failed",
  refused: "refused",
  rejected: "rejected",
  rolledback: "rolled back",
  "rolled-back": "rolled back",
  skipped: "skipped",
  unchanged: "unchanged",
  proxy: "proxy DNS",
  direct: "direct DNS",
  blocked: "blocked",
  ok: "verified",
  degraded: "degraded",
  unknown: "no result",
  "leaf-unavailable": "node unreachable",
  "mixed-request": "mixed request failed",
  "selection-changed": "strict inlet changed, verifying again",
  node: "node unavailable",
  obs: "health observation failed",
  tun: "TUN unavailable",
  dns: "DNS verification failed",
  route: "route unavailable",
  "controller-unavailable": "core controller unavailable",
  "core-gone": "no running core matches the current configuration",
  application: "application path failed",
  "local-dnssec": "local DNSSEC",
  "encrypted-core": "encrypted core DNS",
  "mode-a-local": "local direct DNS",
  eligible: "recovery available",
};

const preferenceValues = {
  palette: ["valley", "wuling"], appearance: ["light", "dark"], language: ["zh", "en"], background: ["terrain", "space"],
};
const preferenceDefaults = {palette: "valley", appearance: "dark", language: "en", background: "space"};
const preferenceInputs = document.querySelectorAll('#view-settings .theme-option input[type="radio"]');
let preferenceWrite = Promise.resolve();
let language = readPreferences().language;

function tr(value, variables = null) {
  let result = language === "en" ? (Object.hasOwn(english, value) ? english[value] : value) : value;
  if (variables) {
    result = result.replace(/\{(\w+)\}/g, (_, key) => variables[key] ?? "");
  }
  return result;
}

function errorText(code) {
  if (language === "en") return englishErrors[code] || english["请求未完成。请查看状态或通过终端重试。"];
  return Object.hasOwn(errors, code) ? errors[code] : "请求未完成。请查看状态或通过终端重试。";
}

function translateDocument() {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent || ["SCRIPT", "STYLE", "CODE", "TEXTAREA"].includes(parent.tagName)) {
        return NodeFilter.FILTER_REJECT;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    if (!node.__i18nSource) node.__i18nSource = node.nodeValue;
    const source = node.__i18nSource;
    const key = source.trim();
    if (!Object.hasOwn(english, key)) continue;
    const leading = source.match(/^\s*/)[0];
    const trailing = source.match(/\s*$/)[0];
    node.nodeValue = leading + tr(key, node.__i18nVariables) + trailing;
  }
  for (const node of document.querySelectorAll("[data-i18n-placeholder]")) {
    node.placeholder = tr(node.dataset.i18nPlaceholder);
  }
  for (const node of document.querySelectorAll("[data-i18n-aria]")) {
    node.setAttribute("aria-label", tr(node.dataset.i18nAria));
  }
  document.title = tr("Mihomo 控制台");
}

function applyLanguage(next) {
  const previous = language;
  language = next;
  document.documentElement.dataset.language = language;
  document.documentElement.lang = language === "en" ? "en" : "zh-CN";
  translateDocument();
  text("page-title", tr(titles[state.view] || titles.overview));
  renderSessionControls();
  text("settings-message", "");
  if (state.token) {
    if (previous !== language) {
      renderEgress();
    }
    renderStatus();
    renderSources();
    renderNodes();
  }
}

const state = {
  token: null,
  sessionExpiry: null,
  view: "overview",
  status: null,
  statusRead: 0,
  refreshing: false,
  sources: null,
  sourcesRead: 0,
  groups: [],
  manualGroup: null,
  nodeRead: 0,
  leaves: [],
  speeds: new Map(),
  speedRows: new Map(),
  speedJob: null,
  pathJob: null,
  pathSamples: new Map(),
  pathRows: new Map(),
  nodeMode: "",
  egress: [],
  egressRead: 0,
  egressBinding: null,
  exitDelays: new Map(),
  egressError: "",
  ruleEgress: null,
  ruleEgressRead: 0,
  delays: new Map(),
  delayJob: null,
  selecting: false,
  noticeVersion: 0,
  sourceError: "",
  nodeError: "",
  pending: false,
  action: null,
  settling: false,
  settleGeneration: 0,
  sourceEdit: null,
  poll: null,
};

const element = (id) => document.getElementById(id);
const text = (id, value) => { element(id).textContent = value; };
const hidden = (id, value) => { element(id).hidden = value; };
const option = (value, label) => Object.assign(document.createElement("option"), {value, textContent: label});
const term = (value) => {
  if (typeof value !== "string" || !value) return "—";
  const table = language === "en" ? englishTerms : terms;
  return Object.hasOwn(table, value) ? table[value] : value;
};
const resultText = (value) => value === true ? tr("已通过") : value === false ? tr("未通过") : tr("未检测");

function readPreferences(value = document.documentElement.dataset) {
  const appearance = preferenceValues.appearance.includes(value.appearance) ? value.appearance : preferenceDefaults.appearance;
  return {
    palette: preferenceValues.palette.includes(value.palette) ? value.palette : preferenceDefaults.palette,
    appearance,
    language: preferenceValues.language.includes(value.language) ? value.language : preferenceDefaults.language,
    background: preferenceValues.background.includes(value.background) ? value.background : preferenceDefaults.background,
  };
}

function applyPreferences(next) {
  const preferences = readPreferences(next);
  const {language: languageValue, ...appearance} = preferences;
  for (const [key, value] of Object.entries(appearance)) {
    if (document.documentElement.dataset[key] !== value) document.documentElement.dataset[key] = value;
  }
  applyLanguage(languageValue);
  for (const input of preferenceInputs) {
    const checked = input.value === preferences[input.name];
    input.checked = checked;
    input.closest(".theme-option")?.classList.toggle("is-selected", checked);
  }
}

function syncPreferenceControls() {
  applyPreferences(readPreferences());
}

async function loadPreferences() {
  const pending = preferenceWrite;
  try {
    await pending.catch(() => {});
    if (pending !== preferenceWrite) return;
    const preferences = await request("/api/preferences");
    if (pending === preferenceWrite) applyPreferences(preferences);
  } catch {
    if (pending === preferenceWrite) syncPreferenceControls();
  }
}

async function savePreference(name, value) {
  const next = {...readPreferences(), [name]: value};
  applyPreferences(next);
  const token = state.token;
  if (!token) return;
  text("settings-message", tr("正在保存界面偏好…"));
  // Persist selections in the order the user made them, including quick toggles.
  const pending = preferenceWrite.catch(() => {}).then(() => {
    if (token === state.token) return request("/api/preferences", next);
  });
  preferenceWrite = pending;
  try {
    const saved = await pending;
    if (saved && pending === preferenceWrite) text("settings-message", tr("界面偏好已保存。"));
  } catch (error) {
    if (pending === preferenceWrite) text("settings-message", tr("界面已切换，但保存失败：") + error.message);
  }
}

(() => {
  const boot = element("boot");
  if (!boot) return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    boot.remove();
    return;
  }
  const percent = element("boot-percent");
  const status = element("boot-status");
  const rail = boot.querySelector(".boot-rail");
  const readout = boot.querySelector(".boot-readout");
  const started = performance.now();
  const rise = 1750;
  const sweep = 520;
  const fade = 620;
  const stages = [
    [.28, "LINKING CONTROL SURFACE"],
    [.58, "SYNCING LOCAL ROUTES"],
    [.86, "VERIFYING SESSION"],
    [1, "READY"],
  ];
  let finished = false;
  let raf = 0;
  let clock = 0;
  const finish = () => {
    if (finished) return;
    finished = true;
    cancelAnimationFrame(raf);
    window.clearInterval(clock);
    boot.hidden = true;
  };
  const render = (now) => {
    if (finished) return;
    const elapsed = now - started;
    const progress = Math.min(1, elapsed / rise);
    const eased = 1 - Math.pow(1 - progress, 3);
    // The rail itself ends above the fixed footer, so the readout only needs
    // the small gap that keeps it aligned with the fill tip.
    const travel = Math.max(0, (rail?.clientHeight || 0) - (readout?.offsetHeight || 0) - 8);
    boot.style.setProperty("--boot-progress", eased.toFixed(4));
    boot.style.setProperty("--boot-readout-top", Math.round(eased * travel) + "px");
    percent.textContent = String(Math.round(eased * 100)).padStart(3, "0") + "%";
    status.textContent = stages.find(([limit]) => progress <= limit)?.[1] || "READY";
    if (elapsed >= rise) boot.classList.add("is-sweeping");
    if (elapsed >= rise + sweep) boot.classList.add("is-out");
    if (elapsed >= rise + sweep + fade) finish();
  };
  const tick = (now) => {
    if (finished) return;
    render(now);
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
  // A second wall-clock keeps the readout honest when rAF is throttled.
  clock = window.setInterval(() => render(performance.now()), 100);
  window.setTimeout(finish, rise + sweep + fade + 1400);
})();

function make(tag, className, value) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (value) item.textContent = value;
  return item;
}

function control(label, listener, disabled = false, pending = state.pending) {
  const button = make("button", "button small outline", label);
  button.type = "button";
  button.disabled = disabled || pending;
  button.addEventListener("click", listener);
  return button;
}

function notice(message, kind = "", variables = null) {
  state.noticeVersion += 1;
  const box = element("notice");
  box.textContent = tr(message, variables);
  if (box.firstChild && Object.hasOwn(english, message)) {
    box.firstChild.__i18nSource = message;
    box.firstChild.__i18nVariables = variables;
  }
  box.dataset.kind = kind;
  hidden("notice", !message);
}

const SESSION_KEY = "mihomo-ui-session";

function readSession() {
  try {
    const session = JSON.parse(window.localStorage.getItem(SESSION_KEY));
    if (typeof session?.token === "string" && session.expiresAt > Date.now()) return session;
    if (session !== null) window.localStorage.removeItem(SESSION_KEY);
  } catch {
    // Storage can be unavailable in a restricted browser profile.
  }
  return null;
}

function writeSession(session) {
  try {
    window.localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  } catch {
    // The current tab can still use the token in memory.
  }
}

function startPolling() {
  if (state.poll) window.clearInterval(state.poll);
  state.poll = window.setInterval(() => {
    if (state.token && !state.refreshing) void refresh({foreground: false, full: false});
  }, 10000);
}

function stopPolling() {
  window.clearInterval(state.poll);
  state.poll = null;
}

function renderSessionControls() {
  text("session-label", tr(state.token ? "会话已配对" : "待配对"));
  const button = element("reload");
  button.textContent = tr(state.refreshing ? "正在刷新…" : "刷新状态");
  button.disabled = state.refreshing;
}

function setSession(token, expiresAt) {
  if (token !== state.token) {
    clearSpeeds();
    state.delayJob = null;
    state.delays.clear();
  }
  window.clearTimeout(state.sessionExpiry);
  if (!token && state.token && readSession()?.token === state.token) {
    try { window.localStorage.removeItem(SESSION_KEY); } catch {}
  }
  state.token = token;
  state.sessionExpiry = token ? window.setTimeout(() => {
    setSession(null);
    text("pair-message", errorText("session-required"));
  }, Math.max(0, expiresAt - Date.now())) : null;
  document.body.dataset.session = token ? "active" : "";
  renderSessionControls();
  hidden("pair-screen", Boolean(token));
  hidden("console", !token);
  hidden("reload", !token);
  if (!token) {
    stopPolling();
    state.status = null;
    state.sources = null;
    resetNodeChoice();
    state.nodeRead += 1;
    state.leaves = [];
    state.groups = [];
    state.egress = [];
    state.egressBinding = null;
    state.chainCatalog = null;
    state.exitDelays.clear();
    state.ruleEgress = null;
    state.delays.clear();
  } else {
    startPolling();
  }
}

async function request(path, data, retries = data ? 0 : 2, signal) {
  const headers = {"Accept": "application/json"};
  const token = state.token;
  if (token) headers.Authorization = "Bearer " + token;
  if (data) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      headers,
      signal,
      method: data ? "POST" : "GET",
      body: data ? JSON.stringify(data) : undefined,
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
    });
  } catch {
    if (retries > 0) {
      await new Promise((resolve) => setTimeout(resolve, 400));
      return request(path, data, retries - 1, signal);
    }
    throw new Error(tr(data
      ? "操作请求中断，正在确认系统状态…"
      : "无法连接本机控制台。请先刷新页面。如果仍然失败，再检查 mihomo-ui 是否在运行。"));
  }
  let body;
  try {
    body = await response.json();
  } catch {
    throw new Error(tr("控制台返回了无法识别的数据。"));
  }
  if (body.error === "session-required" && token && state.token === token) {
    setSession(null);
    text("pair-message", errorText("session-required"));
  }
  if (!response.ok || body.ok !== true) {
    const error = new Error(errorText(body.error));
    error.code = body.error;
    throw error;
  }
  return body.result;
}

async function updateStatus() {
  const token = state.token;
  const read = ++state.statusRead;
  const status = await request("/api/status");
  if (token !== state.token || read !== state.statusRead) return;
  const previous = state.status;
  const routeChanged = previous?.routing_epoch !== status.routing_epoch || previous?.routing_applied !== status.routing_applied
    || previous?.egress_requested !== status.egress_requested || previous?.mode !== status.mode || previous?.ready !== status.ready;
  const generationChanged = previous?.speed_binding !== status.speed_binding
    || previous?.node_generation !== status.node_generation || previous?.routing_requested !== status.routing_requested;
  const sourceChanged = previous?.node_source !== status.node_source;
  if (sourceChanged) resetNodeChoice();
  const changed = generationChanged || routeChanged || sourceChanged;
  if (changed) {
    clearSpeeds();
    state.delayJob = null;
    state.delays.clear();
    state.ruleEgress = null;
    state.ruleEgressRead += 1;
    state.exitDelays.clear();
    state.nodeRead += 1;
    state.groups = [];
    state.leaves = [];
  } else if (rulesRecovery(status)) {
    for (const [key, item] of state.delays) {
      if (performance.now() - item.at > 120000) state.delays.delete(key);
    }
  }
  if (!previous || previous.routing_epoch !== status.routing_epoch || previous.routing_requested !== status.routing_requested) {
    setRouteMode(status.routing_requested || status.routing_applied);
  }
  state.status = status;
  renderStatus();
  if (Boolean(previous?.chain) !== Boolean(status.chain) || previous?.source_schedule !== status.source_schedule) {
    renderSources();
  }
  if (changed && state.view === "routes") renderNodes();
  return changed || previous?.chain_checks?.at !== status.chain_checks?.at
    || previous?.application_health?.recovered_at !== status.application_health?.recovered_at
    || previous?.last_proxy_health?.dns_switched_at !== status.last_proxy_health?.dns_switched_at;
}

function resetNodeChoice() {
  state.manualGroup = null;
  element("node-advanced").checked = false;
  element("node-filter").value = "";
}

async function updateSources() {
  const token = state.token;
  const read = ++state.sourcesRead;
  let result;
  let issue = "";
  try {
    result = await request("/api/sources");
  } catch (error) {
    issue = error.message;
  }
  if (token !== state.token || read !== state.sourcesRead) return "";
  if (!issue) {
    const changed = !state.status?.node_source && state.sources && state.sources.active_source !== result.active_source;
    state.sources = result;
    if (changed) {
      resetNodeChoice();
      if (state.view === "routes") renderNodes();
    }
  }
  state.sourceError = issue;
  renderSources();
  renderStatus();
  return issue;
}

async function updateEgress() {
  const token = state.token;
  const read = ++state.egressRead;
  let result;
  let issue = "";
  let catalog;
  try {
    [result, catalog] = await Promise.all([request("/api/egress"), request("/api/chain", null, 0).catch(() => null)]);
  } catch (error) {
    issue = error.message;
  }
  if (token !== state.token || read !== state.egressRead) return "";
  const binding = result?.binding ?? null;
  if (state.egressBinding !== binding) {
    clearPathTests();
    state.exitDelays.clear();
    if (nodeRoute() === "proxy-only") clearSpeeds();
  }
  state.egress = result?.nodes || [];
  state.egressBinding = binding;
  state.egressError = issue;
  renderEgress();
  syncChain(catalog);
  renderStatus();
  if (state.view === "routes") renderNodes();
  return state.egressError;
}

const chainRoles = ["entry", "exit", "identity", "identity_entry"];
function draftRoles() {
  if (!element("chain-independent").checked) return chainRoles.slice(0, 2);
  return element("chain-separate").checked ? chainRoles : chainRoles.slice(0, 3);
}

function isEntry(role) {
  return role === "entry" || role === "identity_entry";
}

function pathEntry(role) {
  return element(role === "identity" && element("chain-separate").checked ? "chain-identity_entry" : "chain-entry").value;
}
const chainRoleLabels = {entry: "代理 1（入口）", exit: "代理 2（出口）", identity: "身份出口", identity_entry: "身份入口"};
const chainBackups = Object.fromEntries(chainRoles.map(role => [role, []]));

function cityName(location) {
  return location ? [...new Set([location.country, location.region, location.city].filter(Boolean))].join(" / ") : "";
}

function sameServerCountry(a, b) {
  return a?.location?.country && a.source && a.source === b.source && a.location.country === b.location?.country;
}

function chainName(id) {
  const node = state.chainCatalog?.nodes.find(item => item.id === id);
  return node ? [node.source, node.name || id.slice(0, 12)].filter(Boolean).join(" · ") : id?.slice(0, 12) || "—";
}

const hopLabels = {entry: "入口", exit: "系统出口", identity: "身份出口", identity_entry: "身份入口"};
const cityIssues = {"missing-v4": "IPv4 城市未知", "missing-v6": "IPv6 城市未知", "missing-both": "双栈城市未知",
  "country-mismatch": "国家或地区与观测不符", "family-mismatch": "IPv4 与 IPv6 城市不一致", different: "与首次实测的国家或地区不同"};
const checkLabels = {ok: "双栈响应", "ok-ipv4": "仅 IPv4 已核实", ipv4: "IPv4 观测失败", ipv6: "IPv6 观测失败", dns: "DoH 会话未建立",
  "ipv4-timeout": "IPv4 探测超时", "ipv6-timeout": "IPv6 探测超时",
  unreachable: "探测无响应", incomplete: "观测不完整", upstream: "受入口影响",
  "entry-service": "入口服务未运行", "core-service": "核心服务未运行"};

const observationTime = at => new Date(at * 1000).toLocaleTimeString(language === "en" ? "en" : "zh-CN");

function renderDiagnosis(status) {
  const sample = status.chain_checks;
  const fault = status.chain_fault;
  hidden("chain-diagnosis", !status.chain || !(sample || fault || status.mode === "blocked"));
  if (!status.chain) return;
  const list = element("chain-checks");
  list.replaceChildren();
  if (sample) {
    const phase = {baseline: "双栈观测", live: "发生故障时", local: "本机服务"}[sample.phase];
    list.append(make("span", "hint", tr(phase) + " · " + observationTime(sample.at)));
    for (const role of chainRoles) {
      const value = sample.checks[role];
      if (!value) continue;
      const city = cityIssues[sample.city_issues?.[role]];
      const badge = tag([hopLabels[role], checkLabels[value], city].filter(Boolean).map(label => tr(label)).join(" · "));
      badge.classList.toggle("issue", !["ok", "ok-ipv4", "upstream"].includes(value));
      list.append(badge);
    }
    if (Object.values(sample.checks).some(value => /^ipv[46]/.test(value))) {
      list.append(make("span", "hint", tr("探针未能确认出口地址。探测失败不会改走直连。")));
    }
  }
  if (status.mode === "blocked" && (!sample || sample.phase === "baseline"
      || !Object.values(sample.checks).some(v => !["ok", "ok-ipv4", "upstream", "incomplete"].includes(v)))) {
    list.append(tag(tr("故障位置待确认")));
  }
  text("chain-fault", fault ? [tr("上次异常"), observationTime(fault.at), tr(hopLabels[fault.role]),
    chainName(fault.node), tr(checkLabels[fault.issue])].join(" · ") : "");
}

function pathKey(role, id) {
  return isEntry(role) ? id : pathEntry(role) + "/" + id;
}

function webAvailable() {
  return Boolean(state.status?.mode === "proxy" && state.status.ready && state.status.delay_target);
}

function webButton(role, id, disabled) {
  const button = control(tr("网页复测"), () => testPath(role, id, "web-delay"), disabled, testsPaused());
  button.dataset.measure = "web-delay";
  button.setAttribute("aria-label", tr(hopLabels[role]) + " · " + chainName(id) + " · " + button.textContent);
  return button;
}

const sessionHelp = "延迟只测到受管 DoH 端点的 HTTPS 会话。每个目标单测限时 4.5 秒，批测 2.5 秒，主目标无响应时沿原路再试备用目标。";

function sessionNotice(done, count, skipped = 0) {
  const summary = tr("已建立 {done}/{count} 个 DoH 会话。", {done, count: count - skipped});
  notice(summary + (skipped ? " " + tr("本轮未测 {count} 个，请单独重试。", {count: skipped}) : ""), done ? "" : "error");
}

function pathDelay(sample) {
  const reasons = {timeout: "HTTPS 会话超时", transport: "HTTPS 连接失败", "tls-certificate": "证书验证失败",
    policy: "测试目标未获授权", failed: "测试进程失败", dns: "网页目标解析失败", dial: "拨号失败",
    "http-status": "网页响应非 2xx", "node-auth": "节点拒绝认证"};
  const describe = (ms, reason) => ms ? ms + " ms" : tr(reasons[reason] || "未响应");
  const values = [];
  if (sample.reason === "budget") values.push(tr("本轮未测，请单独重试"));
  else if (Object.hasOwn(sample, "delay")) {
    if (!sample.delay) values.push(tr("DoH 会话未建立"));
    if (sample.fallback && sample.primary) values.push(tr("主 DNS 目标"), describe(null, sample.primary));
    if (sample.reason !== "session-unavailable") {
      values.push(tr(sample.fallback ? "备用 DNS 目标" : "主 DNS 目标"), describe(sample.delay, sample.reason));
    }
  }
  if (sample.web) values.push(state.status.delay_target, describe(sample.web.delay, sample.web.reason));
  return values.join(" · ");
}

function pathSummary(role, id) {
  const sample = state.pathSamples.get(pathKey(role, id));
  if (!sample) return "";
  if (sample.issue) return tr(sample.issue);
  const values = [];
  if (Object.hasOwn(sample, "delay") || sample.web) values.push(pathDelay(sample));
  for (const key of directions) {
    const value = sample[key];
    if (value) values.push((key === "download" ? "↓ " : "↑ ") + (value.status === "ok"
      ? (value.mbps < .01 ? "<0.01" : value.mbps.toFixed(2)) + " Mbps" : speedSummary(value)));
  }
  return values.join(" · ");
}

function stopPathTest() {
  if (!state.pathJob) return;
  state.pathJob.controller.abort();
  cancelRates(state.pathSamples);
  state.pathJob = null;
  for (const role of chainRoles) {
    fillChain(role, element("chain-" + role).value);
    delete element("chain-" + role + "-backup").dataset.signature;
  }
}

function cancelPathTest() {
  stopPathTest();
  renderStatus();
  renderNodes();
  notice("已停止测试，保留已完成的数据。");
}

function clearPathTests() {
  stopPathTest();
  if (!state.pathSamples.size) return;
  state.pathSamples.clear();
  for (const role of chainRoles) {
    fillChain(role, element("chain-" + role).value);
    delete element("chain-" + role + "-backup").dataset.signature;
  }
}

function testReady(status = state.status) {
  return Boolean(status?.speed_binding && (status.mode === "blocked" || (status.mode === "proxy" && status.ready)));
}

function testsPaused() {
  // A start or route request can spend its entire health deadline in C.
  // The broker checks the fresh blocked generation on both sides of every test.
  return state.pending && !(state.status?.mode === "blocked" && testReady()
    && ["proxy.on", "proxy.routing"].includes(state.action));
}

function nodeRoute(status = state.status) {
  return status?.mode === "blocked" ? status.routing_requested || status.routing_applied : status?.routing_applied;
}

function canTestPath(entry, exit) {
  if (!entry || entry === exit || !element("chain-enabled").checked || !testReady()
      || !state.chainCatalog?.binding || state.chainCatalog.binding !== state.egressBinding) return false;
  // Never present an exit as a direct test entry, including an unsaved draft.
  const current = state.chainCatalog.chain;
  for (const role of ["exit", "identity"]) {
    if (entry === current?.[role] || entry === current?.anchors?.[role]
        || current?.backups?.[role]?.includes(entry)) return false;
    if (role === "identity" && !element("chain-independent").checked) continue;
    if (entry === element("chain-" + role).value || chainBackups[role].includes(entry)) return false;
  }
  return true;
}

function renderPathTools(box, role, id) {
  const key = pathKey(role, id);
  const [entry, exit] = key.split("/");
  const running = state.pathJob?.busy.has(key);
  const valid = id && canTestPath(entry, exit);
  const disabled = !valid || Boolean(state.speedJob || state.delayJob);
  const summary = pathSummary(role, id);
  const signature = JSON.stringify([key, running, disabled, summary, language, testsPaused(), webAvailable()]);
  if (box.dataset.signature === signature) return;
  box.dataset.signature = signature;
  const tools = make("div", "path-tools");
  if (running) {
    tools.append(control(tr("停止测试"), cancelPathTest, false, false));
  } else {
    for (const kind of ["delay", "speed"]) {
      const button = control(tr(kind === "delay" ? "测延迟" : "测速"),
        () => testPath(role, id, kind), disabled, testsPaused());
      button.dataset.measure = kind;
      button.setAttribute("aria-label", tr(hopLabels[role]) + " · " + chainName(id) + " · " + button.textContent);
      tools.append(button);
    }
    if (webAvailable() && id) {
      tools.append(webButton(role, id, disabled));
    }
    if (box.id) {
      tools.append(control(tr("浏览节点"), () => {
        const radio = element("browse-" + role);
        radio.click();
        radio.focus({preventScroll: true});
        element("route-nodes").scrollIntoView({block: "start"});
      }, Boolean(state.pathJob), testsPaused()));
    }
  }
  const output = make("output", "path-result", running ? tr("测试中…") : summary);
  box.replaceChildren(tools, output);
}

async function testPath(role, id, kind) {
  const token = state.token;
  const generation = state.status?.speed_binding;
  const catalog = state.chainCatalog;
  if (!token || !generation || !catalog || (!id && state.pathJob) || testsPaused()) return;
  if (kind === "web-delay" && (!id || !webAvailable())) return;
  const binding = catalog.binding;
  const keys = (id ? [id] : chainMatches().map(node => node.id))
    .map(node => pathKey(role, node)).filter(key => canTestPath(...key.split("/")));
  const count = keys.length;
  if (!count) return;
  const [first, last] = keys[0].split("/");
  const title = id
    ? tr(last ? "测双跳路径" : "测入口单跳") + " · " + [first, last].filter(Boolean).map(chainName).join(" → ")
    : tr(hopLabels[role]) + " · " + tr(kind === "delay" ? "全部测延迟" : "全部测速") + " · " + count;
  const path = id ? tr("该入口会看到本机公网 IP。测试不会切换当前路由。")
    : tr(isEntry(role) ? "测试 {count} 个入口，每个入口都能看到本机公网 IP。"
      : "通过 {entry} 测试 {count} 个出口。只有该入口能看到本机公网 IP。", {count, entry: chainName(first)})
      + " " + tr("测试不会切换当前路由。");
  const cost = kind === "web-delay"
    ? tr("通过所选路径向 {host} 发送 HTTPS HEAD，连接和响应限时 8 秒，另计解析时间。目标可见路径出口 IP。结果不参与放行或换点。", {host: state.status.delay_target})
    : kind === "delay" ? tr(sessionHelp)
    : tr("下载和上传合计最多 {mib} MiB，另有协议开销。speed.cloudflare.com 可见测试路径的出口 IP。", {mib: count * 1.5});
  const current = () => state.token === token && state.view === "routes" && !testsPaused()
    && state.status?.speed_binding === generation && state.chainCatalog?.binding === binding;
  if (!await ask(title, path + " " + cost) || !current() || state.speedJob || state.delayJob) return;
  await runTests({keys, kind, single: Boolean(id), path: true, generation, binding, current,
    valid(key) {
      const [entry, exit] = key.split("/");
      return canTestPath(entry, exit) && pathKey(role, exit || entry) === key;
    },
    label: key => chainName(key.split("/").at(-1)),
    selector(key) {
      const [entry, exit] = key.split("/");
      return exit ? {entry, exit} : {entry};
    },
  });
}

function fillChain(role, selected) {
  const menu = element("chain-" + role);
  const query = element("chain-" + role + "-filter").value.trim().toLowerCase();
  const catalog = state.chainCatalog;
  menu.replaceChildren(option("", tr("选择已审核节点")));
  for (const node of catalog?.nodes || []) {
    const label = [node.source || catalog.source, node.name || node.id.slice(0, 12), node.protocol, cityName(node.location)].filter(Boolean).join(" · ");
    const sample = pathSummary(role, node.id);
    if (!query || label.toLowerCase().includes(query)) menu.append(option(node.id, sample ? label + " · " + sample : label));
  }
  menu.value = selected || "";
}

function renderBackups(role, active, reserved) {
  const catalog = state.chainCatalog;
  const prefix = "chain-" + role;
  const menu = element(prefix + "-backup");
  const list = element(prefix + "-backups");
  const selected = element(prefix).value;
  const server = catalog?.nodes.find(node => node.id === selected);
  const baseline = selected && selected === catalog?.chain?.[role] && catalog?.observed?.[role];
  const original = selected && selected === catalog?.chain?.[role] && catalog?.chain?.anchors?.[role];
  const same = baseline && cityName(server?.location) === cityName(baseline);
  const hint = [server?.location ? tr(same ? "服务器与首次实测" : "服务器") + " · " + cityName(server.location)
    : selected && tr("城市未知，无法自动切换"), original && tr("首次手选") + " · " + chainName(original),
    baseline && !same && tr("首次实测") + " · " + cityName(baseline)];
  text(prefix + "-location", hint.filter(Boolean).join(" · "));
  renderPathTools(element(prefix + "-test"), role, selected);
  const signature = JSON.stringify([catalog?.binding, selected, active, reserved, language, state.pending, webAvailable(),
    [...state.pathJob?.busy.keys() || []], Boolean(state.status?.speed_binding), Boolean(state.speedJob || state.delayJob)]);
  if (menu.dataset.signature === signature) return;
  menu.dataset.signature = signature;
  const anchor = original ? catalog.nodes.find(node => node.id === original) : server;
  const options = (catalog?.nodes || []).filter(node => sameServerCountry(anchor, node)
    && !active.includes(node.id) && !reserved.includes(node.id)
    && !Object.values(catalog.chain?.anchors || {}).includes(node.id));
  menu.replaceChildren(option("", tr(!selected ? "先选择主节点" : options.length ? "添加同一国家或地区的备用节点" : "暂无符合条件的备用节点")));
  for (const node of options) menu.append(option(node.id, chainName(node.id) + " · " + cityName(node.location)));
  menu.disabled = state.pending || !options.length;
  list.replaceChildren();
  for (const [index, id] of chainBackups[role].entries()) {
    const item = document.createElement("li");
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "button small";
    remove.textContent = tr("移除备用");
    remove.disabled = state.pending;
    remove.addEventListener("click", () => {
      stopPathTest();
      chainBackups[role].splice(index, 1);
      renderStatus();
      renderNodes();
    });
    const tools = make("div", "path-test");
    renderPathTools(tools, role, id);
    item.append(chainName(id), " ", remove, tools);
    list.append(item);
  }
}

function setRouteMode(mode) {
  element(mode === "proxy-only" ? "route-fixed" : "route-rules").checked = true;
}

function routeName(fixed, chain) {
  return tr(chain ? "双跳" : "单跳") + " · " + tr(fixed ? "仅代理" : "规则路由");
}

function syncChain(catalog) {
  const changed = state.chainCatalog?.binding !== catalog?.binding
    || catalog?.nodes.length !== state.chainCatalog?.nodes.length
    || catalog?.nodes.some((node, i) => node.id !== state.chainCatalog?.nodes[i]?.id);
  state.chainCatalog = catalog;
  if (!changed || !catalog) return;
  clearPathTests();
  const path = catalog.chain;
  setRouteMode(catalog.mode);
  element("chain-enabled").checked = Boolean(path);
  element(path ? "browse-exit" : "browse-entry").checked = true;
  element("chain-independent").checked = Boolean(path?.identity || catalog.identity_preference);
  element("chain-separate").checked = Boolean(path?.identity_entry || catalog.identity_entry_preference);
  for (const role of chainRoles) {
    chainBackups[role] = [...(path?.backups?.[role] || [])];
    element("chain-" + role + "-backup").removeAttribute("data-signature");
    element("chain-" + role + "-filter").value = "";
    fillChain(role, path?.[role] || catalog[role + "_preference"]);
  }
  const saved = path ? catalog.single_egress : state.status?.egress_requested;
  element("egress-select").value = state.egress.some(node => node.id === saved) ? saved : "";
}

function renderRouting(status) {
  const catalog = state.chainCatalog;
  const enabled = element("chain-enabled").checked;
  const independent = element("chain-independent").checked;
  const fixed = element("route-fixed").checked;
  const path = status.chain;
  const separate = independent && element("chain-separate").checked;
  const roles = enabled ? draftRoles() : [];
  const active = roles.map(role => element("chain-" + role).value);
  const reserved = roles.flatMap(role => chainBackups[role]);
  const used = [...active, ...roles.flatMap((role, i) => chainBackups[role].filter(id => id !== active[i]))];
  for (const role of roles) renderBackups(role, active, reserved);
  const stale = !catalog || catalog.binding !== state.egressBinding
    || chainRoles.some(role => catalog.chain?.[role] !== path?.[role]);
  const chosen = element("egress-select").value;
  const live = status.mode === "proxy" && status.ready;
  const missing = used.some(id => !id) || new Set(used).size !== used.length;
  const samePath = enabled ? path && roles.every((role, i) => active[i] === path[role]
    && JSON.stringify(chainBackups[role]) === JSON.stringify(path.backups?.[role] || []))
    && Boolean(path.identity) === independent && Boolean(path.identity_entry) === separate && status.identity_ready !== false
    : !path && (!fixed || chosen === status.egress_requested);
  const unchanged = live && samePath && status.routing_applied === (fixed ? "proxy-only" : "rules");
  const leave = path && !enabled;
  const action = leave ? (fixed ? "返回固定出口" : "返回规则路由")
    : enabled ? (path ? "应用双跳更改" : "启用双跳") : fixed ? "应用固定出口" : "应用规则路由";
  const problem = status.mode === "direct" && (fixed || enabled) ? errorText("proxy-enable-required")
    : (enabled || path) && stale ? tr("需要重新读取路由和节点列表。")
    : missing ? tr("请为每一跳选择不同的节点。")
    : !enabled && fixed && !state.egress.length ? tr("当前订阅没有可用的固定出口。请确认订阅已通过验证，或到“订阅”页切换来源。")
    : !enabled && fixed && (!chosen || !state.egressBinding) ? errorText("egress-required") : "";
  const badge = live ? tr("已生效") + " · " + routeName(status.routing_applied === "proxy-only", path)
    : tr(status.mode === "blocked" ? "流量已阻断" : status.mode === "direct" ? "系统直连" : "未放行");
  const backend = status.isolation_backend === "microvm" ? "MicroVM" : "";
  text("route-live", backend ? [badge, backend].join(" · ") : badge);
  element("route-live").classList.toggle("active", Boolean(live));
  text("route-explanation", tr(fixed ? "所有受管流量和 DNS 都走代理，忽略 DIRECT 规则。"
    : "订阅规则决定哪些流量走代理。命中 DIRECT 的流量会直连。"));
  text("chain-help", tr(!catalog ? "需要已审核的本地订阅" : enabled
    ? "双跳 · 仅支持 TCP。取消勾选可返回单跳。" : "单跳 · 勾选后通过入口和出口两个节点。"));
  hidden("single-choice", !fixed || enabled);
  hidden("route-nodes", !enabled && (Boolean(path) || fixed !== (nodeRoute(status) === "proxy-only")));
  renderDiagnosis(status);
  text("path-test-help", tr(testReady(status)
    ? "入口测单跳，出口经所选入口测双跳。测速结果只适用于本次组合。"
    : "等待受保护的测试通道就绪。"));
  hidden("chain-pickers", !enabled);
  hidden("chain-identity-picker", !independent);
  hidden("chain-separate-option", !independent);
  hidden("chain-identity_entry-picker", !separate);
  element("chain-separate").disabled = state.pending || !enabled || !independent;
  for (const id of ["route-rules", "route-fixed"]) element(id).disabled = state.pending;
  element("chain-enabled").disabled = state.pending || !catalog;
  element("chain-independent").disabled = state.pending || !enabled;
  for (const role of roles) {
    element("chain-" + role).disabled = state.pending;
    element("chain-" + role + "-filter").disabled = state.pending;
  }
  element("egress-select").disabled = state.pending || enabled || !fixed || !state.egress.length;
  text("chain-save", tr(unchanged ? "已应用" : action));
  element("chain-save").disabled = Boolean(!status.mode || state.pending || unchanged || problem);
  hidden("route-preview", Boolean(unchanged));
  text("route-preview", tr("将应用") + " · " + routeName(fixed, enabled));
  text("route-note", problem || tr(leave ? "切换至单跳后，代理服务继续运行。" : "切换时先进入保护模式 C，验证通过后恢复联网。"));
  const recovery = path && status.chain_recovery;
  hidden("chain-recovery", !recovery);
  if (recovery) {
    const results = {ready: "已记录双栈出口基准", "ready-ipv4": "已记录出口基准，部分路径仅核实 IPv4",
      unobserved: "缺少有效基准，未切换", unavailable: "观测不完整，未切换", different: "国家或地区不同，未切换",
      "unknown-city": "无法核实出口位置，未切换", "no-candidate": "没有符合条件的备选节点", matched: "候选比对通过，等待整链验证",
      responsive: "当前节点仍有响应，未切换"};
    text("chain-recovery", [tr("自动切换"), recovery.role && tr(chainRoleLabels[recovery.role]),
      tr(results[recovery.result]), recovery.at && tr("上次检查 {time}", {time: observationTime(recovery.at)}),
      recovery.next_retry && tr("下次重试 {time}", {time: observationTime(recovery.next_retry)})].filter(Boolean).join(" · "));
  }
  if (path) {
    element("recover-cached").disabled = true;
    element("recover-download").disabled = true;
    const route = chainName(path.entry) + " → " + chainName(path.exit);
    const identity = chainName(path.identity_entry || path.entry) + " → " + chainName(path.identity || path.exit);
    text("chain-status", route);
    text("chain-identity-status", "Firefox Identity · " + identity + " · " + tr(status.identity_ready ? "当前已放行" : "未放行"));
    if (status.mode !== "direct") {
      text("current-egress", status.ready ? route : tr("未放行"));
      text("current-egress-meta", tr("链式代理") + " · TCP");
    }
  } else {
    const single = state.egress.find(node => node.id === status.egress_requested);
    text("chain-status", live && status.routing_applied === "proxy-only" && single?.name ? single.name : "");
    text("chain-identity-status", "");
  }
}

function applyRouting() {
  if (element("chain-save").disabled) return;
  const enabled = element("chain-enabled").checked;
  const mode = element("route-fixed").checked ? "proxy-only" : "rules";
  const request = {mode};
  if (enabled || state.status?.chain) {
    request.binding = state.chainCatalog.binding;
    request.chain = enabled ? "on" : "off";
  } else if (mode === "proxy-only") {
    request.binding = state.egressBinding;
  }
  if (enabled) {
    request.entry = element("chain-entry").value;
    request.exit = element("chain-exit").value;
    request.identity = element("chain-independent").checked ? element("chain-identity").value : "follow";
    if (request.identity !== "follow") {
      if (element("chain-separate").checked) request.identity_entry = element("chain-identity_entry").value;
      else if (state.chainCatalog.identity_entry_preference || state.chainCatalog.chain?.identity_entry) request.identity_entry = "follow";
    }
    for (const role of draftRoles()) {
      if (chainBackups[role].length || state.chainCatalog.chain?.backups?.[role]) {
        request[role + "_backup"] = chainBackups[role];
      }
    }
  } else if (mode === "proxy-only") {
    request.egress = element("egress-select").value;
  }
  let copy = enabled ? chainName(request.entry) + " → " + chainName(request.exit)
    + " · Firefox Identity · " + chainName(request.identity_entry && request.identity_entry !== "follow" ? request.identity_entry : request.entry)
    + " → " + chainName(request.identity === "follow" ? request.exit : request.identity)
    : (request.chain === "off" ? tr("关闭双跳后，身份浏览器将恢复原严格入口。") + " " : "")
      + (request.egress ? element("egress-select").selectedOptions[0].textContent : "");
  if (enabled) {
    for (const role of chainRoles) {
      const reserves = request[role + "_backup"];
      if (reserves) copy += " · " + tr(chainRoleLabels[role]) + " " + tr("手选备用")
        + " · " + (reserves.map(chainName).join(" → ") || tr("已清空"));
    }
    copy += " " + tr("探测备用入口时，该入口能看到本机公网 IP。");
  }
  void change("proxy.routing", request, tr("已提交路由更改。"), {
    title: element("chain-save").textContent + " · " + mode,
    copy: [copy, element("route-explanation").textContent, tr("切换时先进入保护模式 C，验证通过后恢复联网。")].filter(Boolean).join(" "),
  });
}

for (const role of chainRoles) {
  element("browse-" + role).addEventListener("change", () => {
    element("node-list").scrollTop = 0;
    renderNodes();
  });
  element("chain-" + role + "-filter").addEventListener("input", () => {
    const menu = element("chain-" + role);
    const before = menu.value;
    fillChain(role, before);
    if (menu.value !== before) {
      menu.dispatchEvent(new Event("change"));
      return;
    }
    renderStatus();
  });
  element("chain-" + role).addEventListener("change", event => {
    stopPathTest();
    if (isEntry(role)) {
      for (const key of ["exit", "identity"]) fillChain(key, element("chain-" + key).value);
    }
    const path = state.chainCatalog?.chain;
    chainBackups[role] = event.target.value === path?.[role] ? [...(path?.backups?.[role] || [])] : [];
    renderStatus();
    renderNodes();
  });
  element("chain-" + role + "-backup").addEventListener("change", event => {
    const selected = event.target.value;
    stopPathTest();
    if (selected) chainBackups[role].push(selected);
    renderStatus();
    renderNodes();
  });
}
for (const id of ["route-rules", "route-fixed", "chain-enabled", "chain-independent", "chain-separate"]) {
  element(id).addEventListener("change", () => {
    stopSpeed();
    if (id === "chain-enabled") {
      element("node-filter").value = "";
      element(element("chain-entry").value ? "browse-exit" : "browse-entry").checked = true;
    }
    if (!draftRoles().includes(browseRole())) element("browse-exit").checked = true;
    if (id === "chain-separate") fillChain("identity", element("chain-identity").value);
    renderStatus();
    renderNodes();
  });
}
element("chain-save").addEventListener("click", applyRouting);

function renderEgress() {
  const select = element("egress-select");
  const prior = select.value;
  select.replaceChildren(option("", tr(state.egress.length ? "选择固定出口" : "暂无可用出口")));
  for (const node of state.egress) {
    const label = node.name || node.id.slice(0, 12);
    select.append(option(node.id, node.protocol ? label + " · " + node.protocol : label));
  }
  // The active chain exit is never an implicit choice for a single hop.
  const choice = prior || (state.status?.chain ? state.chainCatalog?.single_egress : state.status?.egress_requested);
  select.value = state.egress.some((node) => node.id === choice) ? choice : "";
}

function rulesMode(status) {
  return (status.routing_requested || status.routing_applied) === "rules"
    && status.routing_applied !== "proxy-only" && !status.egress_requested;
}

function rulesRecovery(status = state.status) {
  return status?.mode === "blocked" && rulesMode(status);
}

function rulesDegraded(status) {
  const health = status?.last_proxy_health;
  return status?.mode === "proxy" && rulesMode(status) && health?.ok === false
    && (health.failure_stages?.includes("mixed-request") || health.managed_dns_ok === false);
}

async function updateRuleEgress() {
  const token = state.token;
  const read = ++state.ruleEgressRead;
  if (!rulesRecovery() && (state.status?.mode !== "proxy" || (!state.status.ready && !rulesMode(state.status)))) return "";
  let result = null;
  let issue = "";
  try {
    result = await request("/api/rule-egress");
  } catch {
    issue = tr("无法读取当前节点和延迟。");
  }
  if (token !== state.token || read !== state.ruleEgressRead) return "";
  const previous = state.ruleEgress;
  state.ruleEgress = result;
  renderStatus();
  if (state.view === "routes" && (state.status.routing_applied === "proxy-only"
      ? previous?.node !== result?.node || previous?.delay !== result?.delay
      : previous?.group !== result?.group)) renderNodes();
  return issue;
}

async function updateNodes() {
  const read = ++state.nodeRead;
  const fixed = nodeRoute() === "proxy-only";
  const mode = fixed ? "fixed" : "rules";
  if (state.nodeMode !== mode) {
    element("node-filter").value = "";
    state.nodeMode = mode;
  }
  if (fixed) return "";
  state.nodeError = "";
  if (!rulesRecovery() && !state.delayJob) state.delays.clear();
  try {
    const result = await request("/api/nodes");
    if (read !== state.nodeRead) return "";
    state.leaves = Array.isArray(result?.leaves) ? result.leaves : [];
    state.groups = Array.isArray(result?.groups) ? result.groups : [];
    if (state.leaves.length) state.groups.push({name: "", members: state.leaves});
    if (!state.groups.some((group) => group.name === state.manualGroup)) state.manualGroup = null;
  } catch (error) {
    if (read !== state.nodeRead) return "";
    state.leaves = [];
    state.groups = [];
    state.nodeError = error.message;
  }
  renderNodes();
  return state.nodeError;
}

function renderStatus() {
  const status = state.status || {};
  const activeRoute = status.routing_applied;
  const mode = status.mode;
  document.body.dataset.mode = mode === "direct" || mode === "proxy" || mode === "blocked" ? mode : "";
  const ready = status.ready;
  let headline = "读取中";
  let description = "";
  let badge = "—";
  if (state.pending && state.action === "proxy.on") {
    headline = "正在验证代理配置";
    description = "系统正在启动核心并检查 TUN、DNS 和出口，完成后会自动更新。";
    badge = "验证中";
  } else if (state.pending && state.action === "proxy.off") {
    headline = "正在关闭代理";
    description = "系统正在停止核心并恢复直连，完成后会自动更新。";
    badge = "关闭中";
  } else if (mode === "proxy") {
    headline = rulesDegraded(status) ? "远端连接异常" : ready ? "代理运行中" : "代理验证中";
    description = rulesDegraded(status)
      ? failureSummary(status) + " · " + tr("系统正在复查远端连接，完整检查通过后自动续租。")
      : "策略验证、TUN 和 DNS 状态由系统服务维护。";
    badge = "模式 B";
  } else if (mode === "direct") {
    headline = "直连模式";
    description = "本机流量按系统直连策略发送。";
    badge = "模式 A";
  } else if (mode === "blocked") {
    const healthFailed = status.last_proxy_health?.ok === false;
    if (state.pending) {
      headline = "正在验证代理配置";
      description = "系统正在启动核心并检查 TUN、DNS 和出口，完成后会自动更新。";
      badge = "验证中";
    } else if (state.settling && !healthFailed) {
      headline = "正在确认代理状态";
      description = "正在读取最终的路由和健康结果，完成后会自动更新。";
      badge = "确认中";
    } else {
      const failure = failureSummary(status);
      headline = "流量已阻断";
      description = status.chain
        ? (failure ? failure + " · " : "") + tr("双跳验证未通过。可在路由与节点页重试、更换节点或取消勾选链式代理并应用。")
        : rulesRecovery(status)
        ? (failure ? tr("代理未通过验证：") + failure + " · " : "") + tr("系统会自动复查，验证通过后恢复联网。也可在“路由与节点”查看三路检查结果或直接切换节点。")
        : failure ? tr("代理验证未通过。失败原因：{reason}。请在“路由与节点”中选择一个固定出口并应用，验证通过后会恢复代理。", {reason: failure})
        : "系统处于保护状态。请在“路由与节点”中选择一个固定出口并应用。验证通过后会恢复代理。";
      badge = "模式 C";
    }
  } else if (mode) {
    headline = "状态待确认";
    description = "系统暂未确认代理策略。";
  }
  text("mode-title", tr(headline));
  text("mode-detail", tr(description));
  text("mode-badge", tr(badge));
  const fixed = state.egress.find((item) => item.id === status.egress_requested);
  const activeFixed = activeRoute === "proxy-only";
  const rule = state.ruleEgress;
  const ruleSession = rulesRecovery(status) && state.delays.get(rule?.node);
  const fixedSession = state.exitDelays.get(fixed?.id);
  const ruleDelay = !rulesRecovery(status) && rule?.delay;
  const fixedDelay = !fixed?.name || fixed.name === rule?.node ? rule?.delay : null;
  text("egress-head", mode === "direct" ? tr("出站方式") : status.chain ? tr("链式代理")
    : activeFixed ? tr("固定出口") : activeRoute === "rules" ? tr("规则默认出口") : tr("当前出口"));
  text("current-egress", mode === "direct" ? tr("系统直连")
    : activeFixed ? (fixed?.name || rule?.node || tr("已审核节点"))
    : activeRoute === "rules" ? (rule?.node || tr("规则分流")) : "—");
  text("current-egress-meta", mode === "direct" ? tr("不经过代理核心")
    : activeFixed ? [fixed?.protocol || rule?.type, fixedSession ? pathDelay(fixedSession)
        : fixedDelay ? fixedDelay + " ms" : tr("延迟未测"), tr("固定出口")]
        .filter(Boolean).join(" · ")
    : activeRoute === "rules" ? (rule?.node
        ? [rule.group || tr("规则组"), ruleSession ? pathDelay(ruleSession) : ruleDelay ? ruleDelay + " ms" : tr("延迟未测"), rule.type]
            .filter(Boolean).join(" · ")
        : tr("未读取到规则默认出口")) : "—");
  const routeLabel = mode => status.chain && ["rules", "proxy-only"].includes(mode)
    ? routeName(mode === "proxy-only", true) : term(mode);
  for (const id of ["overview-route", "route-applied"]) text(id, routeLabel(activeRoute));
  text("route-requested", routeLabel(status.routing_requested));
  text("route-phase", term(status.routing_phase));
  text("overview-phase", term(status.routing_phase));
  text("fixed-source", state.sources?.selected || "—");
  text("metric-tun", resultText(status.last_proxy_health?.tun_ok));
  renderNodeChecks(status);
  text("metric-dns", status.dns_validation ? term(status.dns_validation) : "—");
  text("metric-firewall", term(status.verification));
  text("metric-lease", status.authorization_lease?.active ? status.authorization_lease.remaining + " s"
       : mode === "proxy" || mode === "blocked" ? tr("未授权") : "—");
  text("overview-dns", term(status.dns_mode));
  const probe = mode !== "direct" && status.last_proxy_health;
  text("overview-transport", probe ? resultText(probe.data_plane_ok) : "—");
  text("overview-managed-dns", probe ? resultText(probe.managed_dns_ok) : "—");
  text("overview-source-requested", state.sources?.selected || "—");
  text("overview-source-active", state.sources?.active_source || "—");
  text("overview-source-schedule", term(status.source_schedule));
  const refreshResult = status.profile_refresh?.result || state.sources?.verification;
  const rolledBack = refreshResult === "rolled-back" || refreshResult === "rolled_back";
  text("overview-source-result", term(status.profile_refresh?.reason || refreshResult));
  hidden("source-rollback", !(rolledBack && state.sources?.selected
    && state.sources?.active_source && state.sources.selected !== state.sources.active_source));
  hidden("recovery", mode !== "blocked" || Boolean(status.chain));
  hidden("retry-route", mode !== "blocked");
  element("retry-route").disabled = state.pending;
  text("proxy-toggle", mode === "direct" ? tr("启动代理") : tr("关闭代理"));
  element("proxy-toggle").disabled = state.pending || !["direct", "proxy", "blocked"].includes(mode);
  element("recover-cached").disabled = state.pending || status.source_recovery_cache !== "eligible";
  element("recover-download").disabled = state.pending;
  renderRouting(status);
}

function tag(label, selected = false) {
  return make("span", selected ? "tag active" : "tag", label);
}

function row(name, description) {
  const item = make("div", "data-row");
  const body = make("div", "data-body");
  const label = make("div", "data-title", name);
  const actions = make("div", "data-actions");
  body.append(label);
  if (description) body.append(make("p", "", description));
  item.append(body, actions);
  return {item, label, actions};
}

function renderSources() {
  const list = element("source-list");
  const records = state.sources?.sources || [];
  list.replaceChildren();
  const note = state.sourceError || (records.length ? "" : tr("暂无登记来源，请先导入订阅。"));
  hidden("source-empty", !note);
  text("source-empty", note);
  const blocked = state.status?.mode === "blocked";
  const chained = Boolean(state.status?.chain);
  const schedule = state.status?.source_schedule;
  const hint = chained ? tr("双跳期间暂停自动刷新。切回单跳后可刷新、切换订阅或恢复缓存。")
    : blocked ? tr("保护模式下，切换只会选择订阅。请使用可用缓存或授权重新下载，验证后才会启用。")
    : schedule && schedule !== "scheduled" ? tr("自动刷新 · {state}", {state: term(schedule)}) : "";
  text("source-schedule", hint);
  hidden("source-schedule", !hint);
  const fetch = state.status?.source_fetch;
  const info = [];
  if (fetch && fetch.result !== "deferred") {
    if (fetch.at) info.push(tr("上次下载"), new Date(fetch.at * 1000).toLocaleString(language === "en" ? "en" : "zh-CN"));
    info.push(...[fetch.result, fetch.phase, fetch.application].filter(Boolean).map(term));
  }
  if (fetch?.http_status) info.push("HTTP " + fetch.http_status);
  const refresh = state.status?.profile_refresh;
  for (const record of [fetch, refresh]) {
    if (record?.reason === "authorization-required") info.push(term(record.reason));
    for (const [role, issue] of Object.entries(record?.selection_issues || {})) info.push(role + " " + term(issue));
  }
  text("source-detail", info.join(" · "));
  hidden("source-detail", !info.length);
  text("refresh-source", tr(blocked ? "重新下载" : "刷新当前订阅"));
  hidden("source-cached", !blocked || state.status.source_recovery_cache !== "eligible");
  element("source-cached").disabled = state.pending || chained;
  element("refresh-source").disabled = state.pending || chained || !state.sources?.selected;
  element("add-source").disabled = state.pending;
  for (const source of records) {
    const active = source.id === state.sources.active_source;
    const selected = source.id === state.sources.selected;
    const {item, label, actions} = row(source.id, tr(source.settled_digest ? "已有通过验证的快照" : "等待可用快照"));
    if (active) label.append(tag(tr("运行中"), true));
    if (selected && !active) label.append(tag(tr("已请求")));
    actions.append(
      control(tr(blocked && selected ? "检查缓存" : "切换"), () => change("source.use", {id: source.id},
        tr(blocked ? "已选订阅，请使用缓存或授权重新下载。" : "已提交来源切换。"), blocked ? null : {
        title: tr("切换订阅"),
        copy: tr("更换来源后，代理会重新验证新配置。当前连接可能短暂中断。"),
      }), (chained && (Boolean(state.sources?.selected) || !source.settled_digest)) || (!blocked && selected && active)),
      control(tr("修改"), () => openSource(source)),
      control(tr("撤销"), () => change("source.revoke", {id: source.id}, tr("已撤销来源。"), {
        title: tr("撤销来源"),
        copy: tr("系统窗口将请求管理员确认。若撤销当前运行来源，系统会进入保护模式。"),
      }))
    );
    list.append(item);
  }
}

function currentPaths() {
  const groups = new Map(state.groups.map(group => [group.name, group.selected]));
  return [["MATCH", state.ruleEgress?.node], ["lf-remote", groups.get("lf-remote")], ["lf-dns", groups.get("lf-dns")]];
}

function exitChecks(extra, group, sample) {
  if (Number.isInteger(sample.alternatives_ok)) {
    extra.push(tr("{group} 有 {count} 个备选通过独立 HTTPS 检查。", {group, count: sample.alternatives_ok}));
  }
  const reason = {different: "{group} 出口国家或地区不同，保留原选择。",
    "ready-ipv4": "{group} 仅核实了 IPv4 出口城市，IPv6 未建立会话。",
    "ipv4-unavailable": "{group} 无法核实 IPv4 出口，保留原选择。",
    "ipv6-unavailable": "{group} 无法核实 IPv6 出口，保留原选择。",
    "unknown-city": "{group} 无法核实出口位置，保留原选择。",
    unobserved: "{group} 缺少有效的出口基准，保留原选择。",
    unavailable: "{group} 无法核实双栈出口，保留原选择。"}[sample.exit_check];
  if (reason) extra.push(tr(reason, {group}));
}

function renderNodeChecks(status) {
  if (element("chain-enabled").checked) {
    hidden("node-checks", true);
    return;
  }
  const health = status.last_proxy_health || {};
  const recovery = rulesRecovery(status);
  const extra = [];
  if (recovery || rulesDegraded(status)) {
    const failed = failureSummary(status);
    if (failed) extra.push(failed);
    const paths = currentPaths();
    const names = paths.map(([, name]) => name).filter(Boolean);
    if (new Set(names).size < names.length) extra.push(tr("多个路径使用同一节点。"));
    for (const [role, name] of paths) {
      const session = recovery && state.delays.get(name);
      extra.push(role + " " + (name || "—") + (session ? " · " + pathDelay(session) : ""));
    }
    extra.push(tr("严格入口 HTTP") + " " + resultText(health.data_plane_ok),
      tr("受管 DNS") + " " + resultText(health.managed_dns_ok),
      tr("系统 DNS") + " " + resultText(health.application_dns_ok),
      "TUN " + resultText(health.tun_ok));
    if (["node-auth", "session-unavailable"].includes(health.dns_leaf_session)) {
      extra.push(tr("DNS 节点会话失败，缓存仍可能回答查询。"));
    }
    if (health.managed_dns_ok === false && !health.dns_recovery) {
      extra.push(tr("受管 DNS 查询失败，系统会检查 lf-dns 和备选节点。"));
    }
    if (health.data_plane_ok === false && health.failure_stages?.includes("mixed-request")) {
      extra.push(tr("严格入口未响应，系统会复测 lf-remote。"));
    }
  }
  if ((recovery || status.mode === "proxy") && health.dns_recovery) {
    const outcome = {"no-session": "本轮没有备选节点建立 DoH 会话。", incomplete: "DoH 会话抽查尚未完成。",
      "cold-validator": "DoH 会话已建立，正在等待本地验证器解析。", validated: "本地验证器已确认解析结果。",
      unchanged: "保留原 DNS 节点。", budget: "本轮 DNS 恢复时间不足。", "rolled-back": "已恢复原 DNS 节点。"};
    if (Object.hasOwn(outcome, health.dns_recovery)) extra.push(tr(outcome[health.dns_recovery]));
    if (health.dns_candidates_ok > 0) {
      extra.push(tr("本轮有 {count} 个 DNS 备选节点建立了 DoH 会话。", {count: health.dns_candidates_ok}));
    }
  }
  if ((recovery || status.mode === "proxy") && health.dns_survey_total) {
    extra.push(tr("近期 DNS 候选已测 {tested}/{total}，可用 {ok}", {
      tested: health.dns_survey_tested, total: health.dns_survey_total, ok: health.dns_survey_ok}));
  }
  if (health.dns_switched_at) {
    extra.push(tr("{time} 已自动切换 lf-dns。", {
      time: new Date(health.dns_switched_at * 1000).toLocaleTimeString()}));
  }
  if (recovery || status.mode === "proxy") exitChecks(extra, "lf-remote", health);
  if (health.remote_recovered_at) {
    extra.push(tr("{time} 已自动切换 lf-remote，出口国家或地区一致。", {
      time: new Date(health.remote_recovered_at * 1000).toLocaleTimeString()}));
  }
  const sample = status.application_health;
  const visible = status.mode === "proxy" && status.routing_applied === "rules" && sample?.checks;
  if (visible) exitChecks(extra, "MATCH", sample);
  if (visible && sample.recovered_at) {
    extra.push(tr("{time} 已自动切换默认应用节点，出口国家或地区一致。", {
      time: new Date(sample.recovered_at * 1000).toLocaleTimeString()}));
  }
  hidden("node-checks", !visible && !extra.length);
  if (!visible) {
    text("node-checks", extra.join(" · "));
    return;
  }
  const time = new Date(sample.at * 1000).toLocaleString(language === "en" ? "en" : "zh-CN");
  const parts = [tr("核心探测") + " " + resultText(status.last_proxy_health?.ok), tr("上次检查 {time}", {time})];
  for (const [key, label] of [["rules-https", "桌面 HTTPS"], ["strict-https", "严格入口 HTTPS"]]) {
    const value = sample.checks[key];
    if (value) parts.push(tr(label) + " " + resultText(value === "not-probed" ? null : value === "passed"));
  }
  text("node-checks", parts.concat(extra).join(" · "));
}

function defaultNodeGroup() {
  // /api/nodes only lists manual selectors. The overview may also report
  // an automatic group or a leaf, neither of which can be selected here.
  const target = state.ruleEgress?.group;
  if (!target || target === "lf-remote" || target === "lf-dns") return null;
  return state.groups.find((group) => group.name === target && group.members.length) || null;
}

function selectedNodeGroup() {
  const name = state.manualGroup ?? defaultNodeGroup()?.name ?? "";
  return state.groups.find((item) => item.name === name);
}

function renderNodeGroups(group) {
  const select = element("node-group");
  const preferred = defaultNodeGroup();
  const advanced = element("node-advanced");
  const dns = state.groups.some((item) => item.name === "lf-dns");
  hidden("node-advanced-wrapper", !dns);
  const options = [];
  for (const item of state.groups) {
    if (item.name === "lf-dns" && !advanced.checked) continue;
    const role = item === preferred ? tr("默认应用出口")
      : item.name === "lf-remote" ? tr("严格入口与健康探测")
      : item.name === "lf-dns" ? tr("DNS 自动恢复") : "";
    const entry = option(item.name, role ? role + " · " + item.name : item.name || tr("全部可测节点"));
    if (item === preferred) options.unshift(entry);
    else options.push(entry);
  }
  if (!group) options.unshift(Object.assign(option("", tr("请选择规则组")), {disabled: true}));
  select.replaceChildren(...options);
  select.value = group?.name || "";
  select.disabled = !state.groups.length;

  let hint = "";
  if (group?.name === "lf-dns") hint = tr("这个组负责受管 DNS。解析失败时，系统会自动尝试其他节点，验证通过后才切换。");
  else if (group?.name === "lf-remote") hint = tr("切换这个组会影响严格入口和健康探测，普通应用仍按订阅规则分流。");
  else if (preferred && group === preferred) hint = rulesRecovery() && remoteMembers().size
    ? tr("“切换并恢复”将默认应用组和 lf-remote 一起切到该节点。仅切换应用组无法修复严格入口。")
    : tr("未命中其他规则的新连接走这个组。健康探测通过时，应用请求仍可能失败。");
  else if (!preferred && !group?.name && state.groups.length) {
    const target = state.ruleEgress?.group;
    hint = target ? tr("默认出口「{target}」无法直接手选。可以测速，也可以手动选择其他规则组。", {target})
      : tr("未能确认默认应用出口。可以重新读取或手动选择规则组。");
  }
  text("node-group-help", hint);
  hidden("node-group-help", !hint);
}

function activeFixedExit() {
  const status = state.status;
  return !status?.chain && testReady(status) && nodeRoute(status) === "proxy-only"
    ? status.egress_requested : null;
}

function remoteMembers() {
  return new Set(state.groups.find(item => item.name === "lf-remote")?.members.map(node => node.name));
}

function browseRole() {
  return document.querySelector('[name="browse-hop"]:checked').value;
}

function chainMatches() {
  const query = element("node-filter").value.trim().toLocaleLowerCase();
  return (state.chainCatalog?.nodes || []).filter(node => !query ||
    [node.name, node.source, node.protocol, cityName(node.location)].join(" ").toLocaleLowerCase().includes(query));
}

function renderPathRow(key) {
  const row = state.pathRows.get(key);
  if (!row) return;
  const sample = state.pathSamples.get(key);
  const current = state.pathJob?.busy.get(key);
  row.item.classList.toggle("testing", Boolean(current));
  row.delay.textContent = current === "delay" ? tr("测试中…")
    : sample?.issue ? tr(sample.issue) : sample?.delay === undefined && !sample?.web ? tr("延迟未测") : pathDelay(sample);
  row.web.hidden = !webAvailable() || Boolean(current);
  renderRates(row.values, sample);
}

function chooseHop(role, id) {
  element("chain-" + role + "-filter").value = "";
  fillChain(role, id);
  const picker = element("chain-" + role);
  picker.dispatchEvent(new Event("change"));
  picker.focus();
}

function renderChainNodes() {
  const role = browseRole();
  const roles = draftRoles();
  const entry = pathEntry(role);
  const matches = chainMatches();
  const busy = Boolean(state.pathJob || state.speedJob || state.delayJob);
  const other = new Set(roles.filter(key => key !== role)
    .flatMap(key => [element("chain-" + key).value, ...chainBackups[key]]));
  hidden("node-group-wrapper", true);
  hidden("node-group-help", true);
  hidden("node-checks", true);
  hidden("test-paths", true);
  hidden("browse-identity-label", !roles.includes("identity"));
  hidden("browse-identity_entry-label", !roles.includes("identity_entry"));
  for (const key of chainRoles) element("browse-" + key).disabled = busy || testsPaused();
  text("nodes-title", tr("双跳节点"));
  text("nodes-description", isEntry(role) ? tr("入口单跳测试。正在使用或已选作出口的节点不参与入口测试。")
    : entry ? tr("经 {entry} 测试双跳。测试后可选作出口，应用前不会切换路由。", {entry: chainName(entry)})
      : tr("先选一个入口，再经该入口测试各出口。"));
  element("nodes-description").append(" " + tr(sessionHelp));
  if (webAvailable()) element("nodes-description").append(" " + tr("点「网页复测」可单独测试同一路径的网页延迟。"));
  text("cancel-speed", tr("停止测试"));
  renderSpeedProgress();
  const list = element("node-list");
  const rows = document.createDocumentFragment();
  let eligible = 0;
  for (const node of matches) {
    const id = node.id;
    const key = pathKey(role, id);
    const valid = canTestPath(...key.split("/"));
    if (valid) eligible++;
    const selected = element("chain-" + role).value === id;
    const {item, label, actions} = row(node.name || id.slice(0, 12),
      [node.source, node.protocol, cityName(node.location)].filter(Boolean).join(" · "));
    if (selected) label.append(tag(tr("已选"), true));
    if (chainBackups[role].includes(id)) label.append(tag(tr("手选备用")));
    for (const hop of chainRoles) {
      if (state.status?.chain?.[hop] === id) label.append(tag(tr(hopLabels[hop])));
    }
    const values = make("div", "speed-values");
    const delay = make("span", "data-latency");
    label.parentElement.append(values);
    const web = webButton(role, id, !valid);
    label.parentElement.append(web);
    state.pathRows.set(key, {item, delay, values, web});
    renderPathRow(key);
    actions.append(delay);
    for (const kind of ["speed", "delay"]) {
      const button = control(tr(kind === "speed" ? "测速" : "测延迟"), () => testPath(role, id, kind), state.pathJob?.busy.has(key) || !valid, testsPaused());
      button.dataset.measure = kind;
      actions.append(button);
    }
    const labelText = {entry: "选作入口", exit: "选作出口", identity: "选作身份出口", identity_entry: "选作身份入口"}[role];
    actions.append(control(tr(labelText), () => chooseHop(role, id), selected || other.has(id) || busy));
    rows.append(item);
  }
  list.replaceChildren(rows);
  hidden("node-empty", Boolean(matches.length));
  text("node-empty", state.chainCatalog ? tr("没有匹配的节点。") : tr("需要重新读取路由和节点列表。"));
  text("chain-list-summary", testReady()
    ? tr("显示 {count} 个节点，{eligible} 个可测。批量测试只测列表中可测的节点。", {count: matches.length, eligible})
    : tr("等待受保护的测试通道就绪。"));
  for (const button of ["speed-all-nodes", "test-all-nodes"]) {
    element(button).disabled = !eligible || busy || testsPaused();
  }
}

function renderNodes() {
  const chained = element("chain-enabled").checked;
  hidden("chain-browser", !chained);
  hidden("chain-list-summary", !chained);
  element("node-filter").placeholder = tr(chained ? "搜索节点、订阅、协议或城市" : "搜索名称或协议");
  state.speedRows.clear();
  state.pathRows.clear();
  if (chained) return renderChainNodes();
  text("cancel-speed", tr(state.speedJob?.busy && [...state.speedJob.busy.values()].includes("delay") ? "停止测试" : "取消测速"));
  if (state.status?.chain) {
    element("node-list").replaceChildren();
    return;
  }
  const fixed = nodeRoute() === "proxy-only";
  const activeExit = activeFixedExit();
  const canTestExits = Boolean(activeExit && state.egressBinding);
  const recovery = rulesRecovery();
  renderNodeChecks(state.status || {});
  const eligible = remoteMembers();
  hidden("test-paths", !recovery);
  element("test-paths").disabled = !state.token || !!state.delayJob || !currentPaths().some(([, name]) => eligible.has(name));
  const source = state.sources?.active_source || state.sources?.selected;
  text("nodes-title", fixed ? tr("已审核出口") : tr("规则组节点"));
  text("nodes-description", recovery
    ? tr("模式 C 可测试受管远端节点并切换节点。测试成功仅表示测试目标可达，完整验证通过后才会放行应用。")
    : fixed
    ? (source ? tr("订阅 {source} · ", {source}) : "") + tr("仅显示该订阅中已审核、可用于固定出口的节点。如需使用其他订阅，请到“订阅”页切换。")
      + tr("可先测速，再选择要应用的出口。")
    : tr("在规则组内切换节点、测速或测延迟。"));
  if (recovery || fixed) {
    element("nodes-description").append(" " + tr(sessionHelp));
  } else if (state.status?.delay_target) {
    element("nodes-description").append(" " + tr("网页目标 {host}，单测 4.5 秒，批测 2.2 秒。", {host: state.status.delay_target}));
  }
  if (!recovery || testReady()) element("nodes-description").append(" " + tr("上下行速率为短样本估计值。单节点最多 6 MiB，测速站可见出口 IP。"));
  hidden("node-group-wrapper", fixed);
  const group = selectedNodeGroup();
  const strict = recovery && group && group === defaultNodeGroup()
    ? state.groups.find(item => item.name === "lf-remote") : null;
  if (fixed) hidden("node-group-help", true);
  else renderNodeGroups(group);
  const targets = speedTargets();
  renderSpeedProgress();
  element("speed-all-nodes").disabled = !targets.size || !!state.speedJob || testsPaused();
  element("test-all-nodes").disabled = !state.token || (testsPaused() && !recovery) || !!state.speedJob || !!state.delayJob
    || (recovery && !group?.members.some(node => eligible.has(node.name)))
    || (fixed ? !canTestExits || !state.egress.length : !group?.members.length);

  const nodes = fixed ? state.egress : (group?.members || []);
  const query = element("node-filter").value.trim().toLocaleLowerCase();
  const matches = nodes.filter((node) => ((node.name || node.id) + " " + (node.protocol || node.type || "")).toLocaleLowerCase().includes(query));
  const list = element("node-list");
  list.replaceChildren();
  hidden("node-empty", Boolean(matches.length));
  const issue = fixed ? state.egressError : state.nodeError;
  text("node-empty", query ? tr("没有匹配的节点。") : (issue || (fixed
    ? tr("当前订阅没有可用的固定出口。请确认订阅已通过验证，或到“订阅”页切换来源。")
    : tr("暂无可选择的规则组。"))));
  for (const node of matches) {
    const name = node.name || node.id.slice(0, 12);
    const selected = fixed ? node.id === state.status?.egress_requested : name === group.selected;
    const description = node.protocol || node.type || "";
    const {item, label, actions} = row(name, description);
    if (fixed ? node.id === activeExit : selected) label.append(tag(fixed ? tr("当前出口") : tr("已选"), true));
    const key = fixed ? node.id : name;
    const values = make("div", "speed-values");
    label.parentElement.append(values);
    state.speedRows.set(key, values);
    renderRates(values, state.speeds.get(key));
    const session = fixed ? state.exitDelays.get(node.id) : recovery && state.delays.get(name);
    const delay = fixed
      ? (node.id === activeExit && state.ruleEgress?.node === name ? state.ruleEgress.delay : null)
      : (state.delays.has(name) || recovery ? state.delays.get(name)?.delay : node.delay);
    const testing = state.speedJob?.busy.get(key) === "delay" || state.delayJob?.has(key);
    actions.append(make("span", "data-latency", testing ? tr("测试中…") : session ? pathDelay(session)
      : delay ? delay + " ms" : !fixed && state.delays.has(name) ? tr("未响应") : tr("延迟未测")));
    actions.append(control(tr("测速"), () => measureSpeed(key), state.speedJob?.busy.has(key) || !targets.has(key), testsPaused()));
    actions.append(control(tr("测延迟"), () => fixed ? measureSpeed(node.id, "delay") : measure(name),
      state.speedJob?.busy.has(key) || state.delayJob?.has(key) || (fixed && !canTestExits) || (recovery && !eligible.has(name)), testsPaused() && !recovery));
    if (fixed) {
      actions.append(control(tr("选作出口"), () => {
        element("egress-select").value = node.id;
        renderStatus();
        element("chain-save").focus();
      }, selected));
    } else if (group.name) {
      const linked = strict && eligible.has(name) && strict.selected !== name;
      actions.append(control(tr(linked ? "仅此组" : "选择"), () => useNode(group.name, name), selected || state.selecting,
        state.pending && !recovery));
      if (linked) {
        actions.append(control(tr("切换并恢复"), () => useNode(group.name, name, true), state.selecting, false));
      }
    }
    list.append(item);
  }
}

let viewAnimationTimer = 0;

function showView() {
  const hash = window.location.hash.slice(1);
  const view = hash === "nodes" ? "routes" : Object.hasOwn(titles, hash) ? hash : "overview";
  if (hash === "nodes") history.replaceState(null, "", "#routes");
  if (view !== "routes") stopPathTest();
  state.view = view;
  text("page-title", tr(titles[view]));
  let currentView = null;
  for (const link of document.querySelectorAll("[data-view]")) {
    const current = link.dataset.view === view;
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
    hidden("view-" + link.dataset.view, !current);
    if (current) currentView = element("view-" + link.dataset.view);
  }
  const title = element("page-title");
  if (currentView) {
    currentView.classList.remove("view-enter");
    if (title) title.classList.remove("title-enter");
    void currentView.offsetWidth;
    currentView.classList.add("view-enter");
    if (title) title.classList.add("title-enter");
    window.clearTimeout(viewAnimationTimer);
    viewAnimationTimer = window.setTimeout(() => {
      currentView.classList.remove("view-enter");
      if (title) title.classList.remove("title-enter");
    }, 720);
  }
  if (!state.token) return;
  if (view === "settings") {
    syncPreferenceControls();
    void loadPreferences();
  }
  else if (view === "routes") {
    renderNodes();
    if (state.status) void refresh({foreground: false});
  }
  else if (view === "sources") void updateSources();
}

function ask(title, copy) {
  const dialog = element("confirmation");
  text("confirmation-title", title);
  text("confirmation-copy", copy);
  dialog.returnValue = "";
  const reply = new Promise((resolve) => dialog.addEventListener("close", () => {
    resolve(dialog.returnValue === "continue");
  }, {once: true}));
  dialog.showModal();
  return reply;
}

function setPending(value) {
  state.pending = value;
  renderStatus();
  renderSources();
  renderNodes();
}

function failureSummary(status) {
  if (status?.reason === "core-gone") return term(status.reason);
  const health = status?.last_proxy_health;
  if (health && health.ok === false) {
    const stages = Array.isArray(health.failure_stages) ? health.failure_stages : [];
    if (stages.length) return stages.map((stage) => term(stage)).join(" → ");
    if (health.failure_stage) return term(health.failure_stage);
    if (health.reason) return term(health.reason);
  }
  if (status?.reason) return term(status.reason);
  return "";
}

function stableStatus(status) {
  if (!status) return false;
  if (status.mode === "proxy") return status.ready === true;
  if (status.mode === "direct") return true;
  if (status.mode === "blocked") {
    const health = status.last_proxy_health;
    return status.routing_phase === "failed"
      || (health?.ok === false && Number(health.failure_streak) >= 2);
  }
  return false;
}

async function settle(generation, timeout = 300000) {
  if (!state.token || generation !== state.settleGeneration) return state.status;
  state.settling = true;
  renderStatus();
  let failures = 0;
  const deadline = performance.now() + timeout;
  try {
    while (state.token && generation === state.settleGeneration && performance.now() < deadline) {
      try {
        await updateStatus();
        failures = 0;
        if (stableStatus(state.status)) break;
      } catch {
        failures += 1;
        if (failures >= 5) {
          notice(tr("无法连接本机控制台。请先刷新页面。如果仍然失败，再检查 mihomo-ui 是否在运行。"), "error");
          break;
        }
      }
      await new Promise((resolve) => setTimeout(resolve, 1500));
    }
  } finally {
    if (generation === state.settleGeneration) {
      state.settling = false;
      renderStatus();
    }
  }
  return state.status;
}

async function refresh({foreground = true, full = true} = {}) {
  const token = state.token;
  if (!token) return {};
  try {
    const nodesChanged = await updateStatus();
    if (token !== state.token) return {};
    const details = [updateSources(), updateRuleEgress()];
    const routes = state.view === "routes";
    if (routes && !state.status.chain && (full || nodesChanged || state.nodeError || rulesRecovery() || rulesDegraded(state.status))) {
      details.push(updateNodes());
    }
    if (full || nodesChanged || (routes && state.status.chain && !state.chainCatalog?.observed)) details.push(updateEgress());
    const issues = [...new Set((await Promise.all(details)).filter(Boolean))];
    return {issues};
  } catch (error) {
    if (foreground && token === state.token) notice(error.message, "error");
    return {error: error.message};
  }
}

async function refreshStatus() {
  const token = state.token;
  if (!token || state.refreshing) return;
  state.refreshing = true;
  renderSessionControls();
  try {
    const {error, issues} = await refresh({foreground: false});
    if (token !== state.token) return;
    if (error) notice("状态刷新失败。{error}", "error", {error});
    else if (issues?.length) notice("部分状态未能更新。{errors}", "error", {errors: issues.join(" · ")});
    else notice("状态已刷新。");
  } finally {
    state.refreshing = false;
    renderSessionControls();
  }
}

async function useNode(group, name, linked = false) {
  const token = state.token;
  if (state.selecting || !token || (state.pending && !rulesRecovery())) return;
  const initial = state.status;
  const canLink = () => rulesRecovery() && !state.status.chain && state.status.routing_epoch === initial.routing_epoch
    && state.status.node_generation === initial.node_generation && state.status.node_source === initial.node_source
    && group === defaultNodeGroup()?.name && remoteMembers().has(name);
  if (linked && !canLink()) return;
  stopSpeed();
  state.selecting = true;
  renderNodes();
  let changed = false;
  try {
    if (!linked || defaultNodeGroup().selected !== name) {
      await request("/api/action", {action: "nodes.use", group, name});
      changed = true;
    }
    if (token !== state.token) return;
    if (linked) {
      if (!canLink()) {
        if (changed) notice("默认应用组已切换，严格入口尚未确认。请检查 lf-remote。", "error");
        return;
      }
      await request("/api/action", {action: "nodes.use", group: "lf-remote", name});
      if (token === state.token) notice("已为默认应用和严格入口选择「{name}」。完整验证通过后会自动恢复。", "", {name});
    } else {
      notice("「{group}」已切换到「{name}」。已有连接可能继续使用原节点。", "", {group, name});
    }
  } catch (error) {
    if (token === state.token) notice(changed ? "默认应用组已切换，严格入口尚未确认。请检查 lf-remote。" : error.message, "error");
  } finally {
    state.selecting = false;
    renderNodes();
    if (token === state.token) void refresh({foreground: false});
  }
}

async function change(action, args, message, confirmation = null) {
  if (state.pending || !state.token) return;
  if (confirmation && !await ask(confirmation.title, confirmation.copy)) return;
  stopSpeed();
  state.action = action;
  setPending(true);
  notice(tr("正在执行。若出现系统授权窗口，请在桌面中完成确认。"));
  let actionError = null;
  let actionRejected = false;
  try {
    const reply = await request("/api/action", {action, ...args});
    if (["refused", "rejected", "rolled_back", "rolled-back", "failed", "timeout"].includes(reply?.result)) {
      actionRejected = true;
      notice(tr("系统未应用该请求。请刷新状态并查看运行来源或当前路由。"), "error");
    } else {
      notice(message);
    }
  } catch (error) {
    actionError = error;
    notice(error.message, "error");
  } finally {
    setPending(false);
    state.action = null;
    if (state.token) {
      state.settling = true;
      renderStatus();
    }
  }
  if (!state.token) return;
  const authorizationFailure = actionError?.code && (
    actionError.code.startsWith("authorization-")
    || ["local-session-required", "authentication-agent-unavailable", "proxy-enable-required"].includes(actionError.code));
  if (authorizationFailure) {
    state.settling = false;
    renderStatus();
    void refresh({foreground: false});
    return;
  }
  const generation = ++state.settleGeneration;
  await settle(generation, actionError && !actionError.code ? 300000 : 15000);
  if (action === "proxy.on") {
    const failure = failureSummary(state.status);
    if (state.status?.mode === "proxy" && state.status?.ready) {
      notice(tr("代理已开启。"));
    } else if (state.status?.mode === "blocked") {
      notice(failure ? tr("代理未通过验证：") + failure
        : actionRejected ? tr("系统未应用该请求。请刷新状态并查看运行来源或当前路由。")
        : actionError ? actionError.message
        : tr("代理未通过验证，已停在保护模式 C。"), "error");
    }
  }
  void refresh({foreground: false});
}

const directions = ["download", "upload"];
const speedLabels = {
  queued: "排队中", running: "进行中", failed: "失败", timeout: "超时", cancelled: "已取消", ok: "成功",
  budget: "时间预算有限", connect: "连接失败", tls: "TLS 握手失败", forbidden: "测速站拒绝访问",
  "rate-limit": "测速站限流", http: "测速站响应异常", invalid: "样本无效", interrupted: "传输中断",
  unsupported: "节点不支持测速", service: "测速服务不可用",
};

function speedSummary(result) {
  if (!result) return tr("未测");
  const reason = tr(speedLabels[result.reason] || speedLabels[result.status]);
  return result.status === "ok" && result.reason
    ? tr("短样本 {kib} KiB · {reason}", {kib: result.bytes / 1024, reason}) : reason;
}

function speedTargets() {
  const status = state.status;
  if (!state.token || status?.chain || !testReady(status)) return new Map();
  if (nodeRoute(status) === "rules") {
    const eligible = rulesRecovery() ? remoteMembers() : null;
    return new Map(state.leaves.filter(node => !eligible || eligible.has(node.name)).map(node => [node.name, node]));
  }
  if (!activeFixedExit() || !state.egressBinding) return new Map();
  return new Map(state.egress.map((node) => [node.id, node]));
}

function renderRates(row, sample) {
  if (!row) return;
  row.replaceChildren();
  for (const direction of directions) {
    const result = sample?.[direction];
    const label = direction === "download" ? "↓ " + tr("下载") : "↑ " + tr("上传");
    const column = make("span", "", label + " ");
    if (result?.status === "ok") {
      const value = result.mbps < 0.01 ? "<0.01" : result.mbps.toFixed(2);
      column.append(make("strong", "", value + " Mbps"), make("small", "", tr("建连 {ms} ms", {ms: result.setup_ms})));
      if (result.reason) column.append(make("small", "", speedSummary(result)));
    } else {
      column.append(speedSummary(result));
    }
    row.append(column);
  }
}

function renderSpeedProgress() {
  const job = state.pathJob || state.speedJob;
  hidden("speed-progress", !job);
  if (!job || !job.busy.size) return;
  const [key, direction] = job.busy.entries().next().value;
  const progress = element("speed-complete");
  progress.max = job.count;
  progress.value = job.completed;
  text("speed-current", tr("{index}/{count} · {name} · {direction}", {
    index: job.completed + 1, count: job.count, name: job.labels.get(key),
    direction: tr({delay: "测延迟", download: "下载", upload: "上传"}[direction]),
  }));
}

function stopSpeed() {
  stopPathTest();
  const job = state.speedJob;
  if (!job) return;
  state.speedJob = null;
  job.controller.abort();
  cancelRates(state.speeds);
}

function cancelRates(samples) {
  for (const entry of samples.values()) {
    for (const direction of directions) {
      if (["running", "queued"].includes(entry[direction]?.status)) entry[direction] = {status: "cancelled"};
    }
  }
}

function clearSpeeds() {
  stopSpeed();
  clearPathTests();
  state.speeds.clear();
  state.leaves = [];
  state.nodeRead++;
}

// Share four paired tickets across clicks. Each latency ticket can measure
// twelve paths. Limit transfers separately so they don't monopolize the link.
function scheduleTest(job, kind, run) {
  return new Promise((resolve, reject) => {
    job.queue.push({kind, run, resolve, reject});
    pumpTests(job);
  });
}

function pumpTests(job) {
  while (job.running < 4) {
    const index = job.queue.findIndex(item => item.kind === "delay" || job.transfers < 3);
    if (index < 0) return;
    const item = job.queue.splice(index, 1)[0];
    job.running++;
    if (item.kind === "speed") job.transfers++;
    item.run().then(item.resolve, item.reject).finally(() => {
      job.running--;
      if (item.kind === "speed") job.transfers--;
      pumpTests(job);
    });
  }
}

async function runTests({keys, kind, single, path, generation, binding, current, valid, selector, label}) {
  const slot = path ? "pathJob" : "speedJob";
  if (!current() || !keys.length || keys.some(key => !valid(key) || state[slot]?.busy.has(key))) return;
  const job = state[slot] ??= {controller: new AbortController(), count: 0, completed: 0,
    busy: new Map(), labels: new Map(), queue: [], running: 0, transfers: 0};
  const active = () => state[slot] === job && current();
  const samples = path ? state.pathSamples : state.speeds;
  const latency = kind === "delay" || kind === "web-delay";
  const width = kind === "delay" ? 12 : 1;
  const count = keys.length;
  job.count += count;
  for (const key of keys) {
    job.busy.set(key, latency ? "delay" : "download");
    job.labels.set(key, label(key));
    if (kind === "speed") samples.set(key, {...samples.get(key), issue: undefined,
      download: {status: "queued"}, upload: {status: "queued"}});
  }
  renderStatus();
  renderNodes();
  let done = 0;
  async function test(group) {
    const [key, ...rest] = group;
    const args = selector(key);
    const more = rest.map(id => id.split("/").at(-1));
    const payload = {action: "speed.measure", generation, ...args, ...(binding ? {binding} : {}),
      ...(more.length ? {more} : {}), sample: single && !path && kind === "speed" ? "single" : "batch"};
    try {
      for (const direction of latency ? [kind] : directions) {
        if (!active() || !group.every(valid)) return;
        if (!latency) {
          job.busy.set(key, direction);
          const sample = samples.get(key);
          sample[direction] = {status: "running"};
          if (path) renderPathRow(key);
          else renderRates(state.speedRows.get(key), sample);
          renderSpeedProgress();
        }
        let value;
        try {
          value = await request("/api/action", {...payload, direction}, 0, job.controller.signal);
        } catch (error) {
          if (!active()) return;
          if (path && ["overlapping-chain-endpoints", "chain-node-unavailable"].includes(error.code)) {
            value = {error: error.code};
          } else if (!latency && ["backend-timeout", "backend-unavailable"].includes(error.code)) {
            value = error.code === "backend-timeout" ? {status: "timeout"} : {status: "failed", reason: "service"};
          } else {
            throw error;
          }
        }
        if (!active() || !group.every(valid)) return;
        const results = more.length ? value.results : [value];
        for (const [i, id] of group.entries()) {
          const result = results[i];
          if (result.error) {
            samples.set(id, {issue: result.error === "overlapping-chain-endpoints" ? "端点冲突" : "节点不可用"});
            if (single) notice(errorText(result.error), "error");
          } else if (latency) {
            if (direction === "web-delay") {
              samples.set(id, {...samples.get(id), issue: undefined, web: result});
            } else if (path) samples.set(id, {...samples.get(id), issue: undefined, delay: result.delay,
              reason: result.reason, primary: result.primary, fallback: result.fallback});
            else state.exitDelays.set(id, result);
            if (result.delay) done++;
          } else {
            samples.get(id)[direction] = result;
            if (result.status === "ok") done++;
          }
        }
        if (value.error) break;
        if (!single && direction === "download" && (value.status === "timeout"
            || ["connect", "tls", "unsupported", "rate-limit"].includes(value.reason))) {
          delete samples.get(key).upload;
          break;
        }
      }
    } finally {
      if (active()) {
        for (const id of group) {
          job.busy.delete(id);
          job.completed++;
          if (path) renderPathRow(id);
          else renderRates(state.speedRows.get(id), samples.get(id));
        }
        renderSpeedProgress();
        if (kind === "delay" && !path) renderNodes();
      }
    }
  }
  const tasks = [];
  for (let i = 0; i < count; i += width) {
    tasks.push(scheduleTest(job, kind, () => test(keys.slice(i, i + width))));
  }
  try {
    await Promise.all(tasks);
    if (!active()) return;
    if (kind === "delay") {
      if (!single) sessionNotice(done, count);
    } else if (path) {
      if (!single) notice("测试完成，{done}/{count} 个节点成功。", done ? "" : "error",
        {done: keys.filter(key => directions.every(d => samples.get(key)?.[d]?.status === "ok")).length, count});
    } else {
      const sample = single && samples.get(keys[0]);
      if (sample && (done < 2 || sample.download.reason || sample.upload.reason)) {
        notice("下载 · {down}　上传 · {up}", done ? "" : "error", {
          down: speedSummary(sample.download), up: speedSummary(sample.upload),
        });
      } else {
        notice("测速结束，{done}/{count} 个方向成功。", done ? "" : "error", {done, count: count * 2});
      }
    }
  } catch (error) {
    if (state[slot] === job) {
      stopSpeed();
      notice(error.message, "error");
      void refresh({foreground: false});
    }
  } finally {
    if (state[slot] === job && !job.busy.size) {
      if (path) stopPathTest();
      else state.speedJob = null;
    }
    renderStatus();
    renderNodes();
  }
}

async function measureSpeed(key = null, kind = "speed") {
  if (testsPaused() || (!key && state.speedJob)) return;
  const targets = speedTargets();
  if (!targets.size || (key !== null && !targets.has(key))) return;
  const keys = key === null ? [...targets.keys()] : [key];
  const generation = state.status.speed_binding;
  const fixed = nodeRoute() === "proxy-only";
  const binding = fixed ? state.egressBinding : null;
  const token = state.token;
  if (kind === "speed" && key === null && !await ask(tr("测量全部 {count} 个节点", {count: keys.length}),
    tr("依次测下载和上传，最多传输 {mib} MiB 有效数据，另有协议开销。speed.cloudflare.com 可见各节点的出口 IP。短样本仅供估算。", {mib: keys.length * 1.5}))) return;
  await runTests({keys, kind, single: key !== null, path: false, generation, binding,
    current: () => !testsPaused() && state.token === token && state.status?.speed_binding === generation
      && (!fixed || state.egressBinding === binding),
    valid: id => targets.has(id),
    label: id => targets.get(id).name || id.slice(0, 12),
    selector: id => fixed ? {id} : {name: id},
  });
}

async function measure(name = null, paths = false) {
  const selected = selectedNodeGroup();
  const group = paths ? tr("三路检查") : selected?.name || tr("全部可测节点");
  const recovery = rulesRecovery();
  if ((state.pending && !recovery) || !state.token || (!name && !paths && !selected) || (paths && !recovery)) return;
  const remote = remoteMembers();
  const names = name ? [name] : paths ? [...new Set(currentPaths().map(([, leaf]) => leaf)
    .filter(leaf => remote.has(leaf)))] : selected.members.map(node => node.name).filter(leaf => !recovery || remote.has(leaf));
  if (!names.length || names.some(leaf => state.delayJob?.has(leaf))) return;
  const job = state.delayJob ??= new Set();
  for (const leaf of names) job.add(leaf);
  renderNodes();
  notice(name ? tr("正在测量节点延迟。") : tr("正在测量「{group}」的节点延迟。", {group}));
  const version = state.noticeVersion;
  try {
    const results = [];
    // "All testable nodes" is a view, not a controller selector. Use the
    // managed remote group for its leaves and test any extras individually.
    const batch = !paths && !name && (selected.name || (remote.size && "lf-remote"));
    if (batch) {
      const value = await request("/api/action", {action: "nodes.delay-group", group: batch, recovery});
      if (state.delayJob !== job) return;
      for (const leaf of names) {
        if (selected.name || remote.has(leaf)) {
          const sample = recovery && value.sessions && Object.hasOwn(value.sessions, leaf) && value.sessions[leaf];
          results.push([leaf, sample || {delay: value.delays[leaf] ?? null}]);
        }
      }
    }
    const singles = batch ? (selected.name ? [] : names.filter(leaf => !remote.has(leaf))) : names;
    let next = 0;
    await Promise.all(Array.from({length: Math.min(4, singles.length)}, async () => {
      while (state.delayJob === job && next < singles.length) {
        const leaf = singles[next++];
        const value = await request("/api/action", {action: "nodes.delay", name: leaf, recovery});
        results.push([leaf, value]);
      }
    }));
    if (state.delayJob !== job) return;
    for (const [key, sample] of results) state.delays.set(key, {...sample, at: performance.now()});
    const count = results.filter(([, sample]) => sample.delay).length;
    if (state.noticeVersion === version) {
      if (recovery && name) notice(pathDelay(results[0][1]), count ? "" : "error");
      else if (recovery) sessionNotice(count, results.length, results.filter(([, sample]) => sample.reason === "budget").length);
      else notice(name ? tr(count ? "已更新节点延迟。" : "该节点未返回有效延迟。")
        : tr("「{group}」延迟测试完成，{count}/{total} 个节点返回延迟。", {group, count, total: results.length}), count ? "" : "error");
    }
  } catch (error) {
    if (state.delayJob === job && state.noticeVersion === version) notice(error.message, "error");
  } finally {
    if (state.delayJob === job) {
      for (const leaf of names) job.delete(leaf);
      if (!job.size) state.delayJob = null;
      renderStatus();
      renderNodes();
    }
  }
}

function advancedSource() {
  const advanced = element("source-advanced").checked;
  hidden("source-definition-field", !advanced);
  hidden("source-url-field", advanced);
  const definition = element("source-definition");
  definition.disabled = !advanced;
  definition.required = advanced;
  const url = element("source-url");
  url.disabled = advanced;
  url.required = !advanced;
}

function openSource(source = null) {
  const form = element("source-form");
  form.reset();
  const id = element("source-id");
  state.sourceEdit = source;
  id.readOnly = Boolean(source);
  if (source) id.value = source.id;
  text("source-dialog-title", source ? tr("修改订阅") : tr("导入订阅"));
  text("submit-source", source ? tr("保存修改") : tr("登记订阅"));
  text("source-message", "");
  advancedSource();
  element("source-dialog").showModal();
}

element("source-advanced").addEventListener("change", advancedSource);
element("cancel-source").addEventListener("click", () => element("source-dialog").close());
element("source-dialog").addEventListener("close", () => {
  element("source-form").reset();
  state.sourceEdit = null;
});
element("source-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const args = {id: element("source-id").value};
  if (state.sourceEdit?.revision) args.revision = state.sourceEdit.revision;
  if (element("source-advanced").checked) {
    try {
      args.definition = JSON.parse(element("source-definition").value);
      if (!args.definition || typeof args.definition !== "object" || Array.isArray(args.definition)) throw Error();
    } catch {
      text("source-message", tr("请输入有效的来源定义 JSON 对象。"));
      return;
    }
  } else {
    args.url = element("source-url").value.trim();
    if (!args.url.startsWith("https://")) {
      text("source-message", tr("订阅地址必须以 https:// 开头。"));
      return;
    }
  }
  element("source-dialog").close();
  await change("source.import", args, tr("订阅已登记，可以从列表切换。"));
});

element("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = element("pair-code");
  const submit = event.currentTarget.querySelector("button");
  submit.disabled = true;
  text("pair-message", "");
  try {
    const session = await request("/api/pair", {code: input.value.trim()});
    const expiresAt = Date.now() + session.expires_in * 1000;
    writeSession({token: session.token, expiresAt});
    setSession(session.token, expiresAt);
    showView();
    element("main").focus();
    void refresh();
  } catch (error) {
    text("pair-message", error.message);
  } finally {
    submit.disabled = false;
    input.value = "";
  }
});

window.addEventListener("hashchange", showView);
element("reload").addEventListener("click", () => { void refreshStatus(); });
element("add-source").addEventListener("click", () => openSource());
element("source-cached").addEventListener("click", () => element("recover-cached").click());
element("refresh-source").addEventListener("click", () => {
  if (state.status?.mode === "blocked") return element("recover-download").click();
  void change("source.refresh", {}, tr("已处理刷新请求。"));
});
element("node-group").addEventListener("change", (event) => {
  state.manualGroup = event.target.value;
  renderNodes();
});
element("node-advanced").addEventListener("change", (event) => {
  if (!event.target.checked && state.manualGroup === "lf-dns") state.manualGroup = null;
  renderNodes();
});
element("node-filter").addEventListener("input", renderNodes);
element("speed-all-nodes").addEventListener("click", () => {
  if (element("chain-enabled").checked) void testPath(browseRole(), null, "speed");
  else void measureSpeed();
});
element("cancel-speed").addEventListener("click", () => {
  if (state.pathJob) return cancelPathTest();
  stopSpeed();
  renderNodes();
  notice("已停止测试，保留已完成的数据。");
});
window.addEventListener("pagehide", () => { stopSpeed(); renderNodes(); });
element("test-paths").addEventListener("click", () => void measure(null, true));
element("test-all-nodes").addEventListener("click", () => {
  if (element("chain-enabled").checked) void testPath(browseRole(), null, "delay");
  else if (nodeRoute() === "proxy-only") void measureSpeed(null, "delay");
  else void measure();
});
element("reload-nodes").addEventListener("click", () => {
  void refresh({foreground: false});
});
element("egress-select").addEventListener("change", renderStatus);
element("retry-route").addEventListener("click", () => {
  if (state.status?.mode !== "blocked") return;
  void change("proxy.on", {}, tr("已提交代理启用请求。"), {
    title: tr("重试当前线路"),
    copy: tr("保留当前路由和节点，重新启动代理并验证。验证通过前应用流量保持阻断。"),
  });
});
element("proxy-toggle").addEventListener("click", () => {
  if (state.status?.mode === "direct") {
    void change("proxy.on", {}, tr("已提交代理启用请求。"));
  } else {
    void change("proxy.off", {}, tr("已提交关闭代理请求。"), {
      title: tr("关闭代理"),
      copy: tr("系统将恢复直连。该操作需要管理员授权。"),
    });
  }
});
element("recover-cached").addEventListener("click", () => {
  void change("proxy.recover", {cached: true}, tr("已尝试从缓存恢复。"));
});
element("recover-download").addEventListener("click", () => {
  void change("proxy.recover", {cached: false}, tr("已提交重新下载请求。"), {
    title: tr("重新下载订阅"),
    copy: tr("恢复时会临时授权受限下载。请在系统窗口中确认。"),
  });
});
for (const input of preferenceInputs) {
  input.addEventListener("change", () => {
    if (input.checked) void savePreference(input.name, input.value);
  });
}
element("reload-interface").addEventListener("click", async () => {
  text("settings-message", tr("正在重新加载界面…"));
  await preferenceWrite.catch(() => {});
  window.location.reload();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.token) void refresh();
});
syncPreferenceControls();
const stored = readSession();
if (stored) setSession(stored.token, stored.expiresAt);
showView();
if (stored) void refresh();
