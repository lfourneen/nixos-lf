# 源码目录

[English](../layout.md) | 简体中文 | [文档目录](README_CN.md)

`system/` 负责系统服务和策略，`home/` 里的 Home Manager 模块管桌面和用户应用。每个模块目录都用 `default.nix` 来汇总导入，具体的软件包、服务定义和配置项写在被导入的子模块里；overlay 入口则直接导出软件包覆盖函数。

## 系统与桌面职责

| 目录 | 职责 |
|---|---|
| [`system/config/network/`](../../system/config/network) | 网络声明与配套运行脚本，以 `default.nix` 为入口 |
| [`system/programs/mihomo/`](../../system/programs/mihomo) | 受管 Mihomo、systemd 服务、来源 broker 与本机 WebUI |
| [`system/programs/gost/`](../../system/programs/gost) | Gost 打包、HTTP 补丁与 relay 服务 |
| [`system/programs/hermes/`](../../system/programs/hermes) | Agent 配置、`hermes-skills/`、邮件 CLI 与受限 rootless Docker 集成 |
| [`system/config/desktop.nix`](../../system/config/desktop.nix) | Noctalia Greeter、Umbriel 会话、文件选择 portal 和密钥环 |
| [`home/config/noctalia/`](../../home/config/noctalia) | Noctalia Shell、Umbriel 输入与布局、窗口规则和壁纸桥接插件 |
| [`home/programs/waywallen.nix`](../../home/programs/waywallen.nix) | Waywallen 用户服务和本地开关，开启时保留 `~/.local/state/waywallen/enabled` |
| [`home/config/mihomo/`](../../home/config/mihomo) | 刷新通知与终端状态显示 |
| [`home/programs/brush.nix`](../../home/programs/brush.nix) | 桌面用户的交互式 Brush 命令和环境变量 |
| [`home/programs/firefox/`](../../home/programs/firefox) | 受管浏览器偏好、启动器和桌面沙箱 |
| [`system/programs/systemd/`](../../system/programs/systemd) | journald 与 coredump 全局设置 |
| [`system/hardware/`](../../system/hardware) | 设备声明及配套的启动、CPU 和 NVIDIA 服务设置 |

终端状态显示由 `home/config/mihomo/status.py` 读取 `system/config/network/proxy/state.py` 的共用就绪状态。系统提供终端命令，并负责来源登记、快照授权及核心启停。

### 家目录文件保护

`home-guard.service` 默认给指定用户的 SSH 身份文件、SSH 配置、`authorized_keys` 和 age 密钥文件设置不可变标志。用 `sudo home-guard status` 查看匹配项，编辑前执行 `sudo home-guard unlock`，完成后再执行 `sudo home-guard lock`。不存在的路径和没有匹配结果的通配符会跳过，还没创建这些文件的账户也可以使用默认配置。

`my.homeGuard.home` 默认取账户声明的家目录。`my.homeGuard.paths` 使用绝对路径，也可以显式指定持久化位置。守卫通过文件描述符逐级打开目录，遇到符号链接时拒绝继续，并在已打开的对象上修改标志。目标须为 `my.homeGuard.user` 所有的目录或只有一个硬链接的普通文件。涉及符号链接时，可以配置实际路径或把持久化位置挂载到声明的路径。 [家目录文件保护模块](../../system/config/home-guard.nix)

## 网络配置

`system/config/network/default.nix` 负责把整套网络功能组装起来。宿主和访客的访问控制选项写在 `options.nix`，受管代理选项在 `proxy/options.nix`，而机器相关的身份、网卡名、UID 和端口都统一取自 `system/config/machine.nix`。

| 子目录 | 内容 |
|---|---|
| `dns/` | 上游协调、租约与额度、DNSSEC 探针、黑名单、NetworkManager/resolved 接入 |
| `proxy/` | 根策略、A/B/C 协调器、健康与共用就绪、监听检查、TUN 观测、固定核心命名空间/veth 和 localhost broker |
| `firewall/` | 启动保护、有序规则验证、告警、恢复和直连权限检查 |
| `guests/` | 转发访客与宿主 socket 访客策略 |
| `identity/` | 链路监控、profile 身份准备及恢复 |
| `tailscale/` | 传输源码约定 |
| `diagnostics/` | 状态/诊断命令接入与被动资源采集 |
| `maintenance/` | 所选源码清单与组件检查计划 |
| `lib/` | 共用地址类别 |

## Mihomo 与 Gost 构建输入

`system/programs/mihomo/` 下的 `service/` 包含 systemd 服务、核心启动器和快照处理，`control/` 包含桌面 IPC broker 和 Polkit 策略，`webui/` 包含本机管理页面和 CLI，`mihomo/` 包含核心补丁输入。

Gost 在自己的程序目录内按 `patches/`、`src/` 和 `tests/` 组织代码，由 [package.nix](../../system/programs/gost/package.nix) 构建定制版 Gost，并由 [relay.nix](../../system/programs/gost/relay.nix) 定义 relay 服务。源码入口和对应的验证命令见[维护手册](maintenance_CN.md)。

## 测试

| 目录 | 范围 |
|---|---|
| [`tests/network/`](../../tests/network) | 代理、DNS、防火墙、访客、身份、Tailscale、时间、集成、单元和维护检查 |
| [`tests/home/mihomo/`](../../tests/home/mihomo) | 订阅刷新通知 |
| [`tests/home/firefox/`](../../tests/home/firefox) | 浏览器策略、运行时、沙箱和 ECH fixture |
| [`tests/deployment/`](../../tests/deployment) | 部署复制检查 |

[tests/checks.nix](../../tests/checks.nix) 把这些检查接进了 `checks.x86_64-linux.*`。具体该跑哪些检查、怎么跑，参考[维护手册](maintenance_CN.md#验证)。
