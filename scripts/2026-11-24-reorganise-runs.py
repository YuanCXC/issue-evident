"""Reorganise runs/ into stage level-2 directories, keeping experiment ids at level 3.

User decisions (2026-11-24):
  1. classify by method stage S0/S1/S2/S3, not by era or topic;
  2. move the directories and rewrite every reference in the same pass;
  3. also rewrite the references inside runs/ evidence files.

Layout produced:

    runs/<stage>/<experiment-id>/<timestamp>/...

Stages, in the project's own vocabulary (docs/design/2026-11-19-S2至S5跨文件搜索设计.md):

    s0-preprocess      repository static preprocessing: AST, symbol table, relation graphs
    s1-file-selection  choose the files: four-route RRF plus the Qwen single list
    s2-recovery        recover the missed files: dir_import, and every round that led to it
    curaloc-base       CuraLoc base rewrite and its stage ablations; not one of our S stages
    early-probes       exploration before the CuraLoc base was adopted

Non-experiment directories (_guard, baselines, locator) stay at the top level, so that every
second-level entry is either a stage or an explicitly non-experiment directory.

Byte safety. Evidence under runs/ is protected by .gitattributes `-text` rules that exist to keep
recorded hashes stable. Python's read_text/write_text do universal-newline translation in both
directions, which would silently flip LF evidence to CRLF (and CRLF evidence to CRLF in a way that
still differs from the original bytes wherever a file was mixed). Every read and write here is
binary, decoding and re-encoding UTF-8 around the substitution, so the only byte change in any file
is the inserted stage segment. The substitution pattern can only match `runs/<experiment-id>`
tokens, so recorded sha256 hex values are untouched by construction.

Usage:
    python scripts/2026-11-24-reorganise-runs.py --dry-run
    python scripts/2026-11-24-reorganise-runs.py --apply
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"

STAGES = {
    "s0-preprocess": [
        "017-curaloc-flow-graph",
        "018-curaloc-field-reach",
        "019-curaloc-interface-graph",
    ],
    "s1-file-selection": [
        "020-curaloc-graph-retrieval",
        "021-curaloc-s1-position",
        "022-curaloc-s1-cause",
        "023-curaloc-s1-inventory",
        "028-curaloc-s1-replacement-precheck",
        "029-curaloc-s1-four-route",
        "031-curaloc-sync-retrieval",
        "033-curaloc-perspective-fusion",
        "034-curaloc-four-route-rerank",
        "041-curaloc-model-order",
        "043-curaloc-multi-route",
        "044-curaloc-route-equivalence",
        "045-curaloc-model-prompt",
    ],
    "s2-recovery": [
        "054-cross-file-search",
        "055-relation-jump",
        "056-dual-branch",
        "057-action-interface",
        "058-directed-budget",
        "059-directed-budget-resume",
        "060-clue-directed",
        "061-coverage-width",
        "062-jump-feasibility",
        "063-pool-locate",
        "064-cross-origin",
        "065-model-symbol-jump",
        "066-candidate-ranking",
        "067-model-free-jump",
        "069-map-discrimination",
        "070-test-signal",
        "071-intersection-scale",
        "072-exact-identifier",
        "073-cached-union-audit",
        "073-exact-binding",
        "074-candidate-evidence",
        "075-same-function-budget",
        "076-leverage-check",
        "078-stage-inputs",
        "079-call-frontier",
        "080-centrality-baseline",
        "081-seed-neighborhood",
        "082-pool-boundary",
        "083-issue-edge",
        "084-issue-exhaustion",
        "085-hop-depth",
        "086-onehop-order",
        "087-callee-count-check",
        "088-twohop-order",
        "089-structural-prior",
        "090-content-forms",
        "091-twohop-restriction",
        "092-twohop-quota",
        "093-import-vs-call",
        "094-import-ordering",
        "095-directed-imports",
        "096-directed-import-ordering",
        "097-candidate-replacement",
        "098-candidate-arms",
        "099-id-output",
        "100-short-source",
        "101-rank-diagnostic",
        "102-selective-evidence",
        "103-anchor-attribution",
        "104-literal-message",
        "105-independent-pool",
        "106-independent-shape",
        "107-independent-population",
        "108-stage-scope",
        "109-mechanical-baselines",
        "110-judgment-rule",
        "111-full-candidate-table",
        "112-dir-import-downstream",
        "113-dir-import-slots",
        "114-combination-check",
    ],
    "curaloc-base": [
        "013-curaloc-evidence",
        "014-curaloc-stage-ablation",
        "015-curaloc-innovations",
        "016-curaloc-relational-ablation",
        "025-curaloc-fusion-precheck",
        "026-fusion-localizer",
        "027-curaloc-vs-beta-decompose",
        "030-curaloc-gold-funnel",
        "032-function-fusion",
        "035-curaloc-rule-gate",
        "036-curaloc-issue-types",
        "037-curaloc-issue-target",
        "038-curaloc-gate-ceiling",
        "039-curaloc-query-expansion-ceiling",
        "040-curaloc-consumer-signal",
        "046-curaloc-later-stage-audit",
        "047-curaloc-stage-payoff",
        "048-curaloc-window-anchor",
        "049-curaloc-function-rank",
        "050-curaloc-budget-shape",
        "052-curaloc-three-tier",
    ],
    "early-probes": [
        "001",
        "002",
        "003",
        "004",
        "005",
        "005-lite300",
        "006-预研",
        "007-预研",
        "008-预研",
        "009-mechanism-library",
        "010-faithful-baseline",
        "2026-11-12-field-probe",
        "2026-11-12-semantic-probe",
        "2026-11-12-skeleton-probe",
        "2026-11-12-test-assertion-probe",
        "2026-11-12-typed-edges",
    ],
}

KEEP_AT_TOP = {"_guard", "baselines", "locator"}
SKIP_DIRS = {".git", "data", "scratch", "__pycache__", ".venv", "node_modules"}
TEXT_SUFFIXES = {
    ".md", ".py", ".json", ".jsonl", ".txt", ".yaml", ".yml", ".toml", ".cfg", ".ini",
    ".sh", ".ps1", ".log", ".csv", ".gitignore", ".gitattributes", ".html", ".tex",
}
TEXT_NAMES = {".gitignore", ".gitattributes", "README", "LICENSE"}


def iter_text_files() -> list[Path]:
    """Every candidate text file in the repository, excluding data/ and scratch/."""
    out: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in TEXT_NAMES:
            out.append(path)
    return out


def build_pattern(mapping: dict[str, str]) -> re.Pattern:
    """Match runs/<id> where <id> is a known experiment directory.

    Longest id first so that 005 does not consume the prefix of 005-lite300, and a negative
    lookahead so that 073-exact-binding is not matched as 073.
    """
    ordered = sorted(mapping, key=len, reverse=True)
    return re.compile(r"runs/(" + "|".join(re.escape(i) for i in ordered)
                      + r")(?![A-Za-z0-9_\-])")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="actually rewrite and move")
    ap.add_argument("--dry-run", action="store_true", help="report only, the default")
    args = ap.parse_args()
    dry = not args.apply

    mapping: dict[str, str] = {}
    for stage, names in STAGES.items():
        for name in names:
            if name in mapping:
                sys.exit(f"{name} listed under both {mapping[name]} and {stage}")
            mapping[name] = stage

    # gate 1: every top-level directory is either assigned a stage or explicitly kept
    present = {p.name for p in RUNS.iterdir() if p.is_dir()}
    assigned = set(mapping)
    missing = sorted(assigned - present)
    unassigned = sorted(present - assigned - KEEP_AT_TOP)
    if missing:
        sys.exit(f"assigned but absent on disk: {missing}")
    if unassigned:
        sys.exit(f"present but unassigned (add to STAGES or KEEP_AT_TOP): {unassigned}")
    if assigned & KEEP_AT_TOP:
        sys.exit("a directory cannot be both assigned and kept at top")

    print(f"assigned {len(mapping)} directories, {len(KEEP_AT_TOP)} kept at top")
    for stage in STAGES:
        print(f"  {stage:<20} {len(STAGES[stage]):>3}")

    pattern = build_pattern(mapping)
    files = iter_text_files()
    rewrites: dict[Path, int] = {}
    changed_bytes = 0
    for path in files:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"runs/" not in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        hits = len(pattern.findall(text))
        if not hits:
            continue
        new = pattern.sub(lambda m: f"runs/{mapping[m.group(1)]}/{m.group(1)}", text)
        if new == text:
            continue
        rewrites[path] = hits
        if not dry:
            payload = new.encode("utf-8")
            path.write_bytes(payload)
            changed_bytes += len(payload) - len(raw)

    total = sum(rewrites.values())
    print(f"\nreference rewrites: {total} across {len(rewrites)} files")
    buckets: dict[str, int] = {}
    for path, n in rewrites.items():
        rel = path.relative_to(ROOT)
        key = rel.parts[0] if len(rel.parts) > 1 else rel.name
        buckets[key] = buckets.get(key, 0) + n
    for key, n in sorted(buckets.items(), key=lambda kv: -kv[1]):
        print(f"  {key:<16}{n:>6}")

    if dry:
        print("\n[dry-run] nothing written or moved")
        return

    # gate 2: moving must not collide with an existing destination
    for name, stage in mapping.items():
        dst = RUNS / stage / name
        if dst.exists():
            sys.exit(f"destination already exists: {dst}")

    for name, stage in mapping.items():
        parent = RUNS / stage
        parent.mkdir(exist_ok=True)
        shutil.move(str(RUNS / name), str(parent / name))
    print(f"\nmoved {len(mapping)} directories")
    print(f"net byte change from substitutions: {changed_bytes:+d}")

    # loose logs: file each beside the experiment it belongs to
    filed, orphaned = 0, []
    for log in sorted(RUNS.glob("*.log")):
        prefix = log.name.split("-")[0]
        owner = next((n for n in mapping if n.startswith(prefix)), None)
        if not owner:
            orphaned.append(log.name)
            continue
        shutil.move(str(log), str(RUNS / mapping[owner] / owner / log.name))
        filed += 1
    print(f"filed {filed} loose logs; {len(orphaned)} left in place: {orphaned}")


if __name__ == "__main__":
    main()
