"""统一的 `when:` 条件求值。

所有地方（源码条目、模板生成、上游测试、Hook、设备树属性、守卫与约束）共用这一套语义：
标量按严格相等比（`bool` 与 `int` 不混用），列表/元组/集合按成员判定。
"""
from collections.abc import Mapping


def eq_val(a, b) -> bool:
    """严格相等：True 不等于 1，False 不等于 0。"""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    return a == b


def match_val(actual, expected) -> bool:
    """标量相等或列表成员判定。"""
    if isinstance(expected, (list, tuple, set)):
        return any(eq_val(actual, item) for item in expected)
    return eq_val(actual, expected)


def match_when(cond: Mapping | None, knobs: Mapping | None = None,
               *, missing_ok: bool = False) -> bool:
    """判断条件 `cond` 在 `knobs` 下是否成立。

    - `cond` 为空或 None 时恒成立。
    - `knobs` 为 None 时（起草或静态核对阶段尚未解出配置）返回 True。
    - `missing_ok` 为 True 时，只检查 `knobs` 里存在的键。
    """
    if not cond:
        return True
    if knobs is None:
        return True
    for k, expected in cond.items():
        if k not in knobs:
            if missing_ok:
                continue
            return False
        actual = getattr(knobs[k], "value", knobs[k])
        if not match_val(actual, expected):
            return False
    return True
