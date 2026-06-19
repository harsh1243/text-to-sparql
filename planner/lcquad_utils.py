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


def parse_filter_expr(expr, filters):
    """Parse a FILTER expression node, appending normalized filters."""
    if expr is None or not isinstance(expr, CompValue):
        return filters
    # Handle conjunctions/disjunctions recursively
    for child_key in ("expr", "other"):
        child = expr.get(child_key)
        if isinstance(child, CompValue):
            parse_filter_expr(child, filters)
    var = _cv_get(expr, "var")
    value = extract_values(expr)
    if var is not None and value is not None:
        filters.append({
            "variable": str(var),
            "value": value,
        })
    return filters


def extract_values(node):
    """Extract a concrete value (URI/Literal) from an algebra node, if any."""
    if node is None:
        return None
    if isinstance(node, (URIRef, Literal)):
        return str(node)
    if isinstance(node, CompValue):
        for key in ("value", "expr", "other"):
            val = node.get(key)
            if isinstance(val, (URIRef, Literal)):
                return str(val)
    return None


def _normalize_triple(triple):
    """Normalize a single (s, p, o) triple into a serializable dict."""
    s, p, o = triple

    def _term(t):
        if isinstance(t, Variable):
            return {"type": "variable", "value": str(t)}
        if isinstance(t, Path):
            return {"type": "path", "value": str(t)}
        if isinstance(t, URIRef):
            return {"type": "uri", "value": str(t)}
        if isinstance(t, Literal):
            return {"type": "literal", "value": str(t)}
        return {"type": "unknown", "value": str(t)}

    return {
        "subject": _term(s),
        "predicate": _term(p),
        "object": _term(o),
    }


def collect_bgp_triples(algebra):
    """Collect and normalize BGP triples (with filters) from a SPARQL algebra tree.

    Public signature preserved. Internally delegates to focused helpers:
    - _flatten:        traverse algebra tree to gather raw triples
    - parse_filter_expr / extract_values: handle FILTER expressions
    - _normalize_triple: normalize triple structures
    """
    raw_triples = _flatten(algebra)
    triples = [_normalize_triple(t) for t in raw_triples]

    filters = []
    _collect_filters(algebra, filters)

    return {
        "triples": triples,
        "filters": filters,
    }


def _collect_filters(node, filters):
    """Recursively walk algebra nodes collecting FILTER expressions."""
    if node is None:
        return filters
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_filters(item, filters)
        return filters
    if isinstance(node, CompValue):
        if node.name == "Filter":
            expr = _cv_get(node, "expr")
            parse_filter_expr(expr, filters)
        for child_key in ("p", "p1", "p2", "expr", "part", "graph"):
            child = node.get(child_key)
            if isinstance(child, (CompValue, list, tuple)):
                _collect_filters(child, filters)
    return filters


from graphviz import Digraph
from IPython.display import Image, display


def visualize_plan(plan, filename="query_plan"):

    g = Digraph()

    for step in plan["steps"]:
        label = f"{step['step']} : {step['action']}"

        if "property" in step:
            label += f"\n{step['property']}"

        if "output_variable" in step:
            label += f"\n→ {step['output_variable']}"
        elif "filter_variable" in step:
            label += f"\n⊓ {step['filter_variable']}"
        if "object_variable" in step:
            label += f"\n← {step['object_variable']}"

        g.node(str(step["step"]), label, shape="box")

    for i in range(len(plan["steps"]) - 1):
        s1 = plan["steps"][i]["step"]
        s2 = plan["steps"][i + 1]["step"]
        g.edge(str(s1), str(s2))

    path = g.render(filename, format="png", cleanup=True)

    display(Image(path))


KNOWN_QUESTION_WORDS = {
    "who", "what", "when", "where", "which", "whom", "whose", "why", "how",
}


def extract_question_word(q):
    q = q.strip().lower()
    for p in ["how many", "how much", "how long", "how old"]:
        if q.startswith(p):
            return p
    first = q.split()[0] if q.split() else ""
    return first if first in KNOWN_QUESTION_WORDS else "unknown"


RANGE_TO_SEMANTIC = {
    "http://dbpedia.org/ontology/Person": "Person",
    "http://dbpedia.org/ontology/Place": "Place",
    "http://dbpedia.org/ontology/Organisation": "Organisation",
}