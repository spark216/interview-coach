# 聆析快速开始

## 先跑合成演示

使用 Windows、Python 3.11 或 3.12、Node.js 22、支持 Opus 的 FFmpeg。以下 PowerShell 命令从仓库根目录执行。检查 `ffmpeg -version` 和 `ffmpeg -hide_banner -encoders | Select-String libopus` 能正常返回。

```powershell
python -m venv .workbench-venv
$env:INTERVIEW_PYTHON = (Resolve-Path .workbench-venv/Scripts/python.exe).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.lock.txt
npm.cmd --prefix apps/web ci
npm.cmd --prefix apps/web run dev:agent-fixture
```

打开 [本地工作台](http://127.0.0.1:5173)，按 Ctrl+C 停止服务。启动器优先使用显式设置的 `INTERVIEW_PYTHON`，随后检查 `.workbench-venv`、项目内嵌解释器和系统 Python。新开终端运行本文的 Python 命令时，重新执行第二行。

想先看算法实验，可以直接进入「[语音评测](http://127.0.0.1:5173/benchmarks)」。切换噪声强度和指标，比较固定的合成语音结果。点击「导入本地报告」可查看自己运行[配对评分](35-local-whisper.md#reproduce)生成的单模型报告，试验文件留在浏览器内存中。

进入「[噪声检测](http://127.0.0.1:5173/benchmarks/noise)」可切换干扰类型，比较音量规则与两版小型卷积网络。默认使用固定的合成实验结果。[训练与部署](38-noise-lab.md)提供从本机生成语音、训练和量化到在网页复测的完整步骤。

## 练习和复盘

1. 在「练习台」点击「开始练习」直接进入三题模拟，或从「专项练习」按题干查找单题。按 Ctrl + K 或 ⌘ + K 可以搜索主题、题目和功能。移动端从底栏进入题库、模拟和记录，语音评测、噪声检测和模型状态在「工具」中。
2. 在「回答内容」直接打字，或者点击「开始录音」，停止后回听并选择「生成转写」。合成模式使用固定草稿。本机识别模式返回模型输出。采用草稿前可以检查文本，已有回答会先要求确认覆盖。
3. 需要识别技术词时，展开「简历术语」，输入「用 LangGraph 编排流程，通过 FAISS 做向量检索」，勾选「提取并使用简历术语」。逐项确认相关词。合成转写服务只支持预览，关闭增强后可继续使用固定草稿。
4. 选择自评分数后保存。单题和模拟的记录在「练习记录」里，展开后可以回听、查看提纲、重练。自评 0 或 1 分的回答进入「待复习」，点击「完成复习」后可撤销。重练会生成新记录，不会改动原回答。
5. 从「模拟面试」开始八题标准模拟。保存每道题后可以退出，回到「练习台」继续最近一场，也可以在「模拟记录」选择其他未完成的场次。未保存的回答不会自动提交。

使用 `dev:agent-fixture` 时，标准模拟的项目介绍题可填写「我实现了笔记检索，用十条固定查询比较排序」。保存后选择「使用模拟证据追问」，检查引用和问题。用「合成回答【模拟错引】」或「合成回答【模拟超时】」验证回退。试听使用五秒测试音。复盘保留实际追问，临时生成的追问可从「练习同类题」进入题库。

<a id="local-asr"></a>

## 在本机识别真实录音

使用 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 和预先下载到本机的多语种 CTranslate2 模型。实验使用 [Whisper base 快照](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66)。模型目录至少包含 `model.bin`、`config.json`、`tokenizer.json` 和 `vocabulary.txt` 或 `vocabulary.json`。下列命令假定快照放在 `models/whisper-base`。

```powershell
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.asr.txt
$env:RETEST_WHISPER_MODEL_DIR = (Resolve-Path models/whisper-base).Path
$env:RETEST_CONTENT_PROFILE = 'demo'
npm.cmd --prefix apps/web run dev:local-asr
```

这会使用 CPU INT8。要改用 NVIDIA GPU，先停止原进程。在同一终端运行下面的命令。Windows 需要驱动和可被当前进程找到的 CUDA 12 cuBLAS、cuDNN 9 库，参见 [faster-whisper GPU 要求](https://github.com/SYSTRAN/faster-whisper#gpu)。无需额外启动远程服务。

```powershell
nvidia-smi
& $env:INTERVIEW_PYTHON -c "import ctranslate2 as c; print(c.get_cuda_device_count(), c.get_supported_compute_types('cuda'))"
npm.cmd --prefix apps/web run dev:gpu-asr
```

「模型状态」应显示 `faster-whisper-cuda-float16-context-v2` 或 `faster-whisper-cpu-int8-context-v2`。执行一次转写后刷新此页，核对计时和失败数。设备不支持指定精度时，启动器明确报错。可换用 CPU 入口。

CPU 版默认使用 4 个计算线程。可在启动前用 `$env:RETEST_WHISPER_CPU_THREADS = '6'` 指定 1 到 64 之间的整数，重启后从终端的 `cpu_threads` 字段核对。用 `Remove-Item Env:RETEST_WHISPER_CPU_THREADS` 取消设置。GPU 模式忽略这个环境变量。单独运行 `scripts/asr_whisper_service.py` 时，`--cpu-threads` 优先。见[本机线程数对照](37-asr-serving.md#cpu-threads)。

GPU 服务默认在单次请求中复用相同的声学特征、语言判定和编码结果。CPU 默认关闭该优化。可在启动前设置 `RETEST_WHISPER_REUSE` 为 `none`、`encoder` 或 `frontend`。模型状态页会显示实际调用和复用次数。见[推理性能实验](36-asr-performance.md)。

转写时可在「模型状态」刷新队列占用。单模型按顺序处理音频，默认允许 1 条运行、最多 3 条等待。队列满时先保留现有草稿，等空闲后再补转。排队时间与模型处理时间分别统计。[本机服务压测](37-asr-serving.md)提供了同时比较两种服务方式的步骤。

### 试一次双语术语对照

1. 在录音区输入不含个人信息的项目描述，启用术语预览，检查别名与建议。
2. 录一段带中英文技术名词的答案，生成转写。启用术语后，系统先识别普通稿，再识别带提示的候选。
3. 回听核对人名、数字和否定表达。只有点击「使用草稿并修订」才会把结果放入编辑框。
4. 长答上限为 120 秒。网络或模型中断后可以补转失败段。如果术语缓存过期，重新预览相同的有效词表和语言策略后重试。

## 常用入口和端口

| 服务 | 默认端口 | 覆盖变量 |
| --- | ---: | --- |
| Web | 5173 | `PORT` |
| FastAPI | 8767 | `RETEST_API_PORT` |
| 合成转写 | 8768 | `RETEST_FIXTURE_PORT` |
| 本机 Whisper | 8769 | `RETEST_LOCAL_ASR_PORT` |
| 外部回环识别接口 | 8766 | `RETEST_ASR_URL` |

`dev:fixture` 用固定草稿和规则追问。`dev` 适合手动录入或接入回环服务。`dev:api` 只启动业务 API。`dev:agent-model` 需要另行配置本机授权的语言模型服务，相关协议见 [模型客户端](../services/api/follow_up_v2.py)。服务端凭据只通过进程环境传入。日常演示无需配置任何模型密钥。

业务 API 的 `GET /api/health` 可直接检查。其余业务请求由同源代理注入本机访问令牌。录音、会话数据库和令牌保存在 `.runtime`，浏览器可能保存七天内的补传副本。请分开使用演示和个人练习的运行目录、浏览器来源，避免在共享浏览器中使用个人题库。

## 验证

```powershell
& $env:INTERVIEW_PYTHON -X utf8 -B run_tests.py
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_api_demo.py --fixtures
npm.cmd --prefix apps/web run build
npm.cmd --prefix apps/web run test:browser
```

浏览器回归使用 Microsoft Edge、Playwright、模拟麦克风和独立临时目录。另可在准备好合成音频后，运行[真实模型浏览器检查](35-local-whisper.md#reproduce)。测试结果写入 `.runtime/browser-tests`。

若出现端口占用，先检查是否有上次启动的进程。录音无声时检查浏览器麦克风权限。转码失败时检查 FFmpeg 是否可用，必要时将 `FFMPEG` 设为可执行文件路径。若转写固定返回同一句，请确认是否仍处于合成模式。
