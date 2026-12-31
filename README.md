# 聆析 Lingxi · 本地面试练习与语音复盘

[![点击观看聆析标准模拟全流程，从开始练习、录音转写到项目追问和逐题复盘](docs/demo/lingxi-walkthrough.png)](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4)

**[播放演示 · 1 分 25 秒](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4)** · [下载 MP4 · 1080p](https://raw.githubusercontent.com/spark216/interview-coach/main/docs/demo/lingxi-walkthrough.mp4) · [仓库内视频](docs/demo/lingxi-walkthrough.mp4) · [复现视频配置](docs/quick-start.md#walkthrough)

[00:00 开始练习](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4#t=0) · [00:18 录音作答](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4#t=18) · [00:28 转写与修订](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4#t=28.5) · [00:43 项目追问](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4#t=43.35) · [01:01 逐题复盘](https://cdn.jsdelivr.net/gh/spark216/interview-coach@main/docs/demo/lingxi-walkthrough.mp4#t=61.25)

视频用一场 8 题标准模拟演示完整流程。第 7 题用合成语音回答，由本机 SenseVoice 转写。第 8 题用内置规则引用刚才的回答发起追问。复盘时，可以回听录音，核对修订后的文字和追问依据。

## 聆析能做什么

聆析让你在浏览器里练习技术面试。可以单独练一道题，也可以从英文自我介绍一路答到项目追问。答完后，把自己的录音、确认过的文字和作答提纲放在一起看，挑出下一次要重练的题。

公开版带有 [6 个主题、11 道合成题](services/api/seed/demo.json)。**装好 Python 和 Node.js，打字就能完成一场模拟。** 想把口述转成文字，可以再接入本机 Whisper 或 SenseVoice。复盘分数由你自己给出。

[首次启动](#首次启动) · [练一道题](#练一道题) · [体验项目追问](#体验项目追问) · [用自己的录音转写](#用自己的录音转写) · [配置与排错](docs/quick-start.md)

## 首次启动

以下命令适用于 Windows PowerShell。准备好 Python 3.11 或 3.12、Node.js 22 和 npm。第一次安装依赖需要联网。使用下载的 ZIP 时，解压后进入包含 `apps` 和 `services` 的目录，跳过前两行。

```powershell
git clone https://github.com/spark216/interview-coach.git
cd interview-coach

python -m venv .workbench-venv
.\.workbench-venv\Scripts\python.exe -m pip install -r services/api/requirements.lock.txt
npm.cmd ci --prefix apps/web
npm.cmd run dev:agent-fixture --prefix apps/web
```

等终端显示「聆析 Lingxi」，打开 **[http://127.0.0.1:5173](http://127.0.0.1:5173)**。看到「练习台」就可以开始了。启动脚本会找到上面的虚拟环境，并启动网页、API 和演示服务。按 `Ctrl+C` 停止，下次在项目根目录执行最后一行即可。

> 演示模式用规则模拟项目追问，用提示音测试播放。打字、录音和回听都无需 FFmpeg。点「生成转写」时需要 FFmpeg，演示服务返回的是固定示例，内容与口述无关。

点「开始练习」直接答 3 题。想体验项目追问，点旁边的「选择模式」，再选「标准模拟」。下面的截图来自公开版，使用合成题目和示例回答。

![聆析练习台。左侧是练习和语音工具，右侧显示快速练习、进度和六个专项主题](docs/screenshots/dashboard.png)

## 练一道题

1. 在练习台按 `Ctrl+K`，输入 `softmax`，按回车进入「注意力机制」中的追问。也可以从「专项练习」按主题选题。
2. 在「回答内容」里写下自己的解释，再点「查看作答提纲」。图中的回答解释了权重为何集中，却漏掉了梯度，因此选 **1 分 · 部分覆盖**。
3. 点「保存回答与自评」。进入「练习记录 → 待复习」，展开刚才的记录，点「重练此题」。掌握后，回到「待复习」展开原记录，点「完成复习」移出队列。

![单题练习中展开 softmax 的作答提纲，在回答框下选中 1 分，再点右下角的保存回答与自评](docs/screenshots/practice.png)

<details>
<summary>保存后，在哪里重练这道题？</summary>

自评为「0 需要重学」或「1 部分覆盖」的作答会进入待复习。选「2 回答完整」的作答仍可在「全部作答」中找到。

![练习记录的待复习页。展开刚才的回答后，底部有完成复习和重练此题两个按钮](docs/screenshots/revisit.png)

</details>

## 体验项目追问

打开「模拟面试」，按时间选择一场练习。

| 模式 | 题目 | 预计用时 |
| --- | --- | --- |
| 快速练习 | 3 题，英文自我介绍、注意力机制、项目经历 | 5–8 分钟 |
| 标准模拟 | 8 题，增加 C++、排序、概率、原理追问和项目追问 | 15–20 分钟 |

每题填好回答并自评，点「回答完毕，保存记录」，再点「进入下一题」。中途退出后，可从练习台点「继续模拟」回到已保存的进度。

### 第 7 题 · 从项目回答发起追问

按上面的演示命令启动，在「标准模拟」第 7 题输入这段虚构经历。

> 我负责实现了笔记检索，用固定查询验证排序。

保存后，点「进入下一题」左边的 **「使用模拟证据追问」**。直接点「进入下一题」会使用题库里的固定追问。

![标准模拟第 7 题已保存笔记检索示例，底部出现使用模拟证据追问按钮](docs/screenshots/evidence.png)

### 第 8 题 · 对照原话复盘

第 8 题会引用「用固定查询验证排序」，请你说明怎么重跑验证、怎样判断结果。如果第 7 题只答「做过一个项目」，系统会先请你说清亲自做过的改动。服务超时或引用无法核实时，系统会回到固定追问。

答完后点「完成并查看复盘」，在左边选第 8 题。右边的「追问依据」来自第 7 题，「我的回答」是你对第 8 题的解释。图中的回答交代了如何对照两个版本，重练时可以再补一句，说明达到什么标准才算改进。

![逐题复盘。左侧选中第 8 题，右侧列出如何验证排序的追问、回答以及引用自第 7 题的原话](docs/screenshots/review.png)

## 用自己的录音转写

先停止演示服务。准备好支持 Opus 的 FFmpeg，让 `ffmpeg -version` 能在终端运行。仓库不附模型权重，启动器只读取本机文件。

最简单的方式是用 CPU 跑 Whisper。将 [faster-whisper-base 多语种快照](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66) 的文件放到 `models/asr/faster-whisper-base/`，让 `model.bin` 直接位于该目录下。然后在项目根目录执行以下命令。

```powershell
.\.workbench-venv\Scripts\python.exe -m pip install -r services/api/requirements.asr.txt
$env:RETEST_WHISPER_MODEL_DIR = (Resolve-Path .\models\asr\faster-whisper-base).Path
npm.cmd run dev:local-asr --prefix apps/web
```

打开「模型状态」确认 Whisper 已就绪。回到任意一道题，点「开始录音」并允许麦克风访问，说完点「停止录音 → 生成转写」。先回听，再点「使用草稿并修订」。**只有填入回答框并保存的文字才会进入复盘。**

| 想做什么 | 在页面上怎么操作 |
| --- | --- |
| 减少技术名词误听 | 选 Whisper，展开「简历术语」，只填技术经历，勾选「提取并使用简历术语」并核对候选词。数字或否定词有冲突时，系统会保留普通草稿并提示复核。 |
| 比较两个模型 | 按[双引擎配置](docs/quick-start.md#dual-asr)启动。录音后先用默认的 SenseVoice Small 点「生成转写」。等草稿出现，再切换到 Whisper，点「用所选模型重转」，展开「对比」查看上一份草稿。 |
| 修复长回答 | 超过 30 秒时分段转写。失败的片段可点「补转此段」。如已更改术语，请重新生成整份草稿。 |
| 处理录音上传失败 | 文字和自评先保存。单题练习可在当前页「重试上传录音」，模拟面试可点「补传录音」，无需重复提交文字。 |

一次最多录音 **10 分钟**，单次转写上限 **120 秒**，音频上传上限 **20 MiB**。长于两分钟的回答可以保留录音并手动填写文字。

### 对照同一段录音的两份草稿

下图用本机 CPU 转写同一段英文合成录音。上方是 Whisper 的新草稿，展开「对比」后，下方保留了 SenseVoice 的上一份结果。两份都识别出了 `Docker`。点播放器回听，再点「使用草稿并修订」把上方的文字填入回答框。

![双引擎实测。Whisper 和 SenseVoice 都识别出英文句子中的 Docker，底部可采用当前草稿](docs/screenshots/dual-asr.png)

<details>
<summary>换成中英混读时，为什么还需要回听？</summary>

[合成样例](scripts/synthetic_context_config.py)的原句是「我的练习项目使用了 Docker，我还写了一组自动化测试。」这一次，Whisper 漏掉了 `Docker`，SenseVoice 把它写成了 `dcker`。遇到这种差异，可以先回听术语所在的那一小段，再手动修正。

![中英混读实测。两份草稿在技术名词处出现漏词和拼写错误，页面提示需回听复核](docs/screenshots/dual-asr-mixed.png)

</details>

## 选择启动模式

在项目根目录运行 `npm.cmd run <脚本名> --prefix apps/web`，一次选一种模式。表中的端口都是本机端口。

| 脚本名 | 适合的场景 | 语音服务 |
| --- | --- | --- |
| `dev:agent-fixture` | 首次体验标准模拟、引用追问和复盘 | 固定草稿，8768 |
| `dev:fixture` | 测试录音、分段和补传，使用题库原有追问 | 固定草稿，8768 |
| `dev` | 日常打字、录音，或对接已启动的识别服务 | 默认连接 8766，服务离线时仍可打字 |
| `dev:local-asr` / `dev:gpu-asr` | 本机 Whisper，分别使用 CPU INT8 / CUDA FP16 | Whisper，8769 |
| `dev:dual-cpu` / `dev:dual` | 对同一录音做双引擎对照，分别用 CPU / GPU 跑 Whisper | Whisper 8769，SenseVoice 始终用 CPU INT8，8770 |
| `dev:agent-model` | 用合成回答测试已配置的[本机模型追问](docs/quick-start.md#agent-model) | 转写仍是固定草稿，8768 |

### 记录放在哪里

网页通过 Vite 的 `/api` 代理访问本机 FastAPI。启动器会生成访问令牌。保存录音时，浏览器把文件传给这台电脑上的 API。

- 默认情况下，`dev` 和真实转写模式共享 `.runtime/retest_mvp/`。三个演示或实验模式各用一个目录，详见[运行目录和端口](docs/quick-start.md#runtime)。切换模式后看不到旧记录，可以用原来的命令重新启动。
- 每个目录里的 `retest.sqlite3` 存放练习进度和回答，`audio/` 存放录音。备份时先停止服务，保管好本机数据。分享源码时请排除 `.runtime/`、`.local/`、模型和个人材料。
- 浏览器暂存成功的长答草稿、模拟面试待补传录音可在原浏览器和原站点恢复，期限为 7 天。清除站点数据会移除这些副本。

## 语音评测与开发

侧栏的「语音工具」提供三个入口。手机窄屏下从底部「工具」进入。

| 页面 | 能回答的问题 | 相关实现与实验 |
| --- | --- | --- |
| 语音评测 | 术语增强是否带来误插入？前处理加速后，逐条转写有没有变？可导入本地 JSON 报告。 | [中英混读](docs/35-local-whisper.md#paired-scoring) · [FLEURS 普通话配对评测](docs/36-asr-performance.md#fleurs) |
| 噪声检测 | 把音频切成短窗口后，哪些噪声容易漏检，哪些容易误报？页面默认展示合成样例。 | [数据生成、训练与 ONNX 回放](docs/38-noise-lab.md) |
| 模型状态 | 服务是否可用？时间花在排队还是解码？可查看队列、超时计数和近期 P95 耗时。 | [计算复用](docs/36-asr-performance.md) · [队列与超时](docs/37-asr-serving.md) |

在「语音评测」里选 **0 dB → 术语命中率**。这组样例的参考文本里出现了 18 次目标术语，普通解码命中 2 次，直接提示命中 14 次，双遍校验命中 5 次。切换到「混合错误率」和「P95 耗时」，还能比较全文错误率和解码耗时。

![公开合成语音在 0 dB 下的术语命中率，普通解码 11.11%，直接提示 77.78%，双遍校验 27.78%](docs/screenshots/benchmark.png)

语音评测和噪声检测的内置示例用于比较实验条件，不能据此推断真实面试的识别准确率。

### 复现语音实验

RTX 3060 Ti 上，Whisper base FP16 采用 PCM 向量化和语音预检后，在同一批 945 条普通话录音的[两轮配对测试](docs/36-asr-performance.md#fleurs)中，识别总耗时分别降低 **7.27% 和 7.21%**。逐条输出一致，字错率均为 19.62%。计时覆盖音频校验、语音检测和解码。

| 评测任务 | 输入 | 核对内容 |
| --- | --- | --- |
| [推理性能](docs/36-asr-performance.md#fleurs) | Google FLEURS 普通话测试集，945 条录音、349 个不同句子 | 固定 Whisper 权重，对比原流程、PCM 向量化和语音预检，检查逐条输出、CER、P95、RTF 和配对置信区间。 |
| [术语识别](docs/35-local-whisper.md#paired-scoring) | 中英混读合成语音、噪声和静音对照 | 按主题配对统计混合错误率、术语精确率、召回率、F1 和未说术语误插入。可用 JiWER 独立核对。 |
| [数字与单位保护](docs/33-resume-context-asr.md#数字保护的最小对照测试) | 24 组有冲突的文本与 24 组对照文本 | 增强稿修复术语时，型号、正负号或单位发生变化会保留普通稿，提示回听。 |

前两项可在「语音评测 → 导入本地报告」中查看汇总。评测录音、模型权重和逐条预测由使用者保存在本机。

### 代码入口

- [React + TypeScript 前端](apps/web/src/)负责录音、草稿修订和逐题复盘。[启动器](apps/web/scripts/dev.mjs)统一管理本机子进程。
- [FastAPI](services/api/main.py)处理题库、会话、转写和追问。[记录存储](services/api/repository.py)负责 SQLite 读写和进度校验。
- [追问策略](services/api/follow_up.py)校验引用是否出自已保存的回答。[逐题审核模块](services/api/turn_review.py)支持根据审核结果决定是否继续追问，并在整场结束后汇总有原文依据的反馈。这个模块尚未接入公开版网页，自评流程可独立使用。
- [语音与数据工具](src/interview_data_factory/)包含音频切分、标注、识别和评测。运行 `.\.workbench-venv\Scripts\python.exe data_factory.py --help` 查看离线命令。

### 运行检查

在项目根目录执行。音频测试需要 FFmpeg，浏览器测试使用本机 Microsoft Edge 和合成输入。只安装基础依赖时，部分数值测试会跳过。

```powershell
.\.workbench-venv\Scripts\python.exe -X utf8 -B run_tests.py
.\.workbench-venv\Scripts\python.exe -X utf8 -B scripts/asr_api_demo.py --fixtures
npm.cmd run build --prefix apps/web
npm.cmd run test:browser --prefix apps/web
```

[持续集成配置](.github/workflows/workbench.yml) · [浏览器用例](apps/web/tests/browser/) · [常见问题](docs/quick-start.md#troubleshooting)
