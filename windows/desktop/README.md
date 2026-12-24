# ScreenLingo Windows 安装版

[收件人使用说明](使用说明.txt)　·　[模型清单](catalog.json)　·　[运行库来源](第三方组件.txt)

## 分发范围

0.8.0 仅面向全新安装的 Windows 10 / 11 x64 电脑。发送 `dist/ScreenLingo-0.8.0-Setup-x64.exe` 即可。旁边的 `.sha256` 文件供自愿核对。向导、使用说明、运行环境与第三方许可证已经装入 EXE。不需要把仓库、演示视频、现用的浏览器资料或模型目录发给别人。

安装到当前账户的 `%LOCALAPPDATA%\Programs\ScreenLingo`，添加开始菜单引导。使用者在 Chrome 或 Edge 的扩展页打开开发者模式，选择安装目录下的 `extension` 文件夹。首次加载会打开模型管理中心，只有主动选择下载或导入时才会获取模型。没有商店发布、数字签名、静默安装扩展、自动升级或自动卸载。安装前未装 Visual C++ x64 运行库的电脑可通过向导里的微软官方下载入口安装。

## 项目内构建

构建机使用 Windows x64 CPython 3.11.18 虚拟环境、.NET Framework 4.8 编译器及 WPF。使用 Ollama Windows 安装里的 llama.cpp 文字引擎和 CPU / Vulkan 动态库。已测试的引擎报告构建号 96278e39f。构建期间无需启动 Ollama，也无需运行字幕助手。构建机所需的 Python 依赖见 [requirements-desktop.txt](../requirements-desktop.txt)。

在项目根目录运行以下命令。第一次需要获取随附许可文本，后续使用已保存的许可时去掉最后一个参数。

```powershell
.\.venv\Scripts\python.exe -I -B -X utf8 windows\build_setup.py --fetch-notices
```

- 安装版与旧试用 ZIP 分开构建。原目录使用 `com.screenlingo.host`，安装包使用 `com.screenlingo.desktop`。两者沿用同一扩展公钥和 ID，不能在现有浏览器配置内作为两个扩展共存。不要在原本机版本上做覆盖安装。
- 只取明确列出的程序、依赖与许可。按安装版需要编译引导程序、通信助手和安装程序。运行环境通过 `python311._pth` 查找包内目录。所有音频都由扩展解码为 PCM，因此构建时从固定版 faster-whisper 中移除了独立文件解码入口和远程模型下载代码。
- 安装程序将 `.runtime\com.screenlingo.desktop.json` 的完整路径写入当前用户 Chrome 和 Edge 的 NativeMessagingHosts，不改变扩展安装策略。依据 [Chrome 原生消息传递](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging) 和 [Edge 原生消息传递](https://learn.microsoft.com/en-us/microsoft-edge/extensions/developer-guide/native-messaging)。
- 模型记录在 `%LOCALAPPDATA%\ScreenLingo`，由每个模型的独立记录指向下载时选择的位置。首次下载和继续下载都按清单校验。听写的 Silero 组件也随选择获取。Kotoba 校验后使用项目已测试的双层对齐配置。
- 本机听写使用 CPU，翻译默认使用 CPU，主动检测后可选 Vulkan 显卡。翻译服务按需启动，使用回环地址及进程临时口令。模型管理页无需加载听写或翻译权重。凭据仍由 Windows 凭据管理器保存。

## 验收

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests/host
.\.venv\Scripts\python.exe -I -B -X utf8 tests/windows/release.py
```

第二条在 `.lab/desktop-build` 下创建中文与空格路径，使用同一编译源、资源和私有目标目录运行安装代码，渲染两张窗口预览，生成通信清单与测试快捷方式。逐项核对解压内容和发布 EXE，再使用只保留 Windows 系统目录的搜索路径运行助手。它不会在日常浏览器登记或启动新版本。

执行后续命令前，将 `$app` 设为验收目录下的 `ScreenLingo` 绝对路径。浏览器测试需要 Playwright 和对应浏览器，使用临时配置。它在测试副本中把原生消息转发给包内助手，不会改动系统里的助手登记。未安装分支会点一次实际下载，暂停后清除该份进度。下载验收会从发布方实际取得约 487 MB，先在空目录运行。

浏览器用例依赖合成的测试视频。构建机需提供 Microsoft Zira Desktop 英语语音、带 drawtext 的 FFmpeg 和 Consolas 字体。执行以下命令在本地生成测试素材。

```powershell
uv pip install --python .\.venv\Scripts\python.exe playwright
.\lab\voice.ps1
.\.venv\Scripts\python.exe lab\sample.py
```

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/browser.py $app --channel chrome
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/browser.py $app --channel msedge
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/download.py $app
```

本机导入与推理验收使用自备模型。按清单把听写模型文件分别放到 `.lab/asr-small`、`.lab/parakeet-ja`、`.lab/asr-kotoba-v2`。Hy-MT3 使用 `.lab/Hy-MT3-1.8B-Q8_0.gguf`，TranslateGemma 使用 `.lab/ollama-models/blobs` 下按清单摘要命名的 `sha256-<摘要>`。日语样音可放到 `.lab/listening/mixed-ja.wav` 或使用 `--sample` 指定 WAV 文件，要求 16 kHz、单声道、16 位 PCM。可用 `--expected` 指定前 4.5 秒应识别出的短语。一次选一个模型，听写按 1 倍速，翻译使用独立测试端口，不调用付费接口。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/inference.py $app parakeet
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/inference.py $app kotoba
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/inference.py $app hy
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/inference.py $app gemma --device NVIDIA
.\.venv\Scripts\python.exe -B -X utf8 tests/windows/browser.py $app --channel chrome --installed
```

最终在全新 Windows 账户上还需用正式安装向导进行真实登记、打开文件夹选择框、加载扩展和连接助手。这一项不能由独立目录的测试替代。
