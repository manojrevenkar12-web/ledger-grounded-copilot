"""The assistant answers from the synced books and what models return; it never sees the world's truth."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "lgc"
PRODUCT = ["assistant", "signals", "evals", "mcp"]


def imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def test_product_code_never_imports_the_world_or_the_lab():
    for pkg in PRODUCT:
        for f in (SRC / pkg).glob("*.py"):
            bad = {m for m in imports(f) if m.startswith(("lgc.world", "lgc.lab"))}
            assert not bad, f"{pkg}/{f.name} imports {bad}"


def test_only_world_and_lab_read_the_world_config():
    for f in SRC.rglob("*.py"):
        if f.parent.name in ("world", "lab"):
            continue
        text = f.read_text()
        assert 'load("world")' not in text and "world.yaml" not in text, f


def test_metric_definitions_live_in_config_not_in_code():
    for f in (SRC / "assistant").glob("*.py"):
        assert "SELECT amount" not in f.read_text(), f"{f.name} carries its own metric SQL"
