# qt-macos-store

构建适用于 Mac App Store 的 Qt 开发套件。

使用 GitHub Actions 生成独立的 Qt 6.10.1 Universal SDK，启用
`appstore-compliant`。现有官网 Qt、官网预设及 Windows 构建不接入这套 SDK。

## 构建配置

| 项目 | 配置 |
|---|---|
| Qt | 6.10.1，Release、shared、Framework |
| 架构 | `x86_64;arm64`，最低 macOS 13.0 |
| 环境 | `macos-15-intel`，Xcode 26.0.1，macOS SDK 26.0 |
| 工具 | CMake 3.31.6、Ninja 1.13.0，使用独立 Python venv 安装；NASM 2.16.03 从锁定源码构建 |
| 模块 | QtBase、ShaderTools、SVG、Declarative、Tools、Multimedia、Translations |
| FFmpeg | 7.1.2，共享库，供 Qt Multimedia 使用 |
| OpenSSL | 3.5.8，共享库，包含 `libssl` 和 `libcrypto` |
| TLS | SecureTransport、OpenSSL 两个后端 |

Qt Test 库保留，Qt 自身的测试、示例、文档和 WebEngine 不构建。Qt Tools
保留 Linguist 工具，关闭 QDoc、Designer、Assistant 等本项目不需要的工具。

FFmpeg 保留 avcodec、avformat、avutil、swresample、swscale，启用 VideoToolbox、
AudioToolbox 和 OpenSSL；不引入 GPL 编解码器或非自由组件。x86 汇编使用
锁定版本的 NASM，避免依赖 Runner 预装版本。

关闭自动探测后，显式开启 pthreads、系统 zlib 和 iconv。FFmpeg 配置完成后，先检查
线程、TLS、必要编解码器和 VideoToolbox 硬件解码是否实际启用，再进入编译。

版本和阶段配置见 `config/build.json`；源码地址和 SHA-256 见
`config/source-lock.json`；工具版本见 `config/requirements-build.txt`。

参考 `crashpad-build`、`ffmpeg-base`、`openssl-build` 的源码锁定、脚本、清单和
打包方式。本项目独立构建依赖：FFmpeg 8.x 不符合 Qt 6.10.1 的版本选择，
现有 OpenSSL SDK 只有 `libcrypto`，不能直接用于 Qt TLS。

## 工作流

只允许手动触发，push、PR 和 tag 不会启动构建，也不会自动创建 Release。

```text
配置检查 → FFmpeg / OpenSSL → QtBase → ShaderTools / SVG / Declarative
         → Tools / Multimedia / Translations → 打包 → Intel / ARM 迁移检查
```

每个构建阶段使用新的 Intel Runner，最长 360 分钟。源码在使用前校验哈希，
模块安装后删除源码和中间文件，以控制磁盘占用。阶段间用 tar.gz 传递 SDK，
保留符号链接和可执行权限。首次构建不使用缓存。

每个阶段开始前检查 Runner 架构、Xcode / SDK、构建工具及其版本，不依赖缓存
提供宿主工具。源码下载设置 60 秒连接／读取超时，对网络异常及部分临时 HTTP
错误最多重试 3 次；404 和哈希不匹配直接失败。配置失败时也保存底层日志。

迁移检查在新的 `macos-15-intel` 和 `macos-15` Runner 上，将 SDK 解压到
另一个包含空格的路径，检查 qmake 前缀、CMake 查找、QML 资源编译、插件加载、
SQLite 和两个 TLS 后端。检查程序也会尝试初始化媒体后端。

构建显式选择 Xcode，不修改机器默认配置；清理继承的 Qt、编译和动态库环境变量，
限制 Homebrew、其他 Qt 以及 CMake 包注册表的搜索。Runner 标签不是冻结镜像：
若指定 Xcode / SDK 被移除，任务会提前失败，需先更新配置并重新验证。

### 静态检查

以下命令不会下载源码或编译 Qt：

```bash
python3 -m venv work/checks
work/checks/bin/python -m pip install --only-binary=:all: -r config/requirements-check.txt
python3 scripts/sdk.py check
work/checks/bin/python -m unittest discover -s tests -v
for script in scripts/*.sh; do bash -n "$script"; done
```

Python 脚本需要 Python 3.11.8 或更高版本；配置策略回归还需 CMake 3.22 或更高版本，
只运行脚本模式，不编译代码。`actionlint` 和 `shellcheck` 可用于额外检查工作流和脚本。

工作流回归检查覆盖手动触发、阶段产物衔接、架构声明和 Bash `pipefail`，避免
`脚本 | tee` 隐藏原始失败状态。

### 手动构建

配置提交并推送后，在 Actions 中选择 **Build Qt Mac App Store SDK**，点击
**Run workflow**。配置阶段不需要证书或自定义 Secret，只使用只读的
`GITHUB_TOKEN`。SDK 使用临时签名，应用发布时仍需按应用的签名流程处理。

私有仓库会消耗账号的计算和存储额度。中间产物保留 1 天，最终 SDK、日志和迁移
检查记录保留 7 天；同一分支的手动构建排队运行，不取消正在进行的任务。

## 产物

只有整个工作流成功后，才将该 SDK 视为通过本仓库验证。

- `qt-sdk`：SDK 压缩包、同名 `.sha256` 文件、`artifact-index.json`。
- `logs-*`：各阶段日志及配置报告，失败时也保存。
- `relocation-*`：Intel 和 ARM 的迁移检查记录。

压缩包命名：`qt-6.10.1-macos-store-universal-v<SDK版本>.tar.gz`。
解压后的目录结构：

```text
macos-store/
├── bin/、libexec/          Qt 工具
├── include/、lib/          头文件、Framework、CMake 配置及运行库
├── plugins/、qml/          插件和 QML 模块
├── translations/          翻译文件
├── external/              FFmpeg / OpenSSL 开发包
├── licenses/              第三方许可文本
└── metadata/              版本、源码锁定、环境、配置及二进制检查报告
```

SDK 打包前检查双架构、最低系统版本、合规特性、必要组件及插件、运行库依赖，
并扫描此前发现的私有符号和 Objective-C selector 引用。该扫描针对已知问题，
不能作为所有 Apple 私有 API 均已排除的证明，也不替代 App Store 审核。

依赖及各 Qt 阶段结束后也执行二进制检查，避免到最终打包时才发现架构或合规特性
错误。最终压缩包逐项对照暂存目录，校验文件内容、符号链接及可执行权限后再上传。

`metadata/manifest.json` 记录打包时的静态检查结果，迁移检查状态为 `pending`；
后续迁移结果以同一次工作流的两个 `relocation-*` 任务和记录为准。

下载后先验证 SHA-256，再解压。例如可将 `macos-store` 放到
`~/Applications/Qt/6.10.1/`，与现有 `macos` 目录并列。验证完成后，只调整
Mac App Store 应用预设的 Qt 路径。

真实窗口、录音权限、媒体播放、性能、签名、沙盒和最终应用审核仍需在应用侧验证。
本仓库尚未进行首次云端构建，工具链及依赖组合需由首次运行确认。

## 许可证

仓库的 MIT 许可证仅适用于本仓库编写的脚本和配置。Qt、FFmpeg、OpenSSL
继续遵循各自许可证；SDK 随包保存许可文本和对应源码地址、版本、哈希。
分发 SDK 或应用时，另行确认所用模块和链接方式的许可义务。

Qt 官方说明：[Mac App Store 部署](https://doc.qt.io/qt-6.10/macos.html#deploying-applications-on-macos)、
[macOS 源码构建](https://doc.qt.io/qt-6.10/macos-building.html)。
