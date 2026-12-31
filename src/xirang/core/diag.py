"""诊断闸门：稳定检查号，加一个四处可覆盖的严重级。

文案会改，号不改——写脚本、写豁免、在群里说「又撞上那个」，指的都是号。
只有 `error` 挡住动作，其余照跑并留在报告里。

这里只做注册表与查表：报错由调用方抛，免得与 `manifest` 互相 import。
"""
import dataclasses
import enum


class Level(enum.IntEnum):
    noshow = 0
    trace = 1
    debug = 2
    info = 3
    warn = 4
    error = 5


@dataclasses.dataclass(frozen=True)
class Check:
    code: str
    level: Level
    what: str


def _c(code: str, level: Level, what: str) -> tuple[str, Check]:
    return code, Check(code, level, what)


# 默认级见 xrspec/ip.md 八之三。面积那一族是 info：没有综合流程的人要能跑行为仿真
CHECKS: dict[str, Check] = dict([
    _c("XR-WIRE-001", Level.error, "引脚驱进来的值，模块里一次也没读"),
    _c("XR-WIRE-002", Level.error, "引脚没处置：连接、导出、接成常量、声明不用，四选一"),
    _c("XR-WIRE-003", Level.error, "展平后顶层以下模块存在未驱动的悬空输入端口"),
    _c("XR-PLUG-001", Level.error, "插件加载失败或缺少 register(registry) 入口"),
    _c("XR-PLUG-002", Level.error, "扩展点注册冲突：同名实现已存在且未声明 override"),
    _c("XR-PLUG-003", Level.error, "工作流 hook 指向不认识的生命周期事件或无效配置"),
    _c("XR-PLUG-004", Level.error, "插件或 hook 试图改写已解出的只读配置"),
    _c("XR-REG-001", Level.error, "寄存器接口暴露的方法，实现里没有用到"),
    _c("XR-ADDR-001", Level.error, "某个合法配置下两个寄存器占同一个地址"),
    _c("XR-SCHED-001", Level.error, "生成 Verilog 时 bsc 报出的规则冲突"),
    _c("XR-SCHED-002", Level.error, "目标接口状态由多条规则或方法并发写入"),
    _c("XR-SCHED-003", Level.error, "实例互连存在跨组件组合依赖环，缺少通道切点"),
    _c("XR-LOCK-001", Level.error, "清单、源码与锁对不上"),
    _c("XR-DEP-001", Level.error, "依赖的 path 指过去，那里没有包"),
    _c("XR-DEP-002", Level.error, "依赖的来源指过去，包名不是要的那个"),
    _c("XR-DEP-003", Level.error, "依赖声明了 git，本机却没有它的检出"),
    _c("XR-DEP-004", Level.error, "依赖的检出不在声明的 rev 上"),
    _c("XR-DEP-006", Level.error, "叶子 IP 不得直接依赖总线包"),
    _c("XR-DIP-001", Level.error, "生产 deps 违反依赖倒置直接引用了总线协议仓，应移至 dev_deps"),
    _c("XR-PKG-001", Level.error, "依赖闭包内出现同名 BSV/BH 模块，造成全局搜索路径遮蔽"),
    _c("XR-PY-001", Level.error, "xirang 子包 pyproject.toml 与 AST 跨包 import 闭包不一致"),
    _c("XR-DRV-001", Level.error, "清单声明了尚处于 planned 阶段且无可执行后端的语言驱动"),
    _c("XR-TECH-001", Level.error, "非目标包源码直连具体工艺硬宏，或缺少激活目标提供的 TechABI 插座"),
    _c("XR-SRC-005", Level.error, "源码含 CRLF 行尾，会毒化锁文件摘要"),
    _c("XR-CDC-002", Level.error, "网表或清单存在未同步的跨时钟域路径"),
    _c("XR-DFT-001", Level.error, "综合视图下内部衍生时钟或复位未受 DFT 旁路"),
    _c("XR-ORD-001", Level.error, "跨平面写完成前提前触发中断或事件"),
    _c("XR-ORD-002", Level.error, "DMA/写引擎通道与 DOORBELL 事件之间缺少写入完成栅栏"),
    _c("XR-NOC-001", Level.error, "片上网络虚通道违反消息类严格分层或缺少无条件响应排空"),
    _c("XR-PRICE-001", Level.error, "留一法交叉证伪显示实测点突破误差上界预测"),
    _c("XR-POLY-001", Level.error, "多语言混编前端、原生接口头投影或悬空端口核验失败"),
    _c("XR-PARAM-001", Level.error, "参数约束或表达式校验未通过（设置前/时门禁）"),
    _c("XR-PARAM-002", Level.error, "清单参数或端口与展开后 RTL 不一致（设置后门禁）"),
    _c("XR-SOC-001", Level.error, "处理器或子系统接入档位违反分级 CoreSocket 能力边界"),
    _c("XR-LIC-001", Level.error, "流片树包含传染性或无许可证仓库"),
    _c("XR-MAT-001", Level.error, "声明成熟度缺少对应的实测或测试证据"),
    _c("XR-PIN-001", Level.error, "显式引脚分配冲突或越界"),
    _c("XR-PIN-002", Level.error, "引脚方向或模式与焊盘单元不符"),
    _c("XR-DEP-005", Level.error, "依赖声明了 workspace: true，但工作区树中没有提供该包"),
    _c("XR-WS-001", Level.error, "工作区树或层目录存在循环引用"),
    _c("XR-WS-002", Level.error, "工作区声明的子工作区或层目录不存在"),
    _c("XR-ENV-001", Level.warn, "隔离硬件环境与当前工作区或工具链版本发生漂移"),
    _c("XR-TASK-001", Level.error, "清单里没有这个任务"),
    _c("XR-TASK-002", Level.error, "任务的 needs 成环"),
    _c("XR-TASK-003", Level.error, "任务写得不对：键、名字或占位符"),
    _c("XR-TASK-004", Level.error, "任务跑挂了"),
    _c("XR-GEN-001", Level.error, "生成物与源描述漂移"),
    _c("XR-CONV-001", Level.error, "两段协议不同而未声明 bridge"),
    _c("XR-CONV-002", Level.error, "两段位宽不同而未声明 width 转换"),
    _c("XR-CONV-003", Level.error, "突发或原子性被降级而未声明 downgrade"),
    _c("XR-CDC-001", Level.error, "两端时钟域不同而没写 cdc"),
    _c("XR-FGN-001", Level.error, "黑盒声明里的端口，展开之后并不存在"),
    _c("XR-FGN-002", Level.error, "投影过去的参数，展开之后不是那个值"),
    _c("XR-FGN-003", Level.info, "核对不了黑盒声明：没装 pyslang"),
    _c("XR-SRC-001", Level.error, "glob 或正则一个文件都没匹配到"),
    _c("XR-SRC-002", Level.error, "Flist 里的变量没有值"),
    _c("XR-SRC-003", Level.info, "Flist 的宏或目录被清单覆盖"),
    _c("XR-SRC-004", Level.error, "源码条目指向的文件不在"),
    _c("XR-VIEW-001", Level.error, "视图名不是 rtl、sim、fpga、syn"),
    _c("XR-MACRO-001", Level.error, "占位符指向不存在的旋钮，或不是档位旋钮"),
    _c("XR-MACRO-002", Level.error, "逐档映射漏了合法档位"),
    _c("XR-RCPT-001", Level.error, "顶层非打包数组端口长度为 0"),
    _c("XR-RCPT-002", Level.error, "探针的期望不满足"),
    _c("XR-RCPT-003", Level.error, "探针找不到符号"),
    _c("XR-DIAG-001", Level.error, "放宽了一条前端放不宽的诊断"),
    _c("XR-CFG-001", Level.error, "导入的值不在取值域里"),
    _c("XR-CFG-002", Level.warn, "导入的键不认识"),
    _c("XR-CFG-003", Level.error, "有新旋钮要回答，但不在终端里"),
    _c("XR-SPEC-001", Level.error, "用了规范里有、本版工具还没实现的写法"),
    _c("XR-ASIC-001", Level.error, "要流片的包没有 asic 段"),
    _c("XR-ASIC-002", Level.error, "payload 位不够，或两处分到同一位"),
    _c("XR-ASIC-003", Level.error, "端口没有处置：pads、tie、unused 三选一"),
    _c("XR-ASIC-004", Level.error, "asic 段写得不对：端口不存在、方向不对、落了两处或三态组位宽不一"),
    _c("XR-ASIC-005", Level.error, "展平、自检或 ecc 没跑通"),
    _c("XR-ASIC-006", Level.error, "建立时间没收敛：最差裕量为负"),
    _c("XR-ASIC-007", Level.error, "保持时间没收敛：最差裕量为负"),
    _c("XR-ASIC-008", Level.warn, "ecc 的等价比对没证完：没证出等价，也没证出不等价"),
    _c("XR-AREA-001", Level.info, "价目表量的是另一份生成产物"),
    _c("XR-AREA-002", Level.info, "参数改了，量出来的面积不变"),
    _c("XR-AREA-003", Level.info, "改这个旋钮，面积预测不动"),
    _c("XR-AREA-004", Level.info, "预测面积低于实测"),
    _c("XR-AREA-005", Level.info, "标了价，却没有一行实测打开过这个特性"),
    _c("XR-AREA-006", Level.info, "没有价目表"),
    _c("XR-FORMAL-001", Level.error, "TickIR 单周期转移关系非良型、存在位宽不匹配或重复信号"),
    _c("XR-FORMAL-002", Level.warn, "四态 X/Z 语义已显式提升为 TickIR 自由输入 UndefIn"),
    _c("XR-FORMAL-003", Level.error, "源网表与 TickIR 未通过 equiv_induct 或 Z3 miter 等价性证明"),
    _c("XR-FORMAL-004", Level.error, "形式化属性缺少非空虚性可达见证（SAT witness）"),
    _c("XR-FORMAL-005", Level.error, "TickIR 算子变异未被形式化证明器击杀"),
    _c("XR-FORMAL-006", Level.error, "TickIR 原生 valid/ready 握手反压稳定性定理失败"),
    _c("XR-FORMAL-007", Level.error, "TickIR 原生跨异步域格雷码单比特跳变定理失败"),
    _c("XR-FORMAL-008", Level.error, "TickIR 原生电源域隔离钳位先导定理失败"),
    _c("XR-FORMAL-009", Level.error, "TickIR 原生寄存器安全 W1C 互模拟定理失败"),
    _c("XR-FORMAL-010", Level.error, "TickIR 原生 ChanABI 信用边界 StepRefines 定理失败"),
])


SLANG = "slang:"

SLANG_COMPAT = {
    "UsedBeforeDeclared": "--allow-use-before-declare",
    "SysFuncHierarchicalNotAllowed": "--allow-hierarchical-const",
    "ConstEvalHierarchicalName": "--allow-hierarchical-const",
    # 厂商原语（Xilinx 的 xpm_*、乘法器 IP）没有源码，当黑盒只核顶层
    "UnknownModule": "--ignore-unknown-modules",
}

SUGAR = {"allow": "info", "warn": "warn", "deny": "error"}


def level_of(name) -> Level | None:
    """写在清单里的那个词。不认识就返回 None，由调用方报错。"""
    if isinstance(name, Level):
        return name
    return Level.__members__.get(str(name))


def known(code: str) -> bool:
    return code in CHECKS or code.startswith(SLANG)


def check(code: str) -> Check:
    return CHECKS.get(code) or Check(code, Level.error, "外来 RTL 的语言问题，名字照 slang")


def flatten(over) -> dict:
    """`allow`／`warn`／`deny` 三个列表摊成逐条的级别；逐条写的优先。"""
    out = {}
    for key, lv in SUGAR.items():
        for code in (over or {}).get(key) or []:
            out[code] = lv
    out.update({k: v for k, v in (over or {}).items() if k not in SUGAR})
    return out


def resolve(code: str, layers) -> tuple[Level, str]:
    """这道检查此刻是哪一级，以及这一级从哪来。

    `layers` 是 [(来源, {检查号: 级别})]，靠后的优先——与旋钮取值同一套层叠。
    """
    lv, why = (CHECKS[code].level if code in CHECKS else Level.error), "默认"
    for src, over in layers:
        got = level_of(flatten(over).get(code))
        if got is not None:
            lv, why = got, src
    return lv, why


def slang_flags(layers) -> tuple[list[str], list[str]]:
    """放宽到 error 以下的 slang 诊断对应哪些开关；没有开关的另列出来。"""
    codes = {c for _, over in layers for c in flatten(over) if c.startswith(SLANG)}
    flags, bad = [], []
    for code in sorted(codes):
        if blocks(resolve(code, layers)[0]):
            continue
        flag = SLANG_COMPAT.get(code[len(SLANG):])
        if flag is None:
            bad.append(code)
        elif flag not in flags:
            flags.append(flag)
    return flags, bad


def blocks(lv: Level) -> bool:
    """只有 error 挡住动作。"""
    return lv >= Level.error


def collect_layers(pkg=None, *, ws=None, assembly=None,
                   link: tuple[str, dict] | None = None) -> list[tuple[str, dict]]:
    """按低到高收集四层诊断覆盖：工作区 < 装配 < 包 < 链接。"""
    layers: list[tuple[str, dict]] = []
    if ws is not None:
        ws_diag = getattr(ws, "diagnostics", None)
        if ws_diag is None and hasattr(ws, "doc"):
            ws_diag = ws.doc.get("diagnostics")
        if ws_diag:
            layers.append(("工作区 workspace.yaml", ws_diag))
    if assembly is not None and (pkg is None or assembly.name != pkg.name):
        asm_diag = assembly.ip.get("diagnostics") or {}
        if asm_diag:
            layers.append((f"装配 {assembly.name}", asm_diag))
    if pkg is not None:
        pkg_diag = pkg.ip.get("diagnostics") or {}
        if pkg_diag:
            layers.append(("包 ip.yaml", pkg_diag))
    if link is not None and link[1]:
        layers.append((f"链接 {link[0]}", link[1]))
    return layers
def format_diagnostics(items: list[dict], fmt: str = "text") -> str:
    """按 text / json / sarif 格式化诊断列表，支撑 GitHub Code Scanning 与机器解析。"""
    import json

    if fmt == "json":
        return json.dumps({"diagnostics": items}, ensure_ascii=False, indent=2)
    if fmt == "sarif":
        results = []
        for it in items:
            loc = {}
            if it.get("file"):
                region = {"startLine": int(it.get("line") or 1)}
                loc = {"physicalLocation": {
                    "artifactLocation": {"uri": str(it["file"])},
                    "region": region,
                }}
            results.append({
                "ruleId": str(it.get("code") or "XR-DIAG"),
                "level": "error" if it.get("level") == "error" else "warning",
                "message": {"text": str(it.get("message") or "")},
                **({"locations": [loc]} if loc else {}),
            })
        sarif = {
            "version": "2.1.0",
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "runs": [{
                "tool": {"driver": {
                    "name": "xirang",
                    "rules": [{"id": k, "shortDescription": {"text": v.what}}
                              for k, v in sorted(CHECKS.items())],
                }},
                "results": results,
            }],
        }
        return json.dumps(sarif, ensure_ascii=False, indent=2)
    return "\n".join(
        f"[{it.get('level', 'info')}] {it.get('code', 'XR')}: {it.get('message', '')}"
        for it in items
    )
