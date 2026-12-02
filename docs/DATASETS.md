# DATASETS.md — what to download, where to put it, how to verify

Rule: raw data and cloned repositories live in `data/` (git-ignored). Small, frozen manifests that define YOUR
evaluation sample live in `eval/datasets/` and ARE committed (reproducibility).

**2-week plan:** do section 1 (SWE-bench) on Day 1–2. Section 2 (CodeReviewer) and section 3 (GitHub API) are
optional and only done if time remains after the evaluation and the report (see `docs/ROADMAP.md`).

```
data/                         (git-ignored)
├── swe-bench/   lite.jsonl, lite_summary.json, triples.json
├── repos/       <owner>__<name>/    blobless clones used by SWE-bench instances
└── codereviewer/raw/, <task>/       Zenodo files and unzipped data (optional)
eval/datasets/                (committed)
├── swebench_subset.json      frozen list of ~60 selected instances (seed 42)
└── (later) injection benchmark labels, natural-PR annotations
```

## Prerequisites
- Project installed: `pip install -e ".[dev,data]"` (the `data` extra installs `datasets` for Hugging Face).
- Git installed. ~3 GB free for a first pass (more for the full CodeReviewer set). Internet access.
- No Hugging Face token is needed for public datasets. A GitHub token is NOT needed for cloning public repos.

## 1. SWE-bench (realistic PRs)
What it is: real GitHub issues from popular Python repos, each with `repo`, `base_commit`, gold `patch`, `test_patch`,
`problem_statement`. Variants: **lite** (300 instances, start here), **verified** (500, human-validated), **full** (~2.3k).
We use it ONLY as a source of (repo, base, head) triples with realistic diffs, as a host for injected regressions and
for scale/false-positive tests. We do NOT run its test harness (our analysis is static).
```
python scripts/download_datasets.py swebench --variant lite
python scripts/download_datasets.py select-subset --n 60 --seed 42 --max-files 5 --max-lines 200
python scripts/download_datasets.py repos --only django/django pallets/flask psf/requests   # start with a few repos
python scripts/download_datasets.py make-triples --limit 20
python scripts/download_datasets.py check
```
- `select-subset` keeps instances whose gold patch touches 1–5 `.py` files and ≤200 changed lines, balanced across repos
  (round robin, fixed seed). Commit `eval/datasets/swebench_subset.json`.
- `repos` makes blobless clones (full history, file contents fetched on demand, so the first checkout needs internet).
  Add `--full` for complete clones. Leave `--only` out to clone every repo of the subset (can be several GB).
  With 2 weeks, clone only 2–3 small repos (e.g. flask, requests) and use `make-triples --limit 10` to `20`.
- `make-triples` creates for each instance a local branch `gold/<instance_id>` = base commit + gold patch and writes
  `data/swe-bench/triples.json` with `repo_dir`, `base_sha`, `head_sha`. These feed ingestion in local mode
  (`prreview ingest --repo data/repos/<owner>__<name> --base <base_sha> --head <head_sha>`).
Verification: `data/swe-bench/lite_summary.json` lists instances per repo (lite has 300 in total); `check` shows OK lines.

## 2. CodeReviewer dataset (human review comments) — optional, last
What it is: Microsoft's dataset of real code-review data (diff hunks + reviewer comments) from open-source GitHub
projects in 9 languages, built for three tasks: quality estimation, comment generation, code refinement. Hosted on
Zenodo, record 6900648 (about 4.8 GB in total; each task is a separate zip). Entries are hunk-level
(`old_file`, `diff_hunk`, `comment`), so they cannot evaluate the Dependency Analyst.
We use it for: taxonomy mining (hand-label comments: style, bug, security, design/architecture, performance, tests,
docs; about 50 in the 2-week plan, up to ~200 with more time), the review-quality rubric, and few-shot examples for the
Synthesizer tone.
```
python scripts/download_datasets.py codereviewer --list                       # shows file names, sizes, md5
python scripts/download_datasets.py codereviewer --task comment_generation --unzip
```
- Start with `comment_generation` only. Add `quality_estimation` if you want the "does this hunk need a comment" proxy.
  `code_refinement` is not needed.
- The script resumes interrupted downloads, verifies the md5 checksum and unzips into `data/codereviewer/<name>/`.
- Fallback if the script cannot reach Zenodo: open https://zenodo.org/records/6900648 in a browser, download the zip
  manually into `data/codereviewer/raw/`, then run the same command with `--unzip` (it will detect the file) or unzip yourself.
- Check the dataset licence/terms on the Zenodo and GitHub (microsoft/CodeBERT, CodeReviewer folder) pages and mention
  the source in your report. Do not reproduce long human comments in the report.

## 3. GitHub API (natural examples) — optional, only if time remains
Purpose: mine ~30 merged PRs from 3–5 Python repos whose review comments mention architecture keywords
('circular', 'layer', 'coupling', 'dependency', 'architecture', 'refactor', 'move this to'), plus "Revert" PRs.
1. GitHub > Settings > Developer settings > Personal access tokens > Fine-grained token, read-only access to public repos.
2. Put it in `.env` as `GITHUB_TOKEN=...` (never commit it). Authenticated limit: 5,000 requests/hour (60 without token).
3. Freeze each example as JSON (repo URL, base SHA, head SHA, PR number, review comments) in `eval/datasets/natural_prs.json`.
   Evaluation must never depend on live API calls. The agent writes `scripts/mine_github_prs.py` only after the
   evaluation and the report are done.

## Disk and time estimates (rough)
SWE-bench lite: a few MB. Each cloned repo (blobless): tens to hundreds of MB (Django, SymPy are the largest).
CodeReviewer comment_generation: hundreds of MB to ~1 GB zipped. Check sizes with `--list` first.

## Troubleshooting
- `ModuleNotFoundError: datasets` -> `pip install -e ".[data]"`.
- Hugging Face connection errors -> retry; behind a proxy set `HTTPS_PROXY`; or download the parquet from the dataset page.
- `git apply` failed in `make-triples` -> that instance is skipped; choose another or increase `--n` in `select-subset`.
- Windows: use PowerShell or WSL2; paths in the script use `pathlib`. Long paths: `git config --global core.longpaths true`.
- Disk full -> delete `data/repos/*` clones you do not use; manifests in `eval/datasets/` let you recreate them.