# 本机 Whisper 的配对实验

**结论**　把简历术语直接传给识别器，能找回较多技术词，也可能让普通英文词变成相似的技术缩写。双遍校验在本次开发样本中挡住了两次此类误插入，同时放弃了一些正确修复。增强默认由用户开启，候选需要回听和确认。

[本机启动](quick-start.md#local-asr) · [候选选择](../src/interview_data_factory/context_guard.py) · [推理入口](../scripts/asr_whisper_eval.py) · [评分实现](../scripts/asr_context_eval.py) · [在公开样例上复现流程](#reproduce) · [FLEURS 普通话实测](36-asr-performance.md#fleurs)

## 实验设计

- **A 组**有 6 个主题、24 条 Windows SAPI 合成语音、静音和噪声对照各 1 条，共 266.69 秒。使用 Zira 和 Huihui。混读样本由不同语言的合成片段组成。A 组参与了选择规则的调试。
- **B 组**在确定第二版规则后另行生成。换用 David 和 Kangkang，覆盖 8 个主题、48 条语音及 2 条无语音对照，共 217.74 秒。题材与 A 组有重合，只用于观察声音和句式变化的影响。
- **推理配置**使用 [Whisper base 多语种快照](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66)、faster-whisper 1.2.1、CTranslate2 4.8.5、ONNX Runtime 1.32.0。自动语言识别，温度为 0，每段独立解码。全段语音检测保留停顿，最短语音设置为 100 ms。
- **对照**固定输入音频与模型。普通解码不加提示。直接提示只运行带提示的解码。双遍校验先拿到普通稿，再用相同音频生成候选，从两者中选择一份。A 组还检查了提示过度扩展和无关词两种对照。无关词有数量与长度限制，未严格匹配发音和分词长度。
- **隔离**先用简历、问题和确认词编译请求。推理进程读取请求、协议和绑定的音频，不读取参考答案。评分在推理结束后进行。验收检查输入摘要、重复项、缺少配对、模型与解码配置变化。失败预测计入分母。没有使用真人独立测试集。

## 质量和代价

下表使用 RTX 3060 Ti、FP16、beam size 5。术语列按出现次数统计，误插入列的分母为参考中没有出现的“受跟踪术语与样本”组合数。例如，同一个未说术语在一条预测中重复出现，只计一次误插入。

| 组别和决策 | 术语命中 | 编辑数 / 混合词元数 | TER | 未说术语误插入 |
| --- | ---: | ---: | ---: | ---: |
| A 普通解码 | 28/62 | 160/611 | 26.19% | 0/390 |
| A 直接提示 | **46/62** | 96/611 | **15.71%** | 2/390 |
| A 双遍校验 v1 | 34/62 | 145/611 | 23.73% | 2/390 |
| A 双遍校验 v2 | 34/62 | 143/611 | 23.40% | 0/390 |
| A 过度扩展，v2 | 33/62 | 147/611 | 24.06% | 0/390 |
| A 无关词，v2 | 28/62 | 160/611 | 26.19% | 0/390 |
| B 普通解码 | 17/41 | 110/577 | 19.06% | 0/309 |
| B 直接提示 | **34/41** | 43/577 | **7.45%** | 0/309 |
| B 双遍校验 v2 | 24/41 | 101/577 | 17.50% | 0/309 |

v2 增加了对纯插入、缺少其他术语支持的单个英文单词替换和繁体否定表达的检查。规则只能识别文本差异。B 组直接提示的 TER 更低、命中更多，且同样没有观察到误插入。要决定默认策略，还需要包含人名、普通词和近音负例的自然语音。

**归一化与不确定性**　混合词元使用 NFKC 和大小写归一化，按汉字和 ASCII 单词切分，去除标点，不转换繁简。TER 为编辑距离之和除以参考词元总数。A 组普通稿到 v2 的纯英文 WER 从 19/236 降到 8/236，纯中文 CER 均为 85/235。两组无语音对照都未产生非空文本。按主题成组重采样 2,000 次，v2 相对普通稿的 TER 差值探索性 95% 区间分别为 A 组 −5.38 到 −0.48 个百分点、B 组 −3.14 到 −0.35 个百分点。这里的主题数量少，模板共享声音，参考文本为合成输入，不能据此推断真人面试准确率或承诺零误插入。

## 速度与精度

在 A 组相同 26 条输入上比较有依据的提示和双遍校验 v2。每次加载后预热一次，随机打乱各对照请求，串行计时。每轮先统计片段 P50、P95 和实时率 RTF，再对三轮分别取中位数。三轮顺序种子为 20261209、41 和 97。每个设备三轮的命中数、编辑数和误插入数均一致。

| 设备与配置 | P50 | P95 | RTF | 术语命中 | TER |
| --- | ---: | ---: | ---: | ---: | ---: |
| i5-12400F，4 线程，INT8，beam 5 | 2.357 s | 2.784 s | 0.2116 | 34/62 | 22.91% |
| RTX 3060 Ti 8 GB，FP16，beam 5 | 0.381 s | 0.599 s | 0.0367 | 34/62 | 23.40% |

RTF 为计时总秒数除以音频总秒数。计时包含 WAV 检查、语音检测、解码和选择，不含模型加载、预热、浏览器上传、FFmpeg 和 HTTP 往返。设备和精度同时改变，不能单独归因于硬件。CPU 三轮 P95 为 2.625 至 3.331 秒，GPU 为 0.582 至 0.629 秒。

两个单轮候选值得保留作对照。GPU FP16 改用 beam 1 后，P50 为 0.271 秒，A 组命中 37/62、编辑 144 次，B 组编辑数从 101 增到 105。GPU INT8/FP16 混合精度的 beam 5 命中 33/62、编辑 135 次，P50 为 0.445 秒。工作台保留 FP16 和 beam 5，后续应在给定时延预算下重新选型。

<a id="reproduce"></a>

## 用公开样例复现流程

先按[快速开始](quick-start.md#local-asr)安装本地推理依赖，并在当前 PowerShell 终端设置 `INTERVIEW_PYTHON` 和 `RETEST_WHISPER_MODEL_DIR`。关闭正在运行的开发服务，确保 Windows 安装了 Zira 和 Huihui 语音。没有 GPU 时将 `$device` 改为 `'cpu'`。

以下命令生成一组全新的 26 条合成样例，执行 104 个请求。它用于验证从命题到配对打分的流程。A、B 原始输入与逐条预测均不随仓库分发，公开样例的得分会不同。

```powershell
$ErrorActionPreference='Stop'
$dir = Join-Path .runtime ([guid]::NewGuid().ToString('N'))
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/synthetic_context_config.py --output "$dir/config.json"
if ($LASTEXITCODE) { throw 'Config failed' }
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_eval.py prepare --config "$dir/config.json" --output "$dir/prepared"
if ($LASTEXITCODE) { throw 'Prepare failed' }
.\scripts\make_asr_stress_speech.ps1 -OutputDir "$dir/source" -Config "$dir/prepared/tts_config.json"
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_audio.py --source-dir "$dir/source" --prepared-dir "$dir/prepared" --output "$dir/bound"
if ($LASTEXITCODE) { throw 'Audio binding failed' }
$device = 'cuda'
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_whisper_eval.py --prepared "$dir/prepared" --bound "$dir/bound" --output "$dir/guarded" --device $device --policy guarded
if ($LASTEXITCODE) { throw 'Inference failed' }
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_eval.py score --prepared "$dir/prepared" --audio-manifest "$dir/bound/audio_manifest.jsonl" --predictions "$dir/guarded/predictions.jsonl" --output "$dir/guarded/report.json"
if ($LASTEXITCODE) { throw 'Scoring failed' }
$report = Get-Content "$dir/guarded/report.json" -Raw -Encoding utf8 | ConvertFrom-Json
$report.results | ForEach-Object { $arm = $_.arm; $_.overall | Select-Object @{n='arm';e={$arm}}, mixed_token_error_rate, term_occurrence_recall, unspoken_term_case_insertions, failed_predictions } | Format-Table
Write-Output $dir
```

本机在公开副本上得到 96 条非空结果和 8 条无语音结果，四种配置均为 34/330 次混合编辑、8/18 次术语命中、0/86 次误插入。简单例句上 v2 保留了所有普通稿。短词 Git 的无关词对照因提示长度限制得到空词表，实际只做普通解码。

比较直接提示时，复用同一份 `prepared` 和 `bound`，将推理参数改为 `--policy direct`，输出到新的 `"$dir/direct"`，评分时同时更换预测和报告路径。每次运行都使用新目录以免覆盖已冻结的输入。

### 浏览器接入实际推理服务

在上述终端中运行以下命令。测试通过 Edge 的模拟麦克风输入一条经过校验的合成语音，启动实际服务并检查双遍解码、人工稿保留、计时和窄屏布局。无需读取物理麦克风。CPU 与 GPU 可各自单独运行。

```powershell
$env:LINGXI_SYNTHETIC_DIR = (Resolve-Path "$dir/bound").Path
npm.cmd --prefix apps/web run test:browser:local-asr
npm.cmd --prefix apps/web run test:browser:local-asr -- --cuda
```

开发服务的「模型状态」展示最近 100 个请求的滚动时延和失败数。页面统计的是服务端处理时间，和上面的离线配对计时有不同边界。

## 公开例句上的噪声对照

工作台左侧的「语音评测」可切换下表五档条件，并按策略查看混合错误率、术语命中和单段 P95。这里是公开生成器的实测结果，和前面的 A、B 组分开统计。每格分别列出混合 TER 和术语命中次数。每档使用相同 24 条合成语音和 2 条无语音对照，参考词元 330 个，术语出现 18 次。

| 条件 | 普通稿 | 直接提示 | 双遍校验 v2 |
| --- | ---: | ---: | ---: |
| 原始 | 10.30% · 8 | 11.52% · 12 | 10.30% · 8 |
| 20 dB | 10.61% · 9 | 9.70% · 12 | 10.61% · 9 |
| 10 dB | 12.12% · 8 | 11.21% · 16 | 12.12% · 8 |
| 0 dB | 41.52% · 2 | 39.70% · 14 | 39.70% · 5 |
| −5 dB | 66.97% · 0 | 59.09% · 9 | 66.36% · 1 |

在 0 dB 上，后两种策略的编辑数相同，术语命中却相差 9 次。只看总错误率会遗漏这种差异。五档条件的每项策略均为 0/86 次未说术语误插入，24 条语音均未被判成静音。样例较简单，尤其缺少近音人名。直接提示在这一组中表现较强，A 组的误插入仍然说明需要保留风险提示。

**同一段噪声的对照**　在 0 dB 组额外关闭整段语音检测。双遍识别在 5 秒纯噪声对照上产生 112 个词元，启用检测后这条返回空。24 条语音的转写与状态一致。计算包括无语音对照产生的插入时，总编辑数从 243 降至 131。只有这一条纯噪声负例，不能用它估计线上误报率。

**加噪方法**　逐条按整段 PCM 功率计算，包括停顿。同一句的各个档位使用相同的正态白噪声序列，只调整幅度。为防峰值削波，必要时同时缩小语音和噪声。写回 PCM16 后按残差重测，误差超过 0.1 dB 会停止。无语音对照不参与混音，跨档位摘要保持一致。白噪声没有模拟多人抢话、混响或设备失真。

### 本机复查

先完成上方公开样例的推理与评分。在同一 PowerShell 终端执行下列命令，可检查 0 dB 的双遍校验。其他档位可把 `$snr` 改成 20、10 或 −5 的整数。每次给新的 `$target`，避免覆盖。

```powershell
$snr = 0
$target = Join-Path $dir ("snr-" + $snr)
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_audio.py --source-dir "$dir/source" --prepared-dir "$dir/prepared" --output "$target/bound" --snr-db $snr
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_whisper_eval.py --prepared "$dir/prepared" --bound "$target/bound" --output "$target/guarded" --device $device --policy guarded
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_eval.py score --prepared "$dir/prepared" --audio-manifest "$target/bound/audio_manifest.jsonl" --predictions "$target/guarded/predictions.jsonl" --output "$target/guarded/report.json"
```

若要比较直接提示，保留 `bound`，推理改用 `--policy direct` 并换一个输出目录供推理与评分使用。若要检查无语音误报，使用 `--policy guarded --no-speech-gate`。实际数值可能随系统语音版本与设备变化。

打开「语音评测」选择「导入本地报告」，读取 `"$target/guarded/report.json"`。支持单模型合成评测和 FLEURS 完整配对报告，大小不超过 2 MiB。页面检查配对分母、模型版本、计数和必要字段，只渲染固定标签及汇总数字，不发送导入请求，不显示源文件名。切走或刷新页面可恢复公开样例。相关词表的具体策略由同次实验的 `run.json` 记录。请将评测文件留在本机。

<a id="paired-scoring"></a>

## 怎样判断术语增强有没有帮助

先固定普通解码和术语增强两组，用同一条音频、同一模型版本、相同解码参数和语音检测设置。推理阶段没有参考答案。推理与评分都要求 `audio_manifest.jsonl` 及同目录下的 `audio_audit.json`，核对绑定的实验协议。评分时再检查音频摘要、术语组、配对数及模型版本。缺行、重复行或混用配置会停止评分。保留失败和空预测，避免只统计容易识别的录音。

| 指标 | 计数口径 |
| --- | --- |
| 中英混合 TER | 逐句将汉字按字、ASCII 英文和数字按词元对齐。分别累计替换、删除、插入，三项之和除以总参考词元数。纯英文另报 WER，纯中文另报 CER。 |
| 术语精确率、召回率、F1 | 每条语音按最长不重叠别名计数。每个受跟踪术语的命中数取参考和预测次数的较小值。命中总数分别除以预测、参考总数，F1 为两倍命中数除以预测与参考总数之和。分母为零时留空。 |
| 未说术语误插入 | 只统计参考里没有该术语的「术语和录音」组合。一条录音内多次错误重复同一术语，仅在此项计一次，精确率中则全部扣除。 |
| 负例和失败 | 分别列出语音判为静音、纯噪声或静音产生文本、推理失败。无语音样本产生的文字计入总插入数。 |

编辑计数参考 [NIST OpenASR 的 WER 定义](https://www.nist.gov/system/files/documents/2021/08/03/OpenASR20_EvalPlan_v1_5.pdf#page=3)。项目使用单位代价的最小编辑距离。代价相同时依次优先对角线、删除、插入，其他实现的错误类型划分可能不同。可在同一组规范化词元和字符上用 [JiWER](https://pypi.org/project/jiwer/4.0.0/) 逐句交叉检查总距离，出现差异立即停止。

完成[合成推理](#reproduce)后在同一终端运行。下面的命令仅重算分数，不需要重新加载模型。

```powershell
& $env:INTERVIEW_PYTHON -m pip install jiwer==4.0.0
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_context_eval.py score --prepared "$dir/prepared" --audio-manifest "$dir/bound/audio_manifest.jsonl" --predictions "$dir/guarded/predictions.jsonl" --bootstrap-samples 10000 --verify-jiwer --output "$dir/guarded/checked.json"
```

`independent_alignment` 给出核对工具版本和逐句核对数。该步骤核对编辑距离，不判断参考稿质量、别名是否正确或语义是否等价。`comparisons[].paired_deltas` 给出候选减普通稿的 TER、召回率和未说术语误插入率差值。按来源把同一主题的计数先合并，再成对重采样，每次重新计算总数之比。分母为零的抽样不参与区间计算，记录有效次数。来源不足两个时不报区间。

原始、20、10、0、−5 dB 各自单列。相同语音的不同噪声版本共享内容，不能按独立说话人合并。开发组 A 和换声线组 B 只用于术语与错误模式分析。统计区间只覆盖给定合成来源的波动，尤其是零次误插入不代表线上风险为零。

在「语音评测」导入本地报告后，可在「相关词表相对普通解码的变化」核对增减的百分点和区间。旧报告没有分组统计时只展示计数。导入过程会从计数复算差值，无法从汇总还原每次抽样。

### 双遍校验 v3 的复测

本次比较普通解码和启用相关词表的双遍解码，二者都使用 [Whisper FP16、beam 5 和语音预检](36-asr-performance.md#fleurs)。每个差值均为双遍减普通，括号内为按来源配对重采样 10,000 次的探索性 95% 区间。错误率越低越好，召回率越高越好。

| 合成输入 | 术语命中 / 参考次数 | 召回变化（百分点） | TER 变化（百分点） | 增强后术语 F1 | 增强后未说术语误插入 |
| --- | --- | --- | --- | ---: | ---: |
| 开发组 A，6 个来源 | 28 → 34 / 62 | +9.68（+1.49 至 +20.00） | −2.78（−5.37 至 −0.48） | 70.83% | 0/390 |
| 换声线组 B，8 个来源 | 17 → 24 / 41 | +17.07（+7.14 至 +30.95） | −1.56（−3.25 至 −0.51） | 73.85% | 0/309 |

B 组混合词元编辑数由 110/577 降至 101/577。参考术语共出现 41 次，双遍校验仍漏掉 17 次。表中收益来自相对普通解码的术语增强。v2 和 v3 在这两组的普通稿及相关词表上的术语命中总数相同，不能把这部分收益归给新版[数字保护规则](33-resume-context-asr.md#数字保护的最小对照测试)。

**复查噪声影响**　再用公开合成脚本生成的 26 条输入，在原始、20、10、0、−5 dB 五种条件下分别比较。前面三种条件下，普通解码与双遍校验的命中数分别同为 8、9、8 次，每组分母均为 18。0 dB 时命中从 2 增至 5 次。−5 dB 时只从 0 增至 1 次，召回变化的 95% 区间包含零，增强后仍有 220/330 次词元编辑，强噪声下的识别仍不可靠。此前内置示例在 −5 dB 下是 221 → 219 次编辑，本次是 222 → 220。各自的同批对照均减少两次，跨次差异不用于归因。

**前处理回归**　在以上七组固定 v3 策略和计算复用开关，只切换 `--audio-frontend reference` 与 `--audio-frontend prefix`。A 组 26×4、B 组 50×2、公开合成组 5×26×4，共 724 对请求。每一对的文字、状态和候选选择理由相同，无失败、无语音误拒、无静音或纯噪声出字。对优化组的 724 条预测用 JiWER 4.0.0 复核词元和字符编辑距离，总距离逐条一致。这个分母包含同一音频的多个词表条件。

可在[公开样例](#reproduce)的同一终端复现其中一组。保持两次推理的模型、音频和种子一致，使用新目录。对照脚本只要发现输出变化或失败就返回非零退出码。

```powershell
foreach ($mode in 'reference','prefix') {
    & $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_whisper_eval.py --prepared "$dir/prepared" --bound "$dir/bound" --output "$dir/$mode" --device cuda --policy guarded --reuse-frontend --audio-frontend $mode --seed 20261209
    if ($LASTEXITCODE) { throw "Inference failed for $mode" }
}
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_compare_runs.py "$dir/reference" "$dir/prefix" --vary-audio-frontend
if ($LASTEXITCODE) { throw 'Outputs changed' }
```

### 迁移到自然面试时如何验收

这些结果覆盖受控输入。若要宣称改善了真实面试转写，还需要另做一次冻结测试，以下步骤尚未在独立真人面试上完成。

1. 只用获授权的录音。按说话人和场次划分开发集与测试集，同一段录音的切片和加噪版本保留在同一侧。检查重复录音与近似题稿。冻结后记录样本数量、排除原因和数据摘要。
2. 根据录音独立转写并复核分歧，事先规定停顿、口误、数字、单位和中英文别名的写法。复核人不看模型输出。只允许使用作答前可得的候选术语，禁止从参考稿反推词表。
3. 用开发集的说话人间波动和业务可接受的最小效果规划样本量。开测前确定主指标、可容忍的退化和时延预算。若主指标是术语召回，须同步限制误插入、数字与否定词改错、整体 TER 和端到端 P95。
4. 整段作答配对，按说话人分组重采样，单列不同设备、口音、中英混读、重叠语音与无语音输入。报告分母、不确定性和失败案例。证据不足时保留原策略。任何基于测试结果的调参都要用新的留出集验证。
