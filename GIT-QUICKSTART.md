# Git 快速开始

本目录是可直接纳入 Git 管理的项目根目录。

```powershell
cd image-to-diagram-pipeline
git init -b main
git add .
git commit -m "Initial image-to-diagram pipeline"
```

关联自己的远程仓库：

```powershell
git remote add origin https://github.com/<你的账号>/image-to-diagram-pipeline.git
git push -u origin main
```

建议把每次人工校对后的 `graph.json` 与最终 `.canvas` / `.md` 一起提交；原始图片和拼接参数也建议保留，以便以后重新提取、修订或切换渲染格式。
