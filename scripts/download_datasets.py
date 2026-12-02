#!/usr/bin/env python
"""Download and prepare the datasets of the PR Review Orchestrator project.

Sub-commands (run `python scripts/download_datasets.py <command> --help`):

  swebench        Download SWE-bench (lite | verified | full) from Hugging Face -> data/swe-bench/<variant>.jsonl
  select-subset   Choose a reproducible, repo-balanced subset of instances -> eval/datasets/swebench_subset.json
  repos           Clone (blobless) the GitHub repos of the subset -> data/repos/<owner>__<name>
  make-triples    Build (repo, base SHA, head SHA) triples: head = base + gold patch committed on a local branch
  codereviewer    Download CodeReviewer data from Zenodo (record 6900648) -> data/codereviewer/raw
  check           Show which datasets are present
  all             swebench(lite) + select-subset + codereviewer(comment_generation)

Only the standard library is required, except `swebench`, which needs `pip install datasets`.
Nothing here executes code from the downloaded repositories: we only clone, `git apply` a patch and commit it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
EVAL_DS = ROOT / "eval" / "datasets"

SWE_VARIANTS = {
    "lite": "princeton-nlp/SWE-bench_Lite",          # 300 instances
    "verified": "princeton-nlp/SWE-bench_Verified",  # 500 human-validated instances
    "full": "princeton-nlp/SWE-bench",               # ~2.3k instances
}
ZENODO_RECORD = "6900648"
ZENODO_API = f"https://zenodo.org/api/records/{ZENODO_RECORD}"
CR_TASKS = {"comment_generation": "comment", "quality_estimation": "quality", "code_refinement": "refinement"}


# ----------------------------------------------------------------------------- helpers
def run(cmd: list[str], cwd: Path | None = None, timeout: int = 900) -> str:
    """Run a command (argument list, never a shell) and return stdout; raise on failure."""
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{res.stderr.strip()}")
    return res.stdout


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def patch_stats(patch: str) -> dict:
    files = re.findall(r"^diff --git a/(\S+) b/\S+", patch, flags=re.M)
    added = sum(1 for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in patch.splitlines() if l.startswith("-") and not l.startswith("---"))
    return {"files": files, "n_files": len(files), "added": added, "removed": removed}


# ----------------------------------------------------------------------------- swebench
def cmd_swebench(args) -> None:
    try:
        from datasets import load_dataset  # type: ignore
    except ImportError:
        sys.exit("Missing dependency: run `pip install datasets` (or `pip install -e \".[data]\"`).")
    name = SWE_VARIANTS[args.variant]
    out_dir = DATA / "swe-bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{args.variant}.jsonl"
    print(f"Downloading {name} (split=test) ...")
    ds = load_dataset(name, split="test")
    per_repo: dict[str, int] = defaultdict(int)
    with out.open("w", encoding="utf-8") as f:
        for row in ds:
            f.write(json.dumps(dict(row), ensure_ascii=False) + "\n")
            per_repo[row["repo"]] += 1
    summary = {"dataset": name, "n_instances": len(ds), "per_repo": dict(sorted(per_repo.items()))}
    (out_dir / f"{args.variant}_summary.json").write_text(json.dumps(summary, indent=2))
    print(f"Saved {len(ds)} instances -> {out}")
    for repo, n in sorted(per_repo.items(), key=lambda x: -x[1]):
        print(f"  {repo:40s} {n}")


def load_swe(variant: str) -> list[dict]:
    path = DATA / "swe-bench" / f"{variant}.jsonl"
    if not path.exists():
        sys.exit(f"{path} not found. Run: python scripts/download_datasets.py swebench --variant {variant}")
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def cmd_select_subset(args) -> None:
    rows = load_swe(args.variant)
    rng = random.Random(args.seed)
    by_repo: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        st = patch_stats(r["patch"])
        py_only = st["files"] and all(p.endswith(".py") for p in st["files"])
        if py_only and 1 <= st["n_files"] <= args.max_files and (st["added"] + st["removed"]) <= args.max_lines:
            by_repo[r["repo"]].append({
                "instance_id": r["instance_id"], "repo": r["repo"], "base_commit": r["base_commit"],
                "created_at": r.get("created_at"), "n_files": st["n_files"],
                "added": st["added"], "removed": st["removed"],
            })
    for lst in by_repo.values():
        lst.sort(key=lambda x: x["instance_id"])
        rng.shuffle(lst)
    chosen: list[dict] = []
    repos = sorted(by_repo)
    while len(chosen) < args.n and any(by_repo[r] for r in repos):   # round-robin => balanced across repos
        for r in repos:
            if by_repo[r] and len(chosen) < args.n:
                chosen.append(by_repo[r].pop())
    EVAL_DS.mkdir(parents=True, exist_ok=True)
    out = EVAL_DS / "swebench_subset.json"
    out.write_text(json.dumps({"variant": args.variant, "seed": args.seed, "instances": chosen}, indent=2))
    print(f"Selected {len(chosen)} instances from {len({c['repo'] for c in chosen})} repos -> {out}")
    print("Commit this file: it freezes your evaluation sample.")


# ----------------------------------------------------------------------------- repos & triples
def repo_dir(repo: str) -> Path:
    return DATA / "repos" / repo.replace("/", "__")


def cmd_repos(args) -> None:
    subset = json.loads((EVAL_DS / "swebench_subset.json").read_text())["instances"]
    repos = sorted({i["repo"] for i in subset})
    if args.only:
        repos = [r for r in repos if r in args.only]
    (DATA / "repos").mkdir(parents=True, exist_ok=True)
    for repo in repos:
        d = repo_dir(repo)
        if d.exists():
            print(f"[skip] {repo} already cloned")
            continue
        url = f"https://github.com/{repo}.git"
        cmd = ["git", "clone", "--no-checkout", url, str(d)]
        if not args.full:
            cmd.insert(2, "--filter=blob:none")     # blobless: full history, blobs fetched on demand
        print(f"[clone] {url}")
        run(cmd, timeout=3600)
    missing = []
    for i in subset:
        d = repo_dir(i["repo"])
        if d.exists():
            try:
                run(["git", "cat-file", "-e", f"{i['base_commit']}^{{commit}}"], cwd=d)
            except RuntimeError:
                missing.append(i["instance_id"])
    print(f"Base commits missing locally: {len(missing)}")
    for m in missing[:20]:
        print("  ", m)


def cmd_make_triples(args) -> None:
    """For each instance create a local branch gold/<id> = base + gold patch, and record (base, head) SHAs."""
    rows = {r["instance_id"]: r for r in load_swe(args.variant)}
    subset = json.loads((EVAL_DS / "swebench_subset.json").read_text())["instances"][: args.limit]
    triples_path = DATA / "swe-bench" / "triples.json"
    triples = json.loads(triples_path.read_text()) if triples_path.exists() else {}
    work = DATA / "swe-bench" / "_tmp_worktrees"
    work.mkdir(parents=True, exist_ok=True)
    for inst in subset:
        iid, d = inst["instance_id"], repo_dir(inst["repo"])
        if iid in triples:
            continue
        if not d.exists():
            print(f"[skip] {iid}: repo not cloned (run `repos`)")
            continue
        patch_file = work / f"{iid}.patch"
        patch_file.write_text(rows[iid]["patch"], encoding="utf-8")
        wt = work / iid
        branch = f"gold/{iid}"
        try:
            run(["git", "worktree", "add", "-b", branch, str(wt), inst["base_commit"]], cwd=d)
            run(["git", "apply", "--whitespace=nowarn", str(patch_file.resolve())], cwd=wt)   # only applies a text patch
            run(["git", "add", "-A"], cwd=wt)
            run(["git", "-c", "user.name=prreview", "-c", "user.email=prreview@example.invalid",
                 "commit", "-q", "-m", f"gold patch for {iid}"], cwd=wt)
            head = run(["git", "rev-parse", "HEAD"], cwd=wt).strip()
            triples[iid] = {"repo": inst["repo"], "repo_dir": str(d.relative_to(ROOT)),
                            "base_sha": inst["base_commit"], "head_sha": head, "branch": branch}
            print(f"[ok] {iid}  base={inst['base_commit'][:8]} head={head[:8]}")
        except Exception as e:  # noqa: BLE001 - report and continue with the next instance
            print(f"[fail] {iid}: {e}")
        finally:
            try:
                run(["git", "worktree", "remove", "--force", str(wt)], cwd=d)
            except RuntimeError:
                pass
    triples_path.write_text(json.dumps(triples, indent=2))
    print(f"{len(triples)} triples -> {triples_path}")


# ----------------------------------------------------------------------------- codereviewer
def zenodo_files() -> list[dict]:
    req = urllib.request.Request(ZENODO_API, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        rec = json.load(r)
    files = []
    for f in rec.get("files", []):
        key = f.get("key") or f.get("filename")
        url = (f.get("links") or {}).get("self") or (f.get("links") or {}).get("download")
        files.append({"key": key, "size": f.get("size", 0), "checksum": f.get("checksum", ""), "url": url})
    return files


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, size: int) -> None:
    """Resumable download with a simple progress line."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = dest.stat().st_size if dest.exists() else 0
    if size and done == size:
        return
    headers = {"Range": f"bytes={done}-"} if done else {}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r, dest.open("ab" if done else "wb") as f:
        if done and r.status != 206:      # server ignored Range: restart
            f.close()
            dest.unlink()
            return download(url, dest, size)
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            print(f"\r  {dest.name}: {human(done)} / {human(size)}", end="", flush=True)
    print()


def cmd_codereviewer(args) -> None:
    files = zenodo_files()
    if args.list:
        for f in files:
            print(f"{f['key']:40s} {human(f['size']):>10s}  {f['checksum']}")
        return
    wanted = list(CR_TASKS) if args.task == "all" else [args.task]
    chosen = [f for f in files if any(CR_TASKS[t] in f["key"].lower() for t in wanted)]
    if not chosen:
        sys.exit("No matching file. Run with --list and check the names; the record may have changed.")
    total = sum(f["size"] for f in chosen)
    print("Will download:", ", ".join(f"{f['key']} ({human(f['size'])})" for f in chosen), f"- total {human(total)}")
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        return
    raw = DATA / "codereviewer" / "raw"
    for f in chosen:
        dest = raw / f["key"]
        download(f["url"], dest, f["size"])
        expected = f["checksum"].split(":", 1)[-1]
        if expected and md5_of(dest) != expected:
            sys.exit(f"Checksum mismatch for {dest}. Delete it and retry.")
        print(f"  checksum OK: {f['key']}")
        if args.unzip and dest.suffix == ".zip":
            out = DATA / "codereviewer" / dest.stem
            print(f"  unzipping -> {out}")
            with zipfile.ZipFile(dest) as z:
                z.extractall(out)
    print("Done. Look inside data/codereviewer/<task>/ for the .jsonl files (fields: old_file, diff_hunk, comment...).")


# ----------------------------------------------------------------------------- check / all
def cmd_check(_args) -> None:
    def status(p: Path) -> str:
        return "OK " if p.exists() else "-- "
    print(status(DATA / "swe-bench" / "lite.jsonl"), "data/swe-bench/lite.jsonl")
    print(status(DATA / "swe-bench" / "verified.jsonl"), "data/swe-bench/verified.jsonl (optional)")
    print(status(EVAL_DS / "swebench_subset.json"), "eval/datasets/swebench_subset.json (commit this)")
    print(status(DATA / "repos"), "data/repos/ (cloned repos)")
    print(status(DATA / "swe-bench" / "triples.json"), "data/swe-bench/triples.json")
    print(status(DATA / "codereviewer" / "raw"), "data/codereviewer/raw/")


def cmd_all(args) -> None:
    args.variant = "lite"
    cmd_swebench(args)
    args.seed, args.n, args.max_files, args.max_lines = 42, 60, 5, 200
    cmd_select_subset(args)
    args.task, args.list, args.unzip, args.yes = "comment_generation", False, True, args.yes
    cmd_codereviewer(args)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("swebench"); p.add_argument("--variant", choices=SWE_VARIANTS, default="lite"); p.set_defaults(f=cmd_swebench)
    p = sub.add_parser("select-subset")
    p.add_argument("--variant", choices=SWE_VARIANTS, default="lite")
    p.add_argument("--n", type=int, default=60); p.add_argument("--seed", type=int, default=42)
    p.add_argument("--max-files", type=int, default=5); p.add_argument("--max-lines", type=int, default=200)
    p.set_defaults(f=cmd_select_subset)
    p = sub.add_parser("repos"); p.add_argument("--only", nargs="*"); p.add_argument("--full", action="store_true"); p.set_defaults(f=cmd_repos)
    p = sub.add_parser("make-triples"); p.add_argument("--variant", choices=SWE_VARIANTS, default="lite"); p.add_argument("--limit", type=int, default=20); p.set_defaults(f=cmd_make_triples)
    p = sub.add_parser("codereviewer")
    p.add_argument("--task", choices=[*CR_TASKS, "all"], default="comment_generation")
    p.add_argument("--list", action="store_true"); p.add_argument("--unzip", action="store_true"); p.add_argument("--yes", action="store_true")
    p.set_defaults(f=cmd_codereviewer)
    sub.add_parser("check").set_defaults(f=cmd_check)
    p = sub.add_parser("all"); p.add_argument("--yes", action="store_true"); p.set_defaults(f=cmd_all)

    args = ap.parse_args()
    args.f(args)


if __name__ == "__main__":
    main()
