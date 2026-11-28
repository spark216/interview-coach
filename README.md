# Interview Coach · 双语语音面试工作台

面向中英文面试练习的语音 AI 应用，贯通浏览器录音、双模型语音识别、人工修订、证据追问和逐题复盘。以 React + FastAPI 构建可运行的产品，以数据治理、模型对照和失败恢复验证工程质量。

- **双语 ASR 路由**。结合 SenseVoiceSmall 与 SeACo-Paraformer，在 23 条人工校订开发片段上取得混合 TER **23.49%**，较同集历史单模型基线 **28.07%** 相对降低约 **16.3%**。
- **基于证据的追问**。定位回答原句，校验引用，并对错引、超时进行规则回退。20 组配对盲评中，有原文依据的追问从固定策略的 **15/20** 达到 **20/20**，胜 / 平 / 负为 **5 / 13 / 2**。
- **可恢复的语音交互**。支持 **120 秒**长答分段转写、单段补转、录音补传和跨刷新恢复，使用会话版本校验处理重复提交。
- **可复现的工程验证**。现有 **88 项 Python 回归测试**通过，提供合成音频接口检查、浏览器回归和一条命令启动的演示环境。

识别数字来自小规模开发集和历史缓存对照；追问盲评由一位评审完成，使用合成回答。独立测试与完整真人会话验收继续推进。

**首次体验可从合成演示模式开始。** 一台装有 Python、Node.js 和 FFmpeg 的 Windows 电脑即可运行，不需要显卡或模型权重。下文的现场演示只使用合成材料。

[安装与启动](#setup) · [使用文档](#usage) · [演示文档](#demo) · [系统与接口](#design) · [实验结果](#results) · [验证与排障](#checks)

<a id="setup"></a>

## 安装与启动

在项目根目录打开 PowerShell。准备 Python 3.11 或 3.12、Node.js 22（含 npm）和支持 Opus 的 FFmpeg。以下命令安装锁定依赖，并启动带模拟转写和模拟追问的工作台。

```powershell
python --version
node --version
ffmpeg -version
python -m venv .workbench-venv
$env:INTERVIEW_PYTHON = (Resolve-Path .workbench-venv/Scripts/python.exe).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.lock.txt
npm.cmd --prefix apps/web ci
npm.cmd --prefix apps/web run dev:agent-fixture
```

打开 [本机工作台](http://127.0.0.1:5173)。启动器同时拉起前端、API 和模拟转写服务。首页出现后，进入「准备复试」即可开始练习。也可在另一个终端运行 `Invoke-RestMethod http://127.0.0.1:8767/api/health` 检查业务进程。按 Ctrl+C 结束本次服务。重开终端后，先重新设置上面的 `INTERVIEW_PYTHON` 再启动。

| 要体验的功能 | 从项目根目录执行 | 所需条件与看到的结果 |
| --- | --- | --- |
| 练习、转写草稿、模拟证据追问 | `npm.cmd --prefix apps/web run dev:agent-fixture` | 使用合成内容、固定转写、测试音。适合完整演示。 |
| 主题练习与固定规则模拟 | `npm.cmd --prefix apps/web run dev:fixture` | 使用合成内容和固定转写，追问按规则推进。 |
| 对自己说的话进行真实识别 | `npm.cmd --prefix apps/web run dev:local-asr` | 启动本机 Whisper base INT8，需要另备模型和推理依赖。 |
| 接入已运行的识别服务 | `npm.cmd --prefix apps/web run dev` | 默认连接本机 8766。仅使用文字、自评和复盘时也可运行。 |

**本机真实转写。** 在启动器使用的 Python 中执行 `& $env:INTERVIEW_PYTHON -m pip install faster-whisper==1.2.1 ctranslate2==4.8.5`。将 `RETEST_WHISPER_MODEL_DIR` 设为本机已准备好的 CTranslate2 模型目录，并设 `$env:RETEST_CONTENT_PROFILE = 'demo'` 以继续使用合成内容，然后运行 `dev:local-asr`。模型启动时从本地读取。外部 ASR 通过 `RETEST_ASR_URL` 指向已授权服务的本机 HTTP 回环入口。

<a id="usage"></a>

## 使用文档

### 录一段回答，保存确认稿

1. 从「准备复试」选择一个演示主题，进入自测。点击录音后允许浏览器使用麦克风。说一两句话，停止并试听，确认音量和内容。
2. 点击「生成转写」。在合成演示模式会看到固定文本，在真实识别模式会看到音频的识别结果。选择使用草稿，逐句回听并编辑。也可以直接输入回答。
3. 选择自评：**0** 表示需要重练，**1** 表示方向正确但不完整，**2** 表示回答准确完整。保存后查看作答记录。分数由使用者填写。
4. 长回答最多支持 **120 秒**的分段转写。后端先统一音频格式，再将每段控制在 30 秒以内，尽量在停顿处切开。若个别段失败，可补转失败段，保留其他段及已有修订。

### 完成一次模拟并复盘

在「规则模拟」选择快速练习（3 题）或标准模拟（8 题）。每一题先保存文字和自评，再点击「进入下一题」。在最后一题选择「完成并查看复盘」，逐题查看确认稿、回放已上传的原录音，并标记待复习内容。

在标准模拟的项目介绍环节，保存回答后可选「使用模拟证据追问」。实验模式会从已确认的文字中取一个合格片段，展示引用和追问。回答过于笼统时会请求澄清，引用校验失败或服务超时时则返回固定追问。默认练习使用固定规则。

**中断与恢复。** 模拟会话先保存确认稿，再按作答 ID 上传录音。如果文字已保存但音频未传成功，回到同一浏览器、同一应用地址和会话，使用「补传录音」。浏览器暂存待补传副本七天。会话版本号防止在旧页面重复推进。转写服务出错时仍可回听原录音、手动输入并保存。

<a id="demo"></a>

## 演示文档

### 三分钟走完一次练习

启动 `dev:agent-fixture`，使用新的演示会话。现场只录下方的原创陈述，屏幕保持在合成演示界面。演示者可提前完成一场快速练习并保留复盘页，然后另开一个窗口进入新会话。

| 时间 | 操作 | 请观众看什么 |
| --- | --- | --- |
| 0:00–0:30 | 从首页进入「规则模拟」，选择快速练习。 | 用户可以选口述或文字作答，进度以当前会话为准。 |
| 0:30–1:20 | 录下「我做了一个笔记检索工具，用十条固定查询检查排序。」停止、回听、生成草稿。 | 原音可以播放。说明当前模式返回固定文本，随后将草稿改成刚才实际说的话。 |
| 1:20–2:10 | 选择自评，保存本题并进入下一题。用简短的合成文字完成余下两题。 | 保存和进入下一题是两个动作，可以看见题号变化。 |
| 2:10–3:00 | 打开「完成并查看复盘」，播放第一题的录音，对照修订后的文字和自评。 | 同一条作答挂有原音与确认稿。指出一个要重练的细节，例如下次补充排序的判断标准。 |

**加演证据追问（约 1 分钟）。** 提前将一场标准模拟推进到第 7 题。在该处保存「我负责实现了笔记检索，用固定查询验证排序。」并选「使用模拟证据追问」。让观众对照引用和原句，再播放并停止测试音。若要演示回退，在另一场同一位置提交含 `【模拟错引】` 的合成回答，观察系统改走固定追问。测试音仅用于验证播放控件。

**讲解模型效果时**，切换到下方的聚合结果表。演示页说明工作台可操作；识别误差和追问质量各自有单独的开发集或盲评记录。可当场指出一个仍需解决的问题：英语短答的错误率仍高，自动选模型也会选错。

<a id="design"></a>

## 系统与接口

```text
浏览器录音 / 手工输入（React、TypeScript）
  └─ Vite 本机代理 → FastAPI → SQLite 会话、作答记录 + 原录音文件
                      ├─ FFmpeg → 16 kHz 单声道 PCM16 → ASR → 可编辑草稿
                      └─ 已确认文字 → 引用校验 / 规则回退 → 下一题
```

| 层 | 实现位置 | 设计要点 |
| --- | --- | --- |
| 交互与恢复 | `apps/web/src/` | MediaRecorder 采音，IndexedDB 暂存待补传录音。重录后忽略旧转写请求。 |
| 业务服务 | `services/api/` | FastAPI 负责音频校验、转码和分段；SQLite WAL 保存作答、会话及其版本。 |
| 数据与识别 | `src/interview_data_factory/` | 按录制家族划分数据，导出字幕候选与人工标注，支持模型路由及统一计分。 |
| 实验与回归 | `scripts/`、`tests/`、`apps/web/tests/browser/` | 比较路由、微调及拒识策略；以合成输入检查录音、修订、补传和追问回退。 |

**接口顺序。** 浏览器通过同源 `/api` 代理访问服务。代理注入本机令牌；除健康检查外，业务 API 校验 `X-Interview-Token`。关键操作如下。

| 接口 | 输入或输出 |
| --- | --- |
| `GET /api/health`、`GET /api/models/status` | 分别检查业务进程与模型适配器状态。 |
| `POST /api/asr/draft` | 使用 multipart 字段 `file` 提交音频，获取草稿；生成草稿本身不会创建作答。 |
| `POST /api/practice/attempts` | 提交主题、题目 ID、确认稿和自评，得到作答 ID。 |
| `POST /api/attempts/{attempt_id}/audio` | 按作答 ID 关联录音；同路径 GET 用于回放。 |
| `POST /api/sessions` | 以 `quick` 或 `standard` 创建会话。保存回答和推进分别调用该会话下的 `/answers` 和 `/advance`，携带预期版本。 |
| `GET /api/sessions/{session_id}/report` | 读取逐题证据和自评分布。 |

前端、业务 API、转写 fixture、本机 Whisper 的默认端口分别为 **5173、8767、8768、8769**。演示状态按模式保存在 `.runtime/retest_fixture` 或 `.runtime/retest_agent_fixture`。公开展示使用合成演示模式与聚合指标，源视频、字幕、逐条预测、词表和带个人回答的运行目录均留在本地。

<a id="results"></a>

## 数据与实验结果

数据来源为**会议、面试视频，去重后 24 段，合计约 7.94 小时**。按 22 个录制家族分组，训练、开发、独立测试各留 16、4、4 段视频；同一次录制的多个版本放在同一组。从字幕整理出 6,499 条候选片段。另从开发视频抽样并人工校订，取其中 23 条用于模型对照。完整视频时长与实际参与某一项评测的音频时长分别统计。

| 工程决策 | 对照条件 | 观察结果与取舍 |
| --- | --- | --- |
| 是否采用 LoRA | 同一批 864 条字幕开发样本，SeACo-Paraformer 基线与 5 轮 LoRA | 混合 TER 从 23.573% 变为 23.589%，术语召回均为 7/72；保留基线，继续检查语言与分段错误。 |
| 是否按语言选模型 | 同一批 23 条人工校订开发片段，对照重算的历史基线；推理时使用识别器的语言线索 | Paraformer 基线 TER 为 28.07%，自动路由为 **23.49%**。英文证据充分时选 SenseVoiceSmall，中文及混说走带热词的 Paraformer。借助已有语言标签回放为 22.25%，用于衡量选路误差。 |
| 静音和背景噪声如何处理 | 在量化 Turbo 上对照语音活动检测（VAD）开关 | 纯静音和纯噪声两条对照的非空输出从 2/2 降至 0/2；真人英文开发切片的编辑数从 39/79 增至 40/79。短答漏字仍需验证。 |
| 追问能否引用回答 | 一位评审对 20 组合成回答的两种追问做配对盲评 | 相对固定追问，改进策略 5 胜、13 平、2 负；有回答依据的题面为 20/20 对 15/20。两次落败均因回答已有足够证据却仍要求澄清。 |

**指标读法。** TER 将汉字和英文单词作为计数单位，用替换、删除和插入的总数除以参考词元数；CER 按字符计，WER 按词计，均为越低越好。字幕开发集与人工校订开发集的参考质量不同，比较模型时需固定样本、分段和归一化规则。

另一次鲁棒性实验覆盖 23 条人工开发片段、96 条合成语音变体和 2 条无语音对照，六组实现共留下 **1,376 条预测**。合成材料覆盖干净、加噪、变速及电话编码，四段独立测试视频仍待冻结方案后的最终验收。GPU 候选通过的是服务器回环接口检查；物理麦克风和完整真人会话仍有待验收。

### 用一条合成记录复算错误率

下面的例子演示如何独立核算指标。参考稿与预测都由命令显式给出，运行时只需要 Python。四个英文词中替换了一个，预期混合 TER 为 0.25。每次使用新目录，方便比较多次结果。

```powershell
$evalDir = Join-Path '.runtime' ('metric-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $evalDir | Out-Null
'{"segment_id":"demo-1","video_id":"synthetic","split":"dev","start_ms":0,"end_ms":1000,"reference_text":"we save each draft","reference_quality":"synthetic","language_guess":"en"}' | Set-Content -Encoding ascii (Join-Path $evalDir 'reference.jsonl')
'{"segment_id":"demo-1","model_id":"example","model_revision":"v1","text":"we save each file"}' | Set-Content -Encoding ascii (Join-Path $evalDir 'prediction.jsonl')
& $env:INTERVIEW_PYTHON -X utf8 data_factory.py --root $evalDir evaluate --manifest reference.jsonl --predictions prediction.jsonl --output result
(Get-Content -Raw (Join-Path $evalDir 'result/metrics.json') | ConvertFrom-Json).metrics.mixed_token_error_rate
```

要查看错在哪个词，打开本次结果目录里的 `error_analysis.md`；要对齐其他模型的输出，保持参考清单与 `segment_id` 一致。实验代码中，`training-data` 负责准备训练与开发切片，`evaluate` 读取固定清单计分。上述合成算例可以在没有原始视频的情况下复现。

<a id="checks"></a>

## 验证与排障

从安装依赖时使用的同一 PowerShell 运行：

```powershell
& $env:INTERVIEW_PYTHON -X utf8 -B run_tests.py
npm.cmd --prefix apps/web run build
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_api_demo.py --fixtures
```

Windows 安装 Microsoft Edge 后，可运行 `npm.cmd --prefix apps/web run test:browser`。浏览器测试使用合成音频与独立数据目录，覆盖长答草稿、上传恢复、证据追问和播放控制。

| 现象 | 检查与处理 |
| --- | --- |
| 页面可打开，服务请求却失败 | 检查 8767 的健康接口以及启动终端。通过 5173 的页面进入，由代理发送令牌。 |
| 端口已占用 | 关闭本次启动的旧实例，或在启动前设置 `PORT`、`RETEST_API_PORT`、`RETEST_FIXTURE_PORT` 中对应的一项。 |
| 录音按钮不可用或回听无声 | 使用本机回环地址，检查浏览器的麦克风权限和所选输入设备。现场也可手工输入继续演示。 |
| 转写总是同一句 | 检查启动模式。fixture 使用固定返回；需要听写实际内容时，选择已配置模型的真实转写模式。 |
| 转码失败或等待超时 | 运行 `ffmpeg -version`；也可将 `FFMPEG` 设为可执行文件的绝对路径。检查 ASR 状态，先用一小段音频重试。 |
| 刷新后文字已保存、录音还未关联 | 回到原浏览器中的该场模拟，点击「补传录音」。可在逐题复盘中回放，确认关联成功。 |


Linux GPU 部署时，将 `INTERVIEW_ASR_PROJECT_ROOT` 与 `INTERVIEW_ASR_ENV_ROOT` 分别设为授权项目目录和 Python 环境目录。模型适配器启动时校验这两个路径。
