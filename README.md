# 聆析 Lingxi · 双语语音面试工作台

[![Workbench](https://github.com/spark216/interview-coach/actions/workflows/workbench.yml/badge.svg)](https://github.com/spark216/interview-coach/actions/workflows/workbench.yml)

把一段中英文面试回答变成可以回听、修订和复盘的记录。录音留在本机，语音识别只生成草稿。追问引用已经确认的回答，识别中断时可以单独补转失败的片段。

**[98 秒产品演示](https://github.com/spark216/interview-coach/raw/refs/heads/main/docs/demo/lingxi-captioned.mp4)** · [85 秒语音推理实录](https://github.com/spark216/interview-coach/raw/refs/heads/main/docs/demo/lingxi-inference-captioned.mp4) · [快速开始](docs/quick-start.md) · [识别设计](docs/33-resume-context-asr.md) · [评测报告](docs/35-local-whisper.md) · [推理优化](docs/36-asr-performance.md) · [服务压测](docs/37-asr-serving.md) · [噪声模型](docs/38-noise-lab.md) · [工程取舍](docs/34-context-asr-portfolio.md)

两部视频均为 1080p 无声字幕版，使用合成语音和公开演示题库。

[产品演示](docs/demo/lingxi-captioned.mp4)展示桌面和手机布局。00:20 查看本机 GPU 上 Whisper base 的原始转写，00:28 按合成原文校正错词，00:53 退出并恢复模拟，01:08 逐题复盘，01:20 切换语音评测条件。操作画面经过剪辑和加速，识别性能请查实测报告。

[推理实录](docs/demo/lingxi-inference-captioned.mp4)使用此前的界面，实际运行本机 Whisper 与 ONNX Runtime。00:27 查看同一请求的复用次数，00:37 看三轮计时汇总，00:44 比较固定识别结果，00:58 在 CPU 上复测噪声分类器。

## 近期迭代

| 日期 | 改动 | 验证结果 |
| --- | --- | --- |
| 2026-12-27 | [重排练习、录音、续答和复盘流程](docs/quick-start.md#练习和复盘) | [浏览器回归](apps/web/tests/browser/navigation.cjs)覆盖 320、390、768、1024 和 1440 像素宽度，检查未保存提醒、原题重练和记录分页 |
| 2026-12-27 | [让等待超时的转写释放队列名额](docs/37-asr-serving.md#queue-expiry) | 单等待位压力测试中，过期片段进入模型 6 次 → 0 次，后续有效请求成功 0/6 → 6/6 |
| 2026-12-26 | [按语音分批复测 ONNX 噪声模型](docs/38-noise-lab.md#replay-memory) | 进程峰值内存中位数从 237.9 降至 80.8 MiB，2,064 对模型分数逐项相同 |
| 2026-12-24 | [为 Whisper 配置 CPU 线程数](docs/37-asr-serving.md#cpu-threads) | 4 线程调至 6 线程后，38 次转写总耗时减少 6.84% |
| 2026-12-23 | [在双遍解码间复用声学计算](docs/36-asr-performance.md) | GPU 上 78 次请求总耗时减少 9.01%，采样显存峰值增加约 32 MiB |

## 一个问题贯穿整个项目

如果面试者说的是一个人名，而简历里有读音相近的缩写，识别器该选哪个？

1. **先拿到普通草稿。** FastAPI 校验音频并用 FFmpeg 转成 16 kHz 单声道 PCM。可选语音检测只判断整段是否包含语音，避免直接裁掉短答。
2. **再对照术语。** 用户启用增强后，系统从项目描述和当前题目匹配双语别名。相关词需用户确认，解码服务只接收有界词表。faster-whisper 在同一片段上执行第二次解码。
3. **检查两份结果的差异。** 数字、否定表达有变化，或某个英文单词孤立地变成了技术名词时，系统保留普通草稿，提示使用者核对。选择器只选已有结果。
4. **确认后再追问。** 用户回听并修订，模拟面试从确认稿中定位证据。引用无法验证或服务超时，回到规则追问。

### 本机实测

在 RTX 3060 Ti 上使用本地 Whisper base、FP16、beam size 5。词表增强是一项可选功能。下表比较普通解码与开启双遍校验后的结果。

| 合成语音组 | 术语命中 | 混合词元错误率 TER | 未说术语误插入 |
| --- | ---: | ---: | ---: |
| A · 24 条语音和 2 条无语音对照 | 28/62 → **34/62** | 26.19% → **23.40%** | 0/390 → 0/390 |
| B · 另两种声音，48 条语音和 2 条对照 | 17/41 → **24/41** | 19.06% → **17.50%** | 0/309 → 0/309 |

A 组参与了规则调试。直接采用提示词结果可命中 46/62，也出现了 2 次未说术语误插入。双遍校验保留了更多普通草稿，代价是术语命中减少、计算量增加。B 组在规则修改后另行生成。参考文本来自合成脚本，不能由此推断真人面试准确率。详细分母、速度和限制见[本机对照实验](docs/35-local-whisper.md)。

### 同一段音频，两次解码

两遍使用不同的提示，部分声学计算可以共享。在同一请求内复用完全相同的声学输入，完成后释放引用。A 组开启术语对照时，三轮 78 个请求的合计处理耗时从 28.253 秒降到 25.707 秒，**减少 9.01%**，进程专用显存的采样最高值增加约 32 MiB。合并 A 组、B 组和原声及四档噪声下的公开合成输入，逐条核对 **932 个配对请求**，文字、状态和选择理由全部一致。[查看实验条件、反例和复现命令](docs/36-asr-performance.md)。

### 转写期间还能查看模型状态吗

将 HTTP 状态检查和单模型推理解耦。模型一次处理一条语音，最多再等 3 条。CPU 和 GPU 分别进行 6 轮本机对照，每轮试 1、2、4 个并发请求。1 秒内成功的状态查询由 12/36 增至 **36/36**，84 个配对转写未发现输出差异。CPU 同时收到两条语音时，音频往返 P95 反而有所上升。[查看模型加载、排队和端口响应时间](docs/37-asr-serving.md)。

## 复查一组公开实验

启动后打开「[语音评测](http://127.0.0.1:5173/benchmarks)」。选择原始音频或 20、10、0、−5 dB，比较普通解码、直接提示和双遍校验的错误率、术语命中与 P95。展示的数据来自一组单独生成的公开例句。

例如，0 dB 时直接提示和双遍校验都有 131 次编辑，但术语命中分别为 14/18 和 5/18。单个错误率无法说明哪些词被改对了。再用[同一套脚本](docs/35-local-whisper.md#reproduce)生成新的合成语音，导入本地评分报告检查结果。导入只在浏览器内处理。

### 从 PyTorch 训练到 ONNX 部署

另一个问题是模型能否发现突然出现的噪声。在 4,608 个合成训练窗口上训练 30,721 参数的一维卷积网络，把四分之一的训练噪声换成间歇干扰。换一套中文语音复核时，主种子 INT8 模型在突发声上的漏检从 **59/72 降到 4/72**，却漏掉了 72/72 个高强度扫频窗口。模型仅用于实验，录音不会因此被丢弃。

[打开本机噪声检测实验](http://127.0.0.1:5173/benchmarks/noise)可比较音量规则和两版模型。网页内置固定结果，按[训练与复测说明](docs/38-noise-lab.md)生成本机模型后可执行 CPU 推理。增强模型从 FP32 导出到 INT8 后文件缩小 **67.34%**。报告分开统计了单次模型执行和包含声学特征提取的耗时。

## 快速体验

准备 Windows、Python 3.11/3.12、Node.js 22 和支持 Opus 的 FFmpeg。先用合成模式体验题库、录音、修订、证据追问和复盘，不需要显卡、模型文件或 API 密钥。

```powershell
python -m venv .workbench-venv
$env:INTERVIEW_PYTHON = (Resolve-Path .workbench-venv/Scripts/python.exe).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.lock.txt
npm.cmd --prefix apps/web ci
npm.cmd --prefix apps/web run dev:agent-fixture
```

打开 [127.0.0.1:5173](http://127.0.0.1:5173)，在「练习台」直接开始三题模拟，或按 Ctrl + K 搜题。单题和模拟回答都能在「练习记录」回听、复习和重练。合成模式返回固定草稿，可预览术语。需要识别自己的录音时，按[本机语音配置](docs/quick-start.md#local-asr)准备模型。

| 入口 | 用途 |
| --- | --- |
| `npm.cmd --prefix apps/web run dev:agent-fixture` | 合成题目、固定草稿、模拟证据追问和测试音 |
| `npm.cmd --prefix apps/web run dev:local-asr` | 本机 CPU INT8，支持简历术语对照 |
| `npm.cmd --prefix apps/web run dev:gpu-asr` | 本机 NVIDIA CUDA FP16，支持简历术语对照 |
| `npm.cmd --prefix apps/web run dev` | 接入已授权的回环 ASR 服务，或使用文字练习 |

## 系统与代码

```mermaid
flowchart LR
    A[React · MediaRecorder] --> B[同源代理]
    B --> C[FastAPI]
    C --> D[FFmpeg · 分段]
    D --> E[本地 Whisper · VAD]
    E --> F[术语对照与候选选择]
    F --> G[人工修订与确认]
    G --> H[SQLite · 作答与会话]
    H --> I[证据追问和逐题复盘]
    A --> J[IndexedDB · 待补传录音]
    J --> C
```

| 模块 | 工程实现 |
| --- | --- |
| [录音和恢复](apps/web/src/components/AsrDraftPanel.tsx) | 最长 120 秒，按停顿分为最多 30 秒的片段。重录丢弃过期请求，失败可补转。 |
| [状态一致性](services/api/repository.py) | 先保存确认稿，再按作答 ID 关联原音。SQLite 事务和版本校验防止重复推进，浏览器暂存待传副本七天。 |
| [上下文编译](src/interview_data_factory/asr_context.py) | 按显式确认、当前题目、项目描述排序。分开校验原文证据、请求内容和有效解码输入，支持缓存到期后的补转。 |
| [本地识别](src/interview_data_factory/local_whisper.py) | CTranslate2 推理，校验离线快照和提示词预算。双遍识别可在单请求内复用完全相同的声学特征、语言判定和编码结果。增强失败时保留普通稿。 |
| [服务观测](src/interview_data_factory/asr_service.py) | 模型状态页展示设备、精度、队列占用、最近 100 个片段的排队与转写时间、失败数和增强回退数。计时窗口无音频、文字和请求标识。 |
| [追问和回退](services/api/follow_up_v2.py) | 对照确认稿检查原文引用，处理证据不足、错引、超时。真实语言模型和语音合成服务需另行配置。 |
| [配对评测](scripts/asr_whisper_eval.py) | 推理和评分分开。检查模型、录音、策略及配置一致性，保留失败样本，拒绝缺失对照。 |

历史双模型识别、LoRA 对照、追问盲评及适用范围见[演示与实验记录](docs/31-portfolio-brief.md)。这些实验与上表的本机 Whisper 使用不同的数据和模型。

## 验证与隐私

```powershell
& $env:INTERVIEW_PYTHON -X utf8 -B run_tests.py
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_api_demo.py --fixtures
npm.cmd --prefix apps/web run build
npm.cmd --prefix apps/web run test:browser
```

公开副本的基础测试包括 212 项 Python 回归与 5 项合成 HTTP 检查。安装 NumPy 和 ONNX Runtime 后再覆盖 6 项数值检查。Edge 测试覆盖 21 个原有场景以及噪声实验页的固定结果、条件切换和窄屏展示。另有可选的实际 CPU / GPU [浏览器集成测试](apps/web/tests/browser/local-asr.cjs)，使用合成麦克风输入。运行条件见[快速开始](docs/quick-start.md)。

仓库提供示例题目、通用演示词表和合成测试生成器。原始录音、采集资料、训练与测试语料、人工标注、逐条预测、模型、个人简历和密钥均留在本地。请仅在回环地址使用开发服务。不要公开运行目录、浏览器存储或包含个人资料的截图。
