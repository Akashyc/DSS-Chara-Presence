# DSS 众生绘卷 · 语音试听室

这是 DSS-Living-Portraits 独立工程的 HTML 试听原型。用艾斯特拉的同一份参考录音和逐字稿，对比 Breeze TTS 2 的 Q8_0、Q6_K 两个版本及 KittenTTS 2。三段语音都在本机生成，运行时无需安装或启动众声。

## Windows 启动

1. 工程与 `DSS-Souls-Data` 放在同级目录。服务只读 `DSS-Souls-Data/Customize/艾斯特拉·柴特基普塔/4. 音色/` 中的 `ref.wav` 和 `prompt.txt`。录音为 5 至 30 秒的单人 PCM WAV，最多 16 MB，单声道或双声道，8 至 96 kHz。逐字稿为 UTF-8 文本，最多 500 字。文件缺失或无效时会提示检查声线。
2. 双击 [tts-demo/start.cmd](tts-demo/start.cmd)，保持启动窗口开启。浏览器会打开[本机试听室](http://127.0.0.1:8726/)。直接打开 HTML 只能看到界面。
3. 首次安装需要 [uv](https://docs.astral.sh/uv/) 和网络，建议预留 14 GB 空间。脚本将 Python 3.12、依赖、Windows x64 版 Breeze 推理库、模型和三段问候样音放在项目内的 `.runtime/`。准备完成后可离线启动。
4. 打开页面可直接播放三段示例。选择其他台词或输入 1 至 120 字，点「生成三段语音」。按 Q8_0、Q6_K 和 Kitten 的顺序生成，完成一段就能播放。也可以点一条音轨下的「单独生成」，保留其他两段。
5. 切换播放时上一段自动暂停，拖动波形可以定位。下载键保存该音轨的原始音量 24 kHz 单声道 PCM16 WAV。刷新页面回到本机预生成的问候样音。启动窗口按 Ctrl+C 退出服务。

浏览器只提交台词与模型、声线标识。服务只允许上面三个模型与艾斯特拉组合，合成时重新读取参考录音和逐字稿。原始录音与逐字稿没有网页下载入口，生成的新台词只在内存中处理。角色原件、模型、运行环境和合成音频均不入库。

## 三条音轨

| 音轨 | 运行方式 |
|---|---|
| Breeze Q8_0、Breeze Q6_K | 直接调用项目内的 `libbreeze.dll`。两个版本都用 8 个 CPU 线程编码文字，优先用 Vulkan 显卡生成声音，使用相同的随机种子 42 和引导强度 1。每段独立载入，结束即释放模型，避免两份权重同时占用显存。 |
| KittenTTS 2 | CPU 推理。首次生成时载入，随后在进程内复用。每次合成结束清除参考特征缓存。 |

## 读懂结果

合成耗时包含参考音处理，模型载入时间单列。实时率等于合成耗时除以音频时长。整段合成后才可播放。试听会降低较响片段的音量。

页面可见时，资源监控约每秒更新一次。CPU 在 0.5 秒内采样，容量按二进制单位显示。

| 读数 | 含义 |
|---|---|
| CPU、内存 | 整机 CPU 使用率与逻辑处理器数，物理内存的已用量、总量和占用率。 |
| GPU、显存 | 第一张可读取的 NVIDIA 显卡（设备 0）的整卡使用率，显存已用量、总量和占用率。已用量扣除驱动预留。显卡驱动无法提供读数时显示「不可用」。 |
| 试听服务 | 服务进程使用的 CPU 占整机的比例，以及实际驻留的内存和占整机物理内存的比例。浏览器和其他程序的占用只计入整机。 |

## 模型和许可

[Breeze-TTS-2.cpp v0.1.7](https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/tag/v0.1.7) 使用 Windows x64 Vulkan 版，配套 [GGUF 权重](https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/tree/main)。准备脚本会校验发行包与两个权重的 SHA-256。Breeze 模型及自托管生成的音频适用 [BreezeBlue 研究与非商业许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE)，限本地非商业评测使用。

[KittenML](https://github.com/KittenML/KittenTTS) 的 [1.7B 模型](https://huggingface.co/KittenML/kitten-tts-2) 使用默认 packed 权重和 [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) 的 S3Gen 解码器。Powered by KittenML。模型遵循 [Stellon Labs Community License](https://huggingface.co/KittenML/kitten-tts-2/blob/main/LICENSE.md)。字体采用 [Figtree](tts-demo/web/OFL.txt) 和系统中文字体。

仓库只保留原型源码与页面资源，不分发模型、录音或本地环境。该原型不接入正式角色会话、口型或宿主。
