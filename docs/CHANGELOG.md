# Changelog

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
