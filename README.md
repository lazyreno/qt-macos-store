# qt-macos-store

面向 Mac App Store 应用的 Qt SDK，启用 `appstore-compliant`，同时支持 Intel 和 Apple Silicon。

[Releases](https://github.com/lazyreno/qt-macos-store/releases) · [问题反馈](https://github.com/lazyreno/qt-macos-store/issues)

## 支持范围

| 项目 | 配置 |
|---|---|
| Qt | 6.10.1 |
| 平台 | macOS，Universal：`x86_64;arm64` |
| 最低系统目标 | macOS 13.0 |
| 构建类型 | Release、共享库、Framework，启用 `appstore-compliant` 和 `relocatable` |
| 模块 | QtBase、ShaderTools、SVG、Declarative、Tools、Multimedia、Translations |
| 媒体依赖 | FFmpeg 7.1.2，启用 VideoToolbox、AudioToolbox |
| TLS | OpenSSL 3.5.8（`libssl`、`libcrypto`）和 SecureTransport |

包含 Qt Test 库和 Linguist 工具；不包含 WebEngine、Designer、Assistant、QDoc、示例和离线文档。内置 FFmpeg 未启用 GPL 或 nonfree 选项。

## 获取 SDK

从 [Releases](https://github.com/lazyreno/qt-macos-store/releases) 下载正式 SDK。所需版本尚未发布时，可从 [Actions](https://github.com/lazyreno/qt-macos-store/actions/workflows/build.yml) 下载已通过双架构验证的 `qt-sdk` 产物。

每个版本提供压缩包、同名 `.sha256` 文件和 `artifact-index.json`。SDK 发布版本与 Qt 版本分别记录，例如文件名中的 `6.10.1` 是 Qt 版本，`v<SDK版本>` 是发布版本。

从 Actions 网页下载的 `qt-sdk` 是外层 ZIP，先解压以取得 SDK 压缩包和校验文件。

将单个版本的压缩包和校验文件放在同一目录，执行：

```bash
shasum -a 256 -c ./*.tar.gz.sha256 &&
  tar -xzf qt-6.10.1-macos-store-universal-v*.tar.gz
```

解压得到 `macos-store/`，包含 Qt 工具、Framework、头文件、插件、QML 模块、翻译、第三方依赖和许可证。版本及检查记录位于 `metadata/`。

## 使用方法

以下示例采用 Qt 默认安装路径 `~/Qt/6.10.1/`，将 `macos-store` 与已有的 `macos` 目录并列存放。自定义安装目录时，请相应替换示例中的路径。

**Qt Creator**

1. 在 Qt 版本设置中添加 `~/Qt/6.10.1/macos-store/bin/qmake`。
2. 创建使用该 Qt 版本的构建套件，供 Mac App Store 应用使用。
3. 为应用选择该套件，并使用独立构建目录重新配置、编译。

**CMake**

已有 Qt 项目可通过 `CMAKE_PREFIX_PATH` 指定 SDK，其余应用配置沿用项目自身设置：

```bash
cmake -S . -B build-store \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$HOME/Qt/6.10.1/macos-store"
cmake --build build-store
```

构建 Universal 应用时，还需设置 `-DCMAKE_OSX_ARCHITECTURES="x86_64;arm64"`，并确保其他依赖也支持两个架构。

SDK 使用临时签名。应用的签名、沙盒、文件访问、录音权限及媒体功能仍需在应用侧验证；启用 `appstore-compliant` 不等于应用已通过 App Store 审核。

仓库脚本采用 [MIT License](LICENSE)；Qt 及随包第三方组件的许可文本见 SDK 的 `licenses/`。
