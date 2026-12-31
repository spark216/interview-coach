# 聆析使用指南

这份指南适用于 GitHub 源码和单独导出的工作台 ZIP。所有命令都在含有 `apps`、`services`、`scripts` 的根目录中运行，示例使用 Windows PowerShell。

[打字体验](#start) · [本机转写](#local-asr) · [双引擎](#dual-asr) · [复现视频](#walkthrough) · [模型追问](#agent-model) · [记录与端口](#runtime) · [排错](#troubleshooting)

<a id="start"></a>

## 先完成一次练习

准备 Python 3.11 或 3.12、Node.js 22 和 npm。运行 `python --version`、`node --version` 确认版本。首次安装需要联网。下面的命令直接使用虚拟环境中的 Python，无需激活环境。

```powershell
python -m venv .workbench-venv
.\.workbench-venv\Scripts\python.exe -m pip install -r services/api/requirements.lock.txt
npm.cmd ci --prefix apps/web
npm.cmd run dev:agent-fixture --prefix apps/web
```

演示模式用合成题、固定转写和测试音。文字练习无需麦克风和模型。下面的截图用一条单题记录和一场标准模拟演示操作。

### 保存回答，找回待复习的题

打开 [练习台](http://127.0.0.1:5173)，按 `Ctrl+K` 搜索 `softmax`，回车打开题目。输入回答，选「1 部分覆盖」，点「保存回答与自评」。

进入「练习记录 → 待复习」，展开这条回答。图中的回答提到了权重变化，遗漏了提纲里的梯度。点「重练此题」再答一次，掌握后回到原记录点「完成复习」。

![在待复习页展开作答记录，对照我的回答和作答提纲，右下角可以重练或完成复习](screenshots/revisit.png)

### 从项目经历练到追问

打开「模拟面试」。快速练习有 3 题，**标准模拟**有 8 题。选择标准模拟，每题填好回答并自评，点「回答完毕，保存记录」再进入下一题。

第 7 题试着写「我负责实现了笔记检索，用固定查询验证排序。」保存后，点下图右下角的白色按钮「使用模拟证据追问」。

![第 7 题已保存，使用模拟证据追问按钮在进入下一题左边](screenshots/evidence.png)

第 8 题会请你设计一次可重复的验证。保存后点「完成并查看复盘」，选中第 8 题。右侧的「追问依据」会标出刚才引用的原话。

![选中第 8 题后可同时查看本题回答和第 7 题的引用，左侧列出八道题的自评](screenshots/review.png)

按 `Ctrl+C` 停止当前服务，再选择下面的模式。下次直接执行相应的 `npm.cmd run` 命令即可。新开 PowerShell 窗口后，请重设用到的 `$env:` 变量。

<a id="local-asr"></a>

## 让 Whisper 识别录音

1. 准备可解码 WebM/Opus 的 FFmpeg。若 `ffmpeg -version` 找不到程序，可把环境变量 `FFMPEG` 设为 `ffmpeg.exe` 的完整路径。演示模式下点「生成转写」也需要转码。
2. 下载 [Whisper base 多语种快照](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66)，将实际文件放进 `models/asr/faster-whisper-base/`。目录内应有 `model.bin`、`config.json`、`tokenizer.json` 和 `vocabulary.txt` 或 `vocabulary.json`。避免使用指向目录外的文件链接。
3. 在项目根目录运行以下命令。已有本地快照时，将第二行的路径改成实际包含 `model.bin` 的目录。

```powershell
$env:INTERVIEW_PYTHON = (Resolve-Path .\.workbench-venv\Scripts\python.exe).Path
$env:RETEST_WHISPER_MODEL_DIR = (Resolve-Path .\models\asr\faster-whisper-base).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.asr.txt
npm.cmd run dev:local-asr --prefix apps/web
```

到「模型状态」检查 Whisper，再打开一道题，录制约 10 秒的回答，停止后点「生成转写」。确认草稿与口述相符，再点「使用草稿并修订」。转写失败时仍可手填文字并保存。

- **术语增强**　展开「简历术语」，填入脱敏的技术描述，例如「用 FAISS 做向量检索，用 BM25 做关键词检索」。勾选「提取并使用简历术语」并确认词表。刷新会清空描述。服务端仅临时缓存识别所需的术语上下文，最长 2 小时，服务重启或缓存淘汰后需重新预览。
- **长回答**　单次录音上限 10 分钟，上传上限 20 MiB。超过 30 秒的录音会分段转写，最多支持 120 秒。补转失败片段时沿用原术语。更换术语后需生成完整草稿。
- **推理设备**　`dev:local-asr` 默认用 CPU INT8，默认 4 个解码线程，可通过 `RETEST_WHISPER_CPU_THREADS` 调整。已准备好 [GPU 运行环境](https://github.com/SYSTRAN/faster-whisper#gpu) 时，将启动脚本改为 `dev:gpu-asr`，使用 CUDA FP16。双遍解码默认在 GPU 上复用前端和编码器结果，CPU 默认关闭复用。

### 复测语音识别与推理性能

- [普通话推理性能](36-asr-performance.md#fleurs)使用 Google FLEURS 的 945 条录音，逐条对比原流程、向量化和语音预检，导出每轮的字错率、P95、RTF 和置信区间。
- [中英混读术语](35-local-whisper.md#paired-scoring)在合成样例上统计术语精确率、召回率、F1 和误插入。可选用 JiWER 逐句核对编辑距离。

两类报告都可在「语音评测 → 导入本地报告」中打开。文件只在当前页面解析，离开页面后清除。请保留测试条件和样本量，不要把合成测试成绩当作真人口语准确率。

<a id="dual-asr"></a>

## 用同一段录音比较 SenseVoice 和 Whisper

先准备上节的 Whisper 快照。从 [sherpa-onnx 模型列表](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html) 获取 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`，解压至 `models/asr/`。启动时会校验 [model.int8.onnx 和 tokens.txt 的摘要](../src/interview_data_factory/local_sensevoice.py)。

```powershell
$env:INTERVIEW_PYTHON = (Resolve-Path .\.workbench-venv\Scripts\python.exe).Path
$env:RETEST_WHISPER_MODEL_DIR = (Resolve-Path .\models\asr\faster-whisper-base).Path
$env:RETEST_SENSEVOICE_MODEL_DIR = (Resolve-Path .\models\asr\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.sensevoice.txt
npm.cmd run dev:dual-cpu --prefix apps/web
```

双引擎依赖已包含 Whisper。`dev:dual-cpu` 让两个模型都用 CPU，`dev:dual` 让 Whisper 使用 GPU。SenseVoice Small 始终使用 CPU INT8。

先用默认的 SenseVoice 生成草稿，保留录音，在「识别模型」里切换到 Whisper。只有 Whisper 支持简历术语。如果只想比较两种模型，保持术语增强关闭即可。

想试术语增强，可以像下图一样填写一段包含 Docker 的项目描述，勾选「提取并使用简历术语」。检查词表里是否出现 Docker。示例项目没有使用 Kubernetes，可以跳过这个候选词。

![切换到 Whisper 后，项目描述中的 Docker 出现在术语列表里，候选词 Kubernetes 未勾选](screenshots/terms.png)

点「用所选模型重转」，等新草稿生成后展开「对比」。这段英文合成录音中，两份草稿都保留了 Docker。点「使用草稿并修订」，核对文字后再自评和保存。

![同一段英文合成录音在 Whisper 与 SenseVoice 下的两份转写，上方是可填入回答框的当前草稿](screenshots/dual-asr.png)

<a id="walkthrough"></a>

## 在同一场模拟里用本机转写和规则追问

[观看操作演示](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4)。想跟着视频练习，需要让 API 同时连接本机 SenseVoice 和内置追问规则。开头的 `dev:agent-fixture` 只提供固定转写，不能与 `--local-asr` 一起使用。

完成[首次安装](#start)，准备好 [FFmpeg](#local-asr) 和[上节的 SenseVoice 模型与依赖](#dual-asr)。这里仅启用视频用到的 SenseVoice，可以跳过 Whisper 权重下载。先停掉已有服务，在项目根目录打开三个新的 PowerShell 窗口，依次执行以下命令。

**窗口 1 · 启动 SenseVoice**

按上节的默认路径放好模型。看到 `ready` 后保留这个窗口。

```powershell
.\.workbench-venv\Scripts\python.exe -I -B scripts/asr_sensevoice_service.py --port 8770 --runtime-dir .runtime/retest_video/sensevoice
```

**窗口 2 · 启动 API 和模拟追问**

确保这个窗口能运行 `ffmpeg -version`，或在这里设置 `$env:FFMPEG`。API 首次启动时会在独立的运行目录生成本机访问令牌。

```powershell
$env:INTERVIEW_RUNTIME_DIR = '.runtime/retest_video'
$env:RETEST_CONTENT_PROFILE = 'demo'
$env:RETEST_AGENT_FIXTURE = '1'
$env:RETEST_SENSEVOICE_URL = 'http://127.0.0.1:8770'
.\.workbench-venv\Scripts\python.exe -I -B services/api/run.py --port 8767
```

**窗口 3 · 启动网页**

等窗口 2 显示服务已在 8767 端口运行。网页代理会用下面的命令读取令牌，无需复制或公开它。

```powershell
$env:INTERVIEW_API_TOKEN = (Get-Content -Raw .runtime/retest_video/api-token).Trim()
npm.cmd run dev:web --prefix apps/web
```

打开[练习台](http://127.0.0.1:5173)，点「选择模式 → 开始标准模拟」。第 7 题试着说「我负责实现了笔记检索，用固定查询验证排序。」停止录音后，选 SenseVoice 生成转写，核对文字、自评并保存。点「使用模拟证据追问」进入第 8 题。复盘时选第 8 题看引用，选第 7 题回听。

结束后在三个窗口各按一次 `Ctrl+C`，再关闭窗口。下次按同样步骤启动，就能在「练习记录」里看到这场模拟。

<a id="agent-model"></a>

## 接入项目追问服务

只想体验引用和澄清时，用开头的 `dev:agent-fixture` 即可。`dev:agent-model` 用于已经部署本机推理服务的实验环境。请只输入合成回答，追问服务会接收其中的候选片段。

| 可选能力 | 准备工作 |
| --- | --- |
| 模型选择追问 | 先提供兼容 [项目追问接口](../scripts/project_follow_up_service.py) 的服务。将 `RETEST_LLM_URL` 设为本机 HTTP 基地址，`RETEST_LLM_TOKEN` 设为服务使用的令牌。示例服务需要 CUDA、本地模型和单独的分类配置，仓库未附这些资源。 |
| 朗读当前项目追问 | 另行启动兼容 [朗读接口](../scripts/question_audio_service.py) 的服务，并配置 `RETEST_TTS_URL` 与 `RETEST_TTS_TOKEN`。只看文字可跳过此项。 |

在配置好的终端执行 `npm.cmd run dev:agent-model --prefix apps/web`。标准模拟第 7 题保存后选择「使用 GPU 证据追问」。此模式仍用固定转写，识别模型和追问模型是独立的。不要把访问令牌写进源码。

<a id="runtime"></a>

## 记录与端口

网页默认使用 `5173`，API 使用 `8767`。浏览器通过网页代理访问 API。需要改端口时，在启动前设置 `$env:PORT`、`$env:RETEST_API_PORT`，各服务端口不能重复。

| 脚本 | 默认数据目录 | 识别端口 |
| --- | --- | --- |
| `dev:agent-fixture` | `.runtime/retest_agent_fixture/` | 8768 |
| `dev:fixture` | `.runtime/retest_fixture/` | 8768 |
| `dev:agent-model` | `.runtime/retest_agent_model/` | 8768 |
| `dev` | `.runtime/retest_mvp/` | 默认尝试连接 8766，可设 `RETEST_ASR_URL` |
| `dev:local-asr`、`dev:gpu-asr` | `.runtime/retest_mvp/` | 8769 |
| `dev:dual-cpu`、`dev:dual` | `.runtime/retest_mvp/` | 8769 和 8770 |

可用 `INTERVIEW_RUNTIME_DIR` 指定独立的运行目录。保存文字后，系统再把录音上传到本机 API。练习记录保存在 `retest.sqlite3`，录音保存在 `audio/`。停止服务后再备份，分享源码时排除运行目录、`api-token`、录音和个人配置。

<a id="troubleshooting"></a>

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 启动时报找不到 Python 或 `uvicorn` | 在项目根目录检查 `.\.workbench-venv\Scripts\python.exe -m pip show uvicorn`。若指定了 `INTERVIEW_PYTHON`，确保它指向安装过依赖的解释器。 |
| 网页打不开 | 先查看终端中首个报错。默认地址下，`Invoke-RestMethod http://127.0.0.1:8767/api/health` 应返回 `status` 为 `ok`。识别服务未就绪时，托管该服务的启动脚本会停止。检查模型文件和端口后重启。 |
| 每次转写的文字都一样 | 「演示模式 · 固定草稿」会返回示例。停止演示，按上面的本机转写步骤启动。 |
| 没有「使用模拟证据追问」 | 选择 `dev:agent-fixture`、标准模拟，并先保存第 7 题。快速练习没有第 8 题。 |
| 文字已保存但录音上传失败 | 单题练习留在当前页点「重试上传录音」。模拟面试点「补传录音」。如果页面提示已暂存，可在原浏览器、原地址恢复，最长保留 7 天。 |
| 切换模式后找不到练习记录 | 用上表核对运行目录，重新启动最初保存回答的模式。浏览器暂存内容还与访问地址和端口有关。 |

## 验证安装

下面的命令分别检查 Python 逻辑、固定输入的语音接口、前端构建和浏览器交互。准备 FFmpeg 和 Microsoft Edge 后，在项目根目录执行。基础依赖不含 NumPy，部分噪声测试会跳过。

```powershell
.\.workbench-venv\Scripts\python.exe -X utf8 -B run_tests.py
.\.workbench-venv\Scripts\python.exe -X utf8 -B scripts/asr_api_demo.py --fixtures
npm.cmd run build --prefix apps/web
npm.cmd run test:browser --prefix apps/web
```

要测试真实模型，请先按[合成语音配对实验](35-local-whisper.md#reproduce)准备 `LINGXI_SYNTHETIC_DIR`。配置好两个本机模型后，执行 `npm.cmd run test:browser:local-asr --prefix apps/web -- --sensevoice`。这会用同一条合成语音检查两份草稿、术语增强和模型状态。

更多实验可参阅[推理复用](36-asr-performance.md)、[排队与时延](37-asr-serving.md)和[噪声检测](38-noise-lab.md)。测中文字符错误率时，[FLEURS 评测脚本](../scripts/asr_fleurs_eval.py)另需 OpenCC 及 `cmn_hans_cn` 测试集的 `test.tsv` 和 `test.tar.gz`，可用 `--help` 查看参数。
