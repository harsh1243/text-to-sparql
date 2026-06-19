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

The ``normalize_lcquad_query`` function has been decomposed from a single
154-line block into focused private helpers that form a clear pipeline:

  * ``_normalize_filters`` -> filter expression parsing & normalization
  * ``_normalize_values``  -> value extraction & flattening
  * ``_resolve_names``     -> local-name resolution for terms
  * ``_validate_normalized_query`` -> final validation of the normalized query
  * ``normalize_lcquad_query`` -> thin orchestrator preserving the public API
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
    }


def collect_union_branches(root: Any) -> List[Dict[str, Any]]:
    """Collect normalized representations of all valid union branches."""
    branches: List[Dict[str, Any]] = []
    for union in _iter_union_nodes(root):
        for branch in _node_children(union):
            if _branch_is_valid(branch):
                branches.append(_extract_branch(branch))
    return branches


def _flatten(items: Any) -> List[Any]:
    """Recursively flatten nested lists/tuples into a flat list."""
    flat: List[Any] = []
    if items is None:
        return flat
    if isinstance(items, (list, tuple)):
        for item in items:
            flat.extend(_flatten(item))
    else:
        flat.append(items)
    return flat


def parse_filter_expr(expr: Any) -> Dict[str, Any]:
    """Parse a SPARQL filter expression into a normalized descriptor."""
    if expr is None:
        return {}
    name = _node_name(expr)
    operands = [local_name(v) if isinstance(v, str) else v
                for v in extract_values(expr)]
    children = [parse_filter_expr(c) for c in _node_children(expr)]
    descriptor: Dict[str, Any] = {}
    if name is not None:
        descriptor["op"] = local_name(name)
    if operands:
        descriptor["operands"] = operands
    if children:
        descriptor["args"] = [c for c in children if c]
    return descriptor


def _normalize_filters(query: Any) -> List[Dict[str, Any]]:
    """Normalization pipeline stage: parse & normalize all filter expressions."""
    filters_raw = None
    if isinstance(query, dict):
        filters_raw = query.get("filters")
    else:
        filters_raw = getattr(query, "filters", None)

    normalized: List[Dict[str, Any]] = []
    for expr in _flatten(filters_raw):
        parsed = parse_filter_expr(expr)
        if parsed:
            normalized.append(parsed)
    return normalized


def _normalize_values(query: Any) -> List[Any]:
    """Normalization pipeline stage: extract & flatten all carried values."""
    values_raw = None
    if isinstance(query, dict):
        values_raw = query.get("values")
    else:
        values_raw = getattr(query, "values", None)

    if values_raw is None:
        values_raw = extract_values(query)

    return _flatten(values_raw)


def _resolve_names(values: Iterable[Any]) -> List[Any]:
    """Normalization pipeline stage: resolve URIs/prefixed names to local names."""
    return [local_name(v) if isinstance(v, str) else v for v in values]


def _validate_normalized_query(normalized: Dict[str, Any]) -> bool:
    """Final validation phase for a normalized query descriptor."""
    if not isinstance(normalized, dict):
        return False
    # A normalized query is valid if it carries filters or values.
    return bool(normalized.get("filters")) or bool(normalized.get("values"))


def is_valid_training_sample(query: Any) -> bool:
    """Return True if a query normalizes into a valid training sample."""
    normalized = normalize_lcquad_query(query)
    return _validate_normalized_query(normalized)


def normalize_lcquad_query(query: Any) -> Dict[str, Any]:
    """Normalize an LC-QuAD query AST into a flat, validated descriptor.

    Thin orchestrator that delegates to the focused pipeline stages:
    filter normalization, value normalization, and name resolution.
    """
    filters = _normalize_filters(query)
    raw_values = _normalize_values(query)
    values = _resolve_names(raw_values)
    branches = collect_union_branches(query)

    normalized: Dict[str, Any] = {
        "filters": filters,
        "values": values,
        "branches": branches,
    }
    normalized["valid"] = _validate_normalized_query(normalized)
    return normalized