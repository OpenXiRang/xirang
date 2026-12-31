"""息壤统一扩展注册表与工作流 Hook 机制。

内建实现与用户自定义插件共用同一套注册入口。
不可变铁律：插件与 Hook 只能添产物、做观测或加门禁，不得回改已解出的配置。
"""
from collections.abc import Callable, Mapping
import dataclasses
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import pathlib
import sys
from typing import Any, Protocol, runtime_checkable

from xirang.core.errors import Bad
from xirang.core.when import match_when

HOOK_EVENTS: tuple[str, ...] = (
    "on_load",
    "on_resolve",
    "on_plan",
    "before_gen",
    "after_gen",
    "before_build",
    "after_build",
    "before_test",
    "after_test",
    "before_export",
    "after_export",
    "before_asic",
    "after_asic",
    "on_diagnostic",
)


@dataclasses.dataclass(frozen=True)
class PluginInfo:
    name: str
    source: str
    desc: str = ""


@runtime_checkable
class DriverProtocol(Protocol):
    """语言后端驱动协议：除名称与成熟度外，可执行驱动须提供 elaborate 与 receipt。"""

    name: str
    maturity: str

    def elaborate(self, *args: Any, **kwargs: Any) -> Any: ...
    def receipt(self, *args: Any, **kwargs: Any) -> Any: ...


@dataclasses.dataclass(frozen=True)
class DriverSpec:
    name: str
    desc: str = ""
    maturity: str = "native"
    build_fn: Callable[..., Any] | None = None
    test_fn: Callable[..., Any] | None = None


@dataclasses.dataclass(frozen=True)
class BusSpec:
    name: str
    pkg: str
    pins: str
    bind: str
    bindt: str
    manifest: str
    manager: str = ""
    manager_type: str = ""


@dataclasses.dataclass(frozen=True)
class ProfileSpec:
    name: str
    pkg: str
    pins: str
    adapter: str
    signals: tuple
    addr: str = ""


@dataclasses.dataclass(frozen=True)
class ImporterSpec:
    name: str
    ext: str
    desc: str
    parse: Callable[..., Any]


@dataclasses.dataclass(frozen=True)
class BackendSpec:
    name: str
    kind: str
    desc: str = ""
    available: Callable[[], bool] | None = None
    run: Callable[..., Any] | None = None


@dataclasses.dataclass(frozen=True)
class CheckSpec:
    code: str
    level: str
    what: str
    fn: Callable[..., list[str]]


@dataclasses.dataclass(frozen=True)
class FabricSpec:
    name: str
    topology: str = "xbar"
    coherent: bool = False
    desc: str = ""


@dataclasses.dataclass(frozen=True)
class SocketSpec:
    name: str
    kind: str
    tier: str = ""
    ifaces: tuple[str, ...] = ()
    desc: str = ""


@dataclasses.dataclass(frozen=True)
class TargetSpec:
    name: str
    kind: str = "sim"
    provides: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ("um2",)
    desc: str = ""


@dataclasses.dataclass(frozen=True)
class HookSpec:
    event: str
    name: str
    fn: Callable[["HookCtx"], Any] | None = None
    task: str | None = None
    when: Mapping[str, Any] | None = None
    priority: int = 100
    desc: str = ""
    source: str = "plugin"


@dataclasses.dataclass(frozen=True)
class HookCtx:
    event: str
    pkg: Any = None
    res: Any = None
    pkgs: Mapping[str, Any] | None = None
    out: pathlib.Path | None = None
    plan: Any = None
    extra: Mapping[str, Any] = dataclasses.field(default_factory=dict)


def _snapshot(res: Any) -> str | None:
    if res is None or not hasattr(res, "walk"):
        return None
    data = []
    for depth, inst in res.walk():
        vals = {k: v.value for k, v in sorted(inst.values.items())}
        data.append((depth, inst.name, inst.of, inst.addr, inst.size, inst.bus, vals))
    raw = json.dumps(data, sort_keys=True, default=repr)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _knobs_of(ctx: HookCtx) -> dict[str, Any] | None:
    if ctx.res is None:
        return None
    out: dict[str, Any] = {}
    if ctx.pkg is not None and ctx.res.instances:
        for _, inst in ctx.res.walk():
            if inst.of == getattr(ctx.pkg, "name", None):
                for k, v in inst.values.items():
                    out[k] = v.value
    for _, inst in ctx.res.walk():
        for k, v in inst.values.items():
            out[f"{inst.name}.{k}"] = v.value
    return out


class Registry:
    """息壤十一类一等扩展点与工作流 Hook 注册表。"""

    def __init__(self) -> None:
        self.plugins: dict[str, PluginInfo] = {}
        self.drivers: dict[str, DriverSpec] = {}
        self.buses: dict[str, BusSpec] = {}
        self.profiles: dict[str, ProfileSpec] = {}
        self.fabrics: dict[str, FabricSpec] = {}
        self.sockets: dict[str, SocketSpec] = {}
        self.targets: dict[str, TargetSpec] = {}
        self.exporters: dict[str, Any] = {}
        self.importers: dict[str, ImporterSpec] = {}
        self.backends: dict[str, BackendSpec] = {}
        self.checks: dict[str, CheckSpec] = {}
        self.hooks: dict[str, list[HookSpec]] = {e: [] for e in HOOK_EVENTS}
        self._loaded_specs: set[str] = set()

    def _put(self, bucket: dict[str, Any], key: str, val: Any,
             kind: str, override: bool) -> None:
        if key in bucket and not override:
            raise Bad(f"XR-PLUG-002 {kind} {key!r} 已注册，覆盖须显式传 override=True")
        bucket[key] = val

    def register_driver(self, spec: DriverSpec, *, override: bool = False) -> None:
        self._put(self.drivers, spec.name, spec, "driver", override)

    def register_bus(self, spec: BusSpec, *, override: bool = False) -> None:
        self._put(self.buses, spec.name, spec, "bus", override)

    def register_profile(self, spec: ProfileSpec, *, override: bool = False) -> None:
        self._put(self.profiles, spec.name, spec, "profile", override)

    def register_fabric(self, spec: FabricSpec, *, override: bool = False) -> None:
        self._put(self.fabrics, spec.name, spec, "fabric", override)

    def register_socket(self, spec: SocketSpec, *, override: bool = False) -> None:
        self._put(self.sockets, spec.name, spec, "socket", override)

    def register_target(self, spec: TargetSpec, *, override: bool = False) -> None:
        self._put(self.targets, spec.name, spec, "target", override)

    def discover_targets(self, pkgs: Mapping[str, Any]) -> int:
        """从工作区清单中动态发现 kind: target 包并注册为 TargetSpec，避免核心硬编码 PDK 名。"""
        added = 0
        for p in pkgs.values():
            if not getattr(p, "is_target", False):
                continue
            ip = getattr(p, "ip", {}) or {}
            tinfo = ip.get("target") or {}
            pinfo = ip.get("price") or {}
            ident = ip.get("identity") or {}
            spec = TargetSpec(
                name=p.name,
                kind=str(tinfo.get("kind", "asic")) if isinstance(tinfo, Mapping) else "asic",
                provides=tuple(ip.get("provides") or ()),
                metrics=tuple(pinfo.get("metrics") or ()) if isinstance(pinfo, Mapping) else (),
                desc=str(ident.get("summary") or "") if isinstance(ident, Mapping) else "",
            )
            self.register_target(spec, override=True)
            added += 1
        return added

    def register_exporter(self, target: Any, *, override: bool = False) -> None:
        self._put(self.exporters, target.name, target, "exporter", override)

    def register_importer(self, spec: ImporterSpec, *, override: bool = False) -> None:
        self._put(self.importers, spec.name, spec, "importer", override)

    def register_backend(self, spec: BackendSpec, *, override: bool = False) -> None:
        self._put(self.backends, spec.name, spec, "backend", override)

    def register_check(self, spec: CheckSpec, *, override: bool = False) -> None:
        self._put(self.checks, spec.code, spec, "check", override)

    def register_hook(self, spec: HookSpec, *, override: bool = False) -> None:
        if spec.event not in HOOK_EVENTS:
            raise Bad(f"XR-PLUG-003 未知生命周期事件 {spec.event!r}，"
                      f"合法事件：{', '.join(HOOK_EVENTS)}")
        cur = self.hooks[spec.event]
        if any(h.name == spec.name for h in cur):
            if not override:
                raise Bad(f"XR-PLUG-002 hook {spec.event}:{spec.name!r} 已注册，"
                          f"覆盖须显式传 override=True")
            self.hooks[spec.event] = [h for h in cur if h.name != spec.name]
        self.hooks[spec.event].append(spec)

    def load_plugin(self, spec: str, base_dir: pathlib.Path | None = None) -> PluginInfo:
        """从模块名或 .py 文件路径加载插件并调用 register(registry)。"""
        key = str((base_dir / spec).resolve()) if (
            base_dir is not None and (spec.endswith(".py") or "/" in spec or "\\" in spec)
        ) else spec
        if key in self._loaded_specs and key in self.plugins:
            return self.plugins[key]

        try:
            if spec.endswith(".py") or "/" in spec or "\\" in spec:
                path = pathlib.Path(spec)
                if not path.is_absolute() and base_dir is not None:
                    path = base_dir / path
                path = path.resolve()
                if not path.is_file():
                    raise Bad(f"XR-PLUG-001 找不到插件文件 {path}")
                mod_name = f"xirang_user_plugin_{hashlib.sha256(str(path).encode()).hexdigest()[:12]}"
                sp = importlib.util.spec_from_file_location(mod_name, path)
                if sp is None or sp.loader is None:
                    raise Bad(f"XR-PLUG-001 无法从 {path} 创建模块加载器")
                mod = importlib.util.module_from_spec(sp)
                sys.modules[mod_name] = mod
                sp.loader.exec_module(mod)
                src = str(path)
                pname = getattr(mod, "PLUGIN_NAME", path.stem)
            else:
                mod = importlib.import_module(spec)
                src = spec
                pname = getattr(mod, "PLUGIN_NAME", spec)
        except Bad:
            raise
        except Exception as ex:
            raise Bad(f"XR-PLUG-001 加载插件 {spec!r} 失败：{ex}") from ex

        entry = getattr(mod, "register", None) or getattr(mod, "xirang_plugin", None)
        if not callable(entry):
            raise Bad(f"XR-PLUG-001 插件 {spec!r} 缺少可调用的 register(registry) 入口")

        entry(self)
        info = PluginInfo(
            name=str(pname),
            source=src,
            desc=(getattr(mod, "__doc__", "") or "").strip().splitlines()[0]
            if getattr(mod, "__doc__", "") else "",
        )
        self.plugins[key] = info
        self._loaded_specs.add(key)
        return info

    def load_entry_points(self, group: str = "xirang.plugins") -> list[PluginInfo]:
        loaded: list[PluginInfo] = []
        for ep in importlib.metadata.entry_points(group=group):
            key = f"ep:{ep.name}"
            if key in self._loaded_specs and key in self.plugins:
                loaded.append(self.plugins[key])
                continue
            try:
                fn = ep.load()
                fn(self)
            except Bad:
                raise
            except Exception as ex:
                raise Bad(f"XR-PLUG-001 加载 entry_point {ep.name!r} 失败：{ex}") from ex
            info = PluginInfo(name=ep.name, source=f"entry_point:{ep.value}")
            self.plugins[key] = info
            self._loaded_specs.add(key)
            loaded.append(info)
        return loaded

    def hooks_for(self, event: str, *, pkg: Any = None, ws: Any = None) -> list[HookSpec]:
        if event not in HOOK_EVENTS:
            raise Bad(f"XR-PLUG-003 未知生命周期事件 {event!r}")
        items = list(self.hooks[event])
        for src_label, holder in (("workspace", ws), ("package", pkg)):
            if holder is None:
                continue
            raw = holder.hooks(event) if hasattr(holder, "hooks") else (
                (getattr(holder, "hooks", None) or {}).get(event) or []
            )
            for idx, entry in enumerate(raw):
                if isinstance(entry, str):
                    items.append(HookSpec(event=event, name=entry, task=entry, source=src_label))
                elif isinstance(entry, dict):
                    nm = entry.get("task") or entry.get("plugin") or f"{src_label}:{event}:{idx}"
                    items.append(HookSpec(
                        event=event,
                        name=str(nm),
                        task=entry.get("task"),
                        when=entry.get("when"),
                        priority=int(entry.get("priority", 100)),
                        desc=str(entry.get("desc") or ""),
                        source=src_label,
                    ))
        return sorted(items, key=lambda h: (h.priority, h.name))

    def emit(self, event: str, ctx: HookCtx, *, enabled: bool = True,
             task_runner: Callable[[HookSpec, HookCtx], Any] | None = None,
             ws: Any = None) -> list[tuple[str, str]]:
        if not enabled:
            return []
        specs = self.hooks_for(event, pkg=ctx.pkg, ws=ws)
        if not specs:
            return []
        knobs = _knobs_of(ctx)
        before = _snapshot(ctx.res)
        ran: list[tuple[str, str]] = []
        for h in specs:
            if not match_when(h.when, knobs):
                continue
            if h.fn is not None:
                res_val = h.fn(ctx)
                ran.append((h.name, str(res_val) if res_val is not None else "ok"))
            elif h.task is not None:
                if task_runner is None:
                    raise Bad(f"XR-PLUG-003 任务 hook {h.task!r} 缺少 task_runner")
                res_val = task_runner(h, ctx)
                ran.append((h.name, str(res_val) if res_val is not None else "ok"))
        after = _snapshot(ctx.res)
        if before is not None and after != before:
            raise Bad(f"XR-PLUG-004 生命周期事件 {event} 的 hook 试图改写已解出的只读配置")
        return ran


REGISTRY = Registry()

for _drv, _mat, _ddesc in (
    ("bsv", "native", "Bluespec SystemVerilog native compiler driver"),
    ("bh", "native", "Bluespec Haskell (Classic) native compiler driver"),
    ("verilog", "native", "IEEE 1364 Verilog-2001/2005 frontend driver"),
    ("sv", "native", "IEEE 1800 SystemVerilog frontend driver"),
    ("vhdl", "integrated", "IEEE 1076 VHDL-2008/2019 frontend driver"),
    ("chisel", "integrated", "Chisel / FIRRTL compiler driver"),
    ("spinal", "integrated", "SpinalHDL Scala generator driver"),
    ("veryl", "integrated", "Veryl hardware description compiler driver"),
    ("amaranth", "integrated", "Amaranth Python HDL elaboration driver"),
    ("clash", "integrated", "Clash Haskell-to-HDL compiler driver"),
    ("circt", "integrated", "CIRCT / MLIR / ESI lowering driver"),
):
    REGISTRY.register_driver(DriverSpec(name=_drv, maturity=_mat, desc=_ddesc), override=True)

for _fab in (
    FabricSpec("xbar", topology="crossbar", coherent=False, desc="Mixed-speed parameterized crossbar"),
    FabricSpec("noc", topology="mesh", coherent=True, desc="VC-stratified network-on-chip"),
    FabricSpec("bridge", topology="adapter", coherent=False, desc="Protocol/CDC/width adapter engine"),
):
    REGISTRY.register_fabric(_fab, override=True)

for _sock in (
    SocketSpec("core-m", kind="core", tier="M", ifaces=("RegManager", "EventIf"), desc="MCU core socket"),
    SocketSpec("core-a", kind="core", tier="A", ifaces=("MemManager", "EventIf"), desc="Application core socket"),
    SocketSpec("core-s", kind="core", tier="S", ifaces=("CohManager", "MemManager", "EventIf"), desc="Superscalar coherent core socket"),
    SocketSpec("accel", kind="accel", tier="S", ifaces=("MemManager", "StreamSrc", "StreamSnk"), desc="Co-processor / RoCC / CV-X-IF socket"),
    SocketSpec("device", kind="device", ifaces=("RegIf", "RegTarget", "StreamSrc", "StreamSnk"), desc="Peripheral IP socket"),
    SocketSpec("subsys", kind="subsys", ifaces=("RegTarget", "MemManager", "EventIf"), desc="Reusable subsystem socket"),
    SocketSpec("die", kind="die", ifaces=("D2DIf", "CohIf", "SysIf"), desc="2.5D/3D chiplet die socket"),
):
    REGISTRY.register_socket(_sock, override=True)
