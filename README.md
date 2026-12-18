# DSS 众生绘卷 · 语音试听室

这是 DSS-Living-Portraits 独立工程的本机 HTML 试听原型。输入同一句台词，用 KittenTTS 2 和 Kokoro 中文版分别合成，再比较停顿、读音、音色与耗时。无需众声或其他语音服务。

## Windows 启动

1. 双击 [tts-demo/start.cmd](tts-demo/start.cmd)，保持启动窗口开启。浏览器会打开 [本机试听室](http://127.0.0.1:8726/)。
2. 首次在新工作区安装时需要 [uv](https://docs.astral.sh/uv/) 和网络。脚本把 Python 3.12、依赖、模型和预生成示例放到独立工程的 `.runtime/`，请预留约 6 GB 空间。准备完成后可离线启动。不要移动已创建的 Python 虚拟环境。
3. 选择示例或输入 1–120 字，点「生成两段语音」。两款模型依次运行，一边失败时另一边仍可合成。点「单独生成」只更新对应音轨。
4. 点击播放按钮试听，用波形定位。下载键保存单声道 24 kHz PCM16 WAV。刷新将恢复预生成示例。启动窗口按 Ctrl+C 退出服务。

页面由 [server.py](tts-demo/server.py) 在 127.0.0.1 的 8726 端口提供。直接双击 HTML 无法启动推理。首次请求按需加载各模型，后续在该进程内复用。合成耗时包含参考音处理，单列模型载入时间。实时率等于合成耗时除以音频时长。两段都在完整合成后播放。试听会衰减较响的片段，下载不做这一步处理。

## 音色

- **KittenTTS 2** 提供简体中文预设和参考录音克隆。选择有权使用的单人 PCM WAV（5–30 秒，最多 16 MB，单声道或双声道，8–96 kHz），输入录音的准确逐字稿，再填写要说的新台词。中文关闭英文数字规范化，特殊读法可在台词中改写为汉字。
- **Kokoro v1.1 中文版** 使用 int8 ONNX 模型。中文女声编号 3–57，中文男声编号 58–102。只支持预设。
- 手动选择的参考音只发往本机。服务在请求结束后清理临时录音和参考特征缓存。关闭或刷新页面清除当前页面的选择与合成结果。保存过的下载文件需自行管理。

## 模型和许可

[KittenML](https://github.com/KittenML/KittenTTS) 的 [1.7B 模型](https://huggingface.co/KittenML/kitten-tts-2) 使用默认 packed 权重和 [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) 的 S3Gen 解码器。Powered by KittenML。模型遵循 [Stellon Labs Community License](https://huggingface.co/KittenML/kitten-tts-2/blob/main/LICENSE.md)。[Kokoro 中文模型](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh) 使用 [sherpa-onnx 发行的中英模型包](https://k2-fsa.github.io/sherpa/onnx/tts/all/Chinese-English/kokoro-multi-lang-v1_1.html)。字体采用 [Figtree](tts-demo/web/OFL.txt) 和系统中文字体。

仓库只保留原型源码与页面资源，不分发模型、录音或本地环境。该原型不接入正式角色会话、口型或宿主。
