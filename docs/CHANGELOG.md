# Changelog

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
