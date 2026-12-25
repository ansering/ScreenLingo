# ScreenLingo

**在视频原网页上看双语字幕。** ScreenLingo 是一套面向 Windows 的 Chrome / Edge 扩展和本机助手，支持英语、日语与简体中文。它能读取网页字幕、导入字幕文件，也能在没有字幕时从声音生成原文和译文。

[推荐配置](#推荐配置) · [构建 Windows 版](#从源码构建) · [使用说明](windows/desktop/使用说明.txt) · [模型清单](windows/desktop/catalog.json) · [MIT + NO CLAUDE](LICENSE)

> 当前公开的是 **0.8.0 Windows 预览版源码**。仓库不提供预编译安装包、模型权重、个人配置或 API 密钥。首次使用时由你在模型管理中心选择需要的模型。

## 推荐配置

**DeepSeek 等翻译 API 只负责翻译文字。是否需要本机听写模型，取决于你选择的字幕来源。**

- **同页听写和 MP4 原片听写都需要本机听写模型**，即使你选择了翻译 API。ScreenLingo 先在电脑上把语音转成文字，再把文字交给翻译 API。
- 选择**可读取的网页字幕轨**或**导入 SRT / WebVTT 文件**时，已有原文，无需听写。此时用 API 翻译，无需下载任何模型。

如果画面上有字幕，扩展却提示「未发现字幕」，说明扩展没有找到可选的字幕轨。ScreenLingo 不识别画面里的文字，可以改用听写或导入字幕文件。

### 系统与硬件

以下建议适用于本机听写和翻译。0.8.0 安装版的测试环境为 Windows 11、Ryzen 7 7735H、16 GB 内存和 RTX 4060 Laptop 8 GB。最低硬件要求尚未测定。

| 项目 | 建议 |
| --- | --- |
| 系统与浏览器 | Windows 10 / 11 x64，使用新版 Chrome 或 Edge |
| 处理器 | Ryzen 7 7735H 或同级处理器。听写在 CPU 上运行 |
| 内存 | 建议 16 GB。经常同时运行游戏或其他本地模型时，建议 32 GB |
| 显卡 | 本机翻译默认使用 CPU。需要显卡加速时，推荐支持 Vulkan、配备 8 GB 显存的独显 |
| 磁盘 | 程序安装后约占 312 MB。连同一组常用模型建议预留 5 GB，五个模型全装建议预留 10 GB。源码构建环境与缓存另计 |

双显卡电脑可在「模型管理 → 本机翻译设备」点击「检测显卡」，按名称选择独显。若模型已经加载，切换设备后先在扩展弹窗点「卸载模型」，再重新开始翻译。此操作只释放内存，保留下载文件。

### 常用搭配

| 字幕来源与语言 | 本机听写模型 | 翻译服务 | 模型下载量 |
| --- | --- | --- | ---: |
| 同页听写，手选日语 | Parakeet INT8 | DeepSeek 等兼容 API | 约 665 MB |
| 同页听写（英语、中文或自动识别）或 MP4 原片听写 | Whisper small | DeepSeek 等兼容 API | 约 487 MB |
| 读取网页字幕轨或导入 SRT / WebVTT 文件 | 无需听写 | DeepSeek 等兼容 API | 0 MB |
| 同页听写，手选日语 | Parakeet INT8 | 本机 Hy-MT3 1.8B Q8 | 约 2.57 GB |
| 同页听写（英语）或 MP4 原片听写 | Whisper small | 本机 TranslateGemma 4B | 约 3.79 GB |
| 同页听写或 MP4 原片听写，节省磁盘空间 | Whisper small | 本机 Hy-MT3 1.8B Q8 | 约 2.40 GB |

日语对话推荐选「同页听写 · 当前音画」，手动把原语言设为「日语」，再选 Parakeet。同页听写时若将原语言设为「自动识别」，程序会使用 Whisper small。选择「MP4 原片听写」时，所有语言都使用 Whisper small。使用 API 会把待译文本发给供应商，详见[数据与权限](#数据与权限)。

## 怎么选字幕来源

| 观看场景 | 在扩展中选择 | 需要准备什么 |
| --- | --- | --- |
| 播放器有可读取的字幕 | 自动选择或指定字幕轨 | 有目标语言字幕可以直接显示，跨语言时选择翻译服务 |
| 已有字幕文件 | 导入 SRT / WebVTT 文件 | UTF-8 编码的文件 |
| 视频是可直接读取的 MP4 | MP4 原片听写 | Whisper small |
| 普通网页视频，只有声音或画面内压制字幕 | 同页听写 · 当前音画 | 通用听写模型，或手动选择日语和日语模型 |

只看听写原文时选「仅原文」，无需翻译模型或 API。

## 播放和同步

- 同页听写时，推荐先用默认的**整句翻译**和 **12 秒**缓冲。原文按说话时间分段显示，译文尽量按完整句子显示。语速慢、句中停顿多时选「慢语速 20 秒」。希望开播和拖动进度后更快恢复时，可关闭整句翻译，通常缓冲 5 秒。
- **连续播放**为默认行为。推理较慢时可能错过字幕。开启「等待字幕」后，播放器可以在需要时暂停，等字幕就绪后继续。
- 日语同页听写提供可选的**轻声增强**。它对部分耳语和短答有帮助，也可能把背景声音识别成对白。
- 可随时调整字幕大小，切换双语、仅原文或仅译文。时间微调和术语表在扩展弹窗里。

## 模型管理

安装版首次加载扩展后会打开模型管理中心。选择保存目录后，可以下载或导入模型、暂停和手动续传。文件按清单校验后才会启用。导入会复制文件，删除管理中心里的副本不会删除导入原件。

| 用途 | 模型 | 约需空间 |
| --- | --- | ---: |
| 通用、英语、自动识别和 MP4 听写 | Whisper small | 487 MB |
| 日语同页对话 | Parakeet INT8 | 665 MB |
| 日语同页听写 | Kotoba Whisper v2 | 1.52 GB |
| 本机翻译 | Hy-MT3 1.8B Q8 | 1.91 GB |
| 本机翻译 | TranslateGemma 4B | 3.30 GB |

每个听写模型的体积已计入 Silero 人声检测文件。导入时若未提供该文件，会从清单来源补齐。各模型由对应发布方提供，下载前请查看其使用条款。本机听写使用 CPU，本机翻译默认使用 CPU，也可以点击「检测显卡」按名称选择支持 Vulkan 的设备。

## 从源码构建

构建环境为 Windows 10 / 11 x64，需有 .NET Framework 4.8、64 位 CPython 3.11 和 Windows 版 Ollama。下例使用 [uv](https://docs.astral.sh/uv/) 创建已测试的 Python 环境。Ollama 需要在 PATH 中，安装目录下需有 `lib\ollama\llama-server.exe`、CPU 动态库和 `vulkan\ggml-vulkan.dll`。构建直接取用这些文件，其他引擎版本的目录和参数可能不同。

在 PowerShell 中执行以下命令。

```powershell
git clone https://github.com/ansering/ScreenLingo.git
Set-Location ScreenLingo
uv venv --python 3.11.18 .venv
uv pip install --python .\.venv\Scripts\python.exe -r windows\requirements-desktop.txt
.\.venv\Scripts\python.exe -I -B -X utf8 windows\build_setup.py --fetch-notices
```

构建脚本会获取第三方许可文本，输出 `dist\ScreenLingo-0.8.0-Setup-x64.exe` 和对应的 SHA-256 文件。打包时移除依赖中自带的模型和演示数据。安装后的电脑不需要另外安装 Python、uv 或 Ollama。

开发目录里的扩展清单保留 0.7.1 的版本号和原有助手名称。构建脚本生成 0.8.0 安装版时，会同时写入新版清单、独立助手名称和模型管理页。

1. 在全新环境运行自行构建的 EXE。缺少 Visual C++ x64 运行库时，可从向导里的微软官方入口获取。
2. 打开 `chrome://extensions/` 或 `edge://extensions/`，开启开发者模式，加载已解压的扩展。通过向导复制安装目录下的 `extension` 路径。不要直接加载仓库里的开发版目录。
3. 在模型管理中心按[常用搭配](#常用搭配)下载模型。使用 API 翻译时，选择「配置 DeepSeek」或「其他 OpenAI 兼容服务」，用自己的密钥保存配置。要从声音生成字幕，仍需下载听写模型。
4. 回到视频网页，打开 ScreenLingo，选择字幕来源、语言和翻译服务。点击「开启字幕」或「开始同页听写」。无需启动脚本或手动预热。

## 数据与权限

- 通过 `activeTab` 和 `scripting` 在用户主动打开扩展的网页上工作。浏览器通过 `nativeMessaging` 调用 Windows 助手，偏好设置使用 `storage` 保存。
- 本地模式下，听写和翻译在本机执行。安装版按需从清单中的 HTTPS 地址获取模型。翻译引擎使用本机回环地址。
- 选择外部翻译服务后，待译字幕、翻译指令和命中术语会发给所选服务商，可能产生费用。音频和视频画面不会发送给翻译 API。密钥保存在 Windows 凭据管理器中。
- 兼容接口使用 HTTPS 和 `/chat/completions`，请求超时为 20 秒。发生错误时提示并停止当前任务，不自动重试或改用其他服务商。

## 验证和限制

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests/host
.\.venv\Scripts\python.exe -I -B -X utf8 tests/windows/release.py
```

第二条命令在构建后运行。它把文件解到独立目录，检查发布文件、通信清单和本机助手。浏览器回归、测试样片生成和模型验证见 [Windows 构建与验收](windows/desktop/README.md)。

- 预览版面向首次安装，未提供自动升级、自动卸载或商店安装。自建 EXE 没有代码签名。浏览器和助手的消息已在独立环境中测试，正式注册和手动加载仍需在目标 Windows 账户验证。
- 无法读取的字幕轨、跨域限制、受保护的视频和自定义播放器可能影响使用。压在画面里的文字不属于可读取的字幕轨，本项目不做 OCR。
- 识别效果、翻译速度和同步表现与硬件、环境噪声和说话节奏有关。

## 许可

ScreenLingo 的原创代码和文档采用 [MIT + NO CLAUDE（MITNC-1.0）](LICENSE)，标识为 `LicenseRef-MITNC-1.0`。该许可含针对 Anthropic 及协议所定义相关方的排除条款。项目公开源码，许可范围以 [完整条款](LICENSE) 为准。可对照[上游存档版本](https://github.com/the-shop/mitnc/blob/v1.1/versions/MITNC-1.0/LICENSE)。

第三方组件保留原有许可。浏览器侧的 Mediabunny 适用 [MPL-2.0](extension/vendor/NOTICE.md)，其余组件见 [第三方组件与来源](windows/desktop/第三方组件.txt)。模型权重由用户自行获取，分别遵循发布方的许可。
