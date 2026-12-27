"""Compare agent mode with the default rules on problems that the default rules do not look for.

Usage: python -m eval.compare_extra [--set first|new] [--check] [--limit N]
`--check` builds every pull request and checks its label without any LLM.
Only Gemini is used: when it is unavailable the script stops, and the next start continues from there.
`first`: the 30 examples used to find the faults of the agents. `new`: written before the fixed agents ran.
Results: `reports/eval/extra/results_*.jsonl` (details), `eval/results/agents/extra*.{json,md}`.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from eval.compare_agents_dev import ROOT, SharedAnalysts, gemini_only, load_rows, model_was_missing
from eval.extra_problems import PROBLEMS, Problem
from eval.extra_problems_new import NEW_PROBLEMS
from eval.make_injections import _run_git as git
from eval.oracle import InjectionManifest
from prreview.agentic.graph import run_agentic_review
from prreview.config import Settings, load_settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import LLM, LLMCache

RUN_DIR = ROOT / "reports/eval/extra"
MANIFEST = ROOT / "eval/datasets/injection_manifest.json"
NEAR = 8  # lines between a remark and the changed code to call it "about the same place"
ORDER = ("approve", "comment", "request_changes", "block")
GROUPS = ("api", "dependency", "god_module", "risky_call", "other_risk", "logic", "control")


def host_copies() -> dict[str, tuple[Path, str, str | None]]:
    """Clone each host once, so the repositories of the frozen benchmark are never touched."""
    manifest = InjectionManifest.model_validate_json(MANIFEST.read_bytes())
    hosts: dict[str, tuple[Path, str, str | None]] = {}
    for ex in manifest.examples:
        name = ex.host_repo.split("/")[-1].replace("_host", "")
        if ex.kind == "gold_pr" or name in hosts:
            continue
        copy = RUN_DIR / "hosts" / name
        if not copy.exists():
            copy.parent.mkdir(parents=True, exist_ok=True)
            source = (ROOT / ex.repo_dir).resolve()
            git(source, ["clone", "--quiet", "--no-checkout", str(source), str(copy)])
        hosts[name] = (copy, ex.base_sha, ex.arch_config)
    return hosts


def new_texts(problem: Problem, repo: Path, base: str) -> dict[str, tuple[str, str]]:
    """Text before and after, for every file of the pull request."""
    paths = {path for path, _old, _new in problem.edits} | set(problem.append) | set(problem.imports)
    texts: dict[str, tuple[str, str]] = {}
    for path in sorted(paths):
        before = git(repo, ["show", f"{base}:{path}"]).decode("utf-8")
        after = before
        for target, old, new in problem.edits:
            if target == path:
                if old not in after:
                    raise ValueError(f"{problem.id}: text to replace not found in {path}")
                after = after.replace(old, new)
        if path in problem.imports:
            tree = ast.parse(after)
            first = next(
                n.lineno for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef))
            )
            lines = after.splitlines(keepends=True)
            after = "".join([*lines[: first - 1], problem.imports[path], *lines[first - 1 :]])
        after += problem.append.get(path, "")
        ast.parse(after)  # a pull request with a syntax error would be a different test
        texts[path] = (before, after)
    return texts


def build(problem: Problem, repo: Path, base: str) -> str:
    """Commit the pull request in the copy and return its SHA (same input, same SHA)."""
    index = {"GIT_INDEX_FILE": str((RUN_DIR / "index.tmp").resolve())}
    git(repo, ["read-tree", base], extra_env=index)
    for path, (_before, after) in new_texts(problem, repo, base).items():
        blob = git(repo, ["hash-object", "-w", "--stdin"], input_bytes=after.encode("utf-8")).decode().strip()
        git(repo, ["update-index", "--cacheinfo", f"100644,{blob},{path}"], extra_env=index)
    tree = git(repo, ["write-tree"], extra_env=index).decode().strip()
    head = git(repo, ["commit-tree", tree, "-p", base, "-m", "change"], extra_env=index).decode().strip()
    git(repo, ["update-ref", f"refs/heads/extra/{problem.id}", head])
    return head


def changed_lines(repo: Path, base: str, head: str, path: str) -> list[int]:
    """Line numbers, after the pull request, that git reports as changed."""
    found: list[int] = []
    for line in git(repo, ["diff", "-U0", base, head, "--", path]).decode("utf-8", "replace").splitlines():
        if line.startswith("@@"):
            start, _, count = line.split("+")[1].split(" ")[0].partition(",")
            found.extend(range(int(start), int(start) + max(1, int(count or 1))))
    return found


def review(
    problem: Problem, host: tuple[Path, str, str | None], settings: Settings, llm: LLM
) -> dict[str, Any]:
    """Review one pull request with both modes, on the same analyser output."""
    repo, base, config = host
    head = build(problem, repo, base)
    analysts, out = SharedAnalysts(), RUN_DIR / "examples" / problem.id

    def options(mode: str) -> ReviewOptions:
        return ReviewOptions(
            use_llm=mode == "agents",
            sandbox_mode="none",
            config_path=ROOT / config if config else None,
            out_dir=out / mode,
            cleanup=True,
            workdir=(RUN_DIR / "workdir").resolve(),
        )

    rules = run_review(repo, base, head, options("rules"), settings=settings, agent_runner=analysts)
    started = time.perf_counter()
    agents = run_agentic_review(
        repo,
        base,
        head,
        options("agents"),
        settings=settings,
        llm=llm,
        cache=LLMCache(settings.llm_cache_dir),
        agent_runner=analysts,
    )
    return {
        "example_id": problem.id,
        "rules": rules.model_dump(mode="json"),
        "agents": agents.model_dump(mode="json"),
        "agent_log": json.loads((out / "agents/agents.json").read_text(encoding="utf-8")),
        "changed": changed_lines(repo, base, head, problem.file),
        "seconds": round(time.perf_counter() - started, 1),
    }


def score(problem: Problem, row: dict[str, Any]) -> dict[str, Any]:
    """What each mode said about the problem. `untested` findings are ignored: they name no problem."""

    def reported(mode: str) -> list[dict[str, Any]]:
        return [f for f in row[mode]["findings"] if f["category"] != "DEBT_untested"]

    def names_it(mode: str) -> bool:
        return problem.category is not None and any(
            f["category"] == problem.category and f["location"]["path"] == problem.file
            for f in reported(mode)
        )

    near = [
        r
        for r in row["agent_log"]["remarks"]
        if r["status"] == "not_confirmed"
        and r["path"] == problem.file
        and any(abs(r["line"] - line) <= NEAR for line in row["changed"])
    ]
    known = {f["id"] for f in reported("rules")}
    return {
        "id": problem.id,
        "group": problem.group,
        "truth": problem.truth,
        "rules_found": names_it("rules"),
        "agents_found": names_it("agents"),
        "remarks_near": [f"{r['subject']}: {r['explanation']}" for r in near],
        "remarks": len([r for r in row["agent_log"]["remarks"] if r["status"] == "not_confirmed"]),
        "rules_other": [f["title"] for f in reported("rules")],
        "agents_extra": [f["title"] for f in reported("agents") if f["id"] not in known],
        "rules_verdict": row["rules"]["verdict"],
        "agents_verdict": row["agents"]["verdict"],
        "seconds": row["seconds"],
        "agent_status": row["agent_log"]["status"],
    }


def to_markdown(scores: Sequence[dict[str, Any]]) -> str:
    """Table by group, then one line per pull request."""
    lines = [
        f"# Problems outside the default rules ({len(scores)} pull requests)",
        "",
        "Found = a finding with the right category at the right file. Remark = an agent wrote something",
        "about the changed lines that code could not prove; it counts for nothing in the review.",
        "",
        "| Group | PRs | Default rules: found | Agents: found | Agents: remark only | Verdict stricter |",
        "|---|---|---|---|---|---|",
    ]
    for group in GROUPS:
        rows = [s for s in scores if s["group"] == group]
        if not rows:
            continue
        only = sum(bool(s["remarks_near"]) and not s["agents_found"] for s in rows)
        stricter = sum(ORDER.index(s["agents_verdict"]) > ORDER.index(s["rules_verdict"]) for s in rows)
        found = [sum(s[key] for s in rows) for key in ("rules_found", "agents_found")]
        if group == "control":  # nothing to find: any new finding is a false alarm
            found = [sum(bool(s[key]) for s in rows) for key in ("rules_other", "agents_extra")]
        name = "control (false alarms)" if group == "control" else group
        lines.append(f"| {name} | {len(rows)} | {found[0]} | {found[1]} | {only} | {stricter} |")
    lines += [
        "",
        "| Pull request | Rules | Agents | Finding by agents | Remark on the changed lines |",
        "|---|---|---|---|---|",
    ]
    for s in scores:
        remark = " / ".join(s["remarks_near"]).replace("|", " ")[:220] or "-"
        found_text = ("; ".join(s["agents_extra"]) or "-").replace("|", " ")
        lines.append(
            f"| {s['id']} | {s['rules_verdict']} | {s['agents_verdict']} | {found_text} | {remark} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Build, review the missing pull requests, and write the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--set", choices=("first", "new"), default="first")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    problems = NEW_PROBLEMS if args.set == "new" else PROBLEMS
    hosts = host_copies()
    if args.check:
        for problem in problems:
            repo, base, _config = hosts[problem.host]
            print(problem.id, build(problem, repo, base)[:10])
        return 0
    settings = load_settings()
    llm = gemini_only(settings)
    results = RUN_DIR / f"results_{args.set}.jsonl"
    summary = ROOT / "eval/results/agents" / ("extra_new" if args.set == "new" else "extra")
    rows = load_rows(results)
    for number, problem in enumerate(problems[: args.limit], start=1):
        if problem.id in rows:
            continue
        row = review(problem, hosts[problem.host], settings, llm)
        if model_was_missing(row["agent_log"]):
            print(f"STOP at {problem.id}: {row['agent_log']['problems']}", file=sys.stderr)
            return 1
        rows[problem.id] = row
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        print(f"[{number}/{len(problems)}] {problem.id} {row['seconds']} s", file=sys.stderr, flush=True)
    scores = [score(p, rows[p.id]) for p in problems if p.id in rows]
    summary.with_suffix(".json").write_text(json.dumps(scores, indent=2) + "\n", encoding="utf-8")
    summary.with_suffix(".md").write_text(to_markdown(scores), encoding="utf-8")
    print(to_markdown(scores))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
