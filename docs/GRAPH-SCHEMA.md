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

`parent` 表示层级，`order` 表示同级节点顺序。`root` 必须是字符串并引用已有节点。一级主题可以携带 `color`（Obsidian Canvas 颜色编号 1–6）。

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

`kind` 为 `graph`，使用与流程图相同的 nodes/edges 结构；单条边可设置 `directed: false` 表示无向关系。无向边在 Mermaid 中输出 `---`，在 Canvas 中显式写 `toEnd: "none"`（Canvas 默认是箭头，必须显式取消）；有向边显式写 `toEnd: "arrow"`。

环状关系（例如 A → B → A）无法用拓扑分层表达：有坐标时按坐标摆放，无坐标时改用网格布局，并把「布局为估算」写入 `PipelineResult.warnings`。连线附着方向始终由最终坐标决定，与拓扑层级无关；思维导图的罗盘布局同理——九宫预设只决定默认位置，卡片一旦带了显式 `x`/`y` 并落到另一侧，出边会改从朝向卡片的那条边出发。

## 必填字段与校验分工

`validate_graph()` 与 JSON Schema 共同要求：

- `schema_version` 必须等于 `"1.0"`，`title` 必须非空，`kind` 必须是四种之一。
- `nodes[].id` / `label` 非空且唯一；`order` 必须是整数；`x`/`y` 为数值，`width`/`height` 为正数；坐标与尺寸绝对值不超过 JavaScript 安全整数 `9007199254740991`；`shape` 只能取 `rect`、`round`、`pill`、`diamond`；`color` 只接受 Canvas 颜色编号 1–6（整数或数字字符串）。
- `edges[].from` / `to` 必须引用已有节点（非空白字符串）；`directed` 可为布尔或 `null`——只有 `false` 表示无向，`null` 与缺省一样按有向处理；`label` 必须是字符串。
- 边 `color` 只接受 Canvas 颜色编号 `"1"`–`"6"` 或十六进制颜色（首尾空白会被忽略）；象限 `canvas_color`（可选）同节点 `color`，只接受 1–6。
- 规模上限（所有入口统一强制，超限报校验错误 / HTTP `422`）：节点不超过 5000、边不超过 10000（JSON Schema 也以 `maxItems` 声明）、象限条目合计不超过 5000（合计是跨象限聚合值，由运行时校验，JSON Schema 无法表达；`schema.py` 的 `MAX_GRAPH_NODES` / `MAX_GRAPH_EDGES` / `MAX_MATRIX_ITEMS`）。
- 象限 `color` / `fill` 必须是十六进制颜色（`#RGB` 或 `#RRGGBB`，首尾空白忽略）；四个 `position` 必须齐全且不重复。
- `uncertain` 必须是字符串数组（可以为空数组），其中每一项必须含非空白字符。
- 与 `kind` 无关：`nodes`、`edges`、`quadrants` 只要出现在文档里，就必须满足上述形状与引用规则。即使该类型不渲染它们（mindmap 的 `edges`、matrix 的 `nodes`），`Graph.from_dict()` 也会解析整个文档，跳过校验只会把校验错误变成模型层的 `KeyError`。

任一字段类型不符都统一抛 `GraphValidationError`，不会让内部 `TypeError` 泄漏到调用方。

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

仓库提供 [JSON Schema 1.0](../schemas/graph.schema.json)，可供 Node.js、Java、.NET 等调用方在提交 graph JSON 前进行字段级校验。同一份文件也随 wheel 分发在 `img2diagram/schemas/graph.schema.json`，安装后可直接取用，不必回到仓库根目录；测试会比对两份内容，防止漂移。

Python 侧的 `validate_graph()` 还会检查 JSON Schema 难以表达的引用关系，例如 mindmap 的 parent 必须存在、不得形成环，process/graph 的边必须引用已有节点，以及 matrix 四个象限的位置必须齐全且不重复。两层校验建议同时使用。

两份校验共享同一套字段规则：schema 允许 `matrix_type: null`（非 matrix 类型常见），也允许颜色首尾空白（节点 `color`、边 `color`、象限 `canvas_color` / `color` / `fill`）；`title`、`id`、`label`、`uncertain` 条目在两边都要求含非空白字符；节点与边数量上限也在 schema 中以 `maxItems` 声明。运行时比 schema 多出的规则属于引用/聚合层（引用存在性、parent 环、四象限齐全、象限条目合计上限），schema 无法表达，`test_schema_contract.py` 用同一批样例同时跑两个校验器防止再次漂移。

## 提取不确定性与警告

视觉模型把无法确认的文字写入 `uncertain`。渲染时这些内容不会凭空消失：`PipelineResult.warnings` 会带上「未确认内容：…」，CLI 在 stderr 打印 `WARN:`，HTTP 响应与批处理报告也包含 `warnings` 字段。用户看到的图表因此不会显得「比原图更完整」。
