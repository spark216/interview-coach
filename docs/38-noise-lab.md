# 间歇噪声识别与 ONNX 部署

**一次定位失误的实验。** 第一版模型在常规加噪样例上表现很好，换成突然出现的响声却漏掉大部分高噪声窗口。保持网络、训练量和种子不变，用间歇干扰替换四分之一的训练噪声。在新的中文合成语音上，高强度突发声的漏检从 **59/72 降到 4/72**。扫频声仍然漏检 **72/72**，由简单音量规则胜出。

这项实验判断带语音的 2 秒片段是否被强噪声覆盖。系统不会据此丢弃录音或改写草稿。它和[语音识别配对实验](35-local-whisper.md)的目标及输入不同，不能将这里的正确率用作转写准确率。

[打开本机实验页](http://127.0.0.1:5173/benchmarks/noise) · [信号合成](../scripts/noise_lab_examples.py) · [GPU 训练与量化](../scripts/train_noise_lab.py) · [CPU 评估](../scripts/eval_noise_lab.py) · [服务入口](../services/api/noise_lab.py)

## 先把数据分开

用公开演示词表和[生成器](../scripts/noise_lab_data.py)编排合成语句。所有音频都由本机 Windows 语音生成。安排各分组后检查文件名、语音、句表、音频格式、文件摘要与跨组重复 PCM。声线和题材同时变化，无法单独估计每项因素的影响。

| 分组 | 语句数 | 系统语音 | 作用 |
| --- | ---: | --- | --- |
| `train` | 64 | Zira、Huihui | 32 个词，各有英文和中英混读。随机截取 3 个窗口 |
| `dev` | 16 | Zira、Huihui | 另外 8 个词和不同模板，选迭代轮次及判别阈值 |
| `eval` | 24 | David、Kangkang | 剩余 12 个词，发现突发声漏检，随后作为诊断组 |
| `verify` | 24 | Yaoyao | 新声线和纯中文句式。冻结两版模型及阈值后复核 |

每个窗口为 16 kHz 单声道 2 秒。先以相同噪声波形合成 6 档信噪比。−10、−5、0 dB 标为高噪声，10、15、20 dB 标为低噪声。混音的目标总电平按组在 −32 到 −22 dBFS 间随机选择，必要时降低以防削波。量化回 PCM16 后复查信噪比，偏差达到 0.1 dB 即停止。中间区间没有标签，模型无法输出可靠的连续信噪比估计。

训练共 64 × 3 × 4 × 6 = **4,608 个窗口**。调参使用 16 × 4 × 6 = 384 个窗口。每个评估组只取各条语音的中央两秒。`verify` 在 4 种常规噪声外另加突发、敲击和扫频三组，再检查未加噪原声，合计 24 × 7 × 6 + 24 = **1,032 个窗口**。同一批录音被反复加噪，复核组只有 24 个原始句子和一个合成声音。

## 改动了哪一项

- **音量规则**计算每 10 ms 的能量，使用对数能量的第 10 与第 90 分位数之差。连续噪声可能让音量波动变小。调参组只有白噪声、粉红噪声、合成风扇声时，规则能区分全部 288 个窗口。加入幅度起伏的噪声后，漏检了 46/192 个高噪声窗口。
- **原始模型**使用上述 4 类噪声和 40 维对数梅尔谱。25 ms 汉宁窗，10 ms 帧移，512 点 FFT，每段产生 198 帧。三层一维卷积使用 48、48、64 个输出通道，步幅为 2，接批归一化、ReLU、全局平均池化和线性层，共 30,721 个可训练参数。
- **增强模型**让每个训练片段的 4 个噪声样式轮流替换一个，替换为 2 至 8 段时长约 20 至 180 ms 的矩形门控噪声。其他噪声、语音、信噪比、总窗数和优化器保持不变。复核时的突发声使用五次平滑高斯包络，敲击用衰减音调叠加噪声，扫频用连续变化的正弦信号。

主实验在 RTX 3060 Ti 8 GB 上使用 PyTorch 2.7.0+cu126。AdamW，初始学习率 0.0025，余弦退火，批大小 64，共 16 轮。选择调参组二元交叉熵最低的轮次，再按均衡调参集的错判数量选择阈值。评估与训练分进程执行。量化校准只随机抽取 384 个训练窗口。

## 复核结果

下表使用预先指定的主种子 1729、CPU INT8 推理。每格为漏检数除以对应的高噪声窗口数。低噪声组和 24 个未加噪窗口在这三种方法上均未观察到误报。

| 条件 | 音量规则 | 原始模型 | 增强模型 |
| --- | ---: | ---: | ---: |
| 4 类常规噪声 | 71/288 | 1/288 | 1/288 |
| 突发噪声 | 72/72 | 59/72 | **4/72** |
| 模拟敲击 | 72/72 | 72/72 | **36/72** |
| 扫频声 | **0/72** | 72/72 | 72/72 |

主种子在突发声上的高噪声检出率从 18.06% 到 94.44%，同时计入低噪声组后的总正确率从 59.03% 到 97.22%。其他种子也记录在下表，不按复核分数更换主种子。

| 种子 | 原始 → 增强的最佳轮次 | 常规噪声漏检 | 突发声漏检 | 敲击漏检 | 扫频漏检 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1729 | 6 → 8 | 1 → 1 | 59 → 4 | 72 → 36 | 72 → 72 |
| 2467 | 7 → 10 | 0 → 1 | 39 → 0 | 64 → 26 | 72 → 72 |
| 4099 | 11 → 8 | 0 → 0 | 47 → 2 | 67 → 32 | 72 → 72 |

诊断组也保留了反例。主种子在 `eval` 突发声上从 43 次漏检降到 5 次，但在常规噪声上从 0 次漏检增加到 3 次。训练中未覆盖真实设备、远场混响、人群对话和多种音乐。这个实验不能支持在真实面试里自动拒绝录音。

## 导出和测速

用 [PyTorch ONNX 导出接口](https://docs.pytorch.org/docs/2.7/onnx.html)生成 opset 17 图，保持批维动态。运行图预处理和结构检查，再按 [ONNX Runtime 静态量化说明](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html)用带量化与反量化节点的 QDQ 格式量化卷积和线性算子，使用有符号 8 位激活与按输出通道量化的 8 位权重。音频前处理仍使用浮点计算。

- 主种子增强模型文件从 124,076 字节降到 40,524 字节，**缩小 67.34%**。两份文件均不含特征提取和运行库。调参集上 FP32 ONNX 与 CPU PyTorch 输出的最大绝对差约为 0.000004。
- 同一增强模型在新中文复核组的 1,032 个窗口上量化前后没有改变二分类结果。换成种子 4099 后有 1 个窗口改变。分数本身可能改变很多，不能把未校准的输出值当可信概率。
- 用 i5-12400F 的 [ONNX Runtime 单线程执行模式](https://onnxruntime.ai/docs/performance/tune-performance/threading.html)，批量为 1。预热 32 次，再交替执行 6 轮，每轮每份图 160 次。主种子的增强模型，浮点图和 INT8 图的 P50 分别为 90.0、58.2 微秒。加上原有特征提取后，P50 分别为 1,220.1、1,167.5 微秒。仅计模型执行容易高估整体收益。

### 特征提取的单独对照

[优化实现](../src/interview_data_factory/noise_features.py)将重叠窗直接写进补齐到 512 点的连续内存，再用矩阵乘法计算梅尔滤波。三个增强模型都使用相同输入和交替顺序测试，每个种子每种实现 960 次。下表是各环境平均处理一个 2 秒窗口的时间，含特征与 INT8 推理，不含读盘、混音、启动或 HTTP。

| CPU 运行环境 | 原始实现 | 新实现 | 平均用时降幅 |
| --- | ---: | ---: | ---: |
| 训练环境，NumPy 1.24.1、ORT 1.19.2 | 1,327.1 µs | 1,113.5 µs | 16.10% |
| 工作台，NumPy 2.5.5、ORT 1.32.0 | 1,165.7 µs | 857.0 µs | 26.48% |

工作台三组测试的原始 P50 分布在 790 至 1,271 微秒之间。系统负载会影响结果，表中按每种实现的全部调用合计，不挑最快的一轮。两个环境都在同一批 1,032 个复核窗口上比对了三个增强模型的 FP32 与 INT8 输出，特征实现变化未引起二分类决定变化。这个优化只用于噪声复测，Whisper 的计时在[另一份报告](36-asr-performance.md)中。

<a id="replay-memory"></a>

### 本机复测需要多少内存

[旧版复测](https://github.com/spark216/interview-coach/blob/f9a9691282cf2c949d92d0923d03db9a362fdab7/services/api/noise_lab.py)先为 24 条合成语音生成全部 1,032 个窗口，再按噪声类型执行推理。仅这些两秒的单声道波形就占约 126 MiB（1,032 × 32,000 × 4 字节）。

[新版复测](../services/api/noise_lab.py)先校验整组源文件，再逐条生成混音。每条语音分成 24、6、6、6、1 个窗口的五批，依次送入两份 INT8 模型。复测期间复用加窗和功率谱数组。同一类的漏检、误报和窗口数分别累加，最后统一计算准确率，避免大小批次权重相同。训练和离线评测仍使用完整分组。

2026 年 12 月 26 日在 Windows、i5-12400F、Python 3.12.13、NumPy 2.5.5 和 ONNX Runtime 1.32.0 上进行六轮对照。两份图均使用单线程 CPU，每次启动独立进程，每轮交替谁先运行。下表取各版本六次运行的中位数。

| 复测指标 | 整组处理 | 按语音分批 |
| --- | ---: | ---: |
| 进程峰值工作集 | 237.9 MiB | **80.8 MiB** |
| 一次送入模型的最大窗口数 | 576 | 24 |
| 两份图合计调用次数 | 10 | 240 |
| 从加载模型到汇总完成 | 1,875.1 ms | 1,828.3 ms |
| 进程 CPU 时间 | 1,937.5 ms | 1,968.8 ms |

[进程峰值工作集](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex)包含解释器和依赖。旧版六次为 237.7–238.9 MiB，新版为 80.4–81.0 MiB，峰值中位数降低 **66.04%**。分批增加了推理调用次数，进程 CPU 时间略有上升。两组墙钟耗时范围重叠，后台负载也有变化，无法据此确认加速。测量范围限于噪声复测进程，未加载 Whisper，也未测量 GPU 显存。

按噪声类型和组内顺序配对，1,032 个窗口的特征、标签和能量分数逐项相同，两份模型的 **2,064 对原始输出分数**也逐项相同。另用 NumPy 1.26.4 和 ONNX Runtime 1.19.2 在同一环境内对照两版，结果同样一致。十二次完整复测返回的五组统计全部相同。

<details>
<summary>在 Windows 下复查一次进程峰值和用时</summary>

完成下方第 1 至 3 步，保持主种子 1729。用同一份模型、输入和解释器，分别在两个版本的仓库根目录执行。跨目录执行前把 `$example` 和 `$lab` 设为绝对路径。上表用工作台解释器，复现时可将 `$lab` 换成 `$env:INTERVIEW_PYTHON`。如需比较中位数，每版跑六次，按轮交换先后顺序。

```powershell
$experiment = (Resolve-Path $example).Path
@'
import ctypes as c
import sys
from pathlib import Path
sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd())]
from services.api.noise_lab import NoiseLab

class Counters(c.Structure):
    _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32),
                ("peak", c.c_size_t), ("other", c.c_size_t * 7)]

report = NoiseLab(Path(sys.argv[1])).run()
mem = Counters()
mem.cb = c.sizeof(mem)
handle = c.c_void_p(-1)  # Current process
if not c.windll.psapi.GetProcessMemoryInfo(handle, c.byref(mem), mem.cb):
    raise c.WinError()
print(round(mem.peak / 2**20, 2), "MiB", report["elapsed_ms"], "ms")
'@ | & $lab -I -X utf8 -B - $experiment
```

</details>

## 在本机复现

仓库只带代码、生成器和汇总数字。没有语音文件、训练产物和逐条结果。直接运行[工作台](quick-start.md)即可查看固定图表。要执行模型，下面的步骤会在新的本机目录生成输入、训练并导出。请只加载自己生成的模型。摘要检查用于发现文件变化，无法确认外部模型的来源。

**另一次 CPU 复现**　在干净的 Python 3.11.15 环境使用 PyTorch 2.7.0+cpu，从生成语音开始执行下列步骤。主种子两版模型各自的训练循环均约 17.4 秒。新中文复核组的突发声漏检从 42/72 到 4/72，常规噪声却从 0/288 增加到 4/288，扫频声仍漏检 72/72。训练设备与运行环境有差异，请保留实际结果。

**从公开包重跑**　在同一台机器上从导出的源码重新生成 128 条语音并使用主种子训练。逐条音频摘要相同，两版模型的 FP32 与 INT8 文件均逐字节相同。两组评估的分类统计一致。计时随运行变化，跨环境复现应比较指标并记录版本。

### 1. 准备独立训练环境

在 Windows PowerShell 中从仓库根目录执行。需要 Windows 的 Zira、David、Huihui、Kangkang 和 Yaoyao 语音。下方示例用独立 Python 3.11 环境。训练和 Web 服务使用不同解释器，保留工作台的 `INTERVIEW_PYTHON` 设置。安装 CUDA 版本时，按[官方版本表](https://pytorch.org/get-started/previous-versions/)将 CPU 索引换成适合本机的源。主实验使用 CUDA 12.6。

```powershell
py -3.11 -m venv .runtime/noise-env
$lab = (Resolve-Path .runtime/noise-env/Scripts/python.exe).Path
& $lab -m pip install torch==2.7.0 --index-url https://download.pytorch.org/whl/cpu
& $lab -m pip install -r services/api/requirements.noise.txt
& $lab -m pip check
```

### 2. 生成新语音

```powershell
$ErrorActionPreference = 'Stop'
$example = Join-Path '.runtime' ([guid]::NewGuid().ToString('N'))
$inputDir = Join-Path $example 'input'
& $lab -I -X utf8 -B scripts/noise_lab_data.py --output $inputDir
if ($LASTEXITCODE) { throw 'Speech plan failed' }
.\scripts\make_asr_stress_speech.ps1 -Config "$inputDir/train.json" -OutputDir "$inputDir/train"
.\scripts\make_asr_stress_speech.ps1 -Config "$inputDir/dev.json" -OutputDir "$inputDir/dev"
.\scripts\make_asr_stress_speech.ps1 -Config "$inputDir/eval.json" -OutputDir "$inputDir/eval" -EnglishVoice David -ChineseVoice Kangkang
.\scripts\make_asr_stress_speech.ps1 -Config "$inputDir/verify.json" -OutputDir "$inputDir/verify" -EnglishVoice David -ChineseVoice Yaoyao
```

### 3. 训练两版模型

GPU 环境可以将 `$device` 改为 `'cuda'`。需要检查种子稳定性时将 `$seed` 依次设为 2467、4099，保留同一份输入，每次执行训练与复核。已有的输出目录不会被重写。

```powershell
$device = 'cpu'
$seed = 1729
$base = "$example/seed$seed"
$aug = "$example/interrupted/seed$seed"
& $lab -I -X utf8 -B scripts/train_noise_lab.py --input $inputDir --output $base --seed $seed --device $device
if ($LASTEXITCODE) { throw 'First model failed' }
& $lab -I -X utf8 -B scripts/train_noise_lab.py --input $inputDir --output $aug --seed $seed --device $device --transients
if ($LASTEXITCODE) { throw 'Second model failed' }
```

### 4. 确认量化与输入一致性

```powershell
foreach ($folder in @($base, $aug)) {
    foreach ($split in 'eval','verify') {
        & $lab -I -X utf8 -B scripts/eval_noise_lab.py --input $inputDir --models $folder --split $split --output "$folder/$split.json"
        if ($LASTEXITCODE) { throw 'Evaluation failed' }
    }
}
& $lab -I -X utf8 -B scripts/bench_noise_frontend.py --input $inputDir --models $aug --output "$aug/packed.json"
if ($LASTEXITCODE) { throw 'Frontend parity failed' }
Write-Output $example
```

模型文件和 `fit.json` 留在对应的本机目录。`eval.json` 和 `verify.json` 记录错误数、量化前后决定变化与计时。`packed.json` 记录特征实现的单独对照。训练设备、合成器与数值库版本变化都可能改变数据或结果。

### 5. 在网页运行 CPU 推理

完成[工作台的依赖安装](quick-start.md)后，确保运行工作台的 Python 也装有 NumPy 与 ONNX Runtime。已安装本机 Whisper 依赖的环境包含二者。保留上面的 `$example` 并在同一终端启动演示模式。

```powershell
$env:RETEST_NOISE_LAB_DIR = (Resolve-Path $example).Path
$env:RETEST_CONTENT_PROFILE = 'demo'
npm.cmd --prefix apps/web run dev:agent-fixture
```

打开[噪声检测实验](http://127.0.0.1:5173/benchmarks/noise)后选择「本机复测」。这个启动方式的面试转写使用预置草稿，噪声复测实际执行两份本机 INT8 模型。它只读取固定的主种子目录，接口不接收用户音频或自选路径。同一时刻最多执行一个复测，失败时保留原有图表。页面显示的用时包括加载、样例混音、特征提取和全组模型执行。

停止服务后可用 `Remove-Item Env:RETEST_NOISE_LAB_DIR` 关闭入口。只需要固定图表时无须训练，也无须这个环境变量。
