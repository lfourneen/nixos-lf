# scripts

[English](README.md) | 简体中文

这个目录放着仓库自用的辅助脚本，涵盖 flake 同步与重建、DNS 黑名单刷新、网络策略验证、基准测试、维护台账校验、虚拟机属主迁移、TPM2 密钥槽重绑以及系统 Age 密钥管理。

请在仓库根目录执行它们。脚本依赖 Bash、coreutils、findutils、`rsync`、`util-linux`（`flock`）、Nix 和 Python 3（只用标准库）。部署到 `/etc/nixos/scripts` 里的只是一份 `0600` 权限的构建输入快照，平时跑脚本直接用你本地仓库里的副本就行。

| 脚本 | 作用 |
| --- | --- |
| `rebuild-deployed.sh` | 持有部署锁重建部署副本 |
| `push-to-dir.sh` | 将本地构建输入同步到 `/etc/nixos` |
| `sync-to-git.sh` | 把 `/etc/nixos` 复制到私有 Git 工作目录，不覆盖已有仓库 |
| `refresh-dns-blocklist.py` | 获取、校验并发布 DNS 黑名单快照与 manifest |
| `verify-network.py` | 运行组件检查并记录准确的输入与输出 |
| `network-benchmark.py` | 测量受控 HTTP 吞吐与网络各层时延 |
| `check-maintenance.py` | 用文件、`flake.lock` 和网络来源校验维护台账 |
| `libvirt-qemu-migrate.sh` | 把 VM 镜像和状态的属主交给非特权 QEMU 用户 |
| `system-age-key.py` | 创建或接管用于系统秘密的 root 专属 Age 身份 |
| `tpm2-enroll.sh` | 重新绑定 root 与 swap 的 LUKS2 TPM2 keyslot，默认不绑定 PCR |
| `usbguard-policy-migrate.py` | 把已安装的 USBGuard 策略复制到私有持久目录 |

## push-to-dir.sh

在仓库根目录依次执行：

```sh
./scripts/push-to-dir.sh
sudo bash scripts/rebuild-deployed.sh switch
```

第一条命令用本地 `rsync` 把 flake 文件、`.sops.yaml` 以及 `home/`、`overlays/`、`system/`、`tests/`、`scripts/`、`maintenance/` 和 `local-data/` 同步过去——顺带清掉这些目录里的旧文件，但保留 `/etc/nixos` 挂载点和其他顶层条目。第二条命令在同一把部署锁下完成求值、构建和切换。

如果想先试着同步到临时目录，设 `DEST_DIR` 为其他绝对路径即可；写 `/etc/nixos` 默认走 `sudo`，也可以通过 `SUDO` 换成别的提权命令。

## USBGuard 策略

USBGuard 从 `/persist/usbguard/rules.conf` 读取设备规则（要求 root 属主、`0600` 权限，父目录 `0700`）。Nix 只声明服务参数和策略路径，具体的设备标识都在这份私有文件里——记得在 Git 之外做好私密备份。

### 迁移已有策略

如果原来的 NixOS 配置里已经有放在 Nix store 里的 USBGuard 规则，第一次切换前先跑一遍迁移：

```sh
sudo python3 scripts/usbguard-policy-migrate.py
```

脚本会顺着 `usbguard.service` 的 `-c` 参数找到配置文件，再把里面的 `RuleFile` 复制出来（不打印规则内容；服务停着也能跑，只要 unit 装了就行，已有私有策略不会被覆盖；activation 在替换 `/etc` 前也会自动跑一次接管）。如果之前压根没配过 USBGuard，直接按下面流程初始化。

### 首次启用 USBGuard

1. 先把必须立刻能用的可信键盘、鼠标、集线器和开发设备插好，把不该进初始白名单的设备拔掉（`generate-policy` 会把当前连着的所有设备都扫进去，启用服务前务必先人工过一遍）。
2. 建好私有目录，并用本 flake 自带的 USBGuard 包生成初始策略（不需要 daemon 跑着或全局装 CLI，也不会覆盖已有规则文件）：

   ```sh
   sudo install -d -m 0700 -o root -g root /persist/usbguard
   sudo nix shell .#nixosConfigurations.lfour.pkgs.usbguard --command sh -c 'set -euC; umask 077; usbguard generate-policy > /persist/usbguard/rules.conf'
   sudoedit /persist/usbguard/rules.conf
   ```

   删掉不需要的条目，只留预期设备。生成的规则里带有描述符 hash 和接口约束，别图省事改成只按厂商匹配或无条件 `allow`（而且描述符匹配本身不能认证物理设备身份，改属性时可参考[上游规则语法](https://usbguard.github.io/documentation/rule-language)）。
3. 按 [push-to-dir.sh](#push-to-dirsh) 的流程部署并切换系统（仓库已经导入了 USBGuard 模块；第一次切换时务必确保手头有本地控制台，且输入设备已经写进审阅好的策略里）。
4. 确认服务正常拉起，检查设备是否已放行：

   ```sh
   sudo systemctl status usbguard.service
   sudo usbguard list-devices
   ```

daemon 启动时已经连着的设备会自动放行，之后新插上来的设备则按策略走，没匹配到允许规则的一律拦下。以后要加新设备用下面这套命令就行，别重新跑一遍 `generate-policy` 把之前的决定全盖掉了。

### 添加设备或自定义规则

这里把 raw IPC 限死只给管理员用，所以下面命令都带 `sudo`（活跃本地用户仍能通过桌面 D-Bus 查询，但通过 D-Bus 改动依然要管理员认证）。

1. 插上新设备，查出它的设备 ID：

   ```sh
   sudo usbguard list-devices --blocked
   ```

   核对好 vendor/product、序列号、hash 和接口（下面示例里的 `42` 换成实际查到的 ID）。
2. 先临时放行，测一下功能是否正常：

   ```sh
   sudo usbguard allow-device 42
   ```

3. 确认没问题再永久写入授权：

   ```sh
   sudo usbguard allow-device --permanent 42
   sudo usbguard list-rules
   ```

   这会同步更新运行中的策略和 `/persist/usbguard/rules.conf`，不用重建系统也不用重启 daemon。拔插一下设备确认规则还能匹配——重新插拔或重启 daemon 后，设备 ID 本身可能会变。

如果想手写自定义规则，把示例里的属性换成实际设备的值即可（`equals` 要求完整接口集合精确匹配）：

```sh
sudo usbguard append-rule 'allow id 1234:5678 serial "DEVICE_SERIAL" with-interface equals { ff:00:00 }'
```

`append-rule` 默认持久化规则，加 `--temporary` 则只在内存生效。规则按顺序从上往下匹配、命中第一条即止，如果前面已经有一条 `block`、`reject` 或更宽泛的 `allow`，后加的规则不会生效——先用 `list-rules` 看清顺序再调整。

### 撤销授权

`list-devices` 里的设备 ID 和 `list-rules` 里的规则 ID 是两套编号。先找到并删掉对应规则，再顺手把当前连着的设备阻断掉（`17` 和 `42` 都是示例）：

```sh
sudo usbguard list-rules
sudo usbguard remove-rule 17
sudo usbguard block-device 42
```

删规则会更新持久化策略，阻断设备则立刻收回当前访问（同时检查有没有其他匹配到的允许规则）。记住设备标识始终留在私有策略里，别写进 `services.usbguard.rules`，免得进到 Nix store。

## tpm2-enroll.sh

用来重新绑定 root 和 swap 两个 LUKS2 容器的 TPM2 keyslot（默认目标为 `/dev/disk/by-partlabel/disk-main-nixos` 和 `/dev/disk/by-partlabel/disk-main-swap`，也可以通过参数传别的设备路径）。默认不绑定任何 PCR，这样升级内核、initrd、固件或改 BIOS 都不会让自动解锁失效；以 root 运行后，按提示输入各个容器现有的 LUKS 密码即可：

```sh
sudo ./scripts/tpm2-enroll.sh
```

如果需要改绑 PCR 7，运行前设一下 `TPM2_PCRS=7`。PCR 7 跟踪 Secure Boot 策略，NixOS 升级不会动到它（只有改 Secure Boot 策略或换固件才会变），而 PCR 0 和 1 跟踪固件代码和配置，绑了它们一升固件或改 BIOS 就得重新录入。注意不绑 PCR 时，TPM 依然把磁盘死死绑在这台机器上，但机器上启动的任意系统都能解封卷——如果要求验证完整启动链，请开启 Secure Boot 并配合 PCR 7 或度量后的 UKI。

## sync-to-git.sh

把 `SRC_DIR`（默认 `/etc/nixos`）复制到私有工作目录（默认生成 `0700` 权限的 `~/Projects/Nix/nixos-<时间戳>`），完整保留文件权限、符号链接和时间戳，让私密文件保持不可读、可执行文件保留执行位。如果目标目录已存在且非空会拒绝覆盖，除非加上 `--force`（先把原目录挪到 `<目标>.backup-<时间戳>` 再复制，绝不会删掉已有 Git 仓库）：

```sh
./scripts/sync-to-git.sh
./scripts/sync-to-git.sh --force
```

| 变量 | 含义 |
| --- | --- |
| `SRC_DIR` | 来源目录，默认 `/etc/nixos` |
| `DEST_BASE` | 带时间戳目标的父目录，默认 `$HOME/Projects/Nix` |
| `DEST_DIR` | 显式指定目标，替代带时间戳的名称 |
| `SUDO` | 提权前缀；留空时以普通用户身份复制 |

## refresh-dns-blocklist.py

拉取配置好的上游名单，逐条校验域名并合并去重，然后写出压缩快照、manifest 以及 `system/config/network/dns/blocklist.nix` 里的生成头部。构建阶段会拿 manifest 校验快照，只要格式不对或内容对不上就会直接让构建失败，不会凑合产出一份残缺黑名单。

```sh
./scripts/refresh-dns-blocklist.py
./scripts/refresh-dns-blocklist.py --check
./scripts/refresh-dns-blocklist.py --check --fetch
./scripts/refresh-dns-blocklist.py --offline
```

| 选项 | 行为 |
| --- | --- |
| 不带选项 | 获取、校验并发布新的数据、manifest 和头部 |
| `--check` | 校验已提交的数据、manifest 和头部，不写入文件 |
| `--check --fetch` | 另外把已提交的数据与上游来源比较 |
| `--offline` | 从已提交的快照重建 manifest 和头部 |
| `--accept-large-change` | 发布超过审核阈值的变更 |
| `--json` | 以 JSON 输出结果 |

退出码 `0` 表示数据一致或发布成功，`1` 表示出现漂移或拒绝了大幅变更，`2` 表示输入无效。下载过程在每次重定向时都强制 HTTPS，并限制允许主机、每次尝试的实际耗时和响应大小；传输中断或响应体被截断时最多重试三次，短于 Content-Length 的响应绝不会被接受。发布时持有写锁和持久回退日志（后续刷新会恢复中断的写入，验证也会拒绝未完成的发布），同时禁止受保护的基础设施域名进到后缀阻断快照里。

## verify-network.py

从 `system/config/network/maintenance/sources.json` 里挑出选中的网络组件（`browser-isolation`、`mihomo-service`、`controlled-source`、`dns`、`firefox`、`firewall`、`gost`、`link-identity`、`mihomo`、`sing-tun`、`socks` 和 `tailscale`）跑检查并归档输入输出：

```sh
./scripts/verify-network.py --plan --component dns
./scripts/verify-network.py --component dns --component firewall
./scripts/verify-network.py --all
./scripts/verify-network.py --component dns --frozen
```

证据默认写进 `0700` 权限的 `audit/validation/<时间戳>`，里面有 `results.json`、各项检查日志、lock 文件以及记录了提交、工作区 diff、构建输入（默认存在未跟踪构建输入就失败，加 `--allow-untracked` 则标记为已接受）、lock 摘要、包版本和每项检查 derivation/输出的 manifest。

工具先批量求值选中的检查，再按记录的推导构建，并在求值阶段和运行结束时核对输入。内存和 CPU 余量足够时，轻量回归最多用两个 worker，每个 worker 限制 Nix 一次只跑一个构建任务。VM 和其它重型检查逐个运行。每项检查的结果、构建类型和日志都会留在归档中。

| 选项 | 含义 |
| --- | --- |
| `--component NAME` | 选择组件，可重复指定 |
| `--all` | 选择全部组件 |
| `--plan` | 只打印选中的组件与检查，不运行 |
| `--archive DIR` | 把证据写入指定目录 |
| `--online` | 允许需要网络的检查 |
| `--timeout SECONDS` | 单项检查超时 |
| `--allow-untracked` | 有未跟踪构建输入时，从包含这些文件的私有副本运行 |
| `--runtime-verification` | 要求 `nftables` JSON 结果成功，且启动 ID、策略代次和新鲜度均匹配 |
| `--frozen` | 把准确输入复制到私有临时目录，并从该副本运行 |

## network-benchmark.py

按当前激活的网络策略测量受控负载：

```sh
./scripts/network-benchmark.py serve --bind 127.0.0.1 --port 18094
./scripts/network-benchmark.py measure --url http://127.0.0.1:18094 --samples 20
./scripts/network-benchmark.py layers --name origin.example.test --address 192.0.2.10 --samples 20
./scripts/network-benchmark.py snapshot --tool system/programs/mihomo/service/mihomo-stage.py
```

`serve` 拉起一个回环 HTTP 夹具，`measure` 则对原生或显式代理路径统计 P50/P95 首字节时间与总时间、每秒连接数、批量吞吐，以及客户端 CPU 和 RSS。

`layers` 需要 `dig`、`ping` 和一个受控 HTTPS 源站（把示例名称和地址换成真实源站的域名和 IPv4/IPv6 地址，私有 CA 加 `--ca-file`，有权走受控 HTTP `CONNECT` 入口时加 `--proxy`）。它会按对应地址族查 DNS（记下 rcode、地址记录和 TTL），并独立拿指定地址跑 ICMP echo 和 HTTPS（TLS/HTTP 身份用指定名称），在 JSON 里给出每次观测及分阶段、分结果的 P50/P95/最大值（TCP 测客户端 socket 握手，可能停在 TUN 或 relay；HTTPS 要求 TLS 通过且 HTTP 200 收到正文首字节，`--timeout` 同时约束整个 HTTPS 样本、DNS 查询和 echo 截止）。`snapshot` 在合成的 32 MiB 快照上测完整与快速校验耗时，`blocklist` 则测已提交域名快照的解压和 Python 集合构建。

## check-maintenance.py

校验 `maintenance/inventory.json`：核对 schema、条目 ID 唯一性、仓库文件里的字面 pin、`flake.lock` 里的根输入版本，以及指向 `system/config/network/maintenance/sources.json` 的 `network_ref`（网络条目从 `network_defaults` 继承共享核查说明），同时为 `nix_release` 条目从对应 Nix 文件读取版本和 SHA-256 哈希数量（`--json` 会放在 `nix_releases` 下，默认不联网）：

```sh
python3 scripts/check-maintenance.py
python3 scripts/check-maintenance.py --json
python3 scripts/check-maintenance.py --online --json
```

`--plan-pins` 展示版本和哈希 diff 及受影响的网络检查，`--sync-pins` 展示同样 diff 并在你确认 `[y/N]` 后才写入有变化的 JSON（两者都会读当前 `flake.lock` 并求值所选网络包指纹）。

`--online` 会查 Mozilla 官方扩展 API 获取当前版本、权限和文件摘要，但不会装更新也不会验 XPI 签名。`--snapshot FILE` 以私有权限记下 Firefox、Flatpak、Docker 和插件的已安装元数据（不可访问的运行时会明写，Docker 只记 digest 不验发布者签名），`--baseline FILE` 在观测结果变化时报错，同时台账还会拿 `lock_graph_sha256` 校验整张 flake 锁图：

```sh
python3 scripts/check-maintenance.py --snapshot /private/path/runtime.json
python3 scripts/check-maintenance.py --baseline /private/path/runtime.json --json
```

## libvirt-qemu-migrate.sh

把 libvirt 磁盘镜像和持久 QEMU 状态（只动 `<root>/images` 和 `<root>/qemu`，默认根目录 `/var/lib/libvirt`）的属主交给非特权用户 `qemu-libvirtd`。先停掉 `libvirtd` 和虚拟机，预览确认（预览不改文件且会打出回退命令），再以 root 执行：

```sh
sudo ./scripts/libvirt-qemu-migrate.sh
sudo ./scripts/libvirt-qemu-migrate.sh --apply
```

脚本会拒绝符号链接或不安全的根路径（`LIBVIRT_QEMU_MIGRATE_*` 变量专供测试覆盖使用）。

## system-age-key.py

创建或接管用于系统秘密的 root 专属 Age 身份（默认路径 `/persist/secrets/age/system.key`，root 属主、`0600` 权限）。脚本会用 `0700` 建好 `/persist` 下缺失的子目录，但不会创建 `/persist` 本身，`/persist` 没挂载时也会拒绝写入；私钥绝不打印、不进 Nix store、不上命令行，只输出公钥 recipient。

### 迁移现有密钥

想把现有的桌面身份直接接管成 root 专属身份（或用 `--adopt PATH` 指定别的文件）：

```sh
sudo ./scripts/system-age-key.py --adopt-desktop
```

```sh
sudo ./scripts/system-age-key.py --adopt /path/to/age.txt
```

务必传绝对路径——要是加了引号导致 shell 把字面量 `~` 或 `$HOME` 传进去，脚本会停下来要求展开后的路径。来源必须是普通文件且不能有 group/other 权限（复制时权限宽了先 `chmod 600`）。因为 recipient 没变，`.sops.yaml` 和现有密文都不用改，也不用跑 `sops updatekeys`。该选项默认开启，所以请在下次重建前完成接管（密钥缺失或属主/权限不对都会让激活报错）；重建确认服务正常后删掉桌面的旧副本，免得桌面身份还能读到它。

也可以自己直接复制，不过脚本会顺手检查源文件权限、拒绝符号链接和已存在的目标并打印 recipient：

```sh
sudo install -D -m 600 -o root -g root \
  "$HOME/.config/sops/age/keys.txt" /persist/secrets/age/system.key
```

### 创建新身份

不带 `--adopt` 时会生成全新身份；全新安装可以直接顺手把 recipient 写进覆盖系统秘密的 `creation_rules`：

```sh
sudo ./scripts/system-age-key.py --generate --write-sops-config
```

`--write-sops-config` 只往匹配的 `creation_rules` 里插一条 `- "age1..."`，保留其余内容、属主和权限，并留一份仅 root 可读的 `.sops.yaml.bak-<时间戳>` 备份（`--sops-config PATH` 可指定别的配置文件；没有规则匹配 `system/secrets/*.yaml` 时脚本会停下来让你手改）。同样因为选项默认开启，这些步骤要在下次重建前搞定；如果已有密文用的是老密钥，趁老密钥还能解密先重加密一遍：

```sh
for f in system/secrets/{secrets,soul,skill,proxy}.yaml; do
  sudo SOPS_AGE_KEY_FILE=<old-key> sops updatekeys "$f"
done
```

全新安装没有这类密文。不加 `--write-sops-config` 时，需要手动把脚本打印的 recipient 填进去（`--print-recipient` 可查看已有密钥的公钥）。`--directory` 和 `--key-name` 用来改放位置，`--allow-unprivileged` 只在测试临时目录时用，别拿它建真实密钥。另外，移动身份撤销不了此前已获得的访问，暴露过的凭据记得单独轮换。
