# 多语镜 PolyLens

多语言学习阅读器。读到不懂的地方就问，用「中文讲解 + 目标语原声」的混合语音回答，追问可嵌套，随时回主线，问过的词可收藏进知识库。

> 产品需求与决策沿革见 [docs/PRD.md](docs/PRD.md)。

## 核心能力

- **按需解释**：点原文里任何一个词或句子，得到"先用中文讲清楚，再把目标语原句念一遍（含慢速重放）"的一条音轨
- **混读**：一条讲解里中文和目标语交替出现，不需要你手动切换
- **分支追问**：追问挂在原文的某个词上，可以一层层往下扎，面包屑随时回主线
- **收藏 → 知识库**：收藏的讲解按语种归档，保留原文引用、讲解全文与当时的音频，可重放
- **18 种语言**：中 英 日 韩 印尼 越南 泰 阿拉伯 法 德 西 葡 俄 土耳其 印地 马来 意 斯瓦希里

## TTS 路线（全部零成本）

按顺序尝试，失败自动降级，不打断整段讲解：

| 顺位 | 引擎 | 覆盖 | 说明 |
|---|---|---|---|
| 1 | edge-tts | 74 语种 / 322 音色 | 微软 Edge 朗读接口，免密钥，发音最正，需联网 |
| 2 | Kokoro | 8 语种 | 纯本地，中文 `zf_xiaoxiao`，断网兜底 |
| 3 | Piper | 30+ 语种 | 纯本地，无韩语/泰语 |
| 4 | Windows SAPI | 跟随系统 | 开箱即用，音质最差 |

中文音色是 `zh-CN-XiaoxiaoNeural`，与 Azure 的"晓晓"同源。

## 启动

```powershell
cd polyLens
python -m pip install -r requirements.txt
.\run.ps1
```

浏览器打开 http://127.0.0.1:8765

依赖：Python 3.11+、ffmpeg 在 PATH 里。

> 国内装依赖走镜像：`python -m pip install -i https://mirrors.aliyun.com/pypi/simple -r requirements.txt`

## 不配 LLM Key 也能跑

未填 `LLM_API_KEY` 时自动进入 mock 模式，用内置模板生成讲解脚本，用于验证整条语音链路和界面。

填法：复制 `.env.example` 为 `.env`，或直接设环境变量：

```powershell
$env:LLM_API_KEY="你的key"
$env:LLM_BASE_URL="https://ark.cn-beijing.volces.com/api/v3"
$env:LLM_MODEL="doubao-seed-1-6-flash-250828"
```

## 可选引擎

Kokoro（断网兜底，注意 0.7.x 依赖 numpy 1.26，Python 3.13 上装不了，用 3.11/3.12 更稳）：

```powershell
python -m pip install -i https://mirrors.aliyun.com/pypi/simple torch kokoro soundfile "misaki[zh]"
```

Piper（补小语种）：下载 piper 可执行文件与 onnx 音色模型，模型按 `语言码_地区-名称.onnx` 命名，程序按语言前缀自动匹配。

```powershell
$env:PIPER_EXE="C:\path\to\piper.exe"
$env:PIPER_MODEL_DIR="C:\path\to\voices"
```

## 目录

```
app/            后端
  config.py     配置、语种与音色映射表
  db.py         SQLite 建表
  llm.py        LLM 客户端（含 mock）
  segmenter.py  标签脚本解析（[zh]…[/zh][id rate=-30]…[/id]）
  tts.py        四层合成引擎与降级
  audio.py      逐段合成、响度归一化、拼接、Opus
  main.py       API 与路由
web/            前端（书架 / 阅读 / 知识库）
docs/PRD.md     产品需求文档
data/           数据库与音频缓存（运行时生成，不入库）
```

## 数据流

```
原文段落
  → LLM 输出标签脚本 [zh]…[/zh][id rate=-30]…[/id]
  → 按标签切段，每段路由到对应语种音色合成
  → ffmpeg loudnorm 统一响度，段间插 320ms 静音
  → concat 成一条 Opus 24kbps
  → 缓存 key = 段文本 + 语种 + 语速哈希，相同追问直接命中
```