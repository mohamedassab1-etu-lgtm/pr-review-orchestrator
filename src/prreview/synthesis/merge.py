"""Finding normalization, same-family deduplication, root-edge clustering, and ranking."""

from __future__ import annotations

import json
from collections.abc import Sequence

from prreview.schemas import Evidence, Finding, Severity
from prreview.synthesis.scoring import finding_risk

SEVERITY_RANK: dict[Severity, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}

# Fixed priority when two findings share a root edge in the same severity tier.
CATEGORY_PRIORITY: dict[str, int] = {
    "SEC_secret": 0,
    "SEC_sast": 1,
    "AR1_cycle": 2,
    "AR2_layer_violation": 3,
    "AR6_bypass": 4,
    "AR7_api_break": 5,
    "AR3_coupling": 6,
    "AR4_blast_radius": 7,
    "AR5_god_module": 8,
    "DEBT_complexity": 9,
    "DEBT_untested": 10,
}


def category_family(category: str) -> str:
    """Map taxonomy category to its coarse family (`AR`, `DEBT`, `SEC`)."""
    if category.startswith("AR"):
        return "AR"
    if category.startswith("DEBT_"):
        return "DEBT"
    if category.startswith("SEC_"):
        return "SEC"
    return category


def _lines_overlap(a: Finding, b: Finding) -> bool:
    s1, e1 = a.location.start_line, a.location.end_line
    s2, e2 = b.location.start_line, b.location.end_line
    if s1 is None and s2 is None:
        return a.category == b.category
    if s1 is None or s2 is None:
        return False
    end1 = e1 if e1 is not None else s1
    end2 = e2 if e2 is not None else s2
    return max(s1, s2) <= min(end1, end2)


def _merge_evidence(groups: Sequence[Sequence[Evidence]]) -> list[Evidence]:
    seen: set[str] = set()
    merged: list[Evidence] = []
    for ev_list in groups:
        for ev in ev_list:
            key = json.dumps(ev.model_dump(), sort_keys=True, separators=(",", ":"))
            if key not in seen:
                seen.add(key)
                merged.append(ev)
    return merged


def _primary_dedupe_key(f: Finding) -> tuple[float, int, int, str]:
    return (-f.confidence, SEVERITY_RANK[f.severity], CATEGORY_PRIORITY.get(f.category, 99), f.id)


def dedupe_findings(findings: Sequence[Finding]) -> list[Finding]:
    """Deduplicate findings sharing path, overlapping line span, and category family."""
    ordered = sorted(
        findings,
        key=lambda f: (f.location.path, category_family(f.category), f.location.start_line or 0, f.id),
    )
    groups: list[list[Finding]] = []
    for item in ordered:
        placed = False
        for grp in groups:
            rep = grp[0]
            if (
                rep.location.path == item.location.path
                and category_family(rep.category) == category_family(item.category)
                and _lines_overlap(rep, item)
            ):
                grp.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])

    deduped: list[Finding] = []
    for grp in groups:
        if len(grp) == 1:
            deduped.append(grp[0])
            continue
        grp_sorted = sorted(grp, key=_primary_dedupe_key)
        winner = grp_sorted[0]
        merged_ev = _merge_evidence([f.evidence for f in grp_sorted])
        explanation = next((f.explanation for f in grp_sorted if f.explanation.strip()), "")
        suggestion = next((f.suggestion for f in grp_sorted if f.suggestion), None)
        deduped.append(
            winner.model_copy(
                update={
                    "evidence": merged_ev,
                    "explanation": explanation,
                    "suggestion": suggestion,
                    "introduced_by_pr": any(f.introduced_by_pr for f in grp_sorted),
                }
            )
        )
    return deduped


def extract_root_edges(finding: Finding) -> list[tuple[str, str]]:
    """Extract normalized `(importer, imported)` edge pairs from dependency finding evidence."""
    edges: list[tuple[str, str]] = []
    for ev in finding.evidence:
        data = ev.data
        single = data.get("edge")
        if isinstance(single, (list, tuple)) and len(single) == 2:
            edges.append((str(single[0]), str(single[1])))
        multi = data.get("added_edges")
        if isinstance(multi, (list, tuple)):
            for item in multi:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    edges.append((str(item[0]), str(item[1])))
    return edges


def _primary_cluster_key(f: Finding) -> tuple[int, int, float, str]:
    return (SEVERITY_RANK[f.severity], CATEGORY_PRIORITY.get(f.category, 99), -f.confidence, f.id)


def cluster_by_root_edge(findings: Sequence[Finding]) -> list[Finding]:
    """Cluster findings sharing any root dependency edge under the highest-priority primary finding."""
    items = list(findings)
    n = len(items)
    if n <= 1:
        return items

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    edge_owners: dict[tuple[str, str], list[int]] = {}
    for idx, f in enumerate(items):
        for edge in extract_root_edges(f):
            edge_owners.setdefault(edge, []).append(idx)

    for indices in edge_owners.values():
        first = indices[0]
        for other in indices[1:]:
            union(first, other)

    clusters: dict[int, list[Finding]] = {}
    for idx, f in enumerate(items):
        clusters.setdefault(find(idx), []).append(f)

    result: list[Finding] = []
    for members in clusters.values():
        if len(members) == 1:
            result.append(members[0])
            continue
        ordered = sorted(members, key=_primary_cluster_key)
        primary = ordered[0]
        member_ids = sorted(f.id for f in ordered)
        cluster_ev = Evidence(tool="merge", kind="cluster", data={"members": member_ids})
        merged_ev = [*primary.evidence, cluster_ev]
        result.append(
            primary.model_copy(
                update={
                    "evidence": merged_ev,
                    "introduced_by_pr": any(f.introduced_by_pr for f in ordered),
                }
            )
        )
    return result


def rank_findings(findings: Sequence[Finding]) -> list[Finding]:
    """Sort findings deterministically by risk descending, then severity/category/location/id."""
    return sorted(
        findings,
        key=lambda f: (
            -finding_risk(f),
            SEVERITY_RANK[f.severity],
            f.category,
            f.location.path,
            f.location.start_line or 0,
            f.id,
        ),
    )


def merge_and_rank_findings(findings: Sequence[Finding]) -> list[Finding]:
    """Run the full deterministic merge pipeline: normalize -> dedupe -> cluster -> rank."""
    deduped = dedupe_findings(findings)
    clustered = cluster_by_root_edge(deduped)
    return rank_findings(clustered)
