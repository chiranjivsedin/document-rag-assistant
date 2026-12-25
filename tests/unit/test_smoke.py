"""Smoke test: the package and its key dependencies import, also on Python before 3.14."""

import ast
import builtins
from pathlib import Path

import pytest


def test_imports():
    import langchain_core  # noqa: F401
    import langchain_ollama  # noqa: F401
    import langchain_text_splitters  # noqa: F401
    import pypdf  # noqa: F401
    import rag  # noqa: F401


SOURCES = sorted((Path(__file__).parents[2] / "src" / "rag").rglob("*.py"))


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.stem)
def test_no_annotation_uses_a_builtin_that_its_class_redefines(path):
    """Before Python 3.14 annotations are evaluated as the class is built: after a method called `list`, `list[str]`
    is that method and the import fails. `from __future__ import annotations` avoids it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if any(isinstance(node, ast.ImportFrom) and node.module == "__future__" for node in tree.body):
        return
    for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
        redefined = set()
        for method in (node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
            arguments = [node.annotation for node in ast.walk(method.args) if isinstance(node, ast.arg)]
            used = {name.id for part in (*arguments, method.returns) if part for name in ast.walk(part)
                    if isinstance(name, ast.Name)}
            assert not used & redefined, f"{cls.name}.{method.name} uses {used & redefined} in an annotation"
            if hasattr(builtins, method.name):
                redefined.add(method.name)
