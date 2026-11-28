# 复试工作台快速开始

从 Windows 上的空目录解压源码包，在解压后的根目录运行命令。准备标准 Python 3.11 或 3.12、Node.js 22 和带 Opus 编码支持的 FFmpeg，并将它们加入 PATH。

```powershell
python --version
node --version
ffmpeg -version
python -m venv .workbench-venv
$env:INTERVIEW_PYTHON = (Resolve-Path .workbench-venv/Scripts/python.exe).Path
& $env:INTERVIEW_PYTHON -m pip install -r services/api/requirements.lock.txt
npm.cmd --prefix apps/web ci
npm.cmd --prefix apps/web run dev:fixture
```

在浏览器打开 `http://127.0.0.1:5173`。从「准备复试」选一个主题，输入文本、选择自评并保存。再录一小段音频，点击「生成转写」，应用草稿、编辑并保存。**fixture 提供固定文本，适合验证接口和交互。** 题目与示例内容为合成材料，默认运行数据在 `.runtime/retest_fixture`。按 Ctrl+C 结束前端、业务 API 和 fixture。

本机开发和演示优先用 `dev:fixture`。真实识别验收优先用授权 GPU 上的混合 ASR，业务后端通过本机回环隧道连接。已有 ASR 时用 `npm.cmd --prefix apps/web run dev`，默认连本机 8766，端口可通过 `RETEST_ASR_URL` 配置。未启动 ASR 时仍可手动输入、自评和回放。单独启动后端使用 `npm.cmd --prefix apps/web run dev:api`。

`INTERVIEW_PYTHON` 可以设置为解释器绝对路径，也可以是 PATH 中的命令名。启动器依次使用显式配置、项目内嵌入式 Python、系统 Python。可将 FFmpeg 加入 PATH，或将 `FFMPEG` 设置为它的完整可执行文件路径。默认端口为前端 5173、业务 API 8767 和 fixture 8768。前端和 API 可分别通过 `PORT` 和 `RETEST_API_PORT` 修改。

## 模拟证据追问

```powershell
npm.cmd --prefix apps/web run dev:agent-fixture
```

在「规则模拟」进入「标准模拟」，推进到项目介绍题并保存回答。选择「使用模拟证据追问」，查看引用、澄清或固定追问，并试听、停止播放。可以用合成回答「我负责实现了笔记检索，用固定查询验证排序。」验证原文引用。输入「做过一个项目。」会进入澄清。在合成回答中加入 `【模拟超时】` 或 `【模拟错引】` 可以复现两种回退。

此模式使用合成题库和独立运行目录 `.runtime/retest_agent_fixture`。试听素材为五秒测试音，日常使用规则模拟可继续使用原启动命令。

## 授权 GPU 证据追问实验

这条路径使用合成题库和独立运行目录 `.runtime/retest_agent_model`。在授权服务器的指定 Python 环境中运行 `scripts/project_follow_up_service.py`，传入经过校验的模型快照目录 `--model-dir`。服务只监听 `127.0.0.1`，默认端口 26849，启动前检查五次显存，并使用 `RETEST_LLM_TOKEN` 进行鉴权。由授权 SSH 隧道把该端口转发到本机回环地址。

本机进程加载同一短期 `RETEST_LLM_TOKEN`，`RETEST_LLM_URL` 填回环隧道地址。令牌仅通过进程环境传入。

```powershell
$env:RETEST_LLM_URL = 'http://127.0.0.1:26849'
npm.cmd --prefix apps/web run dev:agent-model
```

在标准模拟的项目介绍题保存合成回答后，选「使用 GPU 证据追问」。向模型发送的是第一段长度合规的已保存文字，最多 120 字符。模型选择追问或澄清，业务端校验引用并以固定模板展示问题。服务不可用或等待超时会回到规则追问。实验可在服务器关闭后使用 `dev:agent-fixture` 复现模拟流程。

如需复现第二轮配对盲评使用的追问策略，在本机启动前设置 `$env:RETEST_AGENT_FOLLOW_UP_POLICY = 'personal-evidence-v2'`。日常练习默认走规则追问。

如需真实读题，在授权服务器的同一 Python 环境启动 `scripts/question_audio_service.py`。服务使用服务器已有的 eSpeak NG 共享库和内置普通话语音，监听回环 26850。用单独的短期 `RETEST_TTS_TOKEN` 鉴权，回环隧道地址填入本机的 `RETEST_TTS_URL`。只有同时配置了 TTS 地址和令牌，GPU 实验的项目追问题才显示「朗读题目」。点击后仅转发当前题面，录音和已保存回答留在原位置。服务出错时可以继续阅读并作答。

## 可选的本机 CPU 转写

在当前开发目录可直接启动本机 Whisper `base` INT8 转写。仍在原地址 `http://127.0.0.1:5173` 打开工作台。这一模式在本机转码和识别，无需 GPU 或远程服务器。

```powershell
npm.cmd --prefix apps/web run dev:local-asr
```

在新环境中，先把 `faster-whisper==1.2.1` 和 `ctranslate2==4.8.5` 装入启动器选用的 Python 环境。通过 `RETEST_WHISPER_MODEL_DIR` 指向已经准备好的 CTranslate2 模型快照目录。演示包不含权重，启动时不会下载模型。CPU 转写服务仅监听回环地址，默认端口 8769，可通过 `RETEST_LOCAL_ASR_PORT` 修改。真实转写结果需要回听核对，尤其是中文和中英混杂内容。

## 本地验证

```powershell
& $env:INTERVIEW_PYTHON -X utf8 -B run_tests.py
npm.cmd --prefix apps/web run build
& $env:INTERVIEW_PYTHON -X utf8 -B scripts/asr_api_demo.py --fixtures
```

在装有 Microsoft Edge 的 Windows 上，可以运行以下命令验证长答恢复、录音补传、模拟追问及播放停止。脚本使用合成音频和独立数据目录，测试端口为 15175、15176、15178、18775、18776、18778、18779。结果写入 `.runtime/browser-tests`。

```powershell
npm.cmd --prefix apps/web run test:browser
```

在完整项目的根目录可生成新的本地合成演示包。输出需使用新文件名。

```powershell
& $env:INTERVIEW_PYTHON scripts/export_workbench.py .artifacts/workbench.zip
```
