# Overlay 与桌面软件包维护

[English](maintenance.md) | 简体中文

本地 overlay 在 [packages.nix](packages.nix) 注册。AppImage 和便携包在各自的包表达式中
固定上游 release 资产及 hash；其它包跟随 [flake.lock](../flake.lock) 中所属的 input。

| 入口 | 自定义与维护 |
| --- | --- |
| [packages.nix](packages.nix) | 锁定的 Niri 26.04 使用固定 hash 的 SHM 录屏回移补丁，此 override 禁用包检查。升级到包含上游合入的源码并验证录屏后可移除。 [Niri #1791](https://github.com/niri-wm/niri/pull/1791) |
| [dsh-desktop-appimage.nix](dsh-desktop-appimage.nix) | ASAR 菜单、内置 pnpm git 安装、解包/执行位和 Landlock 启动器；逐版本检查 JS 锚点、pnpm、sharp WASM 与可执行资源 |
| [bilibili-appimage.nix](bilibili-appimage.nix) | 桌面命令替换与 Wayland 启动器；核对 desktop 布局和沙箱参数 |
| [opencode-rune-appimage.nix](opencode-rune-appimage.nix) | 固定 x86_64 开发版 AppImage，安装其中的桌面入口和 hicolor 图标。升级后核对启动器和 URL 处理器 |
| [waywallen-appimage.nix](waywallen-appimage.nix) | AppImage 自带插件浏览器 helper，包装器提供 WebKitGTK 4.1 和 GIO TLS。升级时核对 helper 可用性，移除启动回退前用已失效的壁纸记录验证自动恢复 |
| [wemeet-cursor-hook.nix](wemeet-cursor-hook.nix) | 固定外部 cursor hook，源码构建；合成器更新后检查 preload/光标 |

相关的 Rime 包 override 位于 [layout.nix](../system/config/layout.nix)：将 Rime Ice
suggestion YAML 安装为默认，升级时核对上游数据文件名。

更新 release 时，除版本与 hash 外，还要比较资产布局和本地补丁。保留精确锚点失败，
使上游代码变化必须经过复核。先构建受影响的包，再验证其自定义行为，例如桌面启动、
录屏、输入或插件安装与持久化；包含原生扩展的包还需检查实际运行时的加载路径。

## 更新 AppImage 的哈希

1. 将 `url` 设为新版本中对应架构的 AppImage 直链。预下载文件即可得到
   SRI 格式的 SHA-256 哈希。

   ```bash
   url='https://example.org/releases/app-linux-x86_64.AppImage'
   nix store prefetch-file --json --hash-type sha256 "$url" | jq -er .hash
   ```

   如果已经下载了同一个文件，可以直接计算本地文件的哈希。

   ```bash
   nix hash file --sri ./app-linux-x86_64.AppImage
   ```

   如果上游提供了该文件的十六进制 SHA-256，也可以将它转换为 SRI 格式。
   如有 `sha256:` 前缀，只取后面的 64 个十六进制字符。

   ```bash
   nix hash convert --hash-algo sha256 --from base16 --to sri '<hex-digest>'
   ```

2. 更新包表达式里的 `version` 和 `hash`。复制完整的 `sha256-…` 值，
   保留末尾的 `=`（如有）。确认更新后的 `url` 指向计算哈希所用的文件，
   然后构建该包。
