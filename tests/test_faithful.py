# -*- coding: utf-8 -*-
"""忠实底座新结构的纯函数单测（零数据、零模型、零 IO 到 data/）。"""
from __future__ import annotations
import json
import pytest

from src.config.faithful import FAITHFUL, UPSTREAM_COMMIT
from src.faithful import (author_sys_path, verify_frozen_source, stage_diff)
from src.evaluation import ranking as R, gold


@pytest.mark.pure
def test_frozen_config_is_dataclass_frozen():
    assert FAITHFUL.upstream_commit == UPSTREAM_COMMIT
    assert FAITHFUL.combine_top_n == 5
    assert FAITHFUL.related_top_n == 3
    assert FAITHFUL.max_context == 128000
    assert FAITHFUL.compress_assign_total_lines == 30
    assert FAITHFUL.gold_key == "S1"
    assert FAITHFUL.micro_denominator == 372
    assert FAITHFUL.macro_denominator == 294
    with pytest.raises((AttributeError, TypeError)):
        FAITHFUL.top_n = 5


@pytest.mark.pure
def test_author_sys_path_contains_upstream():
    paths = author_sys_path()
    assert any(UPSTREAM_COMMIT in p for p in paths)


@pytest.mark.pure
def test_g0_frozen_source_zero_mismatch():
    v = verify_frozen_source()
    assert v["commit"] == UPSTREAM_COMMIT
    assert v["n_files"] == 27
    assert v["mismatch"] == []
    assert v["pass"] is True


@pytest.mark.pure
def test_stage_diff_every_row_has_src_line():
    diff = stage_diff()
    assert len(diff) == 9
    assert all("src" in d and ":" in d["src"] for d in diff)
    stages = [d["stage"] for d in diff]
    assert "combine" in stages and "structure_inject" in stages


@pytest.mark.pure
def test_evaluation_protocol_unchanged():
    assert gold.GOLD_KEY == "S1"
    assert R.KS == (1, 3, 5, 6, 8, 10, 20)
    assert R.HISTORICAL_KS == (6, 8, 10, 20)


@pytest.mark.pure
def test_baselines_config_matches_frozen_settings():
    from pathlib import Path
    import sys
    root = Path(__file__).resolve().parents[1]
    p = root / "baselines" / "agentless" / "config" / "reproduction.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["upstream_commit"] == UPSTREAM_COMMIT
    stages = {s["name"]: s for s in d["stages"]}
    assert stages["combine"]["args"] == ["--top_n", "5"]
    assert stages["retrieve"]["args"][stages["retrieve"]["args"].index("--chunk_size") + 1] == "512"
