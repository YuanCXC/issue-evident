"""以程序事实匹配需求，再返回事实所在实体或真实区间。"""

from __future__ import annotations

from collections import defaultdict
from math import log
from typing import TYPE_CHECKING

from contracts import Candidate, CandidateKind, FileRole

if TYPE_CHECKING:
    from repository.runtime import SnapshotRuntime


FACT_KINDS = frozenset(("definition", "call", "assignment", "guard", "exception", "return"))
INDEX_VERSION = "fact-bm25-v1"


class FactIndex:
    def __init__(self, runtime: SnapshotRuntime):
        self.runtime = runtime

    def _index(self):
        key = self.runtime.cache_id + ":" + INDEX_VERSION
        cached = self.runtime.cache.get("fact_index", key)
        if cached is not None:
            self.runtime.usage.counts["fact_index_cache_hits"] += 1
            return cached
        with self.runtime.usage.measure("fact_index_build"):
            cached = self._build_index()
        self.runtime.cache.put("fact_index", key, cached)
        self.runtime.usage.counts["indexed_fact_records"] += len(cached[0])
        return cached

    def _build_index(self):
        by_path = defaultdict(lambda: defaultdict(list))
        for unit in self.runtime.units():
            metadata = self.runtime.metadata(unit.path)
            if metadata.searchable and metadata.role == FileRole.SOURCE:
                by_path[unit.path][unit.qualified_name or unit.symbol].append(unit)
        atoms, lengths, postings = [], [], defaultdict(list)
        for path, owners in by_path.items():
            self.runtime.usage.index_code(self.runtime.metadata(path).file_version_id,
                                          INDEX_VERSION, self.runtime.content(path))
            seen = set()
            for fact in self.runtime.syntax.parse(path).facts:
                if fact.kind not in FACT_KINDS:
                    continue
                possible = [unit for unit in owners.get(fact.owner, ())
                            if unit.start_line <= fact.start_line <= fact.end_line <= unit.end_line]
                if not possible:
                    continue
                # getter和setter可同名，必须按实际区间选所有者，不能用名称覆盖前者。
                unit = min(possible, key=lambda item: (item.end_line - item.start_line, -item.start_line))
                signature = fact.owner, fact.start_line, fact.end_line, fact.text
                if signature in seen:
                    continue
                seen.add(signature)
                tokens = self.runtime.index._tokens(fact.owner + "\n" + fact.text)
                index = len(atoms)
                atoms.append((unit, fact))
                lengths.append(sum(tokens.values()))
                for term, frequency in tokens.items():
                    postings[term].append((index, frequency))
        average = sum(lengths) / max(1, len(lengths))
        cached = tuple(atoms), tuple(lengths), dict(postings), average
        return cached

    def retrieve(self, query: str, requirement_id: str, limit: int,
                 granularity: str) -> list[Candidate]:
        if granularity not in ("entity", "span"):
            raise ValueError("事实检索粒度必须是 entity 或 span")
        terms = self.runtime.index._tokens(query)
        if not terms:
            return []
        atoms, lengths, postings, average = self._index()
        scores = defaultdict(float)
        for term in terms:
            matches = postings.get(term, ())
            if not matches:
                continue
            inverse = log(1 + (len(atoms) - len(matches) + 0.5) / (len(matches) + 0.5))
            for index, frequency in matches:
                normalized = 1.2 * (0.25 + 0.75 * lengths[index] / max(1, average))
                scores[index] += inverse * frequency * 2.2 / (frequency + normalized)
        best = {}
        for index, score in scores.items():
            unit, fact = atoms[index]
            coord = unit.path, unit.qualified_name or unit.symbol, unit.start_line
            if coord not in best or score > best[coord][0]:
                best[coord] = score, unit, fact
        self.runtime.usage.counts["fact_queries"] += 1
        ordered = sorted(best, key=lambda coord: (-best[coord][0], coord))[:limit]
        result = []
        for coord in ordered:
            _, unit, fact = best[coord]
            if granularity == "entity":
                candidate = self.runtime.unit_candidate(unit, requirement_id)
            else:
                candidate = Candidate(requirement_id, self.runtime.snapshot_id, unit.file_version_id,
                                      CandidateKind.SPAN, unit.path, FileRole.SOURCE,
                                      unit.qualified_name or unit.symbol, fact.start_line, fact.end_line)
            result.append(candidate)
        return result
