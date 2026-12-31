# 从简历证据到语音草稿

目标是识别面试回答中的中英文技术名词，同时降低简历内容被误写进回答的风险。工作台可只用本地词表运行。开启简历术语后，普通稿和带词表的候选来自同一段音频，用户决定最终确认稿。

[快速开始](quick-start.md) · [工程取舍](34-context-asr-portfolio.md) · [实测与复现步骤](35-local-whisper.md)

## 1. 术语从哪里来

[规划器](../src/interview_data_factory/asr_context.py)从项目描述、当前题目和确认词中找出有原文依据的术语。公开模式使用[通用示例词表](../src/interview_data_factory/demo_catalog.json)，包含 52 个技术概念。应用支持独立的本机词表。演示模式始终选择示例词表。

- 使用 NFKC 归一化和英文边界检查，保留原文证据。较长的中文别名优先，避免“量化低秩适配”同时激活独立的 LoRA 条目。英文普通名词 rag 不会直接触发大写 RAG。
- 按明确确认词、题目、项目描述排序。先为每个概念保留一个名称，随后轮流加入别名。相关词需要勾选后才进入提示。
- 默认限制为 32 个词、384 个字符和 192 个 UTF-8 字节，分隔符计入预算。Whisper 适配器还会用实际 tokenizer 检查 192 个提示 token 的上限。
- 可选术语模型的候选必须提供来源和原文片段。无法核对的候选会被拒绝或转为待确认建议。演示启动器关闭该服务。个人模式显式配置回环术语服务后，客户端会先处理邮箱、电话和网址，仍应由用户自行移除姓名或项目机密。

## 2. 请求边界和生命周期

```mermaid
sequenceDiagram
    participant UI as 浏览器
    participant API as FastAPI
    participant ASR as 回环 ASR
    UI->>API: POST /api/asr/context · 项目描述和题目
    API-->>UI: 预览、context_id、有效期
    UI->>API: POST /api/asr/draft · 录音和 context_id
    API->>ASR: GET /health
    ASR-->>API: 支持的上下文版本
    API->>ASR: WAV 和有界术语头
    ASR->>ASR: 普通解码、提示解码、候选校验
    ASR-->>API: 草稿、判定原因、请求摘要
    API-->>UI: 可回听和编辑的草稿
```

浏览器内的项目描述随刷新清除。FastAPI 的内存缓存只保留解码所需字段，容量 128 条、有效期两小时。音频经业务端统一转码，识别服务只接收有界的 `X-ASR-Context` 头和 WAV 请求体。回环服务不开放按路径转写接口。请求临时目录在响应前清理。

[传输协议](../src/interview_data_factory/asr_context_transport.py)限制字段和字符范围，拒绝重复键、非规范编码、路径及不一致的提示。Base64 是编码，运行服务时应保持回环地址。

| 标识 | 用途 |
| --- | --- |
| `profile_hash` | 记录证据、候选来源和规划设置 |
| `context_wire_hash` | 确认本次发送的完整上下文和语言策略 |
| `context_effective_hash` | 判断缓存续期前后的实际解码输入是否相同 |

长答超过 30 秒时按片段处理。服务重启后，用户可以重新预览相同术语获取新 ID。若有效词表或语言策略改变，[补转逻辑](../apps/web/src/lib/api.ts)会拒绝拼接新旧结果。已保存的确认稿和原音保留在本机。

## 3. 候选如何选择

[本机适配器](../src/interview_data_factory/local_whisper.py)校验本地模型、词表和 tokenizer。加载时关闭模型下载，默认 CPU INT8 或 CUDA FP16，beam size 为 5。每次请求独立设置语言与提示，禁用历史文本条件。通过 NumPy 读取经过校验的 PCM，语音检测和识别都使用单声道 16 kHz 输入。

[识别引擎](../src/interview_data_factory/context_decoding.py)先检查音频长度、格式和完整性。数字静音直接返回。Whisper 对长录音先[检查开头的语音活动](36-asr-performance.md#fleurs)，证据不足时用原来的整段 Silero VAD 判定。解码器接收完整录音，保留原始停顿。无词表时仅执行普通解码。可用词表存在时才用 `initial_prompt` 再识别一次。

[候选选择器](../src/interview_data_factory/context_guard.py)使用词元序列对齐。执行顺序包括以下检查。

1. 数字或否定表达改变时保留普通稿。v3 在忽略标点之前检查正负号、科学计数法、型号中的数字及常见时间、容量和频率单位。空结果和词元等价时也保留普通稿。
2. 新增超过 4 个词元、改动比例超过 35%、存在删除或改动位于完整术语之外时保留普通稿。
3. 单独插入术语时保留普通稿。如果仅把一个英文单词替换为单个技术词，且没有其他匹配词提供上下文，也保留普通稿并提示回听。
4. 通过检查后选用完整候选。模型不直接修改确认稿，候选选择器不拼写新句子。

这些规则无法判断声学真值。短答可能被语音检测漏掉，普通稿本身也可能包含错误。增强解码报错时回退到已成功的普通稿，普通解码失败则提示补转。失败、拒识和保留普通稿是不同状态。

### 数字保护的最小对照测试

当一个句子里有合理的术语修复，另一个数字的变化容易被忽略。比如候选同时改正了技术名词，又把 `FP16` 写成 `FP32`。旧规则要求数字的两侧都没有拉丁字母，因而漏掉了一部分型号。另一个问题是去标点后，`−5` 和 `+5` 的词元相同。

[测试代码](../tests/test_context_guard.py)组合 12 种数字变化和两种语言模板。每个普通稿对应两份候选，一份只修复术语，另一份额外改变数字、符号或单位。下表统计整份候选的选择结果。

| 校验器 | 拦下事实变化 | 放行仅修复术语的候选 |
| --- | ---: | ---: |
| [v2](https://github.com/spark216/interview-coach/blob/f6d2da751b5474f4f30b382015a36cabad82b4a3/src/interview_data_factory/context_guard.py) | 2 / 24 | 24 / 24 |
| v3 | 24 / 24 | 24 / 24 |

这些是针对已知缺陷构造的文本单元测试。它们只验证候选选择，不估计真实录音中该错误的发生率。两遍都听错、同一数字在句中换了指代、未覆盖的单位或同义单位换算仍需回听。

## 4. 本地复查

```powershell
$env:INTERVIEW_PYTHON = (Resolve-Path .workbench-venv/Scripts/python.exe).Path
$dir = Join-Path .runtime ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $dir | Out-Null
'使用 LangGraph 编排检索，通过 FAISS 查找候选。' | Set-Content (Join-Path $dir resume.txt) -Encoding utf8
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_plan.py --resume-file "$dir/resume.txt" --output "$dir/plan.json"
```

导出计划包含命中证据，应保存在本机。浏览器中的原始描述不会持久化到草稿。草稿、已确认文字和录音本身可能包含个人信息，应使用独立的浏览器和运行目录。

可注入 SeACo 和 Hugging Face Whisper 适配器进行接口实验。本轮实际跑通的本机模型为 faster-whisper，评测结果见[实验报告](35-local-whisper.md)。
