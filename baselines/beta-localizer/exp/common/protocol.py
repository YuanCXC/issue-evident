"""冻结主次输出和输入边界，复用已有完整函数排名，不重写历史实体输出。"""

from exp.common.datasets import ONLINE_FIELDS

OUTPUT_PROTOCOL = "file-repair-entity-v1"


def output_protocol() -> dict:
    return {"version": OUTPUT_PROTOCOL, "primary": {"file": "rankings.files", "repair_entity": "rankings.functions"},
            "repair_entity_kinds": ["function", "method"], "class_role": "导航与上下文，作者含类指标另列",
            "auxiliary": {"evidence_spans": "spans"}, "ranking_scope": "inspected",
            "online_fields": list(ONLINE_FIELDS), "forbidden_online_fields": ["gold", "patch", "test_patch", "hints", "hints_text"],
            "quality_metrics": ["recall", "ndcg", "mrr", "map", "precision"],
            "requirements_provenance": "原生成记录丢失，来源无法独立追溯；保持现有输入，不声称审计已通过"}
