"""快照内的符号、路径和 FTS；先限制版本集合，再选择 Top-K。"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from math import log
from typing import TYPE_CHECKING
from contracts import Candidate, FileRole
from infra.usage import lexical_words

if TYPE_CHECKING:
    from repository.runtime import SnapshotRuntime


class RepositoryIndex:
    def __init__(self, runtime: SnapshotRuntime):
        self.runtime = runtime

    def paths(self, query: str, requirement_id: str, limit: int) -> list[Candidate]:
        query = query.replace("\\", "/").strip().strip("/:")
        if not query:
            return []
        matches = []
        for path, metadata in self.runtime.files.items():
            if not metadata.searchable:
                continue
            if path == query:
                score = 3
            elif path.endswith("/" + query):
                score = 2
            elif query.lower() in path.lower():
                score = 1
            else:
                continue
            matches.append((-score, len(path), path))
        return [self.runtime.file_candidate(path, requirement_id)
                for _, _, path in sorted(matches)[:limit]]

    def symbols(self, query: str, requirement_id: str, limit: int) -> list[Candidate]:
        query = query.strip().removesuffix("()")
        short = query.rsplit(".", 1)[-1]
        matches = []
        for unit in self.runtime.units():
            qualified = unit.qualified_name or unit.symbol or ""
            if not self.runtime.metadata(unit.path).searchable:
                continue
            if qualified == query:
                priority = 0
            elif qualified.endswith("." + query):
                priority = 1
            elif unit.symbol == short:
                priority = 2
            else:
                continue
            matches.append((priority, unit.end_line - unit.start_line, unit.path, unit.start_line, unit))
        return [self.runtime.unit_candidate(item[-1], requirement_id) for item in sorted(matches, key=lambda row: row[:-1])[:limit]]

    @staticmethod
    def _tokens(text: str) -> Counter:
        # 完整标识符与拆分词同时存在，检索统计保留词频。
        tokens = Counter()
        for identifier in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
            tokens.update(lexical_words(identifier))
        return tokens

    def entities(self, query: str, requirement_id: str, limit: int,
                 roles: tuple[FileRole, ...] = (FileRole.SOURCE,)) -> list[Candidate]:
        """在实体实现上计算 BM25，避免文件命中后丢失内部实现入口。"""
        key = self.runtime.cache_id + ":entity-bm25-v1"
        cached = self.runtime.cache.get("entity_index", key)
        if cached is None:
            with self.runtime.usage.measure("entity_index_build"):
                cached = self._entity_index()
            self.runtime.cache.put("entity_index", key, cached)
        else:
            self.runtime.usage.counts["entity_index_cache_hits"] += 1
        units, postings, lengths, average = cached
        scores = defaultdict(float)
        for term in self._tokens(query):
            matches = postings.get(term, ())
            if not matches:
                continue
            inverse = log(1 + (len(units) - len(matches) + 0.5) / (len(matches) + 0.5))
            for index, frequency in matches:
                normalized = 1.2 * (0.25 + 0.75 * lengths[index] / max(1, average))
                scores[index] += inverse * frequency * 2.2 / (frequency + normalized)
        self.runtime.usage.counts["entity_queries"] += 1
        ordered = sorted(scores, key=lambda index: (-scores[index], units[index].path, units[index].start_line))
        return [self.runtime.unit_candidate(units[index], requirement_id)
                for index in ordered if not roles or self.runtime.metadata(units[index].path).role in roles][:limit]

    def _entity_index(self):
        units = tuple(unit for unit in self.runtime.units()
                      if self.runtime.metadata(unit.path).searchable
                      and self.runtime.metadata(unit.path).role == FileRole.SOURCE)
        postings = defaultdict(list)
        lengths = []
        by_path = defaultdict(list)
        for index, unit in enumerate(units):
            by_path[unit.path].append((index, unit))
        for path, entries in by_path.items():
            content = self.runtime.content(path)
            self.runtime.usage.index_code(self.runtime.metadata(path).file_version_id,
                                          "entity-bm25-v1", content)
            lines = content.splitlines()
            for index, unit in entries:
                body = lines[unit.start_line - 1:unit.end_line]
                if unit.kind == "class":
                    # 类只检索自身声明和状态；子方法不能把整个类抬成实现答案。
                    children = [other for _, other in entries
                                if other.kind != "class" and unit.start_line < other.start_line
                                and other.end_line <= unit.end_line]
                    excluded = {number for child in children
                                for number in range(child.start_line, child.end_line + 1)}
                    body = [line for number, line in enumerate(body, unit.start_line)
                            if number not in excluded]
                tokens = self._tokens((unit.qualified_name or unit.symbol or "") + "\n" + "\n".join(body))
                lengths.append((index, sum(tokens.values())))
                for term, frequency in tokens.items():
                    postings[term].append((index, frequency))
        sizes = dict(lengths)
        average = sum(sizes.values()) / max(1, len(units))
        return units, dict(postings), sizes, average

    def fts(self, query: str, requirement_id: str, limit: int,
            roles: tuple[FileRole, ...] = ()) -> list[Candidate]:
        terms = list(dict.fromkeys(re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+", query)))[:12]
        if not terms:
            return []
        expression = " OR ".join('"' + term + '"' for term in terms)
        # 当前文件集合先物化成小表，避免共享版本的 membership 反查放大为全分区扫描。
        sql = """WITH scoped AS MATERIALIZED (
                    SELECT f.rowid AS doc_id,m.path FROM snapshot_file_memberships m
                    JOIN policy_file_fts_map f ON f.file_version_id=m.file_version_id
                    WHERE m.snapshot_id=?
                 )
                 SELECT scoped.path,bm25(policy_file_fts) AS rank
                 FROM policy_file_fts JOIN scoped ON scoped.doc_id=policy_file_fts.rowid
                 WHERE policy_file_fts MATCH ? ORDER BY rank,scoped.path"""
        self.runtime.usage.counts["fts_queries"] += 1
        # 角色过滤在遍历当前快照的有序命中时完成，不先做全库 Top-K。
        rows = self.runtime.query(sql, (self.runtime.snapshot_id, expression))
        result = []
        for path, _ in rows:
            metadata = self.runtime.metadata(path)
            if metadata.searchable and (not roles or metadata.role in roles):
                result.append(self.runtime.file_candidate(path, requirement_id))
                if len(result) >= limit:
                    break
        rows.close()
        return result
