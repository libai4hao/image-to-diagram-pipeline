# Image-to-Diagram Pipeline

**把截图转成可编辑的流程图 / 思维导图，并导出 Obsidian Canvas 或 Mermaid。**

这是一个通用 Git 项目，不绑定 Spring MVC，也不假设输入一定是线性流程。它把工作拆成独立阶段：

```text
图片 / 多张重叠截图
        │
        ▼
[可选] 拼接、对齐、去除遮挡
        │
        ▼
视觉模型提取节点、层级、箭头与标签（可选还原空间坐标）
        │
        ▼
统一 graph.json（可人工校对、长期保存）
        │
        ├──────────────┐
        ▼              ▼
   Obsidian Canvas   Mermaid
   可自由拖动布局      Markdown 内嵌
```

## 支持的图类型

| 类型 | 典型输入 | 内部表达 | 输出 |
|---|---|---|---|
| `process` 流程图 | Spring MVC 执行流程、审批流程、数据处理链 | 节点 + 有向边 + 边标签 | Canvas、Mermaid `flowchart` |
| `mindmap` 思维导图 / 学习路线图 | 技术学习路线、知识树、课程大纲 | 根节点 + parent-child 层级 | Canvas、Mermaid `mindmap` |
| `graph` 通用关系图 | 系统关系、模块依赖、拓扑图 | 节点 + 关系边 | Canvas、Mermaid `flowchart` |
| `matrix` 矩阵图 | SWOT、四象限、优先级矩阵 | 行列位置 + 象限 + 有序条目 | Canvas 固定 2×2 布局、Mermaid 子图 |

因此，Linux 应用开发学习路线图属于 `mindmap`，不是把每个分支误当成线性流程。

## 本次样例

`samples/linux-roadmap/` 包含两张原始截图、对齐后的合并图、结构化 JSON、Canvas 和 Mermaid 文件。两张截图是同一张导图的平移视图，当前样例使用：

- 第二张相对第一张的偏移：`X=52, Y=207`
- 从第二张源图 `Y=593` 开始优先覆盖，避开第一张底部的视频字幕/控件
- 识别后保留九个一级主题：QT、环境搭建、数据结构及算法、基础入门、Linux网络编程、编程语言、Linux系统编程、设计模式、Makefile

`samples/spring-mvc/` 则保留 Spring MVC 线性执行流程，用来验证 `process` 图类型。`samples/swot-flat-management/` 是第三个样例，验证 `matrix` / `swot` 四象限布局，原始条目按用户图片转录。`samples/mindmap-branches-15/` 是纯 graph 样例（无原始截图），用于覆盖导图超过 9 个一级分支时的 balanced 布局。四个样例共用同一套 CLI 和渲染入口，各图类型使用各自的布局策略。

## Windows 11 安装

需要 Python 3.10 或更新版本。

```powershell
cd image-to-diagram-pipeline
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[extract,auto-stitch,dev]"

# 需要跨语言 HTTP 服务时安装 API 额外依赖：
python -m pip install -e ".[api]"
```

依赖分成两层：`Pillow` 是必装（拼图、读图）；`requests` 属于 `extract` 额外依赖，只有「图片 → graph.json」这一步需要。只用 `graph.json` 导出 Canvas / Mermaid 的项目装 `pip install -e .` 即可，不必引入 HTTP 客户端：

```powershell
python -m pip install -e .
```

## 快速使用

### 1. 拼接重叠截图

手动指定第二张图相对第一张的位置（推荐，确定性更高）：

```powershell
img2diagram merge `
  .\samples\linux-roadmap\inputs\Linux学习路线1.PNG `
  .\samples\linux-roadmap\inputs\Linux学习路线2.PNG `
  --offset 52,207 `
  --prefer-second-from-y 593 `
  --clear-uncovered `
  --crop-bottom 30 `
  -o .\build\Linux路线合并图.png
```

也可以安装 `auto-stitch` 可选依赖后尝试特征点自动对齐：

```powershell
img2diagram merge image-a.png image-b.png --auto --output merged.png
```

`merge` 支持 `-o` / `--output`（必填）、`--offset`、`--auto`、`--prefer-second-from-y`、`--clear-uncovered`、`--crop-bottom`。

自动对齐适用于相同缩放、轻微平移且有充足重叠特征的截图；若截图缩放、旋转或压缩差异大，优先手动提供偏移量。

### 2. 图片提取为统一 graph.json

程序通过 OpenAI-compatible 多模态 Chat Completions API 调用视觉模型。可连接云端服务，也可以连接支持视觉输入的本地服务。

PowerShell 环境变量示例（请替换模型名称和端点）：

```powershell
$env:OPENAI_BASE_URL = "http://localhost:11434/v1"
$env:OPENAI_API_KEY = "ollama"
$env:OPENAI_MODEL = "你的视觉模型名称"

img2diagram extract .\build\Linux路线合并图.png `
  --kind mindmap `
  --title "Linux应用开发学习路线" `
  -o .\build\graph.json
```

要求模型具备图像理解能力。**API 凭据由使用者自行提供；程序不会内置密钥，也不会自动回退到其他云端服务。**

### 3. 从 graph.json 导出格式

```powershell
# 同时生成 .canvas 和 .md（Mermaid）
img2diagram render .\build\graph.json --format both --output-dir .\build\rendered

# 只生成 Canvas
img2diagram render .\build\graph.json --format canvas --output-dir .\build\canvas

# 只生成 Mermaid
img2diagram render .\build\graph.json --format mermaid --output-dir .\build\mermaid
```

### 4. 一条命令跑完整流程

```powershell
img2diagram run `
  .\samples\linux-roadmap\inputs\Linux学习路线1.PNG `
  .\samples\linux-roadmap\inputs\Linux学习路线2.PNG `
  --offset 52,207 `
  --prefer-second-from-y 593 `
  --clear-uncovered `
  --crop-bottom 30 `
  --kind mindmap `
  --title "Linux应用开发学习路线" `
  --format both `
  --output-dir .\build\linux-roadmap
```

`run` 的拼图微调参数只用于恰好两张输入图；使用 `--prefer-second-from-y`、`--clear-uncovered` 或非零 `--crop-bottom` 时，还必须同时提供 `--offset` 或 `--auto-stitch`，否则会明确报错而不是静默忽略。`--clear-uncovered` 需要同时指定 `--prefer-second-from-y`。

## 不依赖视觉模型：直接使用本项目的样例

仓库已经附带人工校对过的样例结构，不需要配置 API 即可立即测试导出：

```powershell
img2diagram render .\samples\linux-roadmap\graph.json --format both --output-dir .\build\linux-roadmap
img2diagram render .\samples\spring-mvc\graph.json --format both --output-dir .\build\spring-mvc
img2diagram render .\samples\swot-flat-management\graph.json --format both --output-dir .\build\swot
img2diagram render .\samples\mindmap-branches-15\graph.json --format both --output-dir .\build\mindmap-15
```

## Obsidian 使用

- `.canvas`：复制到 Obsidian Vault，双击打开；节点是可编辑文本卡片，可拖动、连线、重新布局。
- `.md`：Mermaid 代码块可在 Obsidian 中直接预览；更适合放入知识笔记、版本控制和代码评审。
- `graph.json`：中间标准数据。建议把它当作事实源，人工纠正识别错误后再重新渲染，不要直接把 Canvas/Mermaid 当成唯一源文件。

## 项目结构

```text
image-to-diagram-pipeline/
├── src/img2diagram/
│   ├── cli.py                 # CLI：merge / extract / render / run / batch / serve
│   ├── __main__.py            # python -m img2diagram 入口
│   ├── schema.py              # graph.json 校验、层级处理与图层警告
│   ├── model.py               # 校验后的冻结 Graph/Node/Edge/Quadrant 类型视图
│   ├── cards.py               # 卡片内容单一构造器（布局量高与 Canvas 渲染共用）
│   ├── layout/                # 布局契约与规划器（分层 / 网格 / 罗盘 / 象限）
│   ├── merge.py               # 手动偏移拼图、可选 ORB 自动对齐
│   ├── extract.py             # OpenAI-compatible 视觉模型提取
│   ├── pipeline.py            # 稳定 Python API / 流水线门面
│   ├── registry.py            # 自定义 Renderer 插件注册（实例化注册表）
│   ├── config.py              # 配置优先级解析（TOML/JSON + 环境变量）
│   ├── cache.py               # 内容寻址 graph 缓存（原子写入）
│   ├── fsutil.py              # 原子文本写入（临时文件 + os.replace）
│   ├── imageutil.py           # 透明图压平 + 图像预检（抽取上传与拼图共用）
│   ├── batch.py               # Manifest 批处理
│   ├── api.py                 # 可选 FastAPI HTTP 适配器
│   ├── render_canvas.py       # Obsidian Canvas 渲染
│   ├── render_mermaid.py      # Mermaid mindmap / flowchart / matrix 渲染
│   └── schemas/               # 随包分发的 Graph JSON Schema 副本
├── samples/
│   ├── linux-roadmap/         # 本次两张图的合并学习路线图
│   ├── spring-mvc/            # 流程图样例
│   ├── swot-flat-management/  # SWOT 四象限样例
│   └── mindmap-branches-15/   # 15 个一级分支的导图样例（纯 graph）
├── templates/
│   ├── graph-template-matrix.json
│   ├── graph-template-mindmap.json
│   ├── graph-template-process.json
│   └── graph-template-swot.json
├── docs/                     # Schema / API / Integration / Changelog
├── integrations/             # Python / Node / PowerShell / GitHub Actions 示例
├── schemas/                  # 跨语言 Graph JSON Schema
├── examples/                 # Batch Manifest 示例
├── tests/
├── pyproject.toml
└── README.md
```

## 设计原则

1. **图像不等于结构**：合并后的 PNG 只是来源证据；可编辑结果必须来自结构化节点与关系。
2. **先抽取、后布局**：先保留层级/箭头，再选择 Canvas 或 Mermaid；避免 Mermaid 自动布局强行覆盖原图空间关系。
3. **不同图形使用不同语义**：学习路线图用 parent-child；执行流程图用有向边和边标签；矩阵图用固定位置的象限与有序条目。
4. **不确定内容显式标注**：不静默补全模糊文字，保留 `uncertain` 字段供人工复核。
5. **模型可替换**：只依赖 OpenAI-compatible 多模态接口；本地或云端由使用者配置。

## 当前版本边界

- 目前拼接命令针对两张截图；多于两张时可先逐对合并，后续可扩展成图像集合拼接器。
- 自动对齐是可选的 ORB 平移/轻微旋转估计，不保证适用于缩放差异很大的截图。
- 视觉模型提取质量取决于原图清晰度、遮挡、模型能力；生成 `graph.json` 后建议人工校对。
- Mermaid `mindmap` 适合表达层级，但不能精确固定每个分支的像素坐标；需要空间还原时使用 Canvas。
- `matrix` 当前支持标准 2×2 四象限布局；SWOT 会校验四个象限位置完整且不重复。更复杂的 N×M 矩阵可在后续扩展 schema。
- Canvas 默认把每个一级分支渲染为一个可编辑卡片，分支内部以 Markdown 层级列表呈现；`graph.json` 始终保留每个独立子节点。需要逐节点卡片时用 `LayoutOptions(density="node")`（每个节点一张卡、父子连边），`density="hybrid"` 则只把深度 ≤ `hybrid_depth` 的节点独立成卡（`hybrid_depth` 须为 ≥1 的整数，默认 1），更深的节点只折叠进其最近的独立祖先卡片（每个节点只出现一次；深度恰为 `hybrid_depth` 的卡片折叠其全部后代）。同一套选项在 CLI / HTTP / Manifest 里都用 JSON 传入，例如 `img2diagram render graph.json --layout '{"density": "node"}'`。
- 付费的那一步在 `Extractor` 之后，可通过 `DiagramPipeline(extractor=...)` 换成别的供应商或测试样例，缓存与并发合并由 `CachingExtractor` 包在外面。

## 测试与静态检查

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

以上三条命令都会在 CI（`.github/workflows/ci.yml`）里跑：Linux 上跑 Python 3.10 与 3.13、Windows 上跑 3.13，执行测试与 lint；另有一个 job 构建 wheel 并校验 `py.typed` 与打包进 wheel 的 Graph JSON Schema。包内已带 `py.typed`（PEP 561），下游可直接获得类型信息。

## License

MIT

---

## 其他项目调用与已有流程接入（v0.7.0）

本项目现在提供稳定的公开 Python API、HTTP 服务适配器、批处理 Manifest 和可插拔 Renderer。推荐让业务项目依赖公开接口，而不是复制内部代码。

| 接入方式 | 适用情况 | 入口 |
|---|---|---|
| Python API | Python 服务、脚本、数据/文档流水线 | `from img2diagram import DiagramPipeline` |
| HTTP API | Node.js、Java、.NET、其他语言 | `img2diagram serve`（`--host` / `--port` / `--reload` / `--cache`） |
| CLI | 既有 shell / PowerShell / CI 步骤 | `img2diagram extract` / `render` / `run` |
| Batch Manifest | 一个项目中有多张图或多个子项目 | `img2diagram batch manifest.json` |
| Renderer Plugin | 输出到自有 Wiki、CMS 或其他文本格式 | `register_renderer()` |

### Python API 快速调用

```python
from img2diagram import DiagramPipeline, PipelineConfig

pipeline = DiagramPipeline(PipelineConfig(timeout=240))
result = pipeline.run(
    images=["artifacts/source.png"],
    title="服务处理链",
    kind="process",
    formats=("canvas", "mermaid"),
    output_dir="build/diagrams",
)
print(result.graph_path, result.output_paths)
```

若既有项目已经有 `graph.json`，只需 `load_graph()` + `render_graph()`，无需再次调用视觉模型。可选 HTTP API 通过 `pip install -e ".[api]"` 安装；可通过 `IMG2DIAGRAM_SERVICE_TOKEN` 开启 Bearer Token，安全部署注意事项见 [API 文档](docs/API.md)。

### 安装卡在构建阶段时

如果 `pip install -e .` 长时间停在 setuptools 构建（CPU 占用升高、迟迟不返回），改用非 editable 安装：`pip install .`，或从远端固定版本 `pip install "image-to-diagram-pipeline[extract] @ git+https://github.com/libai4hao/image-to-diagram-pipeline.git@v0.7.4"`。editable 安装只是开发期便利，运行时不需要。

### 批量接入

复制并修改 [examples/workflow-manifest.json](examples/workflow-manifest.json)，把现有流程生成的 graph JSON 或图片路径写入 jobs，然后执行：

```powershell
img2diagram batch .\examples\workflow-manifest.json --root . --report .\build\diagram-report.json
```

CLI 的 Manifest 输入和输出路径默认限制在 Manifest 所在目录内；仓库示例使用 `../samples` 和 `../build`，因此通过 `--root .` 显式信任整个项目根目录。只有在 Manifest 来自可信来源时才应扩大这个根目录；Python API 的兼容语义见 [API 文档](docs/API.md)。

### 接入代码与示例

- [公开 API、异常与数据契约](docs/API.md)
- [已有项目的集成架构、版本固定与接入位置](docs/INTEGRATION.md)
- [Python 内嵌示例](integrations/python_embed.py)
- [Node.js HTTP 示例](integrations/node_http.mjs)
- [PowerShell CLI 示例](integrations/powershell-cli.ps1)
- [GitHub Actions 示例](integrations/github-actions.yml)
- [跨语言 Graph JSON Schema](schemas/graph.schema.json)

### 自定义 Renderer

外部项目可以注册额外格式，不需要 fork 本项目。例如输出到自己的知识库格式：

```python
from img2diagram import register_renderer, render_graph

register_renderer("mywiki", lambda graph: f"# {graph['title']}\n", extension=".wiki.md")
artifacts = render_graph(graph, ("mywiki", "canvas"))
```

注意：当前 `0.7.x` 的公开 API 已作为推荐接入面，但仍处于 `0.x` 阶段。生产项目请锁定 tag/commit，并运行自己的契约测试；不要跟踪 `main`。
