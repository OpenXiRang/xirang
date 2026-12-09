"""基础异常与带行号字典，供底层模块共享而不引入清单解析环。"""


class Bad(Exception):
    """息壤工具链面向用户的可控诊断错误。"""


class Loc(dict):
    """记住每个顶层键在第几行的 dict，供面板回答来源行号。"""

    lines: dict[str, int]
