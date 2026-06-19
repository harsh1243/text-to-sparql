"""Utilities for handling LC-QuAD style SPARQL query ASTs.

This module centralizes query-handling concerns. The ``collect_union_branches``
function below has been refactored from a single 52-line block into several
smaller, single-responsibility helpers:

  * ``_iter_union_nodes``   -> traversal/recursion over the AST
  * ``_branch_is_valid``    -> branch filtering/validation
  * ``_extract_branch``     -> value/name extraction for a single branch
  * ``collect_union_branches`` -> thin orchestrator preserving the public API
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