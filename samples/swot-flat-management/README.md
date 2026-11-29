# 扁平化管理 SWOT 分析样例

本样例用于验证 `matrix` / `swot` 四象限矩阵图支持。输入图像来自用户提供的 SWOT 分析图片。

## 输出

- `graph.json`：四象限结构化数据（事实源）。
- `outputs/扁平化管理swot分析.canvas`：Obsidian Canvas 固定 2×2 布局。
- `outputs/扁平化管理swot分析.md`：Mermaid flowchart 子图布局。

原文条目按图片转录，保留措辞，不擅自纠正或补充。

重新生成：

```powershell
img2diagram render .\samples\swot-flat-management\graph.json --format both --output-dir .\samples\swot-flat-management\outputs
```
