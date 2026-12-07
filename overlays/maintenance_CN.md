# Overlay 与桌面软件包维护

[English](maintenance.md) | 简体中文

本地 overlay 统一注册在 [packages.nix](packages.nix) 里。AppImage 和便携包会在各自的表达式里写死上游下载链接和 hash，其他包则跟着 [flake.lock](../flake.lock) 里对应的 input 走。

| 入口 | 自定义与维护 |
| --- | --- |
| [packages.nix](packages.nix) | 锁定的 Niri 26.04 带了固定 hash 的 SHM 录屏回移补丁，并临时关掉了包检查；等升级到合入该补丁的版本并测通录屏后就可以去掉（[Niri #1791](https://github.com/niri-wm/niri/pull/1791)） |
| [dsh-desktop-appimage.nix](dsh-desktop-appimage.nix) | ASAR 菜单调整、内置 `pnpm` git 安装处理、解包/执行位和 Landlock 启动器；每次升 AppImage 都要核对 JS 锚点、`pnpm`、sharp WASM 和可执行资源 |
| [bilibili-appimage.nix](bilibili-appimage.nix) | 替换桌面启动命令并包了一层 Wayland 启动器；升级后检查 desktop 布局和沙箱参数 |
| [opencode-rune-appimage.nix](opencode-rune-appimage.nix) | 固定 x86_64 开发版 AppImage，并安装桌面入口和 hicolor 图标；升级后核对启动器和 URL 处理器 |
| [waywallen-appimage.nix](waywallen-appimage.nix) | AppImage 自带插件浏览器 helper，包装器补上了 WebKitGTK 4.1 和 GIO TLS；升级时检查 helper 是否可用，去掉启动回退前先拿失效的壁纸记录测一下自动恢复 |
| [wemeet-cursor-hook.nix](wemeet-cursor-hook.nix) | 固定版本的外部 cursor hook，从源码编译；合成器升级后测一下 preload 和光标表现 |

另外，Rime 的 override 写在 [layout.nix](../system/config/layout.nix) 里，用来把雾凇拼音（Rime Ice）的 suggestion YAML 设为默认，升级时顺便核对一下上游数据文件名有没有变。

升级 release 时，别只改完版本号和 hash 就完事，还得对照看看资源目录结构和本地补丁。补丁锚点保持精确匹配，真报错了就说明上游代码动过，正好借机复核一遍。改完先单独构建受影响的包，把定制的功能（桌面启动、录屏、输入法或插件安装持久化）实际跑通再切换系统；带原生扩展的包记得顺手查一下运行时加载路径。

## 更新 AppImage 的哈希

1. 先把 `url` 改成新版本对应架构的 AppImage 直链，预拉取拿到 SRI 格式的 SHA-256 哈希：

   ```bash
   url='https://example.org/releases/app-linux-x86_64.AppImage'
   nix store prefetch-file --json --hash-type sha256 "$url" | jq -er .hash
   ```

   如果本地已经下载好了安装包，直接算本地文件哈希就行：

   ```bash
   nix hash file --sri ./app-linux-x86_64.AppImage
   ```

   要是上游只给了十六进制的 SHA-256，也可以去掉前面的 `sha256:` 前缀，把 64 位十六进制字符转成 SRI 格式：

   ```bash
   nix hash convert --hash-algo sha256 --from base16 --to sri '<hex-digest>'
   ```

2. 把完整的 `sha256-…`（包括末尾的 `=`）连同 `version` 一起填进包表达式里，确认 `url` 和算哈希用的是同一个文件，然后构建测试。
