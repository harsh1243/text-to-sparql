import re
import json
import urllib.request
import urllib.parse

from rdflib import URIRef, Literal
from rdflib.term import Variable
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.paths import Path


def _cv_get(node, *keys):
    """Safe getter for rdflib CompValue nodes.

    CompValue.get(missing_key) returns the key name as a bare string
    instead of None — this wrapper returns None for those false hits,
    accepting only CompValue, Variable, or Literal values.
    Pass multiple keys to try each in order (first valid hit wins).
    """
    for key in keys:
        val = node.get(key)
        if isinstance(val, (CompValue, Variable, Literal)):
            return val
    return None


def _flatten(node):
    """Recursively flatten nested algebra structures into a list of triples."""
    triples = []
    if node is None:
        return triples
    if isinstance(node, (list, tuple)):
        for item in node:
            triples.extend(_flatten(item))
        return triples
    if isinstance(node, CompValue):
        # A bare triple pattern stored as part/triples
        if node.name == "BGP":
            for triple in node.get("triples", []):
                triples.append(triple)
            return triples
        # Recurse into common child-bearing nodes
        for child_key in ("p", "p1", "p2", "expr", "part", "graph"):
            child = node.get(child_key)
            if isinstance(child, (CompValue, list, tuple)):
                triples.extend(_flatten(child))
    return triples


def _operand_to_str(operand):
    """Convert a single filter operand (Variable/Literal/URIRef/CompValue)
    into a normalized string representation, or None if unrecognized."""
    if operand is None:
        return None
    if isinstance(operand, Variable):
        return "?" + str(operand)
    if isinstance(operand, Literal):
        return str(operand)
    if isinstance(operand, URIRef):
        return str(operand)
    if isinstance(operand, CompValue):
        # Nested expression — delegate back to the main parser.
        return None
    return str(operand)


def _parse_comparison(expr):
    """Parse a comparison/relational filter expression node into a dict
    describing the operation, or None if it isn't a comparison."""
    op = expr.get("op")
    if not isinstance(op, str):
        return None

    left = _cv_get(expr, "expr", "left")
    right = _cv_get(expr, "other", "right")

    left_str = _operand_to_str(left)
    right_str = _operand_to_str(right)

    if left_str is None and right_str is None:
        return None

    return {
        "type": "comparison",
        "op": op,
        "left": left_str,
        "right": right_str,
    }


def _parse_logical(expr, filters):
    """Recurse into logical/nested conjunction or disjunction nodes,
    delegating each operand back to parse_filter_expr."""
    handled = False
    for child_key in ("expr", "other", "left", "right", "p1", "p2"):
        child = expr.get(child_key)
        if isinstance(child, CompValue):
            parse_filter_expr(child, filters)
            handled = True
        elif isinstance(child, (list, tuple)):
            for item in child:
                if isinstance(item, CompValue):
                    parse_filter_expr(item, filters)
                    handled = True
    return handled


def parse_filter_expr(expr, filters):
    """Dispatcher: parse a SPARQL FILTER expression node, appending any
    discovered filter descriptors to ``filters``.

    Maintains the original recursive return contract: returns ``filters``.
    """
    if expr is None or not isinstance(expr, CompValue):
        return filters

    name = getattr(expr, "name", None)

    # Logical connectives (AND/OR) and other compound nodes: recurse.
    if name in ("ConditionalAndExpression", "ConditionalOrExpression"):
        _parse_logical(expr, filters)
        return filters

    # Relational / comparison expressions.
    comparison = _parse_comparison(expr)
    if comparison is not None:
        filters.append(comparison)
        return filters

    # Fallback: attempt to recurse into any nested logical structure.
    _parse_logical(expr, filters)
    return filters


def visitor(node, filters):
    """Walk the algebra tree and parse any FILTER expressions encountered."""
    if node is None:
        return filters
    if isinstance(node, (list, tuple)):
        for item in node:
            visitor(item, filters)
        return filters
    if isinstance(node, CompValue):
        if node.name == "Filter":
            expr = node.get("expr")
            if isinstance(expr, CompValue):
                parse_filter_expr(expr, filters)
        for child_key in ("p", "p1", "p2", "expr", "part", "graph"):
            child = node.get(child_key)
            if isinstance(child, (CompValue, list, tuple)):
                visitor(child, filters)
    return filters


def is_valid_training_sample(algebra):
    """Return True if the parsed algebra yields at least one usable filter."""
    filters = []
    visitor(algebra, filters)
    return len(filters) > 0