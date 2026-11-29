# 现有项目接入指南

## 集成方式选择

| 现有项目形态 | 推荐接入方式 | 原因 |
|---|---|---|
| Python 项目 | Python API | 无子进程开销，可直接处理对象和异常 |
| Node.js / Java / .NET | HTTP API | 语言无关，统一部署模型凭据 |
| 已有脚本 / CI 构建 | CLI | 改动小，适合 pre/post-build hook |
| 一次处理多份图 | JSON Manifest + CLI batch | 统一配置、报告成功失败 |
| 需要固定源码版本 | Git submodule / subtree | 仓库版本可审计和锁定 |

## 推荐的分层方式

```text
业务项目 / 文档系统 / CI
          │
          ▼
   Integration Adapter
   Python / HTTP / CLI / Batch
          │
          ▼
     Public Pipeline API
          │
          ├── Extractor（可替换视觉模型）
          ├── Graph Schema（统一中间结构）
          ├── Layout / Renderer（Canvas、Mermaid）
          └── Output Adapter（文件、HTTP 响应、自定义存储）
```

业务系统只应依赖公开 API / HTTP 契约 / CLI 参数，不应复制本项目的内部渲染代码。

## 已有工作流接入位置

1. **输入生成后**：已有系统导出 PNG/JPG 后调用 `pipeline.run()` 或 `img2diagram run`。
2. **人工校对后**：业务系统保存 `graph.json`，以后只调用 `render_graph()` 或 `img2diagram render`，不再重复付出视觉识别成本。
3. **发布前**：通过 batch manifest 将多个图表生成步骤作为 CI job 的一个阶段。
4. **跨语言服务**：集中部署 HTTP API；调用方提交图片或 graph JSON，接收 Canvas / Mermaid 文本。

## 版本与回滚

- 使用 Git tag 或 commit SHA 固定依赖，不要在生产任务中跟踪 `main`。
- 保存源图片、拼接参数和人工校对后的 `graph.json`；渲染产物应可随时重建。
- 升级依赖时执行 `python -m pytest`，并在调用方执行自己的 Graph JSON 合同测试。
- API 契约变化时升级次版本并更新 `docs/API.md`；破坏性 schema 变化应提升 `schema_version`，不要静默改变既有字段语义。

## Git 子模块接入

在消费仓库中固定一个版本：

```powershell
git submodule add https://github.com/YOUR_ORG/image-to-diagram-pipeline.git tools/image-to-diagram-pipeline
git -C tools/image-to-diagram-pipeline checkout v0.3.2
python -m pip install -e .\tools\image-to-diagram-pipeline
```

团队成员初始化仓库时执行 `git submodule update --init --recursive`。也可以使用 subtree 将指定版本合入消费仓库；若不需要修改上游项目，建议使用 submodule 或 Git 依赖锁定。
