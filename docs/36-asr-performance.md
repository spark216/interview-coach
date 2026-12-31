# 同一段语音的双遍推理能复用哪些计算？

当术语提示改变时，音频保持原样，普通稿和增强稿仍需要各自独立生成。这里对同一段输入的前处理和编码做复用。两份文字继续走原来的选择器，保留相同的提示上限、数字与否定保护、人工确认和失败回退。

[本地适配器](../src/interview_data_factory/local_whisper.py) · [对照检查器](../scripts/asr_compare_runs.py) · [隔离测试](../tests/test_local_whisper.py) · [识别质量与噪声](35-local-whisper.md)

如需复测本次语音前处理优化，直接查看 [FLEURS 三组配对评测](#fleurs)。本页前半部分保留双遍解码的历史实验，两次实验的分母与优化对象不同。

## 为什么不用文件名作缓存键

即使同一份音频也可能产生不同的编码器窗口。例如语言判定和实际解码在结尾处理上的差别，可能改变最后一帧。用文件名或分段编号查缓存，可能返回错误的窗口。

- 每个识别请求新建一个作用域。只在形状、元素类型、完整字节都相同时复用同一模型的结果。每个输入最多 2 MiB，只保留两个编码窗口。其他窗口仍正常计算。
- 前处理复用限于默认参数。相同 PCM 可复用频谱，相同特征和默认语言检测参数可复用语言判定。返回独立副本，防止下游修改影响原结果。显式指定语言、参数改变、窗口不同或超限时会走对应的正常计算路径。
- 不缓存解码文本、提示或用户身份。每次退出作用域都清除对象引用，包括识别失败和异常中断。运行时只保留最近 100 个请求的汇总数字。「模型状态」分开显示执行次数、编码复用、声学特征复用和语言判定复用。库的 GPU 内存池仍可能保留已分配的空间。

实现针对 [faster-whisper 1.2.1 的转写接口](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/transcribe.py)和 [CTranslate2 的 Whisper 接口](https://opennmt.net/CTranslate2/python/ctranslate2.models.Whisper.html)。升级依赖后应重新运行配对测试。

## 本机结果

测试设备为 RTX 3060 Ti 8 GB，使用多语种 Whisper base、FP16、beam size 5 和自动语言判定。使用[合成开发组 A](35-local-whisper.md)的同一份音频与冻结词表。每轮 26 条输入，24 条为合成语音，另外 2 条为无语音对照。每种策略都跑了四组提示条件，共 104 个请求。速度表只统计开启有依据术语对照的那 26 个请求。

各策略独立起进程，预热一次再串行计时。三轮打乱种子分别为 41、97、20261209。同一轮内使用相同的输入顺序，三种策略按轮次轮换执行位置。P50、P95 分别先在每轮内计算，再取三轮中位数。总耗时为 3 × 26 个请求相加。

| 策略 | P50 | P95 | 总耗时 | RTF | 进程专用显存采样最高值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 关闭复用 | 357 ms | 585 ms | 28.253 s | 0.0353 | 391 MiB |
| 仅复用编码 | 345 ms | 555 ms | 27.337 s | 0.0342 | 423 MiB |
| 复用特征、语言判定和编码 | **325 ms** | **546 ms** | **25.707 s** | **0.0321** | 423 MiB |

**默认策略的取舍**　完整复用三轮合计少用 2.546 秒，降幅 **9.01%**。各轮降幅为 9.51%、9.35% 和 8.16%。只复用编码三轮合计减少 3.24%，其中第二轮反而慢了 3.02%。GPU 服务选择完整复用，提供关闭开关。CPU 有独立的精度和执行路径，沿用原配置。

**成本**　两种复用方案的进程专用显存采样最高值均多约 32 MiB。Windows WDDM 下在实际模型进程内按约 100 ms 间隔读取 `GPU Process Memory / Dedicated Usage`，样本数依次为 936、910、875。这个计数器包含运行库和分配池的影响，采样可能漏过瞬时峰值。[微软记录了部分系统上的计数偏差](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/gpu-process-memory-counters-report-wrong-value)。表中数值只作同机对照，不能用作部署显存上限。

**计算与质量**　单轮包含四组提示条件的 104 个请求中，实际执行编码的次数从 341 降至 197。完整复用还分别省去 72 次频谱提取和 72 次语言判定。计算减少的比例高于总耗时降幅，文字生成、语音检测和文本校验仍会执行。三轮 A 组中，每种优化分别相对原版做了 312 个配对检查，转写文字、状态和选择理由均相同，无预测失败。

**跨输入复核**　为核对 GPU 默认的完整复用策略，额外检查了 B 组的 100 个请求，以及另一套公开合成输入在原始和 4 档噪声条件下的 520 个请求。加上三轮 A 组的 312 个请求，合计 **932 个配对请求**，两侧均无预测失败，转写文字、状态和选择理由未发现差异。重复运行、改变提示或添加噪声不会增加独立说话人的数量。额外检查不计入上表的速度统计。

## 怎样独立核对

先按[合成生成器的说明](35-local-whisper.md#reproduce)完成准备、音频绑定和原始 `guarded` 运行。在同一终端，保留原来的 `$dir`、`$device` 和模型快照，执行以下命令。评测命令默认关闭复用，便于建立对照。启用 `--reuse-frontend` 时会同时启用编码复用。

```powershell
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_whisper_eval.py --prepared "$dir/prepared" --bound "$dir/bound" --output "$dir/encoder" --device $device --policy guarded --reuse-encoder
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_whisper_eval.py --prepared "$dir/prepared" --bound "$dir/bound" --output "$dir/frontend" --device $device --policy guarded --reuse-frontend
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_compare_runs.py "$dir/guarded" "$dir/encoder"
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_compare_runs.py "$dir/guarded" "$dir/frontend"
```

比较器核对配对 ID、音频与词表摘要、模型版本、解码参数及打乱顺序的种子。再逐条比较文字、状态和决策原因。输入不完整或配置不匹配会拒绝比较。发现失败或任意输出变化时输出非零退出码。`arms.grounded` 表示有依据的术语组，`total_latency_reduction` 为 1 减去优化后与优化前耗时总量的比。负数表示变慢。

若要复查质量，应再对各预测运行独立评分。配对一致只证明在这些请求上的行为相同，无法证明识别结果本身正确。生成的音频、预测、报告只保存在本机。

## 切换服务策略

在同一终端停止原有服务，再用下面的环境变量选择 `none`、`encoder` 或 `frontend`。恢复默认时移除变量。默认设置见[启动说明](quick-start.md#local-asr)。

```powershell
$env:RETEST_WHISPER_REUSE = 'none'
npm.cmd --prefix apps/web run dev:gpu-asr
# 停止服务后移除当前终端内的设置
Remove-Item Env:RETEST_WHISPER_REUSE
```

服务适合单机练习。浏览器上传、业务接口、转码、排队和冷启动都不在上述解码耗时内。需要核对排队和模型状态查询时，可以再看[本机 HTTP 对照](37-asr-serving.md)。这些实验均未测量多租户吞吐量。

<a id="fleurs"></a>

## FLEURS 普通话三组配对评测

目标是在保持单条识别结果的前提下，减少模型执行前的处理时间。使用同一台设备、同一份 Whisper base 多语种权重、相同的 FP16 和 beam 5 配置。三组都开启已有的请求内计算复用，自动判断语言，关闭术语提示。

### 先拆开两项改动

| 组别 | PCM 音量计算 | 语音活动检测 |
| --- | --- | --- |
| `reference` | Python 按采样点累加平方和 | 全段 Silero VAD |
| `vectorized` | 以数组视图读取 PCM16，用 int64 做乘法和累加 | 全段 Silero VAD |
| `prefix` | 同上 | 开头有持续语音时提前放行，其余回到全段检测 |

[音量计算](../src/interview_data_factory/asr_router.py)用 [NumPy 缓冲区视图](https://numpy.org/doc/stable/reference/generated/numpy.frombuffer.html)和[指定计算类型的内积](https://numpy.org/doc/stable/reference/generated/numpy.einsum.html)避免逐个构造 Python 整数。在平方前扩展运算类型，防止最大振幅溢出。没有 NumPy 的基础环境沿用标量路径。业务端转码后只做格式、长度和帧完整性校验，音量和文件摘要由识别服务逐段计算。

[语音预检](../src/interview_data_factory/local_whisper.py)只负责判定有无语音。时长至少 4 秒时，检查最前面 48 个 32 ms 帧。若连续 5 帧的 Silero 输出均不低于 0.85，则交给解码器。前段安静、犹豫或证据不足时仍检查整段。预检使用独立副本，并额外放入一帧隔离[当前版本的尾部写操作](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/vad.py)。这帧不参与判定。短录音和其他依赖版本使用原有全段检测。两种路径均保留原录音的停顿和尾音。

只有开头未通过预检的长录音会额外负担一次探测。持续的类语音噪声也可能引起误判。可在启动前设置 `$env:RETEST_WHISPER_AUDIO_FRONTEND = 'vectorized'` 关闭预检，或设为 `'reference'` 回到标量实现。该选项与双遍解码的 `RETEST_WHISPER_REUSE` 独立。

### 迟开口会不会被丢掉

用[公开生成器](../scripts/synthetic_context_config.py)的 24 条非静音语音，保留原采样率，在开头补零。测试时只调用两种语音检测路径，记录是否放行，未用转写结果判断有无语音。

| 处理 | 预检直接放行 | 回到整段后放行 | 与原检测不同 |
| --- | ---: | ---: | ---: |
| 开头静音 2 秒 | 0/24 | 24/24 | 0/24 |
| 开头静音 5 秒 | 0/24 | 24/24 | 0/24 |
| 开头静音 2 秒，语音幅度降低 30 dB | 0/24 | 24/24 | 0/24 |
| 开头补零，使语音在第 29 秒结束 | 0/24 | 24/24 | 0/24 |

再用数字静音、997 Hz 纯音、高斯噪声、间歇噪声和扫频声各生成 3、4、5、10、20、30 秒的样例。原检测和预检路径都拒绝了这 30 条无语音对照。这些条件仅覆盖特定合成信号。预检的 0.85 和连续 5 帧是工程参数，不代表 Silero 对真实环境的误报率。

### 固定测试集与统计单位

1. 使用 [Google FLEURS](https://huggingface.co/datasets/google/fleurs) 的 `cmn_hans_cn/test`。脚本校验 TSV 和音频包摘要、文件名及采样数。共 945 条普通话朗读、349 个不同句子、35,655 个规范化参考字符，时长 11,065.18 秒。超过 30 秒的录音沿用工作台切分逻辑。946 个片段按原顺序合回 945 条录音后评分。
2. 三组共用已加载的解码器，每组各预热一条，再从头统计全量样本。对每条录音串行运行三组。每连续六条使用所有六种执行顺序各一次，顺序由固定种子打乱。最后一组不足六条时按洗牌结果取前几种。换种子复测时不把同一录音计作新的独立样本。
3. 每条录音只累加各片段调用 `engine.transcribe` 的墙钟时间，包含 WAV 检查、语音检测和完整解码，不含解压、切段、暂存文件、模型加载、评分、网络和网页。P50 取中位数，P95 取排序后第 ⌈0.95 × 样本数⌉ 项。实时率 RTF 为累计识别秒数除以录音总秒数。
4. 在模型返回后，参考和假设均执行 NFKC、OpenCC 繁转简、大小写折叠，只保留字母和数字。不做数词展开。逐条累加字符替换、删除和插入，总和除以全部参考字符数得到 CER。静音和失败片段按空串处理，完整保留参考分母。另逐段核对原文、显示文字、状态、候选选择理由、语言、RMS 和音频摘要。
5. 参考 [Bisani 与 Ney 的 ASR Bootstrap 评测方法](https://ieeexplore.ieee.org/abstract/document/1326009)与[分组原则](https://www-i6.informatik.rwth-aachen.de/publications/download/401/Bisani-ICASSP-2004.pdf#page=1)。本实验按规范化句子分组，把同一句的不同录音放在一起。每次有放回抽取 349 个句子组，三种策略同步取样。按总数重算 CER、配对 CER 差及耗时降幅，重复 10,000 次，取 2.5% 和 97.5% 分位数。耗时降幅为 1 减去优化组与原流程总耗时之比。区间反映本次句子抽样波动，未覆盖说话人、设备和系统负载变化。

**验收条件**　每次完整运行均要求三组逐条输出一致、无失败，`prefix` 相对 `reference` 的累计耗时降幅 95% 区间下界大于零，P95 不高于原流程。任一条件不满足时，脚本先保存汇总再返回非零退出码。仅试跑时始终标记为未完成。该规则用于验证等价加速，主动改变识别结果的算法另做[质量评测](35-local-whisper.md#paired-scoring)。

### 两轮完整结果

测试环境为 Windows、Core i5-12400F、RTX 3060 Ti 8 GB，Python 3.11.15、NumPy 2.4.6、faster-whisper 1.2.1、CTranslate2 4.8.5、ONNX Runtime 1.32.0、OpenCC Python 0.1.7。解码器使用 4 个 CPU 线程，其他线程设置见复测命令。两轮各用一次相同的 945 条录音。

| 种子 | 策略 | 总耗时（秒） | P50（ms） | P95（ms） | RTF | 相对原流程的耗时降幅及 95% 区间 |
| ---: | --- | ---: | ---: | ---: | ---: | --- |
| 41 | 原流程 | 225.21 | 226.3 | 369.0 | 0.02035 | 基线 |
| 41 | 仅向量化 | 212.62 | 214.0 | 347.2 | 0.01922 | 5.59% [4.98%, 6.20%] |
| 41 | 向量化与预检 | 208.85 | 211.4 | 340.7 | 0.01887 | **7.27% [6.72%, 7.80%]** |
| 97 | 原流程 | 225.60 | 225.0 | 365.7 | 0.02039 | 基线 |
| 97 | 仅向量化 | 211.66 | 212.5 | 339.5 | 0.01913 | 6.18% [5.76%, 6.60%] |
| 97 | 向量化与预检 | 209.34 | 210.3 | 341.9 | 0.01892 | **7.21% [6.67%, 7.70%]** |

两轮三组逐条输出一致，均无空结果和失败。每组累计替换 5,023、删除 1,605、插入 366，CER 为 6,994 / 35,655 = **19.62%**。第一轮 CER 的句子分组 95% 区间为 18.13% 至 21.20%，每轮两组优化相对原流程的 CER 差均为零。

**历史复核**　在同一环境单独运行[上一版识别代码](https://github.com/spark216/interview-coach/tree/f6d2da751b5474f4f30b382015a36cabad82b4a3)，同样是 6,994 次编辑，945 条逐句编辑距离与 JiWER 4.0.0 一致。较早留存的同模型评测为 7,005 次编辑（19.65%），有 43 条规范化预测与本次旧版复测不同。跨批次的 11 次编辑差异不能归因于这次前处理改动。

两轮均通过验收。向量化贡献了大部分耗时下降。第二轮增加语音预检后，总耗时继续下降，但 P95 比仅向量化高 2.4 ms。对于以尾延迟为主的业务，应根据本机语音分布单独比较这两组。这里测到的是单机热启动后的识别调用耗时，不能外推为 GPU 内核、网络服务或整场面试的加速比。上文 9.01% 的双遍复用实验使用另一批输入，两项降幅不能相加。

### 在本机复测

从 [FLEURS 普通话目录](https://huggingface.co/datasets/google/fleurs/tree/main/data/cmn_hans_cn)取得 `test.tsv`，从[音频目录](https://huggingface.co/datasets/google/fleurs/tree/main/data/cmn_hans_cn/audio)取得 `test.tar.gz`，将原文件并排放入 `.runtime/fleurs-cmn/`。按[快速开始](quick-start.md#local-asr)准备好 Python、离线 Whisper 快照和 CUDA 环境。以下命令在同一 PowerShell 终端执行。

```powershell
$ErrorActionPreference = 'Stop'
& $env:INTERVIEW_PYTHON -m pip install opencc-python-reimplemented==0.1.7
if ($LASTEXITCODE) { throw 'OpenCC install failed' }
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$folder = (Resolve-Path .runtime/fleurs-cmn).Path
$out = Join-Path .runtime ([guid]::NewGuid().ToString('N'))
foreach ($seed in 41,97) {
    & $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_fleurs_eval.py $folder --engine whisper-cuda --model-dir $env:RETEST_WHISPER_MODEL_DIR --paired-frontend --seed $seed --output "$out/mandarin-$seed.json"
    if ($LASTEXITCODE) { throw "Paired evaluation failed at seed $seed" }
}
Write-Output $out
```

可先追加 `--limit 9` 并使用单独的输出位置检查环境。报告只含计数、摘要、运行参数和性能数据。打开「语音评测 → 导入本地报告」，选择任一完整的 `mandarin-*.json`。浏览器重新核对分母、计数、配置、比值及验收条件，不发送文件内容。报告没有逐条文本，界面无法独立重新计算 Bootstrap 或验证原始录音。
