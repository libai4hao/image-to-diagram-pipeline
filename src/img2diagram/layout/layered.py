"""Layered / grid / manual / pinned placement for process and graph kinds.

Acyclic graphs rank by longest path; cyclic graphs either grid (relationship
networks) or layer with DFS back edges reversed (flowcharts with a loop).
Spacing is derived from actual node sizes, and partial coordinates pin the
explicit nodes as obstacles while the rest are pushed to the first free slot.
"""

from __future__ import annotations

import math
from typing import Any

from ..schema import DIRECTIONS, GraphValidationError, int_field, is_directed
from .contract import Box, DiagramLayout, EdgePlan, LayoutOptions, bounding_box, facing_sides
from .measure import HeuristicMeasurer, TextMeasurer

SIDES = ("right", "bottom", "left", "top")
_OPPOSITE = {"right": "left", "left": "right", "top": "bottom", "bottom": "top"}


def _dfs_edges(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> tuple[set[int], dict[int, tuple[str, str]]]:
    """Deterministic DFS (input order).

    Returns ``(back_edges, traversal)``. ``traversal[i]`` is the direction in
    which edge ``i`` was first walked. For directed edges that is the stored
    direction; for undirected edges it is the DFS direction, which is what the
    ranking step must use: an undirected edge stored ancestor->descendant but
    discovered descendant->ancestor would otherwise be "reversed" into a cycle.
    """
    outgoing: dict[str, list[int]] = {node["id"]: [] for node in nodes}
    # An undirected relation between two nodes is a single connection: a parallel
    # duplicate adds no adjacency, so walking back from the other endpoint (where
    # the ancestor is still grey) cannot look like a cycle the source never had.
    undirected_pairs: set[frozenset[str]] = set()
    for index, edge in enumerate(edges):
        undirected = not is_directed(edge)
        if undirected and edge["to"] != edge["from"]:
            pair = frozenset((edge["from"], edge["to"]))
            if pair in undirected_pairs:
                continue
            undirected_pairs.add(pair)
        outgoing[edge["from"]].append(index)
        if undirected and edge["to"] != edge["from"]:
            outgoing[edge["to"]].append(index)
    color = {node["id"]: 0 for node in nodes}  # 0 white, 1 gray, 2 black
    back: set[int] = set()
    traversal: dict[int, tuple[str, str]] = {}
    for node in nodes:
        if color[node["id"]] != 0:
            continue
        stack: list[tuple[str, int, int]] = [(node["id"], 0, -1)]
        color[node["id"]] = 1
        while stack:
            current, cursor, parent_edge = stack[-1]
            indices = outgoing[current]
            if cursor >= len(indices):
                color[current] = 2
                stack.pop()
                continue
            stack[-1] = (current, cursor + 1, parent_edge)
            edge_index = indices[cursor]
            edge = edges[edge_index]
            if edge_index == parent_edge and not is_directed(edge):
                continue
            target = edge["to"] if edge["from"] == current else edge["from"]
            traversal.setdefault(edge_index, (current, target))
            if color[target] == 1:
                back.add(edge_index)
            elif color[target] == 0:
                color[target] = 1
                stack.append((target, 0, edge_index))
    return back, traversal


def find_back_edges(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> set[int]:
    """Deterministic DFS (input order) marking edges that close a cycle."""
    return _dfs_edges(nodes, edges)[0]


def _rank_edges(
    edges: list[dict[str, Any]], back: set[int], traversal: dict[int, tuple[str, str]]
) -> list[tuple[str, str]]:
    """Edges oriented for ranking: a DAG, with self-loops left out.

    A self-loop adds one to its own in-degree that can never be released, so
    the node (and everything below it) would never be layered. Self-loops are
    drawn by the side-assignment step and carry no rank information.
    """
    ranked: list[tuple[str, str]] = []
    seen_undirected: set[frozenset[str]] = set()
    for index, edge in enumerate(edges):
        if edge["from"] == edge["to"]:
            continue
        if not is_directed(edge):
            pair = frozenset((edge["from"], edge["to"]))
            if pair in seen_undirected:
                # Already ranked: a parallel duplicate carries no extra rank and,
                # if it were ranked in its stored direction, would contradict the
                # first copy and stall the layering.
                continue
            seen_undirected.add(pair)
        source, target = traversal.get(index, (edge["from"], edge["to"]))
        ranked.append((target, source) if index in back else (source, target))
    return ranked


def rank_levels(ids: list[str], rank_edges: list[tuple[str, str]]) -> dict[str, int]:
    """Longest-path layering over a DAG (back edges already reversed)."""
    incoming = dict.fromkeys(ids, 0)
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in ids}
    for source, target in rank_edges:
        outgoing[source].append(target)
        incoming[target] += 1
    levels = {node_id: 0 for node_id, degree in incoming.items() if degree == 0}
    queue = list(levels)
    for node_id in queue:
        for target in outgoing[node_id]:
            levels[target] = max(levels.get(target, 0), levels[node_id] + 1)
            incoming[target] -= 1
            if incoming[target] == 0:
                queue.append(target)
    for node_id in ids:
        levels.setdefault(node_id, 0)
    return levels


def _node_boxes(
    nodes: list[dict[str, Any]], options: LayoutOptions, measurer: TextMeasurer
) -> dict[str, tuple[int, int]]:
    """Final (w, h) per node: explicit/default width, grow height to fit text."""
    sizes: dict[str, tuple[int, int]] = {}
    default_w, default_h = options.node_size
    for node in nodes:
        width = int_field(node, "width", default_w)
        height = int_field(node, "height", default_h)
        if options.fit == "grow":
            _, needed = measurer.card_size(node["label"], node.get("description") or "", width=width)
            height = max(height, needed)
        sizes[node["id"]] = (width, height)
    return sizes


def _crossing_order(
    layers: dict[int, list[str]],
    preds: dict[str, list[str]],
    succs: dict[str, list[str]],
    passes: int = 4,
) -> dict[int, list[str]]:
    """Barycenter sweeps; stable ties keep the result deterministic.

    Neighbour positions are normalised to ``[0, 1]`` per layer before averaging.
    Long edges skip layers, so a node's predecessors can sit on different
    levels; comparing raw indices would treat "2nd of 3" and "2nd of 40" as the
    same position and pull the ordering towards whatever layer happens to be
    shortest.
    """
    order = {level: list(items) for level, items in layers.items()}
    max_level = max(order, default=0)

    def sweep(levels: list[int], neighbours: dict[str, list[str]]) -> None:
        for level in levels:
            positions = {node: i for i, node in enumerate(order[level])}
            span = max(len(order[level]) - 1, 1)
            normalised: dict[str, float] = {}
            for other, nodes in order.items():
                if other == level:
                    continue
                other_span = max(len(nodes) - 1, 1)
                normalised.update({node: index / other_span for index, node in enumerate(nodes)})
            bary: dict[str, float] = {}
            for node in order[level]:
                refs = [normalised[n] for n in neighbours[node] if n in normalised]
                bary[node] = sum(refs) / len(refs) if refs else positions[node] / span
            order[level].sort(key=lambda n: (bary[n], positions[n]))

    down = list(range(1, max_level + 1))
    up = list(range(max_level - 1, -1, -1))
    for step in range(passes):
        if step % 2 == 0:
            sweep(down, preds)
        else:
            sweep(up, succs)
    return order


def _insert_channels(
    order: dict[int, list[str]],
    levels: dict[str, int],
    edges: list[dict[str, Any]],
    back: set[int],
    channel_width: int,
) -> dict[int, list[tuple[str, int, bool]]]:
    """Reserve cross-axis slots in middle layers for long edges (dummy nodes).

    Returns per-layer lists of (id, cross_size, is_dummy). Dummies are never
    rendered; they only keep real nodes out of the straight edge channel.
    """
    slots: dict[int, list[tuple[str, int, bool]]] = {
        level: [(node, 0, False) for node in items] for level, items in order.items()
    }
    index_of = {node: i for level in order for i, node in enumerate(order[level])}
    pending: list[tuple[int, int, int]] = []  # (level, insert_pos, edge_index)
    for edge_index, edge in enumerate(edges):
        if edge_index in back:
            continue
        lo, hi = sorted((levels[edge["from"]], levels[edge["to"]]))
        if hi - lo < 2:
            continue
        pos = round((index_of[edge["from"]] + index_of[edge["to"]]) / 2)
        for level in range(lo + 1, hi):
            pending.append((level, pos, edge_index))
    for level, pos, edge_index in sorted(pending):
        items = slots[level]
        insert_at = min(pos, len(items))
        items.insert(insert_at, (f"__channel_{edge_index}_{level}", channel_width, True))
    return slots


def _auto_boxes(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    sizes: dict[str, tuple[int, int]],
    direction: str,
    options: LayoutOptions,
    back: set[int],
    traversal: dict[int, tuple[str, str]] | None = None,
) -> tuple[dict[str, Box], dict[str, int], str, dict[int, list[str]]]:
    """Ideal automatic placement (layered or grid) before pinning."""
    ids = [node["id"] for node in nodes]
    origin_x, origin_y = options.origin
    grid_gx, grid_gy = options.grid_gutter
    real_back = {index for index in back if edges[index]["from"] != edges[index]["to"]}
    ratio = len(real_back) / len(edges) if edges else 0.0
    if real_back and ratio > options.cycle_backedge_ratio:
        max_w = max(w for w, _ in sizes.values())
        max_h = max(h for _, h in sizes.values())
        columns = max(1, math.ceil(math.sqrt(len(nodes))))
        boxes = {
            node["id"]: Box(
                origin_x + (i % columns) * (max_w + grid_gx),
                origin_y + (i // columns) * (max_h + grid_gy),
                *sizes[node["id"]],
            )
            for i, node in enumerate(nodes)
        }
        return boxes, dict.fromkeys(ids, 0), "grid", {0: ids}

    rank_edges = _rank_edges(edges, back, traversal or {})
    levels = rank_levels(ids, rank_edges)
    layers: dict[int, list[str]] = {}
    for node_id in ids:
        layers.setdefault(levels[node_id], []).append(node_id)
    preds: dict[str, list[str]] = {node_id: [] for node_id in ids}
    succs: dict[str, list[str]] = {node_id: [] for node_id in ids}
    for source, target in rank_edges:
        succs[source].append(target)
        preds[target].append(source)
    if options.crossing_min and len(nodes) <= options.max_crossing_nodes:
        order = _crossing_order(layers, preds, succs)
    else:
        order = {level: list(items) for level, items in layers.items()}

    if options.long_edge_channels:
        slots = _insert_channels(order, levels, edges, back, options.channel_width)
    else:
        slots = {level: [(node, 0, False) for node in items] for level, items in order.items()}

    gutter_main, gutter_cross = options.gutters(direction)
    horizontal = direction in {"LR", "RL"}
    # main-axis thickness per layer, accumulated offsets
    thickness: dict[int, int] = {}
    for level, items in slots.items():
        real = [sizes[node][0 if horizontal else 1] for node, _, dummy in items if not dummy]
        thickness[level] = max(real, default=0)
    max_level = max(slots, default=0)
    offset: dict[int, int] = {0: origin_x if horizontal else origin_y}
    for level in range(1, max_level + 1):
        offset[level] = offset[level - 1] + thickness.get(level - 1, 0) + gutter_main
    total_main = offset[max_level] + thickness.get(max_level, 0)
    origin_main = origin_x if horizontal else origin_y

    # cross-axis spans for alignment
    def cross_size(node: str, dummy_size: int, dummy: bool) -> int:
        if dummy:
            return dummy_size
        return sizes[node][1 if horizontal else 0]

    spans = {
        level: sum(cross_size(n, s, d) for n, s, d in items) + gutter_cross * max(0, len(items) - 1)
        for level, items in slots.items()
    }
    global_span = max(spans.values(), default=0)
    origin_cross = origin_y if horizontal else origin_x

    boxes: dict[str, Box] = {}
    for level, items in slots.items():
        cursor = origin_cross + (global_span - spans[level]) / 2 if options.align == "center" else float(origin_cross)
        for node, dummy_size, dummy in items:
            extent = cross_size(node, dummy_size, dummy)
            if not dummy:
                w, h = sizes[node]
                main = offset[level]
                if direction in {"RL", "BT"}:
                    main = origin_main + total_main - offset[level] - (w if horizontal else h)
                x = main if horizontal else round(cursor)
                y = round(cursor) if horizontal else main
                boxes[node] = Box(x, y, w, h)
            cursor += extent + gutter_cross
    return boxes, levels, "layered", order


def _resolve_strategy(coverage: str, options: LayoutOptions) -> str:
    if options.coordinates == "strict" and coverage == "partial":
        raise GraphValidationError("coordinates='strict' requires every node to carry x/y or none at all")
    if coverage == "all":
        return "manual"
    if coverage == "none":
        return "auto"
    return "manual" if options.coordinates == "manual" else "pinned"


def _push_out(box: Box, placed: list[Box], horizontal: bool, gutter_cross: int) -> Box:
    """Slide along the cross axis to the first slot that overlaps nothing."""
    step = (box.h if horizontal else box.w) + gutter_cross
    candidate = box
    for _ in range(10000):
        if not any(candidate.overlaps(other) for other in placed):
            return candidate
        candidate = (
            Box(candidate.x, candidate.y + step, candidate.w, candidate.h)
            if horizontal
            else Box(candidate.x + step, candidate.y, candidate.w, candidate.h)
        )
    return candidate


def _overlapping_ids(boxes: dict[str, Box]) -> set[str]:
    """Sweep along x so only boxes whose x-ranges intersect are compared."""
    hit: set[str] = set()
    active: list[tuple[str, Box]] = []
    for node_id, box in sorted(boxes.items(), key=lambda item: item[1].x):
        active = [item for item in active if item[1].right > box.x]
        for other_id, other in active:
            if box.overlaps(other):
                hit.update((node_id, other_id))
        active.append((node_id, box))
    return hit


def _fallback_sides(levels: dict[str, int], direction: str, source: str, target: str) -> tuple[str, str]:
    forward = (levels.get(target, 0) >= levels.get(source, 0)) == (direction in {"LR", "TB"})
    if direction in {"TB", "BT"}:
        return ("bottom", "top") if forward else ("top", "bottom")
    return ("right", "left") if forward else ("left", "right")


def _assign_sides(
    edges: list[dict[str, Any]],
    boxes: dict[str, Box],
    levels: dict[str, int],
    direction: str,
    back: set[int],
    strategy: str,
    options: LayoutOptions,
) -> list[EdgePlan]:
    plans: list[tuple[str, str]] = []
    horizontal = direction in {"LR", "RL"}
    for index, edge in enumerate(edges):
        source, target = edge["from"], edge["to"]
        if source == target:
            plans.append(("right", "top"))
        elif index in back and strategy == "layered":
            plans.append(("bottom", "bottom") if horizontal else ("right", "right"))
        else:
            plans.append(facing_sides(boxes[source], boxes[target], _fallback_sides(levels, direction, source, target)))
    # Same node pair drawn more than once: rotate each extra copy so the
    # connections do not sit exactly on top of each other.
    if options.vary_parallel_edges:
        seen_pairs: dict[frozenset[str], int] = {}
        for index, edge in enumerate(edges):
            pair = frozenset((edge["from"], edge["to"]))
            copy = seen_pairs.get(pair, 0)
            seen_pairs[pair] = copy + 1
            if copy:
                f, t = plans[index]
                plans[index] = (
                    SIDES[(SIDES.index(f) + copy) % 4],
                    SIDES[(SIDES.index(t) + copy) % 4],
                )
    # Spill overloaded sides onto adjacent sides (Canvas has no along-side
    # offset, so the only lever is choosing a different side).
    limit = options.max_side_edges
    if limit:
        counts: dict[str, dict[str, int]] = {node: dict.fromkeys(SIDES, 0) for node in boxes}
        for index, (f, t) in enumerate(plans):
            counts[edges[index]["from"]][f] += 1
            counts[edges[index]["to"]][t] += 1
        for node in boxes:
            # Only move into a side below limit: targets never exceed limit, so
            # a single pass leaves every side at or below limit whenever capacity
            # (4 * limit) suffices. Prefer adjacent sides, fall back to others.
            for side in SIDES:
                while counts[node][side] > limit:
                    # move the last-assigned endpoint on this side
                    victim = None
                    for index in range(len(plans) - 1, -1, -1):
                        f, t = plans[index]
                        if edges[index]["from"] == node and f == side:
                            victim = (index, "from")
                            break
                        if edges[index]["to"] == node and t == side:
                            victim = (index, "to")
                            break
                    if victim is None:
                        break
                    neighbours = (
                        SIDES[(SIDES.index(side) + 1) % 4],
                        SIDES[(SIDES.index(side) - 1) % 4],
                    )
                    free = [s for s in SIDES if s != side and counts[node][s] < limit]
                    if not free:
                        break
                    target_side = min(
                        free,
                        key=lambda s: (0 if s in neighbours else 1, counts[node][s], SIDES.index(s)),
                    )
                    index, role = victim
                    f, t = plans[index]
                    plans[index] = (target_side, t) if role == "from" else (f, target_side)
                    counts[node][side] -= 1
                    counts[node][target_side] += 1
    return [EdgePlan(index, f, t) for index, (f, t) in enumerate(plans)]


def plan_layered(
    graph: dict[str, Any],
    options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> DiagramLayout:
    options = options or LayoutOptions()
    measurer = measurer or HeuristicMeasurer(text_scale=options.text_scale)
    nodes = graph["nodes"]
    edges = graph.get("edges", [])
    direction = graph.get("direction", "LR")
    if direction not in DIRECTIONS:
        direction = "LR"
    sizes = _node_boxes(nodes, options, measurer)
    back, traversal = _dfs_edges(nodes, edges)
    positioned = [node.get("x") is not None or node.get("y") is not None for node in nodes]
    coverage = "all" if all(positioned) else "none" if not any(positioned) else "partial"
    strategy = _resolve_strategy(coverage, options)
    warnings: list[str] = []

    ideal, levels, auto_strategy, _order = _auto_boxes(nodes, edges, sizes, direction, options, back, traversal)
    horizontal = direction in {"LR", "RL"}
    _, gutter_cross = options.gutters(direction)

    if strategy == "manual":
        boxes = {
            node["id"]: Box(
                int_field(node, "x", ideal[node["id"]].x),
                int_field(node, "y", ideal[node["id"]].y),
                *sizes[node["id"]],
            )
            for node in nodes
        }
        hit = _overlapping_ids(boxes)
        overlapped = [node["id"] for node in nodes if node["id"] in hit]
        if overlapped:
            warnings.append("手动坐标存在重叠节点：" + ", ".join(overlapped))
    elif strategy == "pinned":
        boxes = {}
        placed: list[Box] = []
        for node in nodes:
            if node.get("x") is not None or node.get("y") is not None:
                box = Box(
                    int_field(node, "x", ideal[node["id"]].x),
                    int_field(node, "y", ideal[node["id"]].y),
                    *sizes[node["id"]],
                )
                boxes[node["id"]] = box
                placed.append(box)
        slot = {node_id: i for items in _order.values() for i, node_id in enumerate(items)}
        order_key = sorted(
            (node for node in nodes if node["id"] not in boxes),
            key=lambda n: (levels[n["id"]], slot.get(n["id"], 0)),
        )
        for node in order_key:
            box = _push_out(ideal[node["id"]], placed, horizontal, gutter_cross)
            boxes[node["id"]] = box
            placed.append(box)
        warnings.append("部分节点缺少坐标，已固定显式坐标并自动避让其余节点")
    else:
        boxes = ideal
        strategy = auto_strategy
        if auto_strategy == "grid":
            warnings.append("检测到环状关系且缺少坐标，已改用网格布局，连线方向为估算结果")
        elif back:
            warnings.append("检测到环状关系，已按分层布局绘制，回边方向为估算结果")

    if options.fit == "strict":
        for node in nodes:
            _, needed = measurer.card_size(node["label"], node.get("description") or "", width=sizes[node["id"]][0])
            if needed > sizes[node["id"]][1]:
                warnings.append(f"节点 {node['id']} 文本超出显式高度，已按 strict 保留尺寸")

    plans = _assign_sides(edges, boxes, levels, direction, back, strategy, options)
    return DiagramLayout(
        kind=graph["kind"],
        strategy=strategy,
        boxes=boxes,
        edges=plans,
        bounds=bounding_box(boxes),
        warnings=warnings,
        levels=levels,
        cycle=bool(back),
        direction=direction,
        back_edges=back,
    )
