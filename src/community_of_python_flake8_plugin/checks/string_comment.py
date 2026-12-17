from __future__ import annotations
import ast
import dataclasses
import typing

from community_of_python_flake8_plugin.violation_codes import ViolationCodes
from community_of_python_flake8_plugin.violations import Violation


@typing.final
@dataclasses.dataclass(kw_only=True, slots=True, frozen=True)
class StringCommentCheck(ast.NodeVisitor):
    syntax_tree: ast.AST
    violations: list[Violation] = dataclasses.field(default_factory=list)

    def visit_FunctionDef(self, ast_node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for one_statement in ast_node.body[1:] if ast.get_docstring(ast_node) is not None else ast_node.body:
            self._check_statement(one_statement)
        # Nested functions own their docstrings; class attribute documentation is ignored.
        self.generic_visit(ast_node)

    def visit_AsyncFunctionDef(self, ast_node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(ast_node)

    def _check_statement(self, ast_node: ast.AST) -> None:
        if isinstance(ast_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if (
            isinstance(ast_node, ast.Expr)
            and isinstance(ast_node.value, ast.Constant)
            and isinstance(ast_node.value.value, str)
        ):
            self.violations.append(
                Violation(
                    line_number=ast_node.lineno,
                    column_number=ast_node.col_offset,
                    violation_code=ViolationCodes.STRING_COMMENT,
                )
            )
        for one_child in ast.iter_child_nodes(ast_node):
            self._check_statement(one_child)
