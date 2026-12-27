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
3. 需要识别技术词时，双模型模式先选 Whisper，再展开「简历术语」，输入「用 LangGraph 编排流程，通过 FAISS 做向量检索」，勾选「提取并使用简历术语」。逐项确认相关词。合成转写服务只支持预览，关闭增强后可继续使用固定草稿。
4. 选择自评分数后保存。单题和模拟的记录在「练习记录」里，展开后可以回听、查看提纲、重练。自评 0 或 1 分的回答进入「待复习」，点击「完成复习」后可撤销。重练会生成新记录，不会改动原回答。
5. 从「模拟面试」开始八题标准模拟。保存每道题后可以退出，回到「练习台」继续最近一场，也可以在「模拟记录」选择其他未完成的场次。未保存的回答不会自动提交。

使用 `dev:agent-fixture` 时，标准模拟的项目介绍题可填写「我实现了笔记检索，用十条固定查询比较排序」。保存后选择「使用模拟证据追问」，检查引用和问题。用「合成回答【模拟错引】」或「合成回答【模拟超时】」验证回退。试听使用五秒测试音。复盘保留实际追问，临时生成的追问可从「练习同类题」进入题库。

<a id="local-asr"></a>

<a id="turn-review"></a>

### 逐题审核与换题

[TurnReviews](../services/api/turn_review.py) 是独立的会话组件。每场建立一个实例，提交时按题号调用 `record()`。返回 `True` 表示换题，返回 `False` 表示允许后续流程选择是否追问。主动跳过、审核失败、结论不确定和检测到错误都会停止追问。仅在全部题目处理完后调用 `report()`。纠错引用必须同时出现在原回答和脱敏回答中。

组件本身不联网。调用方负责脱敏和接入审核服务。公开演示继续使用合成数据，可运行下列命令单独验证换题与复盘逻辑。

```powershell
python -m unittest discover -s tests -p test_turn_review.py
```

可选的 GPU 项目追问服务启动时从工作区的 `.local/prompts/selector.json` 读取本机配置。配置包含非空字符串 `system` 和数组 `examples`。每组示例包含一段文本及其分类标签 A 或 B。缺少配置时该服务停止启动，常规演示和上述测试仍可运行。本地配置目录不参与源码导出。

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

<a id="dual"></a>

### 同一段录音切换识别模型

先准备上面的 Whisper 快照。另从 [sherpa-onnx 的 SenseVoice 模型页](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)取得 2024 年 7 月 17 日多语种 INT8 导出，将 `model.int8.onnx` 和 `tokens.txt` 放在同一目录。服务启动时对照[这两个文件的 SHA-256](../src/interview_data_factory/local_sensevoice.py)，不会自动下载模型。

```powershell
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.sensevoice.txt
$env:RETEST_CONTENT_PROFILE = 'demo'
$env:RETEST_WHISPER_MODEL_DIR = (Resolve-Path models/whisper-base).Path
$env:RETEST_SENSEVOICE_MODEL_DIR = (Resolve-Path models/sensevoice-small).Path
npm.cmd --prefix apps/web run dev:dual
```

| 启动方式 | 默认选择 | 可切换到 |
| --- | --- | --- |
| `dev:dual` | SenseVoice Small，CPU INT8 | Whisper，GPU FP16 |
| `dev:dual-cpu` | SenseVoice Small，CPU INT8 | Whisper，CPU INT8 |

1. 打开专项练习或模拟面试。录音后点「生成转写」，草稿上方显示实际运行的模型与设备。
2. 切换「识别模型」，点「用所选模型重转」。展开「对比」可查看同一段录音的上一份草稿。编辑框中的人工修订会保留。切换选择会在当前标签页的这次访问中沿用，刷新后重新选中 SenseVoice。
3. 使用简历术语时选择 Whisper。SenseVoice 使用自动语言检测和数字等文本格式转换，不接收提示词。长答的每个补转片段必须和原稿使用同一模型。服务未就绪时可以手动选择另一款模型重新转写。
4. 在「模型状态」分别查看两个服务的版本、排队与推理耗时。在「语音评测」查看的是固定的 Whisper 合成语音报告，练习录音不会自动变成评测样本。

<a id="fleurs"></a>

### 复测普通话字错率

使用 Google [FLEURS 简体普通话测试集](https://huggingface.co/datasets/google/fleurs/tree/main/data/cmn_hans_cn)的 `test.tsv` 和 [audio 目录](https://huggingface.co/datasets/google/fleurs/tree/main/data/cmn_hans_cn/audio)的 `test.tar.gz`，放在同一个本地目录。保留原压缩文件，按[数据集说明](https://huggingface.co/datasets/google/fleurs)使用。仓库只包含[离线评测代码](../scripts/asr_fleurs_eval.py)。

```powershell
& $env:INTERVIEW_PYTHON -m pip install opencc-python-reimplemented==0.1.7
$test = (Resolve-Path .runtime/fleurs-cmn).Path
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_fleurs_eval.py $test --engine sensevoice --model-dir $env:RETEST_SENSEVOICE_MODEL_DIR
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_fleurs_eval.py $test --engine whisper-cpu --model-dir $env:RETEST_WHISPER_MODEL_DIR
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_fleurs_eval.py $test --engine whisper-cuda --model-dir $env:RETEST_WHISPER_MODEL_DIR
```

脚本校验文件指纹、文件名和采样数，读取 TSV 第四列作为参考。每条录音转为 16 kHz 单声道 PCM16，再按工作台规则切分，与页面共用语音检测和解码代码。三个配置均自动判断语言，不启用术语或参考文本提示。Whisper base 使用 beam 5，CPU 版使用 4 个线程。SenseVoice 使用 3 个线程，开启 ITN。

参考和识别结果都采用 NFKC 规范化、OpenCC 繁转简和大小写折叠，保留字母和数字，不展开数词。按每条录音计算字符编辑距离，总编辑次数除以总参考字符数得到字错率。失败与空结果都保留在分母内。用 `--limit 7` 可先试运行，完整结果要求 `complete` 为真且 `with_failed_parts` 为零。脚本只打印汇总，不导出录音、逐句参考文本或转写。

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
| SenseVoice Small | 8770 | `RETEST_SENSEVOICE_PORT` |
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

浏览器回归使用 Microsoft Edge、Playwright、模拟麦克风和独立临时目录。另可在准备好合成音频后，运行[真实模型浏览器检查](35-local-whisper.md#reproduce)。测试结果写入 `.runtime/browser-tests`。按该文准备好 `LINGXI_SYNTHETIC_DIR` 后运行 `npm.cmd --prefix apps/web run test:browser:local-asr -- --cuda --sensevoice` 检查双模型切换、相同音频、术语隔离和人工修订保留。去掉 `--cuda` 可在 CPU 运行。

若出现端口占用，先检查是否有上次启动的进程。录音无声时检查浏览器麦克风权限。转码失败时检查 FFmpeg 是否可用，必要时将 `FFMPEG` 设为可执行文件路径。若转写固定返回同一句，请确认是否仍处于合成模式。
