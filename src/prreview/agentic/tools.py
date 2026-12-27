"""The closed list of read-only tools an analyst may ask for (course ch. 3: tool use).

The LLM writes a tool name and arguments; this code checks them, runs the tool and returns text.
No tool writes, executes or opens the network, so a hostile repository can at worst waste turns.
The docstrings are shown to the LLM: they are its instruction manual.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Callable
from pathlib import Path

import networkx as nx

from prreview.agentic.contracts import ToolCall, ToolName
from prreview.agentic.facts import RepoFacts
from prreview.agentic.limits import (
    MAX_CODE_CHARS_PER_REVIEW,
    MAX_CODE_LINES,
    MAX_LINE_CHARS,
    MAX_LISTED,
    MAX_SEARCH_HITS,
)
from prreview.llm_steps.redact import redact_secrets
from prreview.llm_steps.sanitize import wrap_untrusted
from prreview.nodes.ingest import MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import AgentName, ChangedFile, PRContext

TOOLS_BY_AGENT: dict[AgentName, tuple[ToolName, ...]] = {
    "dependency": (
        "read_code",
        "show_change",
        "search_code",
        "module_links",
        "impact_of",
        "compare_api",
        "new_packages",
    ),
    "debt": ("read_code", "show_change", "search_code", "compare_api"),
    "security": ("read_code", "show_change", "search_code", "module_links"),
}


class ToolError(Exception):
    """A request the tool refuses; the message goes back to the LLM so it can correct itself."""


class Toolbox:
    """Runs the tools for one review and counts the source text that is shown to the LLM."""

    def __init__(self, pr: PRContext, facts: RepoFacts) -> None:
        self._pr = pr
        self._facts = facts
        self._graph: nx.DiGraph = nx.DiGraph()
        self._graph.add_nodes_from(facts.modules)
        self._graph.add_edges_from((e.source, e.target) for e in facts.edges_after)
        self._path_to_module = {path: module for module, path in facts.modules.items()}
        self.code_chars = 0
        self._tools: dict[ToolName, Callable[[ToolCall], str]] = {
            "read_code": self.read_code,
            "show_change": self.show_change,
            "search_code": self.search_code,
            "module_links": self.module_links,
            "impact_of": self.impact_of,
            "compare_api": self.compare_api,
            "new_packages": self.new_packages,
        }

    def manual(self, agent: AgentName) -> str:
        """Text describing the tools of one agent, built from the docstrings."""
        return "\n".join(
            f"- {name}: {' '.join((self._tools[name].__doc__ or '').split())}"
            for name in TOOLS_BY_AGENT[agent]
        )

    def leads(self) -> str:
        """Short list of computed facts worth a look; the agents judge whether they are problems.

        Dangerous calls are left out on purpose: the Security Analyst must find them by reading, and code
        then confirms them.
        """
        lines = [
            f"dependency: public {c.name} in {c.path} {c.kind}, still imported by {len(c.users)} module(s)"
            for c in self._facts.api_changes[:MAX_LISTED]
        ]
        lines += [
            f"dependency: new third-party package {p.package} in {p.path}:{p.line}"
            for p in self._facts.new_packages[:MAX_LISTED]
        ]
        lines += [
            f"debt: {s.path} has {s.lines_after} lines and {s.definitions_after} definitions, "
            f"{s.lines_after - s.lines_before:+d} lines and "
            f"{s.definitions_after - s.definitions_before:+d} definitions in this PR"
            for s in self._facts.sizes[:MAX_LISTED]
        ]
        return wrap_untrusted("\n".join(lines)) if lines else "none"

    def run(self, agent: AgentName, call: ToolCall) -> str:
        """Run one tool. A refusal is returned as text: it is information, not a crash."""
        if call.tool not in TOOLS_BY_AGENT[agent]:
            return f"ERROR: {call.tool} is not one of your tools."
        try:
            return self._tools[call.tool](call)
        except (ToolError, IngestError) as exc:
            return f"ERROR: {redact_secrets(str(exc))[:200]}"

    # --- the tools -------------------------------------------------------------------------------

    def read_code(self, call: ToolCall) -> str:
        """Read up to 80 numbered lines of a Python file. target = file path, line = first line,
        side = "head" (after the PR) or "base" (before it)."""
        lines = self._read(call.target, call.side).splitlines()
        if call.line > max(1, len(lines)):
            raise ToolError(f"the file has only {len(lines)} lines")
        shown = lines[call.line - 1 : call.line - 1 + MAX_CODE_LINES]
        numbered = [f"{n:5d} {text[:MAX_LINE_CHARS]}" for n, text in enumerate(shown, start=call.line)]
        return f"{len(lines)} lines in total.\n" + self._show(numbered)

    def show_change(self, call: ToolCall) -> str:
        """Show what the PR changed in one file (80 lines at most), with the line numbers of the file after
        the PR. target = file path, line = where to start, only useful for a long change."""
        item = next((f for f in self._pr.file_details if f.path == call.target), None)
        if item is None:
            raise ToolError("this file is not changed by the PR")
        diff = self._diff(item)
        start = 0
        if len(diff) > MAX_CODE_LINES:  # a short change is always shown whole, whatever line was asked
            start = next((i for i, (number, _text) in enumerate(diff) if number >= call.line), 0)
        shown = diff[start : start + MAX_CODE_LINES]
        rest = len(diff) - start - len(shown)
        more = f" {rest} more: ask again with line = {diff[start + len(shown)][0]}." if rest else ""
        return f"{len(diff)} lines in total.{more}\n" + self._show([text for _number, text in shown])

    def opening_change(self) -> str:
        """The changed source code, given to every analyst before its first turn (80 lines at most).

        Design note: agents used to finish without reading any code. Now nobody can judge without it.
        """
        lines: list[str] = []
        hidden: list[str] = []
        for item in self._pr.file_details:
            if item.category != "source" or not item.path.endswith(".py"):
                continue
            try:
                diff = [text for _number, text in self._diff(item)]
            except (ToolError, IngestError):
                hidden.append(item.path)
                continue
            room = MAX_CODE_LINES - len(lines)
            if room > 1:
                lines += [f"FILE {item.path}", *diff[: room - 1]]
            if len(diff) > room - 1:
                hidden.append(item.path)
        if not lines:
            return "none in Python source files"
        try:
            text = self._show(lines)
        except ToolError as exc:
            return str(exc)
        note = wrap_untrusted(", ".join(hidden[:MAX_LISTED]), max_chars=1500) if hidden else ""
        return text + (f"\nNot fully shown, use show_change: {note}" if note else "")

    def search_code(self, call: ToolCall) -> str:
        """Find a word or exact text in all indexed Python files after the PR (20 results at most).
        target = the text."""
        needle = call.target.strip()
        if len(needle) < 3:
            raise ToolError("search at least 3 characters")
        hits: list[str] = []
        for path in sorted(self._path_to_module):
            try:
                text = self._read(path, "head")
            except (ToolError, IngestError):
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if needle in line:
                    hits.append(f"{path}:{number}: {line.strip()[:MAX_LINE_CHARS]}")
                    if len(hits) == MAX_SEARCH_HITS:
                        return self._show(hits) + f"\nStopped at {MAX_SEARCH_HITS} results."
        return self._show(hits) if hits else "No result."

    def module_links(self, call: ToolCall) -> str:
        """List what a module imports and which modules import it, with its layer and the links added by
        the PR. target = module name or file path."""
        module = self._module(call.target)
        before = {(e.source, e.target) for e in self._facts.edges_before}
        added = [[u, v] for u, v in sorted(self._graph.edges) if module in (u, v) and (u, v) not in before]
        return self._facts_text(
            {
                "module": module,
                "layer": self._layer(module),
                "layers_top_to_bottom": list(self._facts.layers),
                "imports": self._short(self._graph.successors(module)),
                "imported_by": self._short(self._graph.predecessors(module)),
                "links_added_by_pr": added[:MAX_LISTED],
            }
        )

    def impact_of(self, call: ToolCall) -> str:
        """Count the modules that depend on a module, directly or not. target = module name or path."""
        module = self._module(call.target)
        dependents = nx.ancestors(self._graph, module)  # u -> v means "u imports v"
        return self._facts_text(
            {
                "module": module,
                "dependents": len(dependents),
                "modules_in_repo": self._graph.number_of_nodes(),
                "examples": self._short(dependents),
            }
        )

    def compare_api(self, call: ToolCall) -> str:
        """For one changed file: size before and after, and public functions or classes that were removed
        or whose parameters changed, with the modules still using them. target = file path."""
        size = next((s for s in self._facts.sizes if s.path == call.target), None)
        changes = [c for c in self._facts.api_changes if c.path == call.target]
        if size is None and not changes:
            raise ToolError("no such changed Python source file")
        return self._facts_text(
            {
                "size": size.model_dump(exclude={"path"}) if size else None,
                "api_changes": [
                    {**c.model_dump(exclude={"path"}), "users": c.users[:MAX_LISTED]}
                    for c in changes[:MAX_LISTED]
                ],
            }
        )

    def new_packages(self, _call: ToolCall) -> str:
        """List third-party packages that the PR imports for the first time. No target needed."""
        return self._facts_text(
            {"new_packages": [p.model_dump() for p in self._facts.new_packages[:MAX_LISTED]]}
        )

    # --- helpers ---------------------------------------------------------------------------------

    def _diff(self, item: ChangedFile) -> list[tuple[int, str]]:
        """Changed lines with a little context: (line number after the PR, text to show)."""
        old = "" if item.status == "A" else self._read(item.old_path or item.path, "base")
        new = "" if item.status == "D" else self._read(item.path, "head")
        rows: list[tuple[int, str]] = []
        number = 1
        for text in list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""))[2:]:
            if text.startswith("@@"):
                number = max(1, int(text.split("+")[1].split(" ")[0].split(",")[0]))
                rows.append((number, "..."))
            elif text.startswith("-"):  # gone after the PR, so it has no line number
                rows.append((number, f"      {text[:MAX_LINE_CHARS]}"))
            else:
                rows.append((number, f"{number:5d} {text[:MAX_LINE_CHARS]}"))
                number += 1
        return rows

    def _read(self, rel_path: str, side: str) -> str:
        if not rel_path.endswith(".py"):
            raise ToolError("only Python files can be read; give a path ending in .py")
        root = Path(self._pr.head_dir if side == "head" else self._pr.base_dir)
        path = safe_resolve_in_worktree(root, rel_path)
        if path.is_symlink() or not path.is_file():
            raise ToolError("no such file")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ToolError("file too large")
        return path.read_text(encoding="utf-8", errors="replace")

    def _show(self, lines: list[str]) -> str:
        """Redact secrets, mark the text as untrusted data and count it."""
        text = redact_secrets("\n".join(lines))
        if self.code_chars + len(text) > MAX_CODE_CHARS_PER_REVIEW:
            raise ToolError("the code reading limit of this review is reached; finish with what you know")
        self.code_chars += len(text)
        return wrap_untrusted(text, max_chars=MAX_CODE_LINES * (MAX_LINE_CHARS + 10))

    def _facts_text(self, facts: dict[str, object]) -> str:
        # Names of files and modules are chosen by the author of the PR: untrusted too.
        return wrap_untrusted(redact_secrets(json.dumps(facts, sort_keys=True)), max_chars=6000)

    def _module(self, target: str) -> str:
        module = self._path_to_module.get(target, target)
        if module not in self._graph:
            raise ToolError("unknown module; use a module name or a file path of this repository")
        return module

    def _layer(self, module: str) -> str:
        best = ("", "none")
        for name, prefixes in self._facts.layers.items():
            for prefix in prefixes:
                if (module == prefix or module.startswith(prefix + ".")) and len(prefix) > len(best[0]):
                    best = (prefix, name)
        return best[1]

    @staticmethod
    def _short(names: object) -> list[str]:
        ordered = sorted(names)  # type: ignore[call-overload]
        extra = len(ordered) - MAX_LISTED
        return ordered[:MAX_LISTED] + ([f"... and {extra} more"] if extra > 0 else [])
