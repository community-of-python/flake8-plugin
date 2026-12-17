from __future__ import annotations
import ast
import dataclasses
import itertools
import typing
from collections import defaultdict

from community_of_python_flake8_plugin.violation_codes import ViolationCodes
from community_of_python_flake8_plugin.violations import Violation


def is_tuple_unpacking(assign_node: ast.Assign) -> bool:
    return bool(assign_node.targets and isinstance(assign_node.targets[0], ast.Tuple))


def extract_names(expression: ast.expr) -> typing.Iterable[str]:
    if isinstance(expression, ast.Name):
        yield expression.id
    elif isinstance(expression, ast.Tuple):
        for one_elt in expression.elts:
            yield from extract_names(one_elt)


def is_single_line_assignment(assign_node: ast.Assign | ast.AnnAssign) -> bool:
    """Check if assignment value fits on a single line."""
    # For simple values, they're always single line
    if isinstance(assign_node.value, (ast.Constant, ast.Name, ast.Attribute)):
        return True

    # For complex expressions, check if they span multiple lines
    # We'll consider it multi-line if the end line is different from start line
    if hasattr(assign_node, "lineno") and assign_node.value is not None and hasattr(assign_node.value, "end_lineno"):
        return assign_node.lineno == assign_node.value.end_lineno

    return True


@typing.final
@dataclasses.dataclass(kw_only=True, slots=True, frozen=True)
class UsageCollector(ast.NodeVisitor):
    variable_usage: defaultdict[str, list[ast.Name]] = dataclasses.field(default_factory=lambda: defaultdict(list))
    assigned_variable_names: set[str] = dataclasses.field(default_factory=set)
    variable_assignments: dict[str, ast.Assign | ast.AnnAssign] = dataclasses.field(default_factory=dict)
    blocked_names: set[str] = dataclasses.field(default_factory=set)

    def visit_Name(self, name_node: ast.Name) -> None:
        self.variable_usage[name_node.id].append(name_node)
        self.generic_visit(name_node)

    def visit_Assign(self, assign_node: ast.Assign) -> None:
        # Skip collecting variables from tuple unpacking assignments
        if is_tuple_unpacking(assign_node):
            self.generic_visit(assign_node)
            return

        for one_target in assign_node.targets:
            one_names = list(extract_names(one_target))
            self.assigned_variable_names.update(one_names)
            # Store the assignment node for each variable
            for one_name in one_names:
                self.variable_assignments[one_name] = assign_node
        self.generic_visit(assign_node)

    def visit_AugAssign(self, aug_assign_node: ast.AugAssign) -> None:
        self.assigned_variable_names.update(list(extract_names(aug_assign_node.target)))
        self.generic_visit(aug_assign_node)

    def visit_AnnAssign(self, ann_assign_node: ast.AnnAssign) -> None:
        extracted_names: typing.Final = list(extract_names(ann_assign_node.target))  # noqa: COP011
        self.assigned_variable_names.update(extracted_names)
        # Store the assignment node for each variable
        for one_name in extracted_names:
            self.variable_assignments[one_name] = ann_assign_node
        self.generic_visit(ann_assign_node)

    def visit(self, one_node: ast.AST) -> None:  # noqa: COP007 -- ast.NodeVisitor dispatch API
        if isinstance(
            one_node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
                ast.Lambda,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            self.blocked_names.update(one_item.id for one_item in ast.walk(one_node) if isinstance(one_item, ast.Name))
        else:
            ast.NodeVisitor.visit(self, one_node)

    def visit_Global(self, one_node: ast.Global) -> None:
        self.blocked_names.update(one_node.names)

    def visit_Nonlocal(self, one_node: ast.Nonlocal) -> None:
        self.blocked_names.update(one_node.names)


def collect_variable_usage_and_stores_with_nodes(
    function_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[dict[str, list[ast.Name]], set[str], dict[str, ast.Assign | ast.AnnAssign]]:
    collector: typing.Final = UsageCollector()
    for one_statement in function_node.body:
        collector.visit(one_statement)
    collector.assigned_variable_names.difference_update(collector.blocked_names)
    return dict(collector.variable_usage), collector.assigned_variable_names, collector.variable_assignments


def is_deferred_use(one_parent: ast.AST, one_child: ast.AST) -> bool:
    if isinstance(one_parent, (ast.ExceptHandler, ast.match_case)):
        return True
    if isinstance(one_parent, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return True
    if isinstance(one_parent, ast.BoolOp):
        return one_child is not one_parent.values[0]
    if isinstance(one_parent, ast.IfExp):
        return one_child is not one_parent.test
    if isinstance(one_parent, ast.Compare):
        return one_child in one_parent.comparators[1:]
    return False


def find_eager_statement(current_usage: ast.AST, parent_nodes: dict[ast.AST, ast.AST]) -> ast.stmt | None:
    while not isinstance(current_usage, ast.stmt):
        one_parent = parent_nodes.get(current_usage)
        if one_parent is None or is_deferred_use(one_parent, current_usage):
            return None
        current_usage = one_parent
    if isinstance(current_usage, (ast.While, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Assert)):
        return None
    return current_usage


def is_used_in_next_statement(
    assign_node: ast.Assign | ast.AnnAssign,
    usage_nodes: list[ast.Name],
    parent_nodes: dict[ast.AST, ast.AST],
    /,
) -> bool:
    """Require an eager use in the next statement of the same suite."""
    if assign_node.value is None:
        return False
    if isinstance(assign_node, ast.Assign) and (
        len(assign_node.targets) != 1 or not isinstance(assign_node.targets[0], ast.Name)
    ):
        return False
    load_usages: typing.Final = [one_node for one_node in usage_nodes if isinstance(one_node.ctx, ast.Load)]
    if len(load_usages) != 1:
        return False
    one_statement: typing.Final = find_eager_statement(load_usages[0], parent_nodes)
    one_parent: typing.Final = parent_nodes.get(assign_node)
    if one_statement is None or one_parent is None or parent_nodes.get(one_statement) is not one_parent:
        return False
    return any(
        one_previous is assign_node and one_following is one_statement
        for _, statements in ast.iter_fields(one_parent)
        if isinstance(statements, list)
        for one_previous, one_following in itertools.pairwise(statements)
    )


@typing.final
@dataclasses.dataclass(kw_only=True, slots=True, frozen=True)
class TempVarCheck(ast.NodeVisitor):
    syntax_tree: ast.AST
    violations: list[Violation] = dataclasses.field(default_factory=list)

    def visit_FunctionDef(self, ast_node: ast.FunctionDef) -> None:
        self._check_temporary_variables(ast_node)
        self.generic_visit(ast_node)

    def visit_AsyncFunctionDef(self, ast_node: ast.AsyncFunctionDef) -> None:
        self._check_temporary_variables(ast_node)
        self.generic_visit(ast_node)

    def _check_temporary_variables(self, ast_node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        parent_nodes: typing.Final = {
            one_child: one_parent for one_parent in ast.walk(ast_node) for one_child in ast.iter_child_nodes(one_parent)
        }
        usage_and_stores: typing.Final = collect_variable_usage_and_stores_with_nodes(ast_node)
        variable_usages: typing.Final = usage_and_stores[0]
        assigned_variable_names: typing.Final = usage_and_stores[1]
        variable_assignments: typing.Final = usage_and_stores[2]

        for variable_name, usages in variable_usages.items():
            if variable_name.startswith("_") or variable_name in {"self", "cls"}:
                continue

            store_count = len(
                [one_usage_element for one_usage_element in usages if isinstance(one_usage_element.ctx, ast.Store)]
            )
            load_count = len(
                [one_usage_element for one_usage_element in usages if isinstance(one_usage_element.ctx, ast.Load)]
            )

            # Check if variable is assigned once and used once
            if store_count == 1 and load_count == 1 and variable_name in assigned_variable_names:
                # Get the assignment node
                assign_node = variable_assignments.get(variable_name)
                if not assign_node:
                    continue

                # Check if it's a single-line assignment
                if not is_single_line_assignment(assign_node):
                    continue

                # Check adjacency in the statement suite, independently of physical lines
                if is_used_in_next_statement(assign_node, usages, parent_nodes):
                    # Only flag the variable that is assigned and then immediately used
                    # Find the store usage (assignment)
                    store_usages = [one_node for one_node in usages if isinstance(one_node.ctx, ast.Store)]
                    if store_usages:
                        first_store = store_usages[0]
                        self.violations.append(
                            Violation(
                                line_number=first_store.lineno,
                                column_number=first_store.col_offset,
                                violation_code=ViolationCodes.TEMP_VAR,
                            )
                        )
