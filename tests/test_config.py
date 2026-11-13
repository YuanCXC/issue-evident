"""L0 配置层的纯函数测试。"""
from __future__ import annotations

import pytest

from src.config.paths import PATHS, ROOT, Paths
from src.config.settings import (SETTINGS, Settings, ReadBudget, OutputBudget,
                                 CandidateSettings)
from src.config.registry import (REGISTRY_OBJ, stage_table, MATURITY_VERIFIED,
                                 MATURITY_EXPERIMENTAL)


@pytest.mark.pure
def test_root_is_repo_root():
    assert (ROOT / "src").is_dir()
    assert (ROOT / "data").is_dir()
    assert (ROOT / "experiments").is_dir()


@pytest.mark.pure
def test_db_uri_is_readonly():
    uri = PATHS.db
    assert "mode=ro" in uri
    assert "immutable=1" in uri
    assert uri.endswith("?mode=ro&immutable=1")


@pytest.mark.pure
def test_derived_paths_are_separated_from_data():
    """派生资产必须与只读原料分开命名，避免被当成可随意重算的缓存。"""
    assert "runs" in str(PATHS.derived_gold)
    assert "data" not in str(PATHS.derived_gold).split("runs")[0][-20:]
    assert PATHS.derived_snapshot_map != PATHS.derived_gold


@pytest.mark.pure
def test_missing_returns_list():
    assert isinstance(PATHS.missing(), list)


@pytest.mark.pure
def test_read_budget_and_output_budget_are_distinct():
    """读取预算 != 输出预算。这是重写时最关键的一条口径。"""
    r = ReadBudget()
    o = OutputBudget()
    assert r.reads == 6
    assert o.top_k == 10
    assert r.multi_total == 16


@pytest.mark.pure
def test_settings_default_is_production_history():
    """默认值必须是重写前生产实际跑的配置，否则无法逐位复现历史读数。"""
    s = SETTINGS
    assert s.query_method == "single"
    assert s.window_method == "w2"
    assert s.read_order == "block"
    assert s.exclude_tests is False
    assert s.representation == "full"
    assert s.feedback == "none"


@pytest.mark.pure
def test_settings_immutable_replace():
    s2 = SETTINGS.replace(read_order="global", exclude_tests=True)
    assert SETTINGS.read_order == "block", "replace 不得改原对象"
    assert s2.read_order == "global"
    assert s2.exclude_tests is True


@pytest.mark.pure
def test_settings_to_dict_is_flat_and_jsonable():
    import json
    d = SETTINGS.to_dict()
    json.dumps(d)  # 不抛异常即通过
    for k in ("query_method", "window_method", "read_order", "exclude_tests",
              "read", "output", "candidate"):
        assert k in d, k


@pytest.mark.pure
def test_registry_stages():
    t = stage_table()
    assert "read_order" in t
    assert set(t["read_order"]) == {"block", "global"}
    assert set(t["window_method"]) == {"w1", "w2"}
    assert set(t["query_method"]) == {"single", "multiquery"}


@pytest.mark.pure
def test_registry_rejects_unknown():
    with pytest.raises(KeyError):
        REGISTRY_OBJ.spec("read_order", "nonexistent")


@pytest.mark.pure
def test_registry_maturity_marks_unverified():
    """calls 表示从未端到端验证，不得作默认值。"""
    spec = REGISTRY_OBJ.spec("representation", "calls")
    assert spec.maturity == MATURITY_EXPERIMENTAL
    assert not spec.is_default_safe
    full = REGISTRY_OBJ.spec("representation", "full")
    assert full.maturity == MATURITY_VERIFIED
    assert full.is_default_safe


@pytest.mark.pure
def test_registry_validate_settings_no_warning_for_defaults():
    assert REGISTRY_OBJ.validate_settings(SETTINGS) == []


@pytest.mark.pure
def test_registry_validate_settings_warns_on_experimental():
    s = SETTINGS.replace(representation="calls")
    warns = REGISTRY_OBJ.validate_settings(s)
    assert any("calls" in w for w in warns)
