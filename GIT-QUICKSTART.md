# Git 快速开始

本目录已经是一个 Git 仓库；升级后请在仓库根目录执行：

```powershell
git status
git log --oneline -5
python -m pytest -q
```

首次发布一个版本时：

```powershell
git tag -a v0.3.0 -m "Image-to-Diagram Pipeline v0.3.0"
```

关联自己的远程仓库（将地址替换为实际 Git 服务地址）：

```powershell
git remote add origin https://github.com/<你的账号>/image-to-diagram-pipeline.git
git push -u origin main --tags
```

如果 `origin` 已存在，先用 `git remote -v` 检查，不要重复添加。

## 作为其他项目依赖

```powershell
# Git 依赖，固定版本 tag
python -m pip install "image-to-diagram-pipeline @ git+https://github.com/<你的账号>/image-to-diagram-pipeline.git@v0.3.0"

# 或 Git 子模块
git submodule add https://github.com/<你的账号>/image-to-diagram-pipeline.git tools/image-to-diagram-pipeline
git -C tools/image-to-diagram-pipeline checkout v0.3.0
python -m pip install -e .\tools\image-to-diagram-pipeline
```

建议把每次人工校对后的 `graph.json` 与最终 `.canvas` / `.md` 一起提交；原始图片和拼接参数也建议保留，以便以后重新提取、修订或切换渲染格式。调用方请依赖 `img2diagram` 的公开 API，不要直接引用 CLI 私有方法。
