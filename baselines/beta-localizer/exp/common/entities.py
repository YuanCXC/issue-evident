"""跨评价与审计复用的 AST 实体标识规范化。"""


def canonical_key(runtime, path, symbol, start_line):
    """用 AST 完整限定名与声明行返回稳定实体键；失败时保留原键。

    先信任已经与 AST 声明完全一致的符号，避免把类/方法的显式身份改成
    内层实体；只有符号是同一实体的缺限定形式时才补全。不能按字符串后缀
    直接合并不同作用域的同名函数。
    """
    try:
        parsed = runtime.syntax.parse(path)
    except Exception:  # noqa: BLE001 - 评价层必须保留无法解析的路径
        return (path, symbol, start_line)
    if parsed.status != "success":
        return (path, symbol, start_line)
    line = start_line or 1
    for item in parsed.entities:
        unit = item.unit
        if unit.qualified_name == symbol and unit.start_line <= line <= unit.end_line:
            return (path, unit.qualified_name or unit.symbol, unit.start_line)
    unit = parsed.entity_at(line)
    if unit is None:
        return (path, symbol, start_line)
    last = str(symbol).split(".")[-1]
    qualified = unit.qualified_name or unit.symbol
    # 裸符号可由行号定位；带限定的符号必须确实是 AST 完整名的后缀。
    if unit.symbol == last and (
            "." not in str(symbol) or qualified.endswith("." + str(symbol))):
        return (path, qualified, unit.start_line)
    return (path, symbol, start_line)
