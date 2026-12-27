# Python API 与 HTTP API

## 稳定性约定

- 面向调用方的稳定入口统一从 `img2diagram` 导入。
- 优先使用 `DiagramPipeline`、`PipelineConfig`、`PipelineResult`、`Graph`、`load_graph`、`save_graph`、`render_graph`；需要替换抽取实现时用 `Extractor` / `ExtractRequest` / `Extraction` / `VisionExtractor` / `CachingExtractor`。
- `src/img2diagram/cli.py`、`render_canvas.py`、`render_mermaid.py` 等实现模块不是稳定扩展点；自定义集成不要依赖 CLI 私有函数。
- API 遵循语义化版本：`0.x` 仍允许次版本增加或调整接口；升级时应锁定 tag/commit 并运行调用方测试。

## 安装为其他 Python 项目的依赖

只在已有 `graph.json` 上做导出（Canvas / Mermaid / 自定义 renderer）时，核心包即可：

```powershell
python -m pip install "image-to-diagram-pipeline"
```

需要「图片 → graph.json」的视觉提取时再加 `extract` 额外依赖：

```powershell
python -m pip install "image-to-diagram-pipeline[extract]"
```

从 Git 仓库安装（将组织和仓库地址替换为实际地址）：

```powershell
python -m pip install "image-to-diagram-pipeline[extract,api] @ git+https://github.com/YOUR_ORG/image-to-diagram-pipeline.git@v0.7.4"
```

也可以使用 Git submodule，将本仓库固定到某个 tag 或 commit，再执行 `pip install -e ./vendor/image-to-diagram-pipeline`。

未安装 `extract` 时，包仍可导入并完成渲染；调用提取会抛出提示安装项的 `ExtractionError`，不会静默降级。

## Python：直接在现有流程里调用

```python
from pathlib import Path
from img2diagram import DiagramPipeline, PipelineConfig

pipeline = DiagramPipeline(PipelineConfig(timeout=240))
result = pipeline.run(
    images=[Path("artifacts/source-diagram.png")],
    title="服务处理链",
    kind="process",  # auto / process / mindmap / graph / matrix
    formats=("canvas", "mermaid"),
    output_dir=Path("artifacts/diagrams"),
)
print(result.graph_path)
print(result.output_paths)
```

当已有流程已经得到 `graph.json` 时，不需要再次请求视觉模型：

```python
from img2diagram import load_graph, render_graph

graph = load_graph("docs/diagrams/graph.json")
artifacts = render_graph(graph, ("canvas", "mermaid"))
```

`render_graph` 只生成内存字符串，不读写文件；适合 Web 后端、编辑器插件和自定义存储。

落盘文件名是 `<slug>.<扩展名>`：`slug` 由 `title`（或显式 `basename`）清洗而来，超过 60 字符时截断并追加原值的 6 位哈希，因此长标题不会撞上 Windows/POSIX 的文件名上限，不同标题也不会静默落到同一文件。目标已存在时会覆盖，并在 `warnings` 里写明「产物已覆盖：<文件名>」。落盘的 graph 文件在未指定 `basename` 时名为 `graph.json`，指定 `basename` 时名为 `<slug>.graph.json`，覆盖已有 graph 文件同样会追加「产物已覆盖」告警。指定 `merge` 时，拼接图写在 `<output_dir>/_work/merged-<hash>.png`：按「输入文件大小/时间 + 拼接参数」内容寻址，同一组截图重复运行复用一份，目录只保留最近 5 份。

## 布局契约与选项（0.4.0 引入）

所有渲染器消费同一份布局结果。布局入口只有一个：

```python
from img2diagram import layout, LayoutOptions, render_graph

plan = layout(graph, LayoutOptions(fit="grow", coordinates="auto"))
print(plan.strategy)  # layered / grid / manual / pinned / compass / balanced / tree / quadrants
print(plan.boxes["a"])  # Box(x, y, w, h)，最终盒，含自动增高
print(plan.warnings)  # 布局层自己产出的降级说明
artifacts = render_graph(graph, ("canvas",), layout_options=LayoutOptions.compat())
```

`DiagramLayout` 字段：`kind`、`strategy`、`boxes`（node/quadrant id → `Box`）、`edges`（`EdgePlan`，含 `from_side`/`to_side`，mindmap 树边另带 `from_id`/`to_id`）、`bounds`、`warnings`、`density`，以及分层专用的 `levels`（node → 层号）、`direction`（LR/RL/TB/BT）、`back_edges`（被当作回边绘制的边下标集合）、`cycle`（检测到环时为 `True`）。`render_graph` 对每份 graph 只算一次布局，共享给所有需要布局的渲染器。

关键 `LayoutOptions`：

- `fit`：`grow`（默认，高度 = max(显式 height, 文本度量高度)）或 `strict`（严格用显式尺寸，溢出只告警）。
- `coordinates`：`auto`（默认，无坐标自动 / 全坐标 manual / 部分 pinned）、`manual`、`pinned`（显式节点固定为障碍，其余沿交叉轴避让）、`strict`（部分坐标抛 `GraphValidationError`）。
- `density`：导图卡片粒度，`branch`（默认，一级分支一张卡）、`node`（每节点一张卡，父子连边）、`hybrid`（`hybrid_depth` 须为 ≥1 的整数，默认 1；深度 ≤ `hybrid_depth` 独立成卡，更深的节点只折叠进其最近的独立祖先卡片；每个节点只出现一次）。
- `align` / `crossing_min`：层内对齐与交叉最小化，默认居中 + 开启。
- `cycle_backedge_ratio`：回边占比超过该阈值（默认 0.3）退回网格，否则分层 + 回边回路。
- `max_side_edges` / `vary_parallel_edges` / `long_edge_channels`：边侧分摊、平行边旋转、长边通道占位。
- `text_scale`：文本度量安全系数的微调倍率。

其余为几何常量（`origin`、`gutter_main`/`gutter_cross`、`grid_gutter`、`node_size`、`matrix_origin`/`matrix_gutter`/`matrix_size`、`channel_width`、`max_crossing_nodes`、`mindmap_branch_width`/`mindmap_gutter`/`mindmap_hgap`），默认值经样例校准，一般无需调整。

同一套选项也能以 JSON 传入，Python / CLI / HTTP / Manifest 四个入口共用（`LayoutOptions.to_dict()` ↔ `LayoutOptions.from_dict()`）：

```python
from img2diagram import LayoutOptions

options = LayoutOptions.from_dict({"density": "node"})  # 只写要改的键，其余取默认
pipeline.render(graph, layout_options=options)
pipeline.render(graph, layout_options={"density": "node"})  # 直接给 dict 等价
```

`from_dict` 拒绝未知键（`{"densitiy": "node"}` 报错而不是静默忽略）、类型错误（`"crossing_min": 1`）和越界值（`cycle_backedge_ratio` 只能在 0–1 之间），因此写错选项不会悄悄退回默认几何。

`LayoutOptions.compat()` 复现 0.4 之前的旧版几何（start 对齐、关闭交叉最小化与边侧分摊、环图全退网格），用于需要与旧输出逐字节一致的场景。文本度量默认用启发式 `HeuristicMeasurer`；可选 `FontMeasurer(font_path)` 用 Pillow 精确度量，布局与渲染共用同一实例。旧 `LayoutPlan` / `plan_positions` 仍可用，但会发出 `DeprecationWarning`。

## 格式能力矩阵

每个渲染器（更准确地说，每个「渲染器 × 图类型」组合）都会声明自己能**无损**渲染哪些字段；不在能力集合里的字段按降级表保留，不允许静默丢弃。

```python
from img2diagram import get_renderer
from img2diagram.render_mermaid import capabilities, degradations

get_renderer("canvas").capabilities  # {'label','description','edge_label','coordinates','undirected'}
capabilities("mindmap")  # {'label','hierarchy'} —— 不含 description
degradations("mindmap")  # {'description': '无损：输出为『备注：』子叶子'}
```

Canvas 节点是纯文本卡片，JSON Canvas 没有形状概念，因此 `shape` 不在 Canvas 能力集合内（仅 Mermaid 声明 `shape`）；写入 `shape` 的 graph 渲染成 Canvas 时会退化为普通卡片，需要形状时请用 Mermaid。

内置能力表：

| kind | 无损字段 | 降级 |
| --- | --- | --- |
| mindmap | label、hierarchy | description → 「备注：」子叶子（无损） |
| process / graph | label、shape、edge_label、undirected | description → 并入标签，超 160 字截断并告警（有损） |
| matrix | quadrant、items | 条目 description → 并入条目标签，超 160 字截断并告警（有损） |

表与实际渲染行为绑定：降级代码读同一张表，改表即改行为，测试会校验两者一致。第三方渲染器可通过 `register_renderer(..., capabilities=frozenset({...}))`（或 `RendererRegistry.register`）声明自己的能力。

## 提取结果与请求意图的一致性（reconcile）

提取之后、校验之前会执行一次 `reconcile()`，把请求里明确给出的信息与模型返回对齐，规则固定：

- 硬约束：`kind`、`matrix_type` 不一致直接报错（不静默改类型，也不额外付费重试）。
- 软约束：`title` 用户显式给出时覆盖模型结果并告警「标题已按请求覆盖」；`direction` 请求指定则覆盖，与原值不同时告警「方向已按请求覆盖：LR → TB」；mindmap 同级 `order` 缺失时，同级已有显式序号则接在该级最大序号之后并告警「缺少 order，已接在本级最大序号之后」，同级没有显式序号则按输入顺序（下标）补齐；`order` 重复时告警「已按输入顺序理解」。
- 仅 JSON 解析失败沿用一次更严格提示词的重试，其余情况不重试。上游返回 `finish_reason=length`（撞到 `max_tokens` 上限）时直接报「输出超长、请拆图或减少内容」，不再把截断的 JSON 当成解析失败再付费重试一次；`finish_reason=content_filter` 同样直接失败。

## 提取接缝（Extractor）

`run()` 不直接调模块级函数，而是交给一个 `Extractor`：`VisionExtractor` 是默认实现（一次兼容 OpenAI 的多模态调用），`CachingExtractor` 把缓存与 single-flight 套在任意实现外面。`ExtractRequest` 承载一次请求的全部意图，`Extraction` 返回已对齐、已校验的 graph。

```python
from img2diagram import DiagramPipeline, ExtractRequest, Extraction


class FixtureExtractor:
    """不联网的抽取实现：换供应商、注入测试样例、做灰度都从这里接。"""

    def extract(self, request: ExtractRequest) -> Extraction:
        assert request.kind in {"auto", "process", "mindmap", "graph", "matrix"}
        return Extraction(graph=my_graph, warnings=["来自固定样例"])


result = DiagramPipeline(extractor=FixtureExtractor()).run(["diagram.png"], output_dir="build")
```

契约：`extract()` 返回的 graph 必须已经满足请求（reconcile 过、可校验）；`Extraction` 在构造时把它校验并转成 `Graph`，所以返回原始 dict 也可以，下游只负责布局与渲染。`DiagramPipeline(config, cache=..., extractor=...)` 时缓存包在注入的实现外面，键由图片字节、请求意图（含 `include_coordinates`）、实际生效的端点/模型和抽取指纹共同决定；`pipeline.extract()` 默认直连底层实现、不读缓存；显式传 `use_cache=True` 且 pipeline 配置了 `cache=` 时改走缓存/single-flight（CLI 的 `run`/`extract`/`batch`、`run()` 与启用缓存的服务端 HTTP `/convert` 都走同一条统一提取入口；`run_manifest(..., cache=...)` 传入缓存或注入带缓存的 `pipeline` 时才命中缓存）。`include_coordinates`（默认 `False`）控制是否让视觉模型估节点坐标：默认不要求坐标，模型若仍输出 `x/y/width/height` 会被剥离，布局按结构自动计算；只有需要还原原图位置时才显式开启。该参数计入缓存键与抽取指纹，提示词默认变化会使旧抽取缓存整体失效一次。

迁移提示：0.6 起 `run()` 通过 `Extractor` 而不是 `DiagramPipeline.extract()` 取图，子类若重写了 `extract()` 请改用 `extractor=` 注入，否则 `run()` 不会走那段逻辑。

## 配置、缓存与并发（0.5.0 引入）

配置按固定优先级合并：显式参数 > CLI 参数 > `IMG2DIAGRAM_*` 环境变量 > `OPENAI_*` 环境变量 > 配置文件 > 默认值。

```python
from img2diagram import PipelineConfig

config, provenance = PipelineConfig.from_sources(
    cli={"model": "vision-model"},
    file={"base_url": "http://127.0.0.1:11434/v1", "api_key_env": "MY_KEY"},
)
```

配置文件支持 TOML（Python 3.10 需 `tomli`，已作条件依赖）或 JSON；文件中不存明文密钥，只用 `api_key_env` 指向环境变量名。`run` 与 `extract` 提供 `--config / --base-url / --model / --timeout / --no-verify-tls / --show-config`，`--show-config` 打印各项取值来源（密钥脱敏）。

缓存只存通过校验的 graph JSON，键为 sha256(带长度边界的图片字节 + 规范化参数)，参数包含抽取指纹（`extraction_fingerprint()`：system prompt、用户侧指令模板、`MAX_EDGE`/`MAX_TOKENS` 一起哈希）、`kind`、`title`、`direction`、`matrix_type`、`include_coordinates` 以及实际生效的端点和模型，因此改动提示词、图像上限或请求约束都不会命中旧结果；命中时先重新校验，坏条目按未命中处理并被新结果覆盖。渲染产物不缓存，布局改进无需失效缓存。`DiagramPipeline(config, cache=DirCache(...))` 启用，缓存目录默认 Windows 下为 `%LOCALAPPDATA%\img2diagram\Cache`、其他平台为 `$XDG_CACHE_HOME/img2diagram`（未设置时为 `~/.cache/img2diagram`），可用 `IMG2DIAGRAM_CACHE_DIR` 指定；CLI `run`、`extract` 与 `batch` 默认开启，`run`/`extract` 支持 `--no-cache` 与 `--force-refresh`，`batch` 支持 `--no-cache`（单任务强制刷新用任务字段 `force_refresh: true`）；HTTP 服务默认关闭缓存，`img2diagram serve --cache`（等价于 `IMG2DIAGRAM_HTTP_CACHE=1`）或 `create_app(cache=DirCache(...))` 才开启，按上传图片字节寻址。改预处理（例如大图缩放后的 JPEG 编码）不会改变缓存键：旧缓存条目仍按原始图片字节命中，只有拼图产物字节变化会让对应 `merge` 任务失效一次。长期运行的机器不会让缓存无限增长：写入时先删过期条目（`IMG2DIAGRAM_CACHE_TTL`，默认 30 天），再按最旧优先淘汰到 `IMG2DIAGRAM_CACHE_MAX_ENTRIES`（默认 512）以内，两项都设 0 表示不限制；清理只针对缓存根目录下的 `*.json`，读命中不走目录扫描。同一进程内，同键并发请求由 `CachingExtractor` 合并成一次上游调用，其余请求等锁后直接读缓存；失败也会在这批请求间共享同一个异常，避免上游故障时变成 N 倍计费（需要重试请重新发起调用）。锁表只淘汰空闲锁，不会移除仍在使用的锁。

并发护栏由 `UpstreamLimiter` 承担：同时上游调用数（`IMG2DIAGRAM_MAX_CONCURRENCY`，默认 2）、排队上限（`IMG2DIAGRAM_QUEUE_TIMEOUT`，默认 30s）。limiter 是显式对象，`UpstreamLimiter(limit, queue_timeout)` 可自建，`VisionExtractor(config, limiter=...)` 可注入，因此同进程里两个 pipeline 可以有不同上限，测试也不必和全局状态打交道；省略时用 `UpstreamLimiter.from_env()`，并在**构造时**（而不是导入时）读环境变量。`slot(wait=0)` 非阻塞，满员立刻抛 `ExtractBusy`；HTTP `/convert` 正是用它做准入，饱和时直接 503 + `Retry-After`，不再占着线程池线程排队。单次请求最多 4 张图、单文件不超过 50 MiB、总像素上限 40MP、长边超过 2048 先缩放再发送、上游 `max_tokens` 上限 8192、响应体不超过 4 MiB。所有重试共享同一个超时截止时间。

注册表：`RendererRegistry` 为实例（`child()` 继承、`freeze()` 冻结快照），HTTP 启动时先 `load_plugins()` 完成 entry-point 发现，再冻结子副本（先冻结会让惰性注册的插件全部记成加载失败）。`RendererSpec` 字段为 `name`、`extension`、`render`、`builtin`、`wants_layout`（`True` 时以 `render(graph, layout)` 调用）、`accepts_warnings`（`True` 时以 `render(graph, warnings=list)` 调用）、`capabilities`（该格式可无损渲染的字段集合）。entry-point 插件（组名 `img2diagram.renderers`）惰性加载，单个插件失败只记入 `load_errors`，在被请求时才报错，其余格式不受影响。模块级的 `register_renderer` / `unregister_renderer` / `list_renderers` 是进程级便利接口，转调 `DEFAULT_REGISTRY`，签名与行为不变；需要隔离的服务应自己持有 `RendererRegistry` 实例。

环境变量在进程内首次读取后缓存：`IMG2DIAGRAM_MAX_CONCURRENCY`、`IMG2DIAGRAM_QUEUE_TIMEOUT` 在构造 `UpstreamLimiter` 时读取（默认 pipeline 在创建时构造），改值需要重启进程或新建 pipeline。

## 命令行：作为现有任务的子进程

```powershell
img2diagram render .\docs\diagrams\graph.json --format both --output-dir .\build\diagrams
if ($LASTEXITCODE -ne 0) { throw "Diagram rendering failed" }
```

布局选项从 0.6 起也能在命令行指定，取值与 Python 的 `LayoutOptions` 完全一致；也可以写成 `@layout.json` 从文件读取：

```powershell
img2diagram render .\docs\diagrams\graph.json --layout '{"density": "node"}' --output-dir .\build\diagrams
```

`run` / `extract` 还接受 `--direction LR|RL|TB|BT`、`--matrix-type generic|swot` 和 `--include-coordinates`（默认关闭，仅需还原原图位置时显式开启），与 HTTP 表单字段同名同义。`extract` 与 `run` 一样默认使用本地缓存，支持 `--no-cache` 和 `--force-refresh`。

## 批处理 Manifest

`img2diagram batch examples/workflow-manifest.json --root .` 可在一个现有构建任务中渲染多个已有 graph JSON。Manifest 中的相对路径以 Manifest 所在目录为基准；单个任务可指定 `graph`（只渲染）或 `images`（视觉提取并渲染）。失败默认停止；添加 `--continue-on-error` 可继续其他任务并在报告里列出错误。

`images` 任务默认启用与 `run` 相同的本地缓存（目录由 `IMG2DIAGRAM_CACHE_DIR` 决定），加 `--no-cache` 关闭；任务内 `force_refresh: true` 仍表示强制重新提取。`--workers N`（默认 1）让多个任务并发执行，实际线程数不超过上游并发名额（`IMG2DIAGRAM_MAX_CONCURRENCY`，默认 2）；自定义 `extractor` 没有 limiter 时不设上限。并发时结果仍按 Manifest 顺序写入报告；任一任务失败且未加 `--continue-on-error` 时不再提交新任务，已在执行的任务跑完后记入报告，其余计入 `skipped`。任务数、节点/边规模与单任务输出目录见下方上限说明；两个任务的最终输出目录相同（包括显式 `output_dir` 与另一个任务的默认 `build/<id>` 撞车，以及相对路径与绝对路径写法指向同一目录）时，会先把所有任务的最终目录按 Manifest 所在目录解析成绝对路径再比较，相同则自动退回串行，避免并发互踩产物。

批处理报告默认写到 Manifest 同目录的 `batch-report.json`（`--report` 可覆盖），每完成一个任务就原子落盘一次（`complete: false`），全部结束后再写最终版（`complete: true`），中途中断也能看到已完成任务与产物路径。加 `--resume` 时读取已有报告，对 `id` 相同、任务定义哈希（`job_hash`）一致且产物文件仍存在的 `success` 条目直接复用（条目标记 `resumed: true`），其余任务才重新执行；报告不属于当前 Manifest 会直接报错。每个任务对可重试错误（429/5xx/超时/网络中断，即异常的 `retryable=True`）按 `--retries N` 做指数退避重试（默认 2 次，上限 30 秒，带少量抖动），输入错误、解析失败、输出超长等确定性错误不重试；报告中每个任务记录 `attempts`。`run_manifest(..., report_path=..., resume=True, max_retries=..., retry_backoff=...)` 提供同一能力（Python API 默认 `max_retries=0`，CLI 默认 2）。

CLI 的 `graph`、`images` 和 `output_dir` 路径默认必须解析在 Manifest 所在目录内，拒绝 `../` 和目录外绝对路径；可信 Manifest 可用 `--root <目录>` 显式扩大允许范围。Python API 对应参数是 `run_manifest(..., allowed_root=...)`；为了兼容旧调用，Python API 省略该参数时仍按可信 Manifest 处理，不做路径围栏，新集成应显式传入允许根目录。Manifest 文件上限 8 MiB，任务数上限 10000。

任务 `id` 在拼进默认输出目录（`build/<id>`）前会清洗成单个路径片段；重复 `id`、`images` 不是数组、`graph` 不是字符串都会在执行前被拒。上面示例的 `../build` 输出位于 Manifest 目录之外，运行时需配合 `--root .`（或把输出改到 Manifest 目录内）。

任务字段：`id`、`graph` 或 `images`、`title`、`kind`、`formats`、`basename`、`output_dir`、`merge`；`images` 任务另支持 `direction`、`matrix_type`、`force_refresh`（布尔）、`include_coordinates`（布尔，默认 `false`）；所有任务都可带 `layout`（与 CLI `--layout` 同一份 JSON 对象），因此 `density=node` 这类 0.5.0 的布局能力在批处理里同样可用。

```json
{
  "manifest_version": 1,
  "jobs": [
    {
      "id": "architecture",
      "graph": "./architecture/graph.json",
      "formats": ["canvas", "mermaid"],
      "output_dir": "../build/architecture",
      "layout": { "density": "node" }
    },
    {
      "id": "new-diagram",
      "images": ["./screenshots/diagram.png"],
      "kind": "auto",
      "title": "Imported diagram",
      "direction": "TB",
      "formats": ["mermaid"],
      "output_dir": "../build/new-diagram"
    }
  ]
}
```

如果任务包含 `merge`，要求恰好两张图片；`offset` 可以省略，省略时用 OpenCV 自动对齐（需安装 `auto-stitch` 额外依赖），也可以显式给出。`merge` 必须是 JSON 对象，未知键（如把 `offset` 误写成 `offest`）会在调用视觉模型之前直接报错并列出合法选项（`offset`、`prefer_second_from_y`、`clear_uncovered`、`crop_bottom`、`background`），不会静默忽略。拼图拒绝覆盖任一输入文件，单图限制 50 MiB / 40MP，合并画布限制 80MP，输出采用临时文件加原子替换。

```json
"merge": { "offset": [52, 207], "prefer_second_from_y": 593, "clear_uncovered": true, "crop_bottom": 30 }
```

## HTTP：供 Node / Java / .NET 等其他语言调用

安装可选依赖并启动本地服务：

```powershell
python -m pip install -e ".[api]"
# 可选：设置服务端 Bearer Token 后保护所有 /v1 路由
$env:IMG2DIAGRAM_SERVICE_TOKEN = "替换为足够长的随机令牌"
img2diagram serve --host 127.0.0.1 --port 8765
# 可选：缓存 /v1/diagrams/convert 的提取结果（默认关闭）
img2diagram serve --host 127.0.0.1 --port 8765 --cache
```

健康检查：`GET /health`（公开）

设置 `IMG2DIAGRAM_SERVICE_TOKEN` 或在 Python `create_app(service_token="...")` 传入后，所有 `/v1/*` 接口都必须携带 `Authorization: Bearer <token>`（认证方案名大小写不敏感，token 恒定时比较）；未设置时不启用应用层认证。远程部署还应配合 HTTPS、反向代理限流与网络访问控制。

### 已有 graph JSON：`POST /v1/diagrams/render`

请求：

```json
{
  "graph": { "schema_version": "1.0", "title": "...", "kind": "..." },
  "formats": ["canvas", "mermaid"],
  "layout": { "density": "node" }
}
```

`layout` 可选，取值同 `LayoutOptions`；写错键或类型返回 `422`。图规模统一受校验上限约束：节点 ≤ 5000、边 ≤ 10000、象限条目合计 ≤ 5000（`schema.py` 的 `MAX_GRAPH_NODES` / `MAX_GRAPH_EDGES` / `MAX_MATRIX_ITEMS`），超限返回 `422`，CLI 与 Manifest 同样拒绝；这避免 8 MiB 请求体塞进超大规模图后拖慢布局（部分坐标避让仍超线性）。

响应：`{"graph": {...}, "artifacts": {"canvas": "...", "mermaid": "..."}, "warnings": ["..."]}`

### 上传图片：`POST /v1/diagrams/convert`

使用 `multipart/form-data`，字段：

- `files`：一个或多个图片文件（同名重复字段）
- `title`：可选标题
- `kind`：`auto`、`process`、`mindmap`、`graph` 或 `matrix`
- `formats`：逗号分隔的 `canvas,mermaid`
- `direction`：可选，`LR`、`RL`、`TB` 或 `BT`（process / graph 生效）
- `matrix_type`：可选，`generic` 或 `swot`（matrix 生效）
- `include_coordinates`：可选，`true/false`（默认 `false`）；开启后才要求模型估节点坐标，非法值返回 `400`
- `layout`：可选，布局选项的 JSON 字符串，例如 `{"density": "node"}`；解析或校验失败返回 `400`

响应包含 `graph`、各格式 artifact 文本和 `warnings`。视觉模型调用是同步阻塞的，路由内通过 `run_in_threadpool` 交给线程池执行，避免并发请求互相堵住事件循环；调用方负责将结果写到自己的存储。上游槽位以非阻塞方式申请：并发满时立刻返回 `503` 与 `Retry-After`，不会让 `/convert` 占着线程排队几十秒、把 `/render`、`/health` 这些廉价端点饿死。

**安全边界：** 默认只绑定 `127.0.0.1`。`img2diagram serve` 在未设置 `IMG2DIAGRAM_SERVICE_TOKEN` 时拒绝绑定非 loopback 地址，避免把计费模型变成开放代理。不要直接把无认证服务暴露到公网；远程部署前应增加身份认证、访问控制、请求体限制、速率限制和 HTTPS。视觉模型 API Key 只放在服务端环境变量，不能由浏览器或客户端传入。

**部署局限：** 每个 `UpstreamLimiter` 只约束自己所在的进程，多 worker 部署时总并发 = workers × `IMG2DIAGRAM_MAX_CONCURRENCY`，请在 nginx 用 `limit_req` 兜底（例如 `limit_req_zone $binary_remote_addr zone=diagram:10m rate=2r/s;` 加 `limit_req zone=diagram burst=4 nodelay;`）。线程池里的上游调用无法被客户端断开取消，只能靠 `timeout` 兜底。

## 错误处理

稳定异常基类为 `PipelineError`，包含 `InputError`、`ExtractionError`（超时为其子类 `ExtractionTimeout`）和 `RenderingError`。文件路径、模型网络和结构校验错误都会向调用方抛出异常；调用方应记录任务 ID、输入来源和错误内容，不要静默吞错。

`ExtractionError` 带两个分类字段，调用方不必解析文案就能决定是否重试：`retryable`（上游 429/5xx、网络中断、超时为 `True`；401/403/404、返回类型不符、输出被截断为 `False`）与 `status_code`（有上游 HTTP 响应时的状态码，否则 `None`）。`ExtractionTimeout`、`ExtractionBusy` 天然 `retryable=True`。

`formats`、`kind` 等廉价参数在调用视觉模型之前校验：格式写错（例如 `canvs`）会立刻抛 `InputError`，不会先产生一次计费请求。

HTTP 层的状态码约定：

- `400`：请求参数或格式非法（`formats` 未知、文件为空、`kind`/`direction`/`matrix_type`/`include_coordinates` 取值不对、图片数量或像素超限、convert 的 `layout` 无法解析）
- `401`：Bearer Token 缺失或不匹配
- `413`：请求体超过 8 MiB（render）或 64 MiB（convert），或单文件超过 20 MiB / 总量超过 60 MiB
- `422`：Graph JSON 结构校验失败（含节点/边/象限条目超过规模上限），或 `layout` 选项非法（render）
- `502`：上游视觉模型返回错误（只返回状态码和脱敏端点，不回显响应体或凭据）
- `503`：本进程上游并发已满（`Retry-After: 5`），或上游限流 HTTP 429（`Retry-After: 10`）
- `504`：上游视觉模型超时（`Retry-After: 5`）
- `500`：未预期异常，只返回 `Internal server error`，详细信息仅记录在服务端日志

`/convert` 会把上游状态码放在 `X-Upstream-Status` 响应头里；可重试的失败同时带 `Retry-After`。客户端应按头退避，不要靠重试 401/403。

`PipelineResult` 包含 `graph`、`artifacts`、`output_paths`、`graph_path`、`merged_image`、`merge_offset` 和 `warnings`；`to_dict(include_artifacts=False)` 可用于日志或 HTTP 响应。

## 图模型（Graph，0.7.0 引入）

`graph.json` 是无类型 JSON。`model.py` 把它一次性校验并解析成冻结的 `Graph`（以及 `Node` / `Edge` / `Quadrant`），渲染器此后读类型化字段；布局仍按 mapping 读取几何字段，`int_field` 统一处理 `null`。

```python
from img2diagram import Graph

graph = Graph.from_dict(raw_dict)  # 校验 + 解析，只做一次
graph.title, graph.kind, graph.direction
graph.nodes[0].label, graph.nodes[0].width_or(430)
graph.children()  # 同级分组，按 order 排序
graph.to_dict()  # 新的、可直接 json.dumps 的字典
```

三条约定：

- **只校验一次**。`Graph.from_dict()` 走 `validate_graph`；已是 `Graph` 的实例再次传入任何入口都直接复用（`Graph.coerce`），不重复校验。`render(raw_dict)` 因此只校验 1 次，`render(Graph)` 则 0 次。
- **不可变**。`reconcile()` 不再原地改写输入，而是返回调整后的副本；`Extraction.graph` 是不可变的 `Graph`。缓存命中因此不需要再深拷贝一份才敢交给下游。
- **仍然是 mapping**。`graph["nodes"]`、`node.get("order")`、`dict(graph)` 全部照旧可用，`graph == raw_dict` 也成立——为的是让按字典写的旧代码继续工作。

下面这些入口同时接受 `Graph` 与原始 dict：`render_graph()`、`DiagramPipeline.render()`、`render_file()`、`save_graph()`、`layout()`、`Graph.coerce()`。`DiagramPipeline.extract()` 返回 `Graph`，`PipelineResult.graph` 仍是可直接序列化的 dict。

迁移提示（0.7.0 起的破坏性变更）：

- 传给 renderer 的 `graph` 现在是 `Graph`。按字典读字段的代码不用改；`isinstance(graph, dict)` 与 `json.dumps(graph)` 需要换成 `graph.to_dict()`。
- 自定义 `Extractor` 可以继续返回 `Extraction(graph=原始 dict)`，`Extraction` 会校验并转成 `Graph`；不合法的文档在那里抛 `ExtractionError`。

## 自定义输出格式（Renderer Plugin）

其他项目可以在进程启动时注册自己的导出器，不需要修改本项目：

```python
import json

from img2diagram import register_renderer, render_graph


def render_mywiki(graph) -> str:
    # graph 是 Graph：既能 graph["kind"] 这样按字典读，也能用 graph.kind
    return f"# {graph.title}\n\nKind: {graph.kind}\n"


def render_debug_json(graph) -> str:
    return json.dumps(graph.to_dict(), ensure_ascii=False)


register_renderer("mywiki", render_mywiki, extension=".wiki.md")
artifacts = render_graph(graph, formats=("mywiki", "canvas"))
```

注册名会成为 `formats` 参数名，`extension` 决定落盘后缀。自定义 renderer 只接收已通过校验的 `Graph`（mapping 兼容，序列化用 `to_dict()`），并返回文本；如需二进制输出，请由调用项目自行写入文件或在项目侧包装输出适配器。自定义注册表是当前 Python 进程级状态，适合应用启动时注册，不建议在并发请求中动态增删。

## Batch Manifest 返回码

`img2diagram batch` 默认遇到首个错误就停止；`--continue-on-error` 会继续跑完剩余任务。报告包含顶层 `manifest`、`total`、`succeeded`、`failed`、`skipped`、`resumed`、`complete` 和逐任务结果（含 `attempts`、`job_hash`，失败任务带 `error`）。CLI 在存在失败任务时返回退出码 `2`，方便 CI 判断失败；完整报告仍会保留已完成任务的产物路径。

## 批处理并发

`run_manifest(..., workers=N)` / `img2diagram batch --workers N` 并行执行任务，默认 1（串行）。实际线程数不超过上游并发名额（`IMG2DIAGRAM_MAX_CONCURRENCY`，默认 2）；清单里有两个任务的最终输出目录解析成绝对路径后相同（包括默认 `build/<id>`、显式 `output_dir`、相对与绝对路径写法）时退回串行。未开 `--continue-on-error` 时，首个失败后不再开始新任务，已在途的任务会跑完并记入报告。
