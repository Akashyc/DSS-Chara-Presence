# DSS 众生绘卷 · 语音子模块

这是众生绘卷独立工程的本机 HTML 原型。7 个 Breeze TTS 2 版本和 KittenTTS 2 共用本机音色库，可同时安装多个模型。每次只有一个模型可合成。网页试听和推理在本机完成，无需安装或启动众声。接入 MCP 后，Agent 可以直接在页面开口，也可按需返回 WAV 文件。

| 板块 | 可以做什么 |
|---|---|
| [Agent 连接](http://127.0.0.1:8726/#agent) | 默认入口。复制 MCP 配置、查看连接状态、选择授权音色与回复方式，监控 CPU、内存、GPU 和显存。 |
| [语音室](http://127.0.0.1:8726/#studio) | 试听台词、选择或克隆音色、切换已安装模型、下载试听结果。 |
| [模型库](http://127.0.0.1:8726/#library) | 查看推荐配置，管理安装、下载代理、暂停、继续、取消和删除。 |

在同一页内切换板块会保留台词、试听结果、播放和下载进度。每个板块都可以单独收藏。刷新后仍在当前板块，浏览器会清空本页临时试听结果。

## 工程结构

| 路径 | 用途 |
|---|---|
| [start.cmd](start.cmd) | 开发版从仓库根目录启动 |
| [modules/voice/](modules/voice/) | 语音子模块。推理引擎在 `engines/`，本机服务、音色和模型管理在 `server/`，Agent 桥接在 `mcp/`，三个网页板块在 `web/` |
| [packaging/windows/](packaging/windows/) | Windows 分发清单、连接配置、用户说明与第三方声明 |
| `.runtime/` | 可重建的 Python 运行环境和缓存。已安装模型、音色和设置独立保存 |
| `data/models/voice/` | 模型、解码器和配套运行库。Kitten 的 `hf/hub/` 包含必需的解码器 |
| `data/voices/`、`data/outputs/` | 本机音色和选择保留的 Agent 音频 |
| `data/settings/` | 模型选择、模型下载代理、可选的默认音色与显示名 |
| `dist/` | 构建产物。只转发刚构建的 ZIP |

`data/`、`.runtime/` 和 `dist/` 不纳入 Git。开发版与分发版共用语音程序和启动脚本，各自读取项目目录里的 `modules/voice/profile.json`。开发版使用 `8726` 和 `dss_tts`，分发版使用 `8727` 和 `dss_voice_demo`。

### 已有开发目录如何迁移

先关闭本机语音服务，检查新位置是否已有同名文件，避免覆盖。将旧 `.runtime/` 下的 `breeze/`、`kitten-tts-2/` 和 `hf/` 整目录移至 `data/models/voice/`，将 `active-model.txt`、`download-proxy.txt` 移至 `data/settings/`。根目录的 `voices/` 和 `outputs/` 如存在，移到 `data/` 下。保留原 Python 和虚拟环境，启动后核对模型库及音色列表。旧版分发包的模型和设置原先在 `data/` 下，详见[分发使用说明](packaging/windows/使用说明.txt)。

## Windows 轻量分发包

对外体验用 `dist/DSS-Voice-Windows-x64.zip`。只转发新构建的 ZIP。开发目录和启动过的解压目录含本机数据，不用于分发。

完整解压到新的可写短路径，双击「启动语音室.cmd」。包内 `tools/python/` 自带 Python 3.12、音频处理、资源监控和 MCP 依赖，也已包括 Breeze 的 Vulkan 运行库。首次启动可离线打开[分发版](http://127.0.0.1:8727/)。从「模型库」下载或手动放入一个模型，再点「切换使用」。Breeze Q4_K 只需另外准备一个约 2.54 GB 的 GGUF 文件。

选用 KittenTTS 2 时，模型库会先在包内安装专用依赖，已手动放齐模型文件时点「安装依赖」。安装工具与下载缓存位于 `.runtime/cache/`，专用依赖位于 `.runtime/kitten/`，只由 Kitten 推理进程加载。首次安装需要网络，建议给 Kitten 预留至少 5 GB 磁盘空间。下载代理同时用于模型和这些依赖。安装工具与四个大依赖合计约 261 MB，支持分段下载、暂停、继续和 SHA-256 校验。其余依赖由包内下载的 uv 按锁定版本安装。已安装的模型可离线使用。

分发版使用独立的 `8727` 和 `dss_voice_demo`。在「Agent 连接」复制当前解压路径的配置。大肥鱼版默认用大肥鱼，空音色版请先导入录音。两版仅从自己的 `data/voices/` 读取音色，语音授权默认关闭。

构建时用项目 `.runtime/python/` 下的 Windows x64 Python 3.12 创建开发环境，装好 [requirements.txt](modules/voice/requirements.txt) 和打包用的 `packaging`，并通过模型库准备好 Breeze 运行库。仓库根目录执行以下命令，去掉 `--dafeiyu` 即构建空音色版。

```powershell
.\.runtime\venv\Scripts\python.exe -B packaging\windows\build.py --dafeiyu
```

脚本使用[分发配置](packaging/windows/profile.json)，校验本地运行库、依赖文件与联网获取的许可文本。带音色时只读取核对过 SHA-256 的 `data/voices/大肥鱼/ref.wav` 和 `prompt.txt`，单独生成默认音色设置。不会打包其他录音、素材、样音、本机配置、模型权重或输出。脚本检查源码、私人标识和 ZIP 完整性后才替换同名产物，ZIP 不进入 Git。

## Windows 启动与试听

1. 新环境的音色库为空，请先准备一段本人或获授权的录音。
2. 双击根目录的 [start.cmd](start.cmd)，保持启动窗口开启。首次安装需要 [uv](https://docs.astral.sh/uv/) 和网络。优先复用现有 64 位 Python 3.12，缺少时自动下载到 `.runtime/python/`，依赖安装在 `.runtime/venv/`，启动脚本不会批量下载权重。首次启动先校验本机文件，再打开[语音模块](http://127.0.0.1:8726/)。同一目录重复启动时复用已有服务。直接打开 HTML 只能看到界面。
3. 到「模型库」点「一键下载」或「手动安装」。可连续选择多个下载，任务依次执行。安装不会切换正在使用的模型。点「切换使用」或从编辑区下拉框选择已安装的模型。选择保存在 `data/settings/active-model.txt`，同一服务的所有页面共用。
4. 在「语音室」选择音色，选示例或输入 1 至 120 字，点「生成语音」。默认「边生成边播」，可暂停、继续或停止。取消勾选可等整段生成再手动播放。合成中会锁定模型，其他下载可以继续。更换模型或音色会暂停试听并保留台词，当前页按音色与模型的组合保留最近一次完整结果。完成后可拖动波形定位，下载原始音量的 24 kHz 单声道 PCM16 WAV。
5. 刷新后重新选中默认音色并清除本页生成的结果。已有问候样音的组合可直接播放。安装完成后可离线使用。启动窗口按 Ctrl+C 退出服务。

## 让 Agent 开口或发语音消息

1. 在[模型库](http://127.0.0.1:8726/#library)选好模型。打开[Agent 连接](http://127.0.0.1:8726/#agent)，从「MCP 连接配置」复制配置。DeepSeek Harness 等支持 [MCP stdio](https://modelcontextprotocol.io/specification/latest/basic/transports) 的宿主用「通用 JSON」。已有其他服务时只合并 `dss_tts`。原有配置如还指向旧目录，请重新复制连接配置并重连。当前入口为 `modules/voice/mcp/agent_mcp.py`。Codex 可选「Codex CLI」，复制命令到项目目录的 PowerShell 7，使用[单次配置](https://learn.chatgpt.com/docs/config-file/config-basic)启动新会话。原型不会改全局 Agent 设置。
2. 「本机服务在线」表示网页连上了语音服务。「MCP 客户端」表示已经接入的本机桥接进程数。连接每 4 秒更新一次，正常退出时移除，异常退出后约 12 秒过期。此数字不代表聊天数。授权与播放页面的接收状态分别显示。
3. 在「语音回复」选择音色和回复方式，点「允许本次使用」。在已接入工具的聊天里说一次「我搭话时，请用 avatar_perform 简短回复。」由 Agent 决定是否调用[工具](https://modelcontextprotocol.io/specification/latest/server/tools)，宿主可能要求确认。

开启后，三个板块共用顶部的播放器和回复方式下拉框。切换下一条回复方式无需重连，也不会打断上一条。需要播放时请保持接收页面打开，可以在后台播放。刷新后点「在此页播放」恢复接收。

| 回复方式 | 页面行为 | 交给 Agent 的内容 |
|---|---|---|
| 在本页播放（默认） | 边生成边播，可暂停、继续、停止、重播 | 朗读接收回执，无 WAV 附件或落盘文件 |
| 播放并返回 WAV | 同一次合成，先播放已有音频块 | 完整 WAV 和本地文件路径 |
| 仅返回 WAV | 不自动播放 | 完整 WAV 和本地文件路径 |

在「语音回复」中选「在本页播放」并勾「同时返回 WAV 文件」等同于第二种。选「仅返回文件」等同于第三种。启用文件返回后，桥接程序会把 WAV 写到 `data/outputs/agent-voice/`，不同回复使用不同文件名。文件不会自动删除，也不纳入版本控制。聊天端可以保留文件或音频副本，能否内嵌播放取决于宿主。工具不返回网页地址。

- 朗读和语音回复都调用一次 `avatar_perform(text)`，每条最多 120 字。即使未勾选「同时返回 WAV 文件」也可朗读。`accepted` 表示播放器已接收这句话，无需补发。`finished` 表示播放结束。浏览器只保留最近一条完整朗读供重播。
- `avatar_capabilities()` 查看 MCP 连接数、模型、授权音色、播放页是否连接、下一条回复方式和本连接最近一次状态。`avatar_stop()` 停止本连接的任务。用户也能从网页顶部停止。
- 明确要求单独发文件且允许返回 WAV 时，`avatar_voice_message(text)` 只返回文件。若在仅播放模式下调用此工具，会按页面设置朗读一次，只返回回执。同一句不要再调用另一个工具。
- 试听和 Agent 共用当前模型，授权音色独立于手动试听音色。播放页同一时间只接收一份音频。开着多页时「在此页播放」可以转移接收位置。没有接收页时，播放请求会提示重新连接。
- 授权初始关闭，开启后适用于本机连接，无法区分同一宿主里不同的聊天。关网页会断开该页播放，不会撤销文件权限。点「关闭授权」停止本次任务并撤销授权。重启服务也会关闭授权。已交付的文件仍保留。原始参考录音和逐字稿不交给 Agent。

## 克隆与选择音色

在「语音室」点「克隆音色」，填写名称，选择本人或获授权的录音，试听后填写与录音一致的逐字稿并确认使用权。点「保存并使用」自动选中新音色，再输入新台词生成。模型每次合成时参考录音和逐字稿，无需训练。建议用 10 至 20 秒无伴奏的清晰独白。

- 接受 5 至 30 秒的 WAV、MP3、FLAC，单声道或双声道，8 至 96 kHz，最多 16 MB。音色名用 1 至 32 字的有效文件夹名，同名时不会覆盖。逐字稿为 1 至 500 字。
- 每个音色独占一个 `data/voices/<音色名>/` 文件夹。导入的录音保存为 `ref.wav`（单声道 24 kHz PCM16），逐字稿为 UTF-8 的 `prompt.txt`。本机问候样音和对应耗时放在该音色的 `samples/` 子目录，按模型区分。普通试听结果只保留在当前页面，想保留时点「下载 WAV」。
- 默认按音色目录名称排序。可在 `data/settings/voices.json` 写入 `{"default":"demo","names":{"demo":"演示音色"}}`，重启后将 `data/voices/demo/` 置顶并使用显示名。迁移时如需保留旧版示例链接，`legacySample` 可填带有样音的音色目录名。只查找本工程的音色目录。
- 新录音在保存前可试听。语音室没有麦克风录制或自动转写，逐字稿需手填。音色切换独立于模型，切换时会暂停当前播放。

## 选择模型

模型库的常规版和实验版各按文件总大小从小到大排列，下拉框对所有已安装模型按大小排序。以下是单路合成的建议，按 8 线程 CPU、16 GB 系统内存估算。Breeze 优先使用支持 Vulkan 的显卡。建议空闲显存考虑了模型以外的运行开销，和显卡标称总量可能相差很大。具体余量取决于驱动、桌面角色和其他程序。文件大小用十进制 GB，监控容量用 GiB。

| 模型 | 文件大小 | 建议空闲显存 | 适合场景 |
|---|---:|---:|---|
| KittenTTS 2 | 2.06 GB | 无需独显 | CPU 合成，含 S3Gen 解码器 |
| Breeze Q4_K | 2.54 GB | 3.5 GB | 显存有限的常规对白 |
| Breeze Q6_K | 3.07 GB | 4 GB | 同时运行桌面角色 |
| Breeze Q8_0 | 3.57 GB | 5 GB | 日常对白，优先试听 |
| Breeze F16 | 6.28 GB | 8 GB | 高精度音质参照 |
| Breeze Q4_K-dd2 | 2.46 GB | 3.5 GB | 实验版，低显存短句 |
| Breeze Q8_0-dd2 | 3.32 GB | 4.5 GB | 实验版，检查 2 位深度解码器的短句音色 |
| Breeze Q8_0-dd4 | 3.40 GB | 5 GB | 实验版，比较 4 位深度解码器的速度 |

[上游权重说明](https://github.com/HoppouAI/Breeze-TTS-2.cpp#weights)给出常规版的大致显存用量。上述建议保留了余量，实验版的配置由 DSS 估算。三个 `-dd` 版本额外压缩了深度解码器，上游提示连续生成超过约 45 秒时音色可能逐渐发闷。

## 下载与手动安装

- **一键下载**只访问清单固定的版本和地址。分段写入模型目录的 `.dss-part` 临时文件，整套文件校验通过后才使用正式文件名。网络中断后可点「重试下载」。多文件模型会复用校验通过的本地文件。若已有同名文件校验失败，请核对文件名和版本，移走不匹配的文件后重新扫描。服务不会覆盖原件。
- **下载代理**默认留空，跟随环境变量和系统设置。可以填 `http://主机:端口` 或 `主机:端口`，用于下载模型、运行库及 Kitten 专用依赖。自定义地址不支持账号、密码或 SOCKS，保存到本项目的 `data/settings/download-proxy.txt`。保存后新开始的任务生效，正在下载的任务可暂停后继续。
- **测试连接**按输入框中的设置请求约 1 MiB 的公开模型分段，结果包含连接耗时，测试不会保存配置。实际下载最多 12 路并行，进度旁显示本次任务写入新分段的平均速度，续传时重新计时。单次测试速度受线路和站点负载影响。
- **暂停下载**适用于排队中和正在下载的模型。暂停后保留已写入的进度，让队列中的下一项继续。点「继续下载」重新排队。退出服务后仍可续传已保存的分段。
- **取消下载**经确认会退出队列并清理该模型的下载临时文件。保留已安装的文件、共享运行库和其他任务。只想稍后再下载时请选择「暂停下载」。
- **删除**会先显示模型文件清单、路径和大小。确认后永久删除这些文件，不经过回收站。当前模型会先停用，其他模型需要手动选择。删除不涉及共享运行库、原始录音、样音或其他模型。合成期间无法删除。
- **手动安装**只在尚未安装完成的模型上显示，列出每个文件的官方直链和本机绝对目录，可以复制路径。按目录放好原文件后点「重新扫描」。扫描会跳过正在下载的模型，其他模型无需重启即可识别。
- **Breeze** 的 GGUF 放在 `data/models/voice/breeze/`。便携包已含运行库，开发版首次安装还需要 [v0.1.7 Windows x64 Vulkan 压缩包](https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/v0.1.7/breeze-tts-2-v0.1.7-windows-x64-vulkan.zip)，约 73 MB，所有版本共用。手动安装时把包内的 `libbreeze.dll`、`LICENSE`、`THIRD_PARTY_NOTICES.txt` 放在同一目录。
- **KittenTTS 2** 的主模型、分词器、声纹和许可文件按相对目录放入 `data/models/voice/kitten-tts-2/`。解码器 `s3gen_meanflow.safetensors` 放入 `data/models/voice/hf/hub/models--ResembleAI--chatterbox-turbo/snapshots/749d1c1a46eb10492095d68fbcf55691ccf137cd/`。校验后自动补齐缺失的本地缓存索引。
- [catalog.py](modules/voice/server/catalog.py) 统一维护文件名、大小、SHA-256 和下载版本。手动下载和自动下载共用清单。浏览器不能指定任意下载地址或目标路径。

## 推理与资源

Breeze 用 8 个 CPU 线程编码文字，优先用 Vulkan 显卡生成声音，随机种子 42，引导强度 1。每段结束即释放模型。Kitten 首次生成时启动一个 CPU 推理进程，后续复用。切换前等待该进程退出。服务端拒绝使用非当前模型或无法读取的参考音色合成。

「首播」从点击生成算到浏览器安排第一段播放，包含载入和缓冲。Breeze 按[原生回调](https://github.com/HoppouAI/Breeze-TTS-2.cpp/blob/v0.1.7/include/breeze/breeze.h#L19-L44)传回音频块，先攒约 0.8 秒音频。Kitten 按句末标点和换行分段，短句可能一次生成完。点停止会立即停播，Kitten 需等正在计算的短句结束才释放合成位置。

合成耗时包含参考音处理，模型载入时间单列。实时率等于合成耗时除以音频时长。合成跟不上播放时会出现「等待下一段」。试听会降低较响片段的音量。原有 `POST /api/speech` 仍默认返回完整 WAV，网页通过 `stream: true` 和本次请求编号选用逐行音频流。

页面可见时，「Agent 连接」的资源监控约每秒更新一次。CPU 在 0.5 秒内采样，容量按二进制单位显示。

| 读数 | 含义 |
|---|---|
| CPU、内存 | 整机 CPU 使用率与逻辑处理器数，物理内存的已用量、总量和占用率。 |
| GPU、显存 | 第一张可读取的 NVIDIA 显卡（设备 0）的整卡使用率，显存已用量、总量和占用率。已用量扣除驱动预留。显卡驱动无法提供读数时显示「不可用」。 |
| 试听服务 | 试听服务和 Kitten 推理子进程合计使用的 CPU 占整机的比例，以及合计驻留的内存和占整机物理内存的比例。浏览器和其他程序的占用只计入整机。 |

## 模型和许可

[Breeze-TTS-2.cpp v0.1.7](https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/tag/v0.1.7) 使用 Windows x64 Vulkan 版，配套 [GGUF 权重](https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/tree/main)。Breeze 模型及自托管生成的音频适用 [BreezeBlue 研究与非商业许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE)，限本地非商业评测使用。

[KittenML](https://github.com/KittenML/KittenTTS) 的 [1.7B 模型](https://huggingface.co/KittenML/kitten-tts-2) 使用默认 packed 权重和 [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) 的 S3Gen 解码器。Powered by KittenML。模型遵循 [Stellon Labs Community License](https://huggingface.co/KittenML/kitten-tts-2/blob/main/LICENSE.md)。字体采用 [Figtree](modules/voice/web/OFL.txt) 和系统中文字体。

模型权重、参考音色、分发 ZIP 和本机运行环境均不提交到仓库。参考录音和逐字稿没有网页下载入口。正式角色会话绑定和口型联动仍待开发。
