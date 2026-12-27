"""文档与代码一致性门禁。

每条断言对应文档中的一句可验证声明；文档或代码任一侧漂移，这里就会亮红灯。
不校验历史版本说明（CHANGELOG 记录的是过去的事实）。
"""

import json
import re
from pathlib import Path

import pytest

import img2diagram
from img2diagram.batch import run_manifest
from img2diagram.cli import build_parser, main
from img2diagram.render_canvas import dumps_canvas
from img2diagram.render_mermaid import render_mermaid
from img2diagram.schema import validate_graph

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "img2diagram"


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _slug(value: str) -> str:
    slug = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-._").lower()
    return slug or "diagram"


def test_documents_do_not_reference_stale_versions():
    # 只核对「安装 / 固定版本」语句：这些命令会把读者钉在某个版本上，
    # 写旧版本就会装错。正文里「（0.4.0 引入）」这类历史标注不算漂移。
    # 版本号用三段式动态匹配，避免每次升版都要改测试。
    pinned = ("pip install", "git checkout", "git tag", "git clone", "@v")
    stale = []
    for rel in ("README.md", "GIT-QUICKSTART.md", "docs/API.md", "docs/INTEGRATION.md"):
        for line in _text(rel).splitlines():
            if not any(token in line for token in pinned):
                continue
            for version in re.findall(r"(?<![\d.])v?\d+\.\d+\.\d+(?![\d.])", line):
                if version.lstrip("v") != img2diagram.__version__:
                    stale.append((rel, version))
    assert stale == []


def test_readme_project_structure_lists_existing_modules():
    content = _text("README.md")
    missing = [name for name in re.findall(r"[├└]── (\w+\.py)", content) if not (SRC / name).is_file()]
    assert missing == []
    assert (SRC / "schemas" / "graph.schema.json").is_file()


def test_every_module_and_package_is_listed_in_readme():
    content = _text("README.md")
    listed = set(re.findall(r"[├└]── (\w+\.py)", content))
    listed |= {f"{name}/" for name in re.findall(r"[├└]── (\w+)/", content)}
    modules = {p.name for p in SRC.glob("*.py") if p.name != "__init__.py"}
    packages = {p.name + "/" for p in SRC.iterdir() if p.is_dir() and p.name != "__pycache__"}
    assert modules - listed == set()
    assert packages - listed == set()


def test_documented_env_vars_exist_in_code():
    blob = "".join(path.read_text(encoding="utf-8") for path in SRC.rglob("*.py"))
    docs = "".join(_text(rel) for rel in ("README.md", "docs/API.md", "docs/INTEGRATION.md"))
    code_vars = set(re.findall(r'"(IMG2DIAGRAM_[A-Z_]+|OPENAI_[A-Z_]+)"', blob))
    documented = set(re.findall(r"(IMG2DIAGRAM_[A-Z_]+|OPENAI_[A-Z_]+)", docs))
    assert code_vars - documented == set()
    assert documented - code_vars == set()


def test_documented_user_facing_layout_options_exist():
    api = _text("docs/API.md")
    import dataclasses

    from img2diagram.layout import LayoutOptions

    names = {f.name for f in dataclasses.fields(LayoutOptions)}
    documented = set(re.findall(r"`(\w+)`", api))
    # 用户可见选项必须写明；纯几何常量允许只作整体说明
    user_facing = {
        "fit",
        "coordinates",
        "density",
        "hybrid_depth",
        "align",
        "crossing_min",
        "cycle_backedge_ratio",
        "max_side_edges",
        "vary_parallel_edges",
        "long_edge_channels",
        "text_scale",
    }
    assert user_facing - names == set()
    assert user_facing - documented == set()


def test_documented_cli_flags_are_registered():
    parser = build_parser()
    registered = set()
    stack = [parser]
    while stack:
        current = stack.pop()
        for action in current._actions:
            registered.update(action.option_strings)
            choices = getattr(action, "choices", None)
            if isinstance(choices, dict):
                stack.extend(p for p in choices.values() if hasattr(p, "_actions"))
    documented = set()
    for rel in ("README.md", "docs/API.md", "GIT-QUICKSTART.md", "docs/INTEGRATION.md"):
        for line in _text(rel).splitlines():
            if "img2diagram " in line:
                documented.update(re.findall(r"--[a-z][a-z0-9\-]+", line))
    assert documented - registered == set()


def test_readme_branch_list_matches_sample_graph():
    content = _text("README.md")
    line = next(line for line in content.splitlines() if line.startswith("- 识别后保留九个一级主题"))
    labels = {item.strip().rstrip("。") for item in line.split("：", 1)[1].split("、")}
    graph = json.loads((ROOT / "samples/linux-roadmap/graph.json").read_text(encoding="utf-8"))
    actual = {node["label"] for node in graph["nodes"] if node.get("parent") == graph["root"]}
    assert labels == actual


def test_schema_document_examples_validate():
    blocks = re.findall(r"```json\n(.*?)```", _text("docs/GRAPH-SCHEMA.md"), re.DOTALL)
    assert blocks
    for block in blocks:
        validate_graph(json.loads(block))


@pytest.mark.parametrize("template", sorted((ROOT / "templates").glob("*.json")), ids=lambda p: p.name)
def test_templates_validate(template):
    validate_graph(json.loads(template.read_text(encoding="utf-8")))


def test_documented_extras_exist_in_pyproject():
    content = _text("pyproject.toml")
    extras = set(re.findall(r"\n(extract|auto-stitch|dev|api) = \[", content))
    for mentioned in re.findall(r"\.\[([a-z,0-9\-]+)\]", _text("README.md")):
        for extra in mentioned.split(","):
            assert extra in extras, f"README 引用了不存在的 extra: {extra}"


def test_documented_entrypoints_and_env_vars_exist_in_code():
    blob = "".join(path.read_text(encoding="utf-8") for path in SRC.glob("*.py"))
    for token in (
        "/health",
        "/v1/diagrams/render",
        "/v1/diagrams/convert",
        "IMG2DIAGRAM_SERVICE_TOKEN",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "manifest_version",
        "toEnd",
    ):
        assert token in blob, f"文档提到但代码中不存在: {token}"


def test_documented_python_snippets_do_not_escape_newlines_twice():
    for rel in ("README.md", "docs/API.md"):
        assert "\\\\n" not in _text(rel), f"{rel} 中的 Python 示例把换行写成了字面量 \\\\n"


def test_workflow_document_lists_all_supported_kinds():
    head = _text("docs/WORKFLOW.md").split("### B.")[0]
    for kind in ("mindmap", "process", "graph", "matrix"):
        assert kind in head


def test_cli_defaults_match_documents():
    parser = build_parser()
    choices = parser._subparsers._group_actions[0].choices
    render = {action.dest: action.default for action in choices["render"]._actions}
    assert render["format"] == "both"
    assert str(render["output_dir"]) == "output"
    serve = {action.dest: action.default for action in choices["serve"]._actions}
    assert (serve["host"], serve["port"]) == ("127.0.0.1", 8765)
    run = {action.dest: action.default for action in choices["run"]._actions}
    assert (run["format"], run["kind"]) == ("both", "auto")


def test_batch_failure_exit_code_is_documented_two(tmp_path, monkeypatch):
    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"manifest_version": 1, "jobs": [{"id": "broken", "graph": "missing.json"}]}),
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    assert main(["batch", str(manifest), "--report", str(report)]) == 2
    assert json.loads(report.read_text(encoding="utf-8"))["failed"] == 1


def test_committed_sample_artifacts_match_current_renderers():
    mismatch = []
    samples = sorted(p.parent.name for p in (ROOT / "samples").glob("*/graph.json"))
    assert samples, "samples/ 下没有任何 graph.json"
    for sample in samples:
        graph = json.loads((ROOT / "samples" / sample / "graph.json").read_text(encoding="utf-8"))
        expected = {
            f"{_slug(graph['title'])}.canvas": dumps_canvas(graph),
            f"{_slug(graph['title'])}.md": render_mermaid(graph),
        }
        for name, content in expected.items():
            path = ROOT / "samples" / sample / "outputs" / name
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                mismatch.append(str(path.relative_to(ROOT)))
    assert mismatch == []


def test_pipeline_result_fields_are_all_documented():
    content = _text("docs/API.md")
    fields = [field.name for field in __import__("dataclasses").fields(img2diagram.PipelineResult)]
    for name in fields:
        assert name in content, f"PipelineResult.{name} 未在 API.md 中说明"


def test_example_manifest_still_runs():
    report = run_manifest(ROOT / "examples" / "workflow-manifest.json", allowed_root=ROOT)
    assert (report["total"], report["succeeded"], report["failed"]) == (3, 3, 0)


def test_committed_merged_image_matches_documented_parameters(tmp_path):
    """README 声明的 offset/prefer-second-from-y/clear-uncovered/crop-bottom 必须复现仓库内合并图。"""
    from PIL import Image, ImageChops

    from img2diagram.merge import merge_pair

    merged = tmp_path / "merged.png"
    offset = merge_pair(
        ROOT / "samples/linux-roadmap/inputs/Linux学习路线1.PNG",
        ROOT / "samples/linux-roadmap/inputs/Linux学习路线2.PNG",
        merged,
        offset=(52, 207),
        prefer_second_from_y=593,
        clear_uncovered=True,
        crop_bottom=30,
    )
    assert offset == (52, 207)
    committed = ROOT / "samples/linux-roadmap/outputs/Linux应用开发学习路线-合并图.png"
    with Image.open(merged) as produced, Image.open(committed) as reference:
        assert produced.size == reference.size
        assert ImageChops.difference(produced.convert("RGB"), reference.convert("RGB")).getbbox() is None


def test_documented_package_imports_resolve():
    """文档里的 `from img2diagram import ...` 必须真的能导入。"""
    names = set()
    for rel in ("README.md", "docs/API.md", "docs/INTEGRATION.md", "docs/WORKFLOW.md"):
        for match in re.findall(r"^from img2diagram import (.+)$", _text(rel), re.MULTILINE):
            for item in match.split(","):
                # 表格或行内代码会把名字包在反引号里，取第一段标识符
                name = item.strip().strip("`").split("`")[0].strip()
                if name.isidentifier():
                    names.add(name)
    assert names
    missing = sorted(name for name in names if not hasattr(img2diagram, name))
    assert missing == [], f"文档导入但包未导出：{missing}"


def test_diagram_layout_fields_are_all_documented():
    content = _text("docs/API.md")
    fields = [field.name for field in __import__("dataclasses").fields(img2diagram.DiagramLayout)]
    missing = [name for name in fields if name not in content]
    assert missing == [], f"DiagramLayout 字段未在 API.md 中说明：{missing}"


def test_renderer_spec_fields_are_all_documented():
    from img2diagram.registry import RendererSpec

    content = _text("docs/API.md")
    fields = [field.name for field in __import__("dataclasses").fields(RendererSpec)]
    missing = [name for name in fields if name not in content]
    assert missing == [], f"RendererSpec 字段未在 API.md 中说明：{missing}"
