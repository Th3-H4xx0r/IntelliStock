"""What an agent sees of each MCP tool: a description that says what it does, and every argument described.

The MCP server builds its tools from the API's internal OpenAPI document. A
direct tool's description is its operation's description (the route's
docstring up to a form feed), led by the summary when the description does not
open with it, and its arguments are the operation's parameters and request
body. These tests read the real app's document through the MCP server's own
catalog builder, so a new direct tool without a docstring, or with an argument
nobody described, fails here rather than reaching an agent as "Api Xyz".
"""
import ast
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from api import main
from api.mcp_routes import _first_sentence, build_internal_openapi, schema_hash
from mcp_server.catalog import build_catalog, canonical_schema_hash

MIN_DESCRIPTION_CHARS = 80
TOOLS_PY = Path(__file__).resolve().parents[1] / "mcp_server" / "tools.py"
# A name the instructions route to: a direct tool, a built-in or an operation_id.
_TOOLISH = re.compile(r"\b(?:get|list|create|start|stop|find|describe|call|live)_[a-z_]+\b")


def _tools_py_constant(name):
    """A literal constant of mcp_server/tools.py, read without importing it (it needs the mcp package)."""
    tree = ast.parse(TOOLS_PY.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not a constant of {TOOLS_PY}")


BUILTIN_TOOLS = _tools_py_constant("BUILTIN_TOOLS")


@pytest.fixture(scope="module")
def doc():
    return build_internal_openapi(main.app)


@pytest.fixture(scope="module")
def catalog(doc):
    return build_catalog(doc)


@pytest.fixture(scope="module")
def direct(catalog):
    """Direct tool name -> operation, as the MCP server lists them (a built-in's name is never a direct tool)."""
    return {op.tool: op for op in catalog.operations.values() if op.tool and op.tool not in BUILTIN_TOOLS}


def test_the_catalog_has_the_direct_tools(direct):
    assert {"get_account_summary", "get_positions", "get_orders", "get_instance", "list_instances",
            "create_backtest", "live_command"} <= set(direct)


def test_every_direct_tool_has_a_real_description(direct):
    short = {name: op.description or op.summary for name, op in direct.items()
             if len(op.description or op.summary) < MIN_DESCRIPTION_CHARS}
    assert not short, f"describe these routes in their docstrings: {short}"


def test_every_direct_tool_argument_is_described(direct):
    missing = []
    for name, op in sorted(direct.items()):
        for arg, schema in op.input_schema["properties"].items():
            if not schema.get("description"):
                missing.append(f"{name}.{arg}")
            if arg == "body":
                missing += [f"{name}.body.{field}" for field, sub in schema.get("properties", {}).items()
                            if not sub.get("description")]
    assert not missing, f"give these a description (Path/Query/Field): {missing}"


def test_summaries_are_docstring_sentences_not_function_names(doc):
    for route in main.app.routes:
        if not isinstance(route, APIRoute) or route.summary or not route.description:
            continue
        for method in route.methods:
            op = doc["paths"].get(route.path_format, {}).get(method.lower())
            if op is None:
                continue  # not offered over MCP
            assert op["summary"] == _first_sentence(route.description), route.path_format
            assert op["summary"] != route.name.replace("_", " ").title(), route.path_format


def test_the_public_schema_keeps_fastapis_summaries():
    # Only the MCP document is rewritten; the app's own schema is FastAPI's.
    assert main.app.openapi()["paths"]["/brokerages/{brokerage_id}/positions"]["get"]["summary"] == (
        "Api Brokerage Positions")


def test_developer_notes_after_a_form_feed_stay_out_of_the_tool(direct):
    positions = direct["get_positions"].description
    assert positions.startswith("Open positions and uninvested cash of one brokerage account")
    assert "\f" not in positions and "dashboard" not in positions


def test_first_sentence():
    assert _first_sentence("One line\nwrapped (e.g. this). Next one.\n\nPara two.") == "One line wrapped (e.g. this)."
    assert _first_sentence("No full stop") == "No full stop"


def test_every_tool_the_instructions_name_exists(catalog, direct):
    named = set(_TOOLISH.findall(_tools_py_constant("INSTRUCTIONS")))
    assert {"get_positions", "get_live_trading_logs", "create_backtest"} <= named
    unknown = named - set(direct) - set(BUILTIN_TOOLS) - set(catalog.operations)
    assert not unknown, f"the MCP instructions name tools the API does not offer: {sorted(unknown)}"


def test_health_and_the_mcp_server_agree_on_the_schema_hash(doc):
    # /health publishes schema_hash(app); the MCP server accepts a document only when its published hash is
    # canonical_schema_hash of its paths and components, and refetches when /health reports another.
    assert doc["x-mcp-schema-hash"] == schema_hash(main.app) == canonical_schema_hash(
        doc["paths"], doc.get("components"))
