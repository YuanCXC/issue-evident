#!/bin/sh
set -eu
d="${ROOT:-../..}"; c="$d/admission-ai/cache"
python3 -IB ev1.py "$c" "$d/retrieval/downstream" "$d/terminal/origin/cohort.json" "$d/retrieval/git-tree.json" "$d/admission-next2/results/Q.jsonl" "$d/admission-next2/results/AC.jsonl" "$c/tokenizer.json" "$c/deps"
