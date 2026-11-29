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
