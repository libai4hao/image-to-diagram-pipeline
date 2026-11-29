# Changelog

## 0.3.3 - Review Fixes

对 0.3.2 复审报告的逐条修复：把「校验器允许、渲染器处理不了」的缺口补齐，并加固提取、合并、批处理与 HTTP 边界。

- **空坐标崩溃**：视觉模型常把可选字段写成 `null`。`x/y/width/height` 为 `null` 时，`int(None)` 会直接抛 `TypeError`。现在 `int_field()` 把 `null`、`NaN`、`±inf` 一律当作“未提供”并回退默认值；校验器同时改为只接受有限数值，`NaN`/`inf` 在校验阶段就报 `GraphValidationError`。
- **带标签的无向边多出箭头**：`render_mermaid` 此前只看是否存在标签就输出 `-->|"rel"|`，忽略了 `directed: false`，与 `collect_warnings()` 的“无箭头”承诺矛盾。现在无向边输出 `---|"rel"|`。
- **保留字节点 ID**：`end`、`graph`、`subgraph`、`style`、`class`、`click` 是 Mermaid 关键字，裸用会破坏流程图。`_mermaid_ids()` 改为统一加 `n_` 前缀，顺带去掉“数字开头”特判，ID 碰撞哈希逻辑保留。
- **Canvas 色值类型**：JSON Canvas 规范要求颜色是字符串。整型 `color: 3` 不再原样输出为数字，`color: null` 也不再写成 `"color": null`，而是省略字段或回退预设色。
- **格式校验前置**：`DiagramPipeline.run()`、`render_file()` 与 `POST /v1/diagrams/convert` 现在先校验 `formats`，传错参数（如 `canvs`）不会先消耗一次计费的视觉模型调用。
- **API Key 泄露**：`PipelineConfig.api_key` 改为 `field(repr=False)`，`repr(config)` 与异常栈不再打印密钥。
- **Authorization 非 ASCII 崩溃**：`secrets.compare_digest` 只接受 ASCII 字符串，非 ASCII 请求头会让鉴权返回 500。比对改为字节级，正常返回 401。
- **ORB 匹配对少于两个邻点**：`knnMatch` 在描述子稀疏时返回单元素列表，原列表推导解包会抛 `ValueError`。抽出 `filter_ratio_matches()`，跳过不足两项的匹配对。
- **提取健壮性**：容忍模型把 JSON 包在 ```json 围栏或前后夹带说明文字（先就地剥离，不额外消耗调用）；首次解析失败时用更严格的系统提示重试一次；HTTP 错误带上响应体摘要，不再被 `raise_for_status()` 丢弃；响应结构异常给出可读报错而非裸 `KeyError`；默认端点指向 `api.openai.com` 且未配 Key 时明确提示 `OPENAI_API_KEY`，不再用 `"ollama"` 占位换来困惑的 401；显式请求了 `kind` 而模型返回其他类型时直接报错。
- **HTTP 状态码语义**：上游提取失败由 422 改为 502，超时为 504，格式/参数错误为 400；未预期异常的 500 响应不再回显 `str(exc)`（原信息可能包含上游地址），改为服务端记录日志。
- **非回环地址保护**：`img2diagram serve` 在未设置 `IMG2DIAGRAM_SERVICE_TOKEN` 时拒绝绑定非 loopback 地址，避免把计费模型变成开放代理。
- **合并模块**：`Image.open` 句柄改为上下文管理；按 EXIF 方向校正；RGBA 透明区域改为合成到白底而不是变黑；`__import__("math")` 换回头部 `import math`。
- **批处理安全**：任务 `id` 拼进输出目录前做路径片段清洗，`../../x` 不再逃出 manifest 目录；重复 `id`、`images` 不是数组、`graph` 不是字符串都会在校验阶段被拒。
- **布局警告**：环状关系图只给了部分坐标时，`collect_warnings()` 用 `all()` 判断导致漏报；现在区分“全部缺坐标（网格回退）”和“部分缺坐标（估算位置可能重叠）”。
- **Canvas 文本转义**：分支卡片文本与矩阵卡片统一 HTML 转义；列表项内的换行折叠为空格，避免破坏 Markdown 列表结构。
- **CLI 收敛**：`cli.py` 不再重复实现提取/渲染/合并，改为薄封装 `DiagramPipeline`；`_slug` 与流水线共用 `slugify()`（此前 CLI 少剔除 `._`，同名标题落盘不一致）；`--format` 不再写死 choices，进程内注册的自定义 renderer 也可用；CLI 合并图路径统一为 `{output_dir}/_work/merged-input.png`，与 API 一致。
- **回归测试**：`tests/test_correctness.py` 与 `tests/test_batch_api.py` 新增 20 项，覆盖空坐标、非有限数、无向标签边、保留字 ID、色值类型、`repr`、格式前置校验、非 ASCII 鉴权、上游 502、批处理路径穿越与重复 ID、ORB 单邻点、JSON 围栏与重试。测试总数 73 → 93。

## 0.3.2 - Correctness & Reliability

纯质量版本：不新增功能模块，只修正确性缺陷、补齐契约校验和回归测试。

- **Mermaid 节点 ID 碰撞**：`node-1` 与 `node_1` 清洗后同名的问题修复。`_mermaid_ids()` 维护 `原始 id → Mermaid id` 映射，冲突时追加原始 id 的短哈希后缀，节点声明与连线统一走映射。
- **Canvas 无向边**：JSON Canvas 的 `toEnd` 默认是 `arrow`，此前 `directed: false` 的边仍带箭头。现在显式写 `toEnd: "none"`，有向边显式写 `toEnd: "arrow"`。
- **环状关系图布局**：拓扑分层无法表达环。新增 `layout.py`：无环图继续按拓扑分层，有环且无坐标时改用简单网格，有坐标时优先用坐标；连线附着方向一律按最终几何计算，不再只看拓扑层级。
- **Schema 契约统一**：`validate_graph()` 现在强制 `schema_version == "1.0"` 与非空 `title`，并校验 `order`（整数）、坐标/尺寸（数值且宽高为正）、颜色（Canvas 1–6 或十六进制）、`shape`、`direction`、`directed`、`uncertain` 等字段；`process`/`graph` 必须带 `edges` 数组。类型错误统一抛 `GraphValidationError`，`child_map()` 不再把 `int`/`str` 混排的 `order` 变成 `TypeError`。
- **文本与颜色转义**：Canvas 矩阵卡片标题与条目、Mermaid 标签统一 HTML 转义；Mermaid 含括号类结构字符的思维导图文本自动加引号；非法十六进制颜色在校验阶段拒绝，渲染器另有安全回退。
- **`uncertain` 转警告**：`PipelineResult.warnings` 不再恒为空，`collect_warnings()` 把未确认内容、无向边、环状网格布局等降级信息汇总，CLI 输出 `WARN:` 到 stderr，HTTP 响应新增 `warnings` 字段，批处理报告沿用。
- **图片 MIME**：按 Pillow 解码出的真实格式判断，扩展名与实际内容不一致时不再向模型谎报 MIME。
- **CLI 参数互斥**：`run` 的 `--offset` 与 `--auto-stitch` 放进同一互斥组。
- **HTTP 并发**：`/v1/diagrams/convert` 的同步模型调用改走 `run_in_threadpool`，不阻塞事件循环。
- **Renderer 扩展名冲突**：注册时检测已被占用的输出后缀（`.md`、`.canvas` 等），避免两个 renderer 覆盖同一文件。
- **Schema 随包分发**：`schemas/graph.schema.json` 增加包内副本 `src/img2diagram/schemas/graph.schema.json`，通过 `package-data` 进入 wheel；测试断言两份内容一致，避免漂移。
- **回归测试**：新增 `tests/test_correctness.py`（24 项）、`tests/test_schema_contract.py`（6 项，含与 JSON Schema 的一致性比对）和 `tests/test_docs_consistency.py`（18 项，文档断言门禁），测试总数 25 → 73。
- **文档与代码一致性**：README 的一级主题名与样例 `graph.json` 对齐（`Linux网络编程`、`Linux系统编程` 去掉多余空格）；README/API 的 Python 示例换行转义多写了一个反斜杠，会打印字面量 `\n`，已修正；API.md 更正 merge 的 `offset` 说明（可省略，省略时走 OpenCV 自动对齐）；WORKFLOW 的类型清单补上 `matrix`。
- 版本文档统一：README、GIT-QUICKSTART、INTEGRATION、API 中残留的 `v0.3.0` / `v0.3.1` 引用更新为 `v0.3.2`。

## 0.3.1 - 依赖分层与元数据修正

- `requests` 从必装依赖改为可选 `extract` 额外依赖：只做 Canvas / Mermaid / 自定义 renderer 导出的项目不必再引入 HTTP 客户端。
- `img2diagram.extract` 在缺少 `requests` 时仍可导入；真正调用提取时抛出 `ExtractionError`，消息指明 `pip install 'image-to-diagram-pipeline[extract]'`，不静默降级。
- `pyproject.toml` 元数据改用 PEP 639：`license = "MIT"` + `license-files`，构建后端提升到 `setuptools>=77`，消除 setuptools 弃用告警。
- 新增回归用例：模拟缺少 `requests` 时提取路径给出可操作报错；另加一条 `__version__` 与 `pyproject` 的 `version` 一致性断言，避免发布漂移。
- `ruff check src tests` 全库清零（原 20 条）：`typing.Tuple/Optional` 改内建泛型、`collections.abc` 导入、`__all__` 排序、冗余 `encode("utf-8")`、嵌套 `if` 合并；两处 `except Exception` 属刻意设计（批处理隔离单任务错误、CLI 顶层收敛退出码），保留并标注原因。
- HTTP 服务 `FastAPI(version=...)` 改为引用包内 `__version__`，不再写死；`File(...)` 默认值提到模块级单例，避免参数默认值里做调用。

## 0.3.0 - Integration & Embedding

- 新增公开 Python API：`DiagramPipeline`、`PipelineConfig`、`PipelineResult`、`load_graph`、`save_graph`、`render_graph`、`render_file`、`convert_images`。
- 统一格式参数，支持 `canvas`、`mermaid`、`both` 和注册的自定义 renderer。
- 新增 Renderer Registry：可由下游项目注册自定义文本导出格式。
- 新增可选 FastAPI HTTP 服务：健康检查、graph JSON 渲染、图片上传提取与导出；支持通过环境变量启用 Bearer Token。
- 新增 JSON Batch Manifest：支持 render-only 与 image-to-diagram jobs、失败报告和 continue-on-error。
- 增强输入校验：文件存在性、图片格式可读性、50 MiB 单图限制；HTTP 上传有单文件与总大小限制。
- 视觉提取增加 timeout / TLS verify 配置项。
- 新增 Python、Node.js、PowerShell、GitHub Actions 接入示例与语言无关 Graph JSON Schema。
- 原有 process / mindmap / matrix 数据结构与三个样例保持兼容。

## 0.2.0

- 新增 2×2 matrix / SWOT Schema、Canvas 和 Mermaid 输出。
- 新增 Linux 路线图、Spring MVC 流程图和 SWOT 样例。
