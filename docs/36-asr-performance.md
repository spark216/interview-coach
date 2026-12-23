# 同一段语音的双遍推理能复用哪些计算？

当术语提示改变时，音频保持原样，普通稿和增强稿仍需要各自独立生成。这里对同一段输入的前处理和编码做复用。两份文字继续走原来的选择器，保留相同的提示上限、数字与否定保护、人工确认和失败回退。

[本地适配器](../src/interview_data_factory/local_whisper.py) · [对照检查器](../scripts/asr_compare_runs.py) · [隔离测试](../tests/test_local_whisper.py) · [识别质量与噪声](35-local-whisper.md)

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
