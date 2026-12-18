# DSS 众生绘卷 · 语音试听室

这是 DSS-Living-Portraits 独立工程的 HTML 试听原型。7 个 Breeze TTS 2 版本和 KittenTTS 2 均使用艾斯特拉的参考录音与逐字稿，可同时安装多个模型。每次只有一个模型可合成。录音和台词留在本机，无需安装或启动众声。

## Windows 启动与试听

1. 工程与 `DSS-Souls-Data` 放在同级目录。服务只读 `DSS-Souls-Data/Customize/艾斯特拉·柴特基普塔/4. 音色/` 中的 `ref.wav` 和 `prompt.txt`。录音为 5 至 30 秒的单人 PCM WAV，最多 16 MB，单声道或双声道，8 至 96 kHz。逐字稿为 UTF-8 文本，最多 500 字。文件缺失或无效时提示检查声线。
2. 双击 [tts-demo/start.cmd](tts-demo/start.cmd)，保持启动窗口开启。首次安装需要 [uv](https://docs.astral.sh/uv/) 和网络。Python 3.12 与依赖放在项目内的 `.runtime/`，启动脚本不会批量下载权重。每次启动先校验本机文件，再打开[本机试听室](http://127.0.0.1:8726/)。直接打开 HTML 只能看到界面。
3. 到「模型库」点「一键下载」或「手动安装」。可连续选择多个下载，任务依次执行。安装不会切换正在使用的模型。点「切换使用」或从编辑区下拉框选择已安装的模型。选择保存在 `.runtime/active-model.txt`，同一服务的所有页面共用。
4. 选择示例或输入 1 至 120 字，点「生成语音」。合成中会锁定模型，其他下载可以继续。切换会暂停播放并保留台词，每个模型在当前页面各保留最近一次试听结果。返回原模型可以重听。拖动波形可定位，下载键保存原始音量的 24 kHz 单声道 PCM16 WAV。
5. 刷新页面会清除新生成的结果，已有旧版问候样音的模型会显示本机示例。安装完成后可离线使用。启动窗口按 Ctrl+C 退出服务。

## 选择模型

模型库的常规版和实验版各按文件总大小从小到大排列，下拉框对所有已安装模型按大小排序。以下是本试听室对单路合成的建议，按 8 线程 CPU、16 GB 系统内存估算。Breeze 优先使用支持 Vulkan 的显卡。建议空闲显存考虑了模型以外的运行开销，和显卡标称总量可能相差很大。具体余量取决于驱动、桌面角色和其他程序。文件大小用十进制 GB，监控容量用 GiB。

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
- **暂停下载**适用于排队中和正在下载的模型。暂停后保留已写入的进度，让队列中的下一项继续。点「继续下载」重新排队。退出服务后仍可续传已保存的分段。
- **取消下载**经确认会退出队列并清理该模型的下载临时文件。保留已安装的文件、共享运行库和其他任务。只想稍后再下载时请选择「暂停下载」。
- **删除**会先显示模型文件清单、路径和大小。确认后永久删除这些文件，不经过回收站。当前模型会先停用，其他模型需要手动选择。删除不涉及共享运行库、原始录音、样音或其他模型。合成期间无法删除。
- **手动安装**只在尚未安装完成的模型上显示，列出每个文件的官方直链和本机绝对目录，可以复制路径。按目录放好原文件后点「重新扫描」。扫描会跳过正在下载的模型，其他模型无需重启即可识别。
- **Breeze** 的 GGUF 放在 `.runtime/breeze/`。首次安装还需要 [v0.1.7 Windows x64 Vulkan 压缩包](https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/v0.1.7/breeze-tts-2-v0.1.7-windows-x64-vulkan.zip)，约 73 MB，所有版本共用。手动安装时把包内的 `libbreeze.dll`、`LICENSE`、`THIRD_PARTY_NOTICES.txt` 放在同一目录。
- **KittenTTS 2** 的主模型、分词器、声纹和许可文件按相对目录放入 `.runtime/kitten-tts-2/`。解码器 `s3gen_meanflow.safetensors` 放入 `.runtime/hf/hub/models--ResembleAI--chatterbox-turbo/snapshots/749d1c1a46eb10492095d68fbcf55691ccf137cd/`。校验后自动补齐缺失的本地缓存索引。
- [catalog.py](tts-demo/catalog.py) 统一维护文件名、大小、SHA-256 和下载版本。手动下载和自动下载共用清单。浏览器不能指定任意下载地址或目标路径。

## 推理与资源

Breeze 用 8 个 CPU 线程编码文字，优先用 Vulkan 显卡生成声音，随机种子 42，引导强度 1。每段结束即释放模型。Kitten 首次生成时启动一个 CPU 推理进程，后续复用。切换前等待该进程退出。服务端会拒绝非当前模型和非艾斯特拉声线的合成请求。

合成耗时包含参考音处理，模型载入时间单列。实时率等于合成耗时除以音频时长。整段合成后才可播放。试听会降低较响片段的音量。

页面可见时，资源监控约每秒更新一次。CPU 在 0.5 秒内采样，容量按二进制单位显示。

| 读数 | 含义 |
|---|---|
| CPU、内存 | 整机 CPU 使用率与逻辑处理器数，物理内存的已用量、总量和占用率。 |
| GPU、显存 | 第一张可读取的 NVIDIA 显卡（设备 0）的整卡使用率，显存已用量、总量和占用率。已用量扣除驱动预留。显卡驱动无法提供读数时显示「不可用」。 |
| 试听服务 | 试听服务和 Kitten 推理子进程合计使用的 CPU 占整机的比例，以及合计驻留的内存和占整机物理内存的比例。浏览器和其他程序的占用只计入整机。 |

## 模型和许可

[Breeze-TTS-2.cpp v0.1.7](https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/tag/v0.1.7) 使用 Windows x64 Vulkan 版，配套 [GGUF 权重](https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/tree/main)。Breeze 模型及自托管生成的音频适用 [BreezeBlue 研究与非商业许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE)，限本地非商业评测使用。

[KittenML](https://github.com/KittenML/KittenTTS) 的 [1.7B 模型](https://huggingface.co/KittenML/kitten-tts-2) 使用默认 packed 权重和 [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) 的 S3Gen 解码器。Powered by KittenML。模型遵循 [Stellon Labs Community License](https://huggingface.co/KittenML/kitten-tts-2/blob/main/LICENSE.md)。字体采用 [Figtree](tts-demo/web/OFL.txt) 和系统中文字体。

仓库只保留原型源码与页面资源，不分发模型、录音或本地环境。参考录音和逐字稿没有网页下载入口。该原型不接入正式角色会话、口型或宿主。
