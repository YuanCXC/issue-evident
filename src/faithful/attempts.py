"""真模型批次的追加式逐题记录。"""


def index_attempts(rows):
    """失败可以重试，首次成功为最终记录。标出成功后又出现的记录。"""
    by_iid = {}
    retries = set()
    conflicts = set()
    for row in rows:
        iid = row.get("instance_id")
        if not isinstance(iid, str) or not iid:
            raise ValueError("逐题记录缺少有效的 instance_id")
        previous = by_iid.get(iid)
        if previous is not None:
            if previous.get("ok") is True:
                conflicts.add(iid)
                continue
            retries.add(iid)
        by_iid[iid] = row
    return by_iid, sorted(retries), sorted(conflicts)


def request_failure_limit_reached(attempted, failed, consecutive):
    """按本次启动的尝试计数，累计超过 20% 或连续 5 次时停止。"""
    return consecutive >= 5 or 5 * failed > attempted
