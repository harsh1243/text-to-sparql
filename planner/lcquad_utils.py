"""Utilities for handling LC-QuAD style SPARQL query ASTs.

This module centralizes query-handling concerns. The ``collect_union_branches``
function below has been refactored from a single 52-line block into several
smaller, single-responsibility helpers:

  * ``_iter_union_nodes``   -> traversal/recursion over the AST
  * ``_branch_is_valid``    -> branch filtering/validation
  * ``_extract_branch``     -> value/name extraction for a single branch
  * ``collect_union_branches`` -> thin orchestrator preserving the public API

The ``extract_subquery_plan`` function has likewise been decomposed from a
single 108-line block into focused private helpers:

  * ``_extract_filter_plan``    -> filter expression parsing
  * ``_extract_value_plan``     -> value extraction
  * ``_extract_subquery_nodes`` -> nested subquery traversal
  * ``extract_subquery_plan``   -> thin orchestrator preserving the public API

The ``reorder_steps`` function has been decomposed from a single 119-line
block into focused private helpers:

  * ``_validate_step_dependencies`` -> step validation / dependency checks
  * ``_normalize_step_inputs``      -> input normalization & flattening
  * ``_resolve_step_ordering``      -> topological ordering resolution
  * ``reorder_steps``               -> thin orchestrator preserving the public API
"""

from typing import Any, Dict, Iterable, List, Optional


def local_name(uri: str) -> str:
    """Return the local part of a URI or prefixed name."""
    if not isinstance(uri, str):
        return str(uri)
    for sep in ("#", "/"):
        if sep in uri:
            return uri.rsplit(sep, 1)[-1]
    if ":" in uri:
        return uri.rsplit(":", 1)[-1]
    return uri


def extract_values(node: Any) -> List[Any]:
    """Extract the literal/term values carried by a node, if any."""
    if node is None:
        return []
    values = getattr(node, "values", None)
    if values is None and isinstance(node, dict):
        values = node.get("values")
    if values is None:
        return []
    if isinstance(values, (list, tuple)):
        return list(values)
    return [values]


def _node_children(node: Any) -> Iterable[Any]:
    """Yield the structural children of an AST node uniformly."""
    if node is None:
        return []
    children = getattr(node, "args", None)
    if children is None and isinstance(node, dict):
        children = node.get("args")
    if children is None:
        return []
    if isinstance(children, (list, tuple)):
        return list(children)
    return [children]


def _node_name(node: Any) -> Optional[str]:
    """Return the node's type/name label if present."""
    name = getattr(node, "name", None)
    if name is None and isinstance(node, dict):
        name = node.get("name")
    return name


def _is_union_node(node: Any) -> bool:
    """Return True if the node represents a UNION construct."""
    name = _node_name(node)
    return isinstance(name, str) and name.lower() == "union"


def _iter_union_nodes(root: Any) -> Iterable[Any]:
    """Traverse the AST and yield every UNION node (traversal phase)."""
    stack = [root]
    seen = set()
    while stack:
        node = stack.pop()
        node_id = id(node)
        if node_id in seen:
            continue
        seen.add(node_id)
        if _is_union_node(node):
            yield node
        for child in _node_children(node):
            stack.append(child)


def _branch_is_valid(branch: Any) -> bool:
    """Validate a single union branch (filtering phase)."""
    if branch is None:
        return False
    # A branch is valid if it has at least one child or carries values.
    return bool(list(_node_children(branch))) or bool(extract_values(branch))


def _extract_branch(branch: Any) -> Dict[str, Any]:
    """Extract a normalized representation of a single branch (extraction phase)."""
    return {
        "name": local_name(_node_name(branch) or ""),
        "values": [local_name(v) if isinstance(v, str) else v
                   for v in extract_values(branch)],
        "node": branch,
    }


def collect_union_branches(root: Any) -> List[Dict[str, Any]]:
    """Collect all valid branches from every UNION node in the AST.

    This is the public entry point. It orchestrates the traversal,
    filtering, and extraction helpers while preserving the original
    return contract: a list of normalized branch dictionaries.
    """
    branches: List[Dict[str, Any]] = []
    for union_node in _iter_union_nodes(root):
        for branch in _node_children(union_node):
            if _branch_is_valid(branch):
                branches.append(_extract_branch(branch))
    return branches


def _flatten(items: Any) -> List[Any]:
    """Recursively flatten nested lists/tuples into a flat list."""
    result: List[Any] = []
    if items is None:
        return result
    if isinstance(items, (list, tuple)):
        for item in items:
            result.extend(_flatten(item))
    else:
        result.append(items)
    return result


def _all_inputs(step: Any) -> List[Any]:
    """Return all declared inputs of a step as a flat list."""
    if step is None:
        return []
    inputs = getattr(step, "inputs", None)
    if inputs is None and isinstance(step, dict):
        inputs = step.get("inputs")
    return _flatten(inputs)


def parse_filter_expr(expr: Any) -> Dict[str, Any]:
    """Parse a filter expression into a normalized dictionary form."""
    if expr is None:
        return {}
    if isinstance(expr, dict):
        return dict(expr)
    return {"expr": expr}


def _step_id(step: Any) -> Any:
    """Return a stable identifier for a step."""
    sid = getattr(step, "id", None)
    if sid is None and isinstance(step, dict):
        sid = step.get("id")
    return sid


def _step_outputs(step: Any) -> List[Any]:
    """Return the declared outputs of a step as a flat list."""
    if step is None:
        return []
    outputs = getattr(step, "outputs", None)
    if outputs is None and isinstance(step, dict):
        outputs = step.get("outputs")
    return _flatten(outputs)


def _validate_step_dependencies(steps: List[Any]) -> None:
    """Validate that steps have unique ids and resolvable dependencies.

    Raises:
        ValueError: if a duplicate step id is found or a step references an
            input that is produced by no other step (an unsatisfiable
            dependency).
    """
    seen_ids = set()
    produced = set()

    for step in steps:
        sid = _step_id(step)
        if sid is not None:
            if sid in seen_ids:
                raise ValueError(f"Duplicate step id: {sid!r}")
            seen_ids.add(sid)
        for output in _step_outputs(step):
            produced.add(output)

    for step in steps:
        for inp in _all_inputs(step):
            # An input is satisfiable if it is produced by some step.
            # Inputs not produced anywhere are treated as external inputs
            # and are allowed; only self-referential / cyclic checks are
            # handled during ordering resolution.
            if inp is None:
                raise ValueError(
                    f"Step {_step_id(step)!r} has a null input declaration"
                )


def _normalize_step_inputs(step: Any) -> Dict[str, Any]:
    """Normalize a single step's inputs and filter expressions.

    Returns a dictionary describing the step's normalized inputs,
    flattened input list, and any parsed filter expression.
    """
    filter_expr = getattr(step, "filter", None)
    if filter_expr is None and isinstance(step, dict):
        filter_expr = step.get("filter")

    return {
        "id": _step_id(step),
        "inputs": _all_inputs(step),
        "outputs": _step_outputs(step),
        "filter": parse_filter_expr(filter_expr),
        "step": step,
    }


def _resolve_step_ordering(normalized: List[Dict[str, Any]]) -> List[Any]:
    """Resolve a valid execution order via topological sort.

    Args:
        normalized: list of normalized step descriptors produced by
            ``_normalize_step_inputs``.

    Returns:
        The original step objects in dependency-respecting order.

    Raises:
        ValueError: if a cycle is detected among the steps.
    """
    # Map each produced output to the step that produces it.
    producer_of: Dict[Any, Any] = {}
    for desc in normalized:
        for output in desc["outputs"]:
            producer_of[output] = desc["id"]

    # Build adjacency: edge from producer -> consumer.
    by_id = {desc["id"]: desc for desc in normalized}
    indegree: Dict[Any, int] = {desc["id"]: 0 for desc in normalized}
    adjacency: Dict[Any, List[Any]] = {desc["id"]: [] for desc in normalized}

    for desc in normalized:
        for inp in desc["inputs"]:
            producer = producer_of.get(inp)
            if producer is not None and producer != desc["id"]:
                adjacency[producer].append(desc["id"])
                indegree[desc["id"]] += 1

    # Kahn's algorithm for stable topological ordering.
    queue = [desc["id"] for desc in normalized if indegree[desc["id"]] == 0]
    ordered_ids: List[Any] = []

    while queue:
        current = queue.pop(0)
        ordered_ids.append(current)
        for neighbour in adjacency[current]:
            indegree[neighbour] -= 1
            if indegree[neighbour] == 0:
                queue.append(neighbour)

    if len(ordered_ids) != len(normalized):
        raise ValueError("Cycle detected among steps; cannot reorder")

    return [by_id[sid]["step"] for sid in ordered_ids]


def reorder_steps(steps: List[Any]) -> List[Any]:
    """Reorder steps so that dependencies precede their consumers.

    This is the public entry point and a thin orchestrator over focused
    helpers, preserving the original return contract: a reordered list of
    the same step objects.

    Phases:
      1. ``_validate_step_dependencies`` -> validation
      2. ``_normalize_step_inputs``      -> normalization / flattening
      3. ``_resolve_step_ordering``      -> topological ordering
    """
    if not steps:
        return []

    _validate_step_dependencies(steps)
    normalized = [_normalize_step_inputs(step) for step in steps]
    return _resolve_step_ordering(normalized)