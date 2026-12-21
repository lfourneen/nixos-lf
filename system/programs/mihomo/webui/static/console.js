"use strict";

const titles = {
  overview: "网络概览",
  sources: "订阅管理",
  nodes: "节点与出口",
  routes: "路由控制",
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
  "pin-addresses": "节点地址解析与校验",
  "validator-dns": "受管 DNS 解析失败",
  "application-dns": "系统 DNS 解析失败",
  "remote-outage": "远端链路异常",
  "target-unavailable": "探测目标不可用",
  "session-unavailable": "节点会话不可用",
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
  node: "节点不可用",
  obs: "健康观察失败",
  tun: "TUN 不可用",
  dns: "DNS 验证失败",
  route: "路由不可用",
  "controller-unavailable": "核心控制器不可用",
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
  "node-not-in-group": "该规则组的节点列表已更新。请重新读取。",
  "egress-required": "请先选择一个已审核的出口。",
  "egress-selection-changed": "来源或路由已更新，请从刷新后的列表重新选择出口。",
  "proxy-enable-required": "请先授权启动代理，再应用固定出口。",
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
  "node-not-in-group": "The rule-group node list changed. Reload it.",
  "egress-required": "Choose a reviewed egress first.",
  "egress-selection-changed": "The source or route changed. Choose an exit from the refreshed list.",
  "proxy-enable-required": "Authorize starting the proxy before applying fixed egress.",
  "invalid-request": "Check the submitted values.",
  "invalid-request-length": "The source definition exceeds the console limit.",
  "preferences-unavailable": "Interface preferences could not be saved.",
};

const english = {
  "远端连接异常": "Remote connection degraded",
  "系统正在复查远端连接，完整检查通过后自动续租。": "Remote connectivity is being rechecked. A successful full check renews the lease.",
  "DNS 节点会话失败，缓存仍可能回答查询。": "The DNS node session failed. Cached answers may still be available.",
  "三路检查": "Test current paths",
  "{time} 已自动切换 lf-dns。": "lf-dns switched automatically at {time}.",
  "检查缓存": "Check cache",
  "已选订阅，请使用缓存或授权重新下载。": "Source selected. Use the cache or authorize a download.",
  "严格入口未响应，系统会复测 lf-remote。": "The strict inlet did not respond. The system will recheck lf-remote.",
  "受管 DNS 查询失败，系统会检查 lf-dns 和备选节点。": "Managed DNS lookup failed. The system will check lf-dns and its alternatives.",
  "多个路径使用同一节点。": "Several paths share a node.",
  "系统会自动复查，验证通过后恢复联网。也可在“节点与出口”查看三路检查结果或直接切换节点。": "Automatic checks continue. Service resumes after verification. You can also test current paths or switch nodes under Nodes.",
  "保护模式下，切换只会选择订阅。请使用可用缓存或授权重新下载，验证后才会启用。": "In protected mode, switching selects the source. Use an eligible cache or authorize a download to verify and activate it.",
  "模式 C 只测受管远端节点到指定 DNS 端点的 HTTPS 会话延迟。成功仅表示该会话可用。可边测边切换节点。": "Mode C measures only HTTPS sessions through managed remote nodes to configured DNS endpoints. A successful sample verifies that session alone. You can switch nodes during testing.",
  "严格入口 HTTP": "Strict HTTP",
  "受管 DNS": "Managed DNS",
  "系统 DNS": "System DNS",
  "近 30 分钟 DNS 候选已测 {tested}/{total}，可用 {ok}": "DNS sessions over 30 min · {tested}/{total} sampled, {ok} passed",
  "{time} 已自动切换 lf-remote，双栈出口比对一致。": "lf-remote switched automatically at {time} after both exit addresses matched.",
  "{time} 已自动切换默认应用节点，双栈出口比对一致。": "The default application node switched automatically at {time} after both exit addresses matched.",
  "{group} 有 {count} 个备选通过独立 HTTPS 检查。": "{count} alternatives passed the independent HTTPS check for {group}.",
  "{group} 出口 IP 不一致，保留原选择。": "{group} kept its selection because exit IPs differ.",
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
  "路由控制": "Routing control",
  "当前出口": "Current egress",
  "已应用策略": "Applied policy",
  "链路健康": "Link health",
  "防火墙": "Firewall",
  "授权租约": "Authorization lease",
  "订阅状态": "Source status",
  "当前请求": "Requested source",
  "运行来源": "Running source",
  "刷新结果": "Refresh result",
  "请求的来源未通过健康验证，系统仍在使用运行来源。可在“路由控制”中选择该来源的固定出口重试。": "The requested source did not pass health verification, so the running source remains active. Choose a fixed egress from the requested source under Routing control and retry.",
  "管理订阅": "Manage sources",
  "网络诊断": "Network diagnostics",
  "解析模式": "Resolver mode",
  "传输探测": "Transport probe",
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
  "两种模式只能选一种。切换时，系统会先进入保护模式 C 进行验证。": "Only one mode can be active. Switching modes first runs verification in protected mode C.",
  "规则路由": "Rule routing",
  "固定出口": "Fixed egress",
  "按订阅自带的分流规则运行。规则允许直连的流量会直接出网，其余流量按规则组走代理。你可以在“节点”页切换规则组节点，也可以测试节点延迟。": "Uses the routing rules supplied by the subscription. Traffic that the rules allow as DIRECT exits locally, and all other traffic follows the rule groups. You can switch rule-group nodes or test node latency on the Nodes page.",
  "所有受管应用和 DNS 都只通过一个已审核节点出网。规则中的 DIRECT 不会生效，规则组的选择也不再影响应用出口。切换模式或更换节点时，系统会先进入保护模式 C，验证通过后才回到 B。如果验证失败，会停在 C 等待处理。": "All managed apps and DNS exit through one reviewed node. DIRECT entries in the rules no longer apply, and rule-group choices no longer affect app egress. Switching modes or nodes first enters protected mode C, and the system returns to B only after verification succeeds. If verification fails, it stays in C until the problem is fixed.",
  "已应用": "Applied",
  "切换到规则路由": "Switch to rule routing",
  "从固定出口切回规则路由需要管理员授权。": "Returning from fixed egress requires administrator authorization.",
  "当前订阅：": "Current source: ",
  "。只显示该订阅中已审核、可用于固定出口的节点。如需使用其他订阅，请先在“订阅”页切换。": ". Only reviewed nodes from this source that are eligible for fixed egress are shown. To use another source, switch to it on the Sources page first.",
  "已审核出口": "Reviewed egress",
  "应用固定出口": "Apply fixed egress",
  "策略事务": "Policy transaction",
  "请求 ≠ 生效": "Requested ≠ applied",
  "请求策略": "Requested policy",
  "生效策略": "Applied policy",
  "事务阶段": "Transaction phase",
  "请求策略是目标，生效策略是当前已经过验证并正在运行的模式。两者不同说明事务仍在保护模式 C 中验证，请不要把请求当成已经生效。": "The requested policy is the target. The applied policy is the mode that passed verification and is running now. If they differ, the transaction is still being verified in protected mode C, so do not treat the request as applied.",
  "恢复被阻断的代理": "Recover blocked proxy",
  "可以尝试使用缓存，或请求管理员授权重新下载。": "Try the cached profile, or request administrator authorization to download again.",
  "使用缓存": "Use cache",
  "重新下载": "Download again",
  "界面设置": "Interface settings",
  "界面偏好保存在本机。": "Preferences are saved on this device.",
  "配色": "Palette",
  "强调色与轨道标线会一起切换。": "Change the accent and orbit colors.",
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
  "代理验证未通过。失败原因：{reason}。请在“路由控制”中选择一个固定出口并应用，验证通过后会恢复代理。": "Proxy verification failed. Failure reason: {reason}. Choose a fixed egress under Routing control and apply it; proxying resumes after verification.",
  "代理已开启。": "Proxy is running.",
  "代理未通过验证：": "Proxy verification failed: ",
  "代理未通过验证，已停在保护模式 C。": "Proxy verification failed; the system remains in protected Mode C.",
  "直连模式": "Direct mode",
  "流量已阻断": "Traffic blocked",
  "状态待确认": "Status unconfirmed",
  "策略验证、TUN 和 DNS 状态由系统服务维护。": "Policy verification, TUN and DNS state are maintained by the system service.",
  "本机流量按系统直连策略发送。": "Local traffic follows the system direct policy.",
  "系统处于保护状态。请在“路由控制”中选择一个固定出口并应用。验证通过后会恢复代理。": "The system is in a protected state. Choose a fixed egress under Routing control and apply it. Proxying resumes after verification.",
  "系统暂未确认代理策略。": "The system has not confirmed the proxy policy.",
  "出站方式": "Egress type",
  "规则默认出口": "Rule default egress",
  "系统直连": "System direct",
  "已审核节点": "Reviewed node",
  "规则分流": "Rule-based routing",
  "不经过代理核心": "Bypasses the proxy core",
  "未读取到规则默认出口": "No rule default egress was read",
  "延迟未测": "Latency not tested",
  "退出固定出口，切换到规则路由": "Leave fixed egress and switch to rule routing",
  "当前已是规则路由": "Already using rule routing",
  "当前已是该出口": "Already using this egress",
  "请先选择一个固定出口。要退出固定出口，请使用上方的“切换到规则路由”。": "Choose a fixed egress first. To leave fixed egress, use Switch to rule routing above.",
  "当前生效的固定出口就是这个节点。": "This node is the active fixed egress.",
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
  "已取消测速，保留已完成的数据。": "Test cancelled. Completed results are preserved.",
  "上下行速率为短样本估计值。单节点最多 6 MiB，测速站可见出口 IP。": "Rates are short-sample estimates. A single test uses up to 6 MiB and exposes the exit IP to the test site.",
  "正在测量「{group}」的节点延迟。": "Measuring node latency in {group}.",
  "「{group}」延迟测试完成，{count}/{total} 个节点返回延迟。": "Latency tests in {group} finished. {count} of {total} nodes returned a result.",
  "使用出口": "Use egress",
  "选择": "Choose",
  "切换固定出口": "Switch fixed egress",
  "已提交固定出口切换。": "Fixed egress switch submitted.",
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
  "已提交退出固定出口的请求。": "Request to leave fixed egress submitted.",
  "已提交规则路由事务。": "Rule-routing transaction submitted.",
  "退出固定出口": "Leave fixed egress",
  "应用规则路由": "Apply rule routing",
  "这会取消固定出口，恢复按订阅规则分流。规则允许 DIRECT 的流量会直接出网。系统会通过保护模式 C 重新验证，失败会停在 C。": "This removes fixed egress and restores subscription rules. Traffic allowed as DIRECT exits locally. The system re-verifies through protected mode C and stays in C on failure.",
  "这会切换到规则路由，并按订阅规则分流。规则允许 DIRECT 的流量会直接出网。系统可能要求管理员授权。": "This switches to rule routing and follows the subscription rules. Traffic allowed as DIRECT exits locally. Administrator authorization may be required.",
  "已提交固定出口事务。": "Fixed-egress transaction submitted.",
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
  "节点与出口": "Nodes and egress",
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
  "pin-addresses": "node address resolution and validation",
  "validator-dns": "managed DNS lookup failed",
  "application-dns": "system DNS lookup failed",
  "remote-outage": "remote path unavailable",
  "target-unavailable": "probe target unavailable",
  "session-unavailable": "node session unavailable",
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
  node: "node unavailable",
  obs: "health observation failed",
  tun: "TUN unavailable",
  dns: "DNS verification failed",
  route: "route unavailable",
  "controller-unavailable": "core controller unavailable",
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
  state.status = status;
  renderStatus();
  if (changed && state.view === "nodes") renderNodes();
  return changed || previous?.application_health?.recovered_at !== status.application_health?.recovered_at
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
      if (state.view === "nodes") renderNodes();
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
  try {
    result = await request("/api/egress");
  } catch (error) {
    issue = error.message;
  }
  if (token !== state.token || read !== state.egressRead) return "";
  const binding = result?.binding ?? null;
  if (state.egressBinding !== binding) {
    state.exitDelays.clear();
    if (state.status?.routing_applied === "proxy-only") clearSpeeds();
  }
  state.egress = result?.nodes || [];
  state.egressBinding = binding;
  state.egressError = issue;
  renderEgress();
  renderStatus();
  return state.egressError;
}

function renderEgress() {
  const select = element("egress-select");
  const prior = select.value;
  select.replaceChildren(option("", tr(state.egress.length ? "选择固定出口" : "暂无可用出口")));
  for (const node of state.egress) {
    const label = node.name || node.id.slice(0, 12);
    select.append(option(node.id, node.protocol ? label + " · " + node.protocol : label));
  }
  const choice = prior || state.status?.egress_requested;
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
  return status?.mode === "proxy" && rulesMode(status) && status.last_proxy_health?.ok === false
    && status.last_proxy_health.failure_stages?.includes("mixed-request");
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
  if (state.view === "nodes" && (state.status.routing_applied === "proxy-only"
      ? previous?.node !== result?.node || previous?.delay !== result?.delay
      : previous?.group !== result?.group)) renderNodes();
  return issue;
}

async function updateNodes() {
  const read = ++state.nodeRead;
  const fixed = state.status?.routing_applied === "proxy-only";
  const mode = fixed ? "fixed" : "rules";
  if (state.nodeMode !== mode) {
    element("node-filter").value = "";
    state.nodeMode = mode;
  }
  if (fixed) {
    const error = await updateEgress();
    renderNodes();
    return error;
  }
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
      description = rulesRecovery(status)
        ? (failure ? tr("代理未通过验证：") + failure + " · " : "") + tr("系统会自动复查，验证通过后恢复联网。也可在“节点与出口”查看三路检查结果或直接切换节点。")
        : failure ? tr("代理验证未通过。失败原因：{reason}。请在“路由控制”中选择一个固定出口并应用，验证通过后会恢复代理。", {reason: failure})
        : "系统处于保护状态。请在“路由控制”中选择一个固定出口并应用。验证通过后会恢复代理。";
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
  const ruleDelay = rulesRecovery(status) ? state.delays.get(rule?.node)?.delay : rule?.delay;
  const fixedDelay = state.exitDelays.has(fixed?.id) ? state.exitDelays.get(fixed.id)
    : (!fixed?.name || fixed.name === rule?.node ? rule?.delay : null);
  text("egress-head", mode === "direct" ? tr("出站方式")
    : activeFixed ? tr("固定出口") : activeRoute === "rules" ? tr("规则默认出口") : tr("当前出口"));
  text("current-egress", mode === "direct" ? tr("系统直连")
    : activeFixed ? (fixed?.name || rule?.node || tr("已审核节点"))
    : activeRoute === "rules" ? (rule?.node || tr("规则分流")) : "—");
  text("current-egress-meta", mode === "direct" ? tr("不经过代理核心")
    : activeFixed ? [fixed?.protocol || rule?.type, fixedDelay ? fixedDelay + " ms" : tr("延迟未测"), tr("固定出口")]
        .filter(Boolean).join(" · ")
    : activeRoute === "rules" ? (rule?.node
        ? [rule.group || tr("规则组"), ruleDelay ? ruleDelay + " ms" : tr("延迟未测"), rule.type]
            .filter(Boolean).join(" · ")
        : tr("未读取到规则默认出口")) : "—");
  for (const id of ["overview-route", "route-applied"]) text(id, term(activeRoute));
  text("route-requested", term(status.routing_requested));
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
  text("overview-transport", status.last_proxy_health ? resultText(status.last_proxy_health.data_plane_ok) : "—");
  text("overview-source-requested", state.sources?.selected || "—");
  text("overview-source-active", state.sources?.active_source || "—");
  const refreshResult = status.profile_refresh?.result || state.sources?.verification;
  const rolledBack = refreshResult === "rolled-back" || refreshResult === "rolled_back";
  text("overview-source-result", term(refreshResult));
  hidden("source-rollback", !(rolledBack && state.sources?.selected
    && state.sources?.active_source && state.sources.selected !== state.sources.active_source));
  hidden("recovery", mode !== "blocked");
  hidden("applied-rules", activeRoute !== "rules");
  hidden("applied-fixed", !activeFixed);

  text("proxy-toggle", mode === "direct" ? tr("启动代理") : tr("关闭代理"));
  element("proxy-toggle").disabled = state.pending || !["direct", "proxy", "blocked"].includes(mode);
  const chosenEgress = element("egress-select").value;
  const sameEgress = activeFixed && chosenEgress && chosenEgress === status.egress_requested;
  text("rules-action", activeFixed ? tr("退出固定出口，切换到规则路由")
    : activeRoute === "rules" ? tr("当前已是规则路由") : tr("切换到规则路由"));
  element("rules-action").disabled = state.pending || (mode === "proxy" && activeRoute === "rules" && ready);
  text("fixed-action", sameEgress ? tr("当前已是该出口") : tr("应用固定出口"));
  element("fixed-action").disabled = state.pending || !chosenEgress || !state.egressBinding || sameEgress || mode === "direct";
  element("fixed-action").title = mode === "direct" ? errorText("proxy-enable-required") : !chosenEgress
    ? tr("请先选择一个固定出口。要退出固定出口，请使用上方的“切换到规则路由”。")
    : sameEgress ? tr("当前生效的固定出口就是这个节点。") : "";
  element("egress-select").disabled = state.pending || !state.egress.length;
  element("recover-cached").disabled = state.pending || status.source_recovery_cache !== "eligible";
  element("recover-download").disabled = state.pending;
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
  const fetch = state.status?.source_fetch;
  const info = fetch ? [fetch.result, fetch.phase, fetch.application].filter(Boolean).map(term) : [];
  if (fetch?.http_status) info.push("HTTP " + fetch.http_status);
  if (blocked) info.push(tr("保护模式下，切换只会选择订阅。请使用可用缓存或授权重新下载，验证后才会启用。"));
  text("source-detail", info.join(" · "));
  hidden("source-detail", !info.length);
  text("refresh-source", tr(blocked ? "重新下载" : "刷新当前订阅"));
  hidden("source-cached", !blocked || state.status.source_recovery_cache !== "eligible");
  element("source-cached").disabled = state.pending;
  element("refresh-source").disabled = state.pending || !state.sources?.selected;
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
      }), !blocked && selected && active),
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
  const reason = {different: "{group} 出口 IP 不一致，保留原选择。",
    unobserved: "{group} 缺少有效的出口基准，保留原选择。",
    unavailable: "{group} 无法核实双栈出口，保留原选择。"}[sample.exit_check];
  if (reason) extra.push(tr(reason, {group}));
}

function renderNodeChecks(status) {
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
      const delay = state.delays.get(name)?.delay;
      extra.push(role + " " + (name || "—") + (delay ? " " + delay + " ms" : state.delays.has(name) ? " ×" : ""));
    }
    extra.push(tr("严格入口 HTTP") + " " + resultText(health.data_plane_ok),
      tr("受管 DNS") + " " + resultText(health.managed_dns_ok),
      tr("系统 DNS") + " " + resultText(health.application_dns_ok),
      "TUN " + resultText(health.tun_ok));
    if (["node-auth", "session-unavailable"].includes(health.dns_leaf_session)) {
      extra.push(tr("DNS 节点会话失败，缓存仍可能回答查询。"));
    }
    if (health.managed_dns_ok === false) extra.push(tr("受管 DNS 查询失败，系统会检查 lf-dns 和备选节点。"));
    else if (health.failure_stages?.includes("mixed-request")) {
      extra.push(tr("严格入口未响应，系统会复测 lf-remote。"));
    }
  }
  if ((recovery || status.mode === "proxy") && health.dns_survey_total) {
    extra.push(tr("近 30 分钟 DNS 候选已测 {tested}/{total}，可用 {ok}", {
      tested: health.dns_survey_tested, total: health.dns_survey_total, ok: health.dns_survey_ok}));
  }
  if (health.dns_switched_at) {
    extra.push(tr("{time} 已自动切换 lf-dns。", {
      time: new Date(health.dns_switched_at * 1000).toLocaleTimeString()}));
  }
  if (recovery || status.mode === "proxy") exitChecks(extra, "lf-remote", health);
  if (health.remote_recovered_at) {
    extra.push(tr("{time} 已自动切换 lf-remote，双栈出口比对一致。", {
      time: new Date(health.remote_recovered_at * 1000).toLocaleTimeString()}));
  }
  const sample = status.application_health;
  const visible = status.mode === "proxy" && status.routing_applied === "rules" && sample?.checks;
  if (visible) exitChecks(extra, "MATCH", sample);
  if (visible && sample.recovered_at) {
    extra.push(tr("{time} 已自动切换默认应用节点，双栈出口比对一致。", {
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
  else if (preferred && group === preferred) hint = tr("未命中其他规则的新连接走这个组。健康探测通过时，应用请求仍可能失败。");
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
  return status?.mode === "proxy" && status.ready && status.routing_applied === "proxy-only"
    ? status.egress_requested : null;
}

function remoteMembers() {
  return new Set(state.groups.find(item => item.name === "lf-remote")?.members.map(node => node.name));
}

function renderNodes() {
  const fixed = state.status?.routing_applied === "proxy-only";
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
    ? tr("模式 C 只测受管远端节点到指定 DNS 端点的 HTTPS 会话延迟。成功仅表示该会话可用。可边测边切换节点。")
    : fixed
    ? (source ? tr("订阅 {source} · ", {source}) : "") + tr("仅显示该订阅中已审核、可用于固定出口的节点。如需使用其他订阅，请到“订阅”页切换。")
      + tr("可先测速，再选择要应用的出口。")
    : tr("在规则组内切换节点、测速或测延迟。"));
  if (!recovery) element("nodes-description").append(" " + tr("上下行速率为短样本估计值。单节点最多 6 MiB，测速站可见出口 IP。"));
  hidden("node-group-wrapper", fixed);
  const group = selectedNodeGroup();
  if (fixed) hidden("node-group-help", true);
  else renderNodeGroups(group);
  const targets = speedTargets();
  state.speedRows.clear();
  renderSpeedProgress();
  element("speed-all-nodes").disabled = !targets.size || !!state.speedJob || state.pending;
  element("test-all-nodes").disabled = !state.token || (state.pending && !recovery) || !!state.speedJob || !!state.delayJob
    || (recovery && !group?.members.some(node => eligible.has(node.name)))
    || (fixed ? !canTestExits || !state.egress.length : !group?.name || !group.members.length);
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
    renderRates(key);
    const delay = fixed
      ? (state.exitDelays.has(node.id) ? state.exitDelays.get(node.id)
        : (node.id === activeExit && state.ruleEgress?.node === name ? state.ruleEgress.delay : null))
      : (state.delays.has(name) || recovery ? state.delays.get(name)?.delay : node.delay);
    actions.append(make("span", "data-latency", delay ? delay + " ms"
      : !fixed && state.delays.has(name) ? tr("未响应") : tr("延迟未测")));
    actions.append(control(tr("测速"), () => measureSpeed(key), !!state.speedJob || !targets.has(key)));
    actions.append(control(tr("测延迟"), () => fixed ? measureExits(node.id) : measure(name),
      !!state.speedJob || !!state.delayJob || (fixed && !canTestExits) || (recovery && !eligible.has(name)), state.pending && !recovery));
    if (fixed) {
      actions.append(control(tr("使用出口"), () => change("egress.use",
        {id: node.id, binding: state.egressBinding}, tr("已提交固定出口切换。"), {
        title: tr("切换固定出口"),
        copy: tr("所有受管应用和 DNS 将只通过该节点出网，规则中的 DIRECT 不再生效。系统会先进入保护模式 C，验证失败会停在 C。"),
      }), selected));
    } else if (group.name) {
      actions.append(control(tr("选择"), () => useNode(group.name, name), selected || state.selecting,
        state.pending && !recovery));
    }
    list.append(item);
  }
}

let viewAnimationTimer = 0;

function showView() {
  const hash = window.location.hash.slice(1);
  const view = Object.hasOwn(titles, hash) ? hash : "overview";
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
  else if (view === "nodes") {
    renderNodes();
    if (state.status) void refresh({foreground: false});
  }
  else if (view === "sources") void updateSources();
  else if (view === "routes") void updateEgress();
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
    const nodes = state.view === "nodes";
    if (nodes && (full || nodesChanged || state.nodeError || rulesRecovery() || rulesDegraded(state.status))) details.push(updateNodes());
    if (full && !nodes) details.push(updateEgress());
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

async function useNode(group, name) {
  const token = state.token;
  if (state.selecting || !token || (state.pending && !rulesRecovery())) return;
  stopSpeed();
  state.selecting = true;
  renderNodes();
  try {
    await request("/api/action", {action: "nodes.use", group, name});
    if (token === state.token) notice("「{group}」已切换到「{name}」。已有连接可能继续使用原节点。", "", {group, name});
  } catch (error) {
    if (token === state.token) notice(error.message, "error");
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
  if (!state.token || status?.mode !== "proxy" || !status.ready || !status.speed_binding) return new Map();
  if (status.routing_applied === "rules") return new Map(state.leaves.map((node) => [node.name, node]));
  if (!activeFixedExit() || !state.egressBinding) return new Map();
  return new Map(state.egress.map((node) => [node.id, node]));
}

function renderRates(key) {
  const row = state.speedRows.get(key);
  if (!row) return;
  row.replaceChildren();
  for (const direction of directions) {
    const result = state.speeds.get(key)?.[direction];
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
  const job = state.speedJob;
  hidden("speed-progress", !job);
  if (!job) return;
  const progress = element("speed-complete");
  progress.max = job.count * 2;
  progress.value = job.completed;
  text("speed-current", tr("{index}/{count} · {name} · {direction}", {
    index: Math.floor(job.completed / 2) + 1, count: job.count, name: job.name,
    direction: tr(job.completed % 2 ? "上传" : "下载"),
  }));
}

function stopSpeed() {
  const job = state.speedJob;
  if (!job) return;
  state.speedJob = null;
  job.controller.abort();
  for (const entry of state.speeds.values()) {
    for (const direction of directions) {
      if (["running", "queued"].includes(entry[direction].status)) entry[direction] = {status: "cancelled"};
    }
  }
}

function clearSpeeds() {
  stopSpeed();
  state.speeds.clear();
  state.leaves = [];
  state.nodeRead++;
}

async function measureSpeed(key = null) {
  if (state.pending || state.speedJob) return;
  const targets = speedTargets();
  if (!targets.size || (key !== null && !targets.has(key))) return;
  const entries = key === null ? [...targets] : [[key, targets.get(key)]];
  const count = entries.length;
  const generation = state.status.speed_binding;
  const fixed = state.status.routing_applied === "proxy-only";
  const binding = fixed ? state.egressBinding : null;
  const token = state.token;
  if (key === null && !await ask(tr("测量全部 {count} 个节点", {count}),
    tr("依次测下载和上传，最多传输 {mib} MiB 有效数据，另有协议开销。speed.cloudflare.com 可见各节点的出口 IP。短样本仅供估算。", {mib: count * 1.5}))) return;
  if (state.pending || state.speedJob || state.token !== token || state.status?.speed_binding !== generation
      || (fixed && state.egressBinding !== binding)) return;
  const job = {controller: new AbortController(), count, completed: 0, name: ""};
  state.speedJob = job;
  for (const [id] of entries) state.speeds.set(id, {download: {status: "queued"}, upload: {status: "queued"}});
  renderNodes();
  let done = 0;
  try {
    for (const [id, node] of entries) {
      job.name = node.name || id.slice(0, 12);
      const args = fixed ? {id, binding} : {name: id};
      const entry = state.speeds.get(id);
      for (const direction of directions) {
        entry[direction] = {status: "running"};
        renderRates(id);
        renderSpeedProgress();
        let value;
        try {
          value = await request("/api/action", {
            action: "speed.measure", direction, generation, sample: key === null ? "batch" : "single", ...args,
          }, 0, job.controller.signal);
        } catch (error) {
          if (state.speedJob !== job) return;
          if (["speed-cancelled", "egress-selection-changed", "controller-denied", "local-session-required",
               "session-required", "controller-busy", "session-check-unavailable"].includes(error.code)) {
            stopSpeed();
            if (error.code !== "controller-busy") state.speeds.clear();
            notice(error.message, "error");
            void refresh({foreground: false});
            return;
          }
          value = error.code === "backend-timeout" ? {status: "timeout"} : {status: "failed", reason: "service"};
        }
        if (state.speedJob !== job) return;
        entry[direction] = value;
        if (value.status === "ok") done++;
        job.completed++;
        renderRates(id);
      }
    }
    const single = state.speeds.get(key);
    if (single && (done < 2 || single.download.reason || single.upload.reason)) {
      notice("下载 · {down}　上传 · {up}", done ? "" : "error", {
        down: speedSummary(single.download), up: speedSummary(single.upload),
      });
    } else {
      notice("测速结束，{done}/{count} 个方向成功。", done ? "" : "error", {done, count: count * 2});
    }
  } finally {
    if (state.speedJob === job) state.speedJob = null;
    renderNodes();
  }
}

async function measure(name = null, paths = false) {
  const group = paths ? tr("三路检查") : selectedNodeGroup()?.name;
  const recovery = rulesRecovery();
  if ((state.pending && !recovery) || state.delayJob || !state.token || (!name && !group) || (paths && !recovery)) return;
  const job = {};
  state.delayJob = job;
  renderNodes();
  notice(name ? tr("正在测量节点延迟。") : tr("正在测量「{group}」的节点延迟。", {group}));
  const version = state.noticeVersion;
  try {
    let results;
    if (paths || name) {
      const remote = remoteMembers();
      const names = paths ? [...new Set(currentPaths().map(([, leaf]) => leaf).filter(leaf => remote.has(leaf)))] : [name];
      results = await Promise.all(names.map(async leaf => {
        const value = await request("/api/action", {action: "nodes.delay", name: leaf, recovery});
        return [leaf, value.delay];
      }));
    } else {
      const members = selectedNodeGroup().members;
      const value = await request("/api/action", {action: "nodes.delay-group", group, recovery});
      if (state.delayJob !== job) return;
      for (const node of members) state.delays.delete(node.name);
      results = Object.entries(value.delays);
    }
    if (state.delayJob !== job) return;
    for (const [key, delay] of results) state.delays.set(key, {delay, at: performance.now()});
    const count = results.filter(([, delay]) => delay).length;
    if (state.noticeVersion === version) notice(name ? tr(count ? "已更新节点延迟。" : "该节点未返回有效延迟。")
      : tr("「{group}」延迟测试完成，{count}/{total} 个节点返回延迟。", {group, count, total: results.length}), count ? "" : "error");
  } catch (error) {
    if (state.delayJob === job && state.noticeVersion === version) notice(error.message, "error");
  } finally {
    if (state.delayJob === job) {
      state.delayJob = null;
      renderStatus();
      renderNodes();
    }
  }
}

async function measureExits(id = null) {
  const {token, egressBinding: binding} = state;
  if (state.pending || !token || !binding || !activeFixedExit()) return;
  const epoch = state.status.routing_epoch;
  const group = tr("已审核出口");
  setPending(true);
  notice(id ? tr("正在测量节点延迟。") : tr("正在测量「{group}」的节点延迟。", {group}));
  try {
    const args = id ? {id, binding} : {binding};
    const result = await request("/api/action", {action: "egress.delay", ...args});
    if (token !== state.token || result.binding !== state.egressBinding || !activeFixedExit()
        || epoch !== state.status.routing_epoch) return;
    const entries = Object.entries(result.delays);
    for (const [identity, delay] of entries) state.exitDelays.set(identity, delay);
    const count = entries.filter(([, delay]) => delay).length;
    notice(id ? tr(count ? "已更新节点延迟。" : "该节点未返回有效延迟。")
      : tr("「{group}」延迟测试完成，{count}/{total} 个节点返回延迟。", {group, count, total: entries.length}), count ? "" : "error");
  } catch (error) {
    notice(error.message, "error");
  } finally {
    setPending(false);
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
element("speed-all-nodes").addEventListener("click", () => measureSpeed());
element("cancel-speed").addEventListener("click", () => {
  stopSpeed();
  renderNodes();
  notice("已取消测速，保留已完成的数据。");
});
window.addEventListener("pagehide", () => { stopSpeed(); renderNodes(); });
element("test-paths").addEventListener("click", () => void measure(null, true));
element("test-all-nodes").addEventListener("click", () => {
  if (state.status?.routing_applied === "proxy-only") void measureExits();
  else void measure();
});
element("reload-nodes").addEventListener("click", () => {
  void refresh({foreground: false});
});
element("egress-select").addEventListener("change", renderStatus);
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
element("rules-action").addEventListener("click", () => {
  const leavingFixed = state.status?.routing_applied === "proxy-only";
  void change("proxy.routing", {mode: "rules"},
    leavingFixed ? tr("已提交退出固定出口的请求。") : tr("已提交规则路由事务。"), {
      title: leavingFixed ? tr("退出固定出口") : tr("应用规则路由"),
      copy: leavingFixed
        ? tr("这会取消固定出口，恢复按订阅规则分流。规则允许 DIRECT 的流量会直接出网。系统会通过保护模式 C 重新验证，失败会停在 C。")
        : tr("这会切换到规则路由，并按订阅规则分流。规则允许 DIRECT 的流量会直接出网。系统可能要求管理员授权。"),
    });
});
element("fixed-action").addEventListener("click", () => {
  void change("proxy.routing", {mode: "proxy-only", egress: element("egress-select").value, binding: state.egressBinding},
    tr("已提交固定出口事务。"), {
      title: tr("应用固定出口"),
      copy: tr("所有受管应用和 DNS 将只通过所选节点出网，规则中的 DIRECT 不再生效。系统会先进入保护模式 C，验证失败会停在 C。"),
    });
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
