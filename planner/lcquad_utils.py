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


def _is_filter_node(node: Any) -> bool:
    """Return True if the node represents a FILTER construct."""
    name = _node_name(node)
    return isinstance(name, str) and name.lower() == "filter"


def _is_subquery_node(node: Any) -> bool:
    """Return True if the node represents a (sub)SELECT construct."""
    name = _node_name(node)
    return isinstance(name, str) and name.lower() in ("select", "subselect")


def _all_inputs(node: Any) -> Iterable[Any]:
    """Yield all input/child nodes of a node uniformly."""
    return _node_children(node)


def _flatten(items: Iterable[Any]) -> List[Any]:
    """Flatten one level of nested iterables into a single list."""
    flattened: List[Any] = []
    for item in items:
        if isinstance(item, (list, tuple)):
            flattened.extend(item)
        else:
            flattened.append(item)
    return flattened


def parse_filter_expr(node: Any) -> Optional[Dict[str, Any]]:
    """Parse a FILTER node into a normalized expression dictionary."""
    if node is None:
        return None
    expr = getattr(node, "expr", None)
    if expr is None and isinstance(node, dict):
        expr = node.get("expr")
    return {
        "type": "filter",
        "name": local_name(_node_name(node) or ""),
        "expr": expr,
    }


def _extract_filter_plan(node: Any) -> List[Dict[str, Any]]:
    """Extract filter plan entries from a single node (filter phase)."""
    plan: List[Dict[str, Any]] = []
    if _is_filter_node(node):
        parsed = parse_filter_expr(node)
        if parsed is not None:
            plan.append(parsed)
    return plan


def _extract_value_plan(node: Any) -> List[Dict[str, Any]]:
    """Extract value plan entries from a single node (value phase)."""
    values = extract_values(node)
    if not values:
        return []
    return [{
        "type": "values",
        "name": local_name(_node_name(node) or ""),
        "values": [local_name(v) if isinstance(v, str) else v for v in values],
    }]


def _extract_subquery_nodes(root: Any) -> Iterable[Any]:
    """Traverse the AST and yield every nested subquery node (traversal phase)."""
    stack = [root]
    seen = set()
    while stack:
        node = stack.pop()
        node_id = id(node)
        if node_id in seen:
            continue
        seen.add(node_id)
        if node is not root and _is_subquery_node(node):
            yield node
        for child in _all_inputs(node):
            stack.append(child)


def extract_subquery_plan(alg: Any, question: Any, owl: Any) -> Dict[str, Any]:
    """Build a normalized plan for a (sub)query algebra tree.

    This is the public entry point. It orchestrates the filter, value,
    and subquery-traversal helpers while preserving the original public
    signature and return contract.
    """
    filters: List[Dict[str, Any]] = []
    values: List[Dict[str, Any]] = []

    stack = [alg]
    seen = set()
    while stack:
        node = stack.pop()
        node_id = id(node)
        if node_id in seen:
            continue
        seen.add(node_id)
        filters.extend(_extract_filter_plan(node))
        values.extend(_extract_value_plan(node))
        for child in _all_inputs(node):
            stack.append(child)

    subqueries = [
        extract_subquery_plan(sub, question, owl)
        for sub in _extract_subquery_nodes(alg)
    ]

    return {
        "question": question,
        "owl": owl,
        "filters": _flatten(filters),
        "values": _flatten(values),
        "subqueries": subqueries,
    }