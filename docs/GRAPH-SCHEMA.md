# graph.json 结构说明

当前 schema 版本：`1.0`

## 思维导图 / 学习路线图

```json
{
  "schema_version": "1.0",
  "title": "学习路线",
  "kind": "mindmap",
  "root": "root",
  "nodes": [
    {"id": "root", "label": "学习路线", "parent": null},
    {"id": "branch-a", "label": "基础知识", "parent": "root", "order": 1},
    {"id": "topic-a1", "label": "基本概念", "parent": "branch-a", "order": 1}
  ],
  "uncertain": []
}
```

`parent` 表示层级，`order` 表示同级节点顺序。一级主题可以携带 `color`（Obsidian Canvas 颜色编号 1–6）。

## 执行流程图

```json
{
  "schema_version": "1.0",
  "title": "处理流程",
  "kind": "process",
  "direction": "LR",
  "nodes": [
    {"id": "input", "label": "输入", "shape": "pill"},
    {"id": "worker", "label": "处理器"},
    {"id": "output", "label": "输出"}
  ],
  "edges": [
    {"from": "input", "to": "worker", "label": "提交任务"},
    {"from": "worker", "to": "output", "label": "返回结果"}
  ],
  "uncertain": []
}
```

`shape` 可用 `rect`、`round`、`pill`、`diamond`；`edges[].label` 是连线文字。可选 `x`、`y`、`width`、`height` 供 Canvas 固定布局。

## 通用关系图

`kind` 为 `graph`，使用与流程图相同的 nodes/edges 结构；单条边可设置 `directed: false` 表示无向关系。

## 来源信息

可以附加 `source` 对象记录原始文件名、拼接偏移、模型名称、提取日期、人工复核状态等元数据。渲染器忽略不认识的元数据字段，不会影响节点与关系。

## 四象限矩阵 / SWOT

```json
{
  "schema_version": "1.0",
  "title": "SWOT 分析",
  "kind": "matrix",
  "matrix_type": "swot",
  "matrix": {"rows": 2, "columns": 2},
  "quadrants": [
    {"id": "strengths", "label": "S 优势", "position": "top-left", "color": "#1683D8", "items": ["条目 1", "条目 2"]},
    {"id": "weaknesses", "label": "W 劣势", "position": "top-right", "color": "#E2B900", "items": ["条目 1"]},
    {"id": "opportunities", "label": "O 机会", "position": "bottom-left", "color": "#20C934", "items": ["条目 1"]},
    {"id": "threats", "label": "T 威胁", "position": "bottom-right", "color": "#E02020", "items": ["条目 1"]}
  ],
  "uncertain": []
}
```

`matrix_type` 可为 `swot` 或 `generic`。当前实现固定为 2×2；象限 `position` 只能是 `top-left`、`top-right`、`bottom-left`、`bottom-right`，四个位置必须齐全且各不重复。`items` 按原图阅读顺序保存，支持字符串或带 `label` 的对象。

Canvas 使用四张固定坐标卡片保持 2×2 空间关系；Mermaid 使用上下两行、每行左右排列的子图。颜色用于标题及 Mermaid 卡片样式，不会改写条目内容。


## 跨语言合同与校验

仓库提供 [JSON Schema 1.0](../schemas/graph.schema.json)，可供 Node.js、Java、.NET 等调用方在提交 graph JSON 前进行字段级校验。Python 侧的 `validate_graph()` 还会检查 JSON Schema 难以表达的引用关系，例如 mindmap 的 parent 必须存在、不得形成环，process/graph 的边必须引用已有节点，以及 matrix 四个象限的位置必须齐全且不重复。两层校验建议同时使用。
