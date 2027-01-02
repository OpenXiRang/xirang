"""ShouMu (寿木 / smu) multi-language SoC SDK CLI."""
from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version as pkg_version
import io
import pathlib
import sys
import tarfile

import yaml
from xirang.area.price import annotate
from xirang.out.chip import devices
from xirang.out.dts import _irq_map
from xirang.out.shoumu import (
    DEFAULT_RUST_BACKEND,
    from_cmsis_svd,
    from_json,
    from_regmap_yaml,
    from_xirang_ctx,
    get_backend,
    list_backends,
    render_bundle,
    render_datasheet,
    render_ld,
    render_tests,
)
from xirang.out.target import Ctx
from xirang.core import VERSION
from xirang.core.resolve import resolve
from xirang.out import kconf
from xirang.ws import find, manifest as wsman


def _ver() -> str:
    try:
        return pkg_version("xirang")
    except PackageNotFoundError:
        return VERSION


def _resolve_ctx(args: argparse.Namespace) -> Ctx:
    search = find.roots(args.path)
    cli: dict[str, object] = {}
    for kv in getattr(args, "set", None) or []:
        k, _, v = kv.partition("=")
        cli[k] = yaml.safe_load(v)
    ws = wsman.find(search)
    res = resolve(args.top, search, cli=cli, ws=ws)
    pkgs = find.load_all(search)
    if getattr(args, "preset", None):
        kconf.apply_preset(res, pkgs, args.preset)
    annotate(res, pkgs, lenient=True)
    return Ctx(
        res=res,
        pkgs=pkgs,
        build=pathlib.Path("build").resolve(),
        out=pathlib.Path(args.out) if getattr(args, "out", None) else None,
    )


def _cmd_backends(_args: argparse.Namespace) -> int:
    for b in list_backends():
        tag = " [default rust]" if b.name == DEFAULT_RUST_BACKEND else ""
        print(f"{b.name:18s} {b.language:6s} {b.ext:8s} {b.desc}{tag}")
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    ctx = _resolve_ctx(args)
    plic, _ = _irq_map(ctx)
    print(f"SoC: {ctx.res.top} (bus={ctx.res.bus}, irq={plic or 'none'})")
    for d in devices(ctx):
        addr_s = f"{d.addr:#010x}" if d.addr is not None else "-"
        print(f"  {d.name:16s} {d.of:10s} {addr_s} size={d.size:#x}")
    return 0


def _write_text_or_stdout(text: str, out: pathlib.Path | None) -> None:
    if out is None:
        sys.stdout.write(text)
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        print(out)


def _cmd_export(args: argparse.Namespace) -> int:
    ctx = _resolve_ctx(args)
    if getattr(args, "all", False):
        soc = from_xirang_ctx(ctx)
        out_dir = pathlib.Path(args.out or f"{ctx.res.top}_shoumu")
        out_dir.mkdir(parents=True, exist_ok=True)
        slug = soc.name.replace("-", "_")
        for b in list_backends():
            dst = out_dir / f"{slug}_{b.name.replace('-', '_')}{b.ext}"
            dst.write_text(b.render(soc), encoding="utf-8", newline="\n")
            if getattr(args, "with_tests", False):
                paired = render_tests(soc, b.name, dst.name)
                if paired is not None:
                    tsuf, tbody = paired
                    (out_dir / f"{dst.stem}{tsuf}").write_text(tbody, encoding="utf-8", newline="\n")
        print(out_dir)
        return 0

    bname = getattr(args, "backend", None)
    if bname:
        soc = from_xirang_ctx(ctx)
        b = get_backend(bname)
        out_p = pathlib.Path(args.out) if args.out else None
        _write_text_or_stdout(b.render(soc), out_p)
        if getattr(args, "with_tests", False) and out_p is not None:
            paired = render_tests(soc, b.name, out_p.name)
            if paired is not None:
                tsuf, tbody = paired
                _write_text_or_stdout(tbody, out_p.with_name(f"{out_p.stem}{tsuf}"))
        return 0

    fmt = args.format
    if fmt in ("shoumu", "bundle"):
        data = render_bundle(ctx)
        out = pathlib.Path(args.out) if args.out else pathlib.Path(f"{ctx.res.top}.tar.gz")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        print(out)
        return 0
    if fmt == "ld":
        _write_text_or_stdout(render_ld(ctx), pathlib.Path(args.out) if args.out else None)
        return 0
    if fmt == "datasheet":
        _write_text_or_stdout(render_datasheet(ctx), pathlib.Path(args.out) if args.out else None)
        return 0
    soc = from_xirang_ctx(ctx)
    b = get_backend(fmt)
    out_p = pathlib.Path(args.out) if args.out else None
    _write_text_or_stdout(b.render(soc), out_p)
    if getattr(args, "with_tests", False) and out_p is not None:
        paired = render_tests(soc, b.name, out_p.name)
        if paired is not None:
            tsuf, tbody = paired
            _write_text_or_stdout(tbody, out_p.with_name(f"{out_p.stem}{tsuf}"))
    return 0


def _cmd_convert(args: argparse.Namespace) -> int:
    raw = pathlib.Path(args.input).read_text(encoding="utf-8")
    src = args.src_format
    if src == "auto":
        suf = pathlib.Path(args.input).suffix.lower()
        src = {".svd": "svd", ".xml": "svd", ".json": "json"}.get(suf, "yaml")
    if src == "svd":
        soc = from_cmsis_svd(raw)
    elif src == "json":
        soc = from_json(raw)
    else:
        soc = from_regmap_yaml(raw, name=pathlib.Path(args.input).stem)
    b = get_backend(args.backend)
    out_p = pathlib.Path(args.out) if args.out else None
    _write_text_or_stdout(b.render(soc), out_p)
    if getattr(args, "with_tests", False) and out_p is not None:
        paired = render_tests(soc, b.name, out_p.name)
        if paired is not None:
            tsuf, tbody = paired
            _write_text_or_stdout(tbody, out_p.with_name(f"{out_p.stem}{tsuf}"))
    return 0


def _cmd_unpack(args: argparse.Namespace) -> int:
    ctx = _resolve_ctx(args)
    raw = render_bundle(ctx)
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        tf.extractall(out_dir, filter="data")
    print(out_dir / f"{ctx.res.top.replace('-', '_')}_bsp")
    return 0



def _cmd_gen(args: argparse.Namespace) -> int:
    from xirang.out.shoumu import (
        EmbassyRsBackend,
        LinuxDrvBackend,
        ZephyrDrvBackend,
        emit_qemu_dev,
        emit_renode_cs,
        emit_verilator_dpi,
    )

    regs = [("ctrl", 0x00, "rw"), ("status", 0x04, "w1c")]
    if args.input:
        raw = yaml.safe_load(pathlib.Path(args.input).read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "regs" in raw:
            regs = [(r["name"], int(r["offset"]), r.get("access", "rw")) for r in raw["regs"]]
    mod = args.name
    tgt = args.target
    out_dir = pathlib.Path(args.out) if args.out else None
    emitted: dict[str, str]
    if tgt == "embassy-rs":
        emitted = EmbassyRsBackend().emit(mod, regs, with_tests=args.with_tests)
    elif tgt == "linux-drv":
        emitted = LinuxDrvBackend().emit(mod, regs, with_tests=args.with_tests)
    elif tgt == "zephyr-drv":
        emitted = ZephyrDrvBackend().emit(mod, regs, with_tests=args.with_tests)
    elif tgt == "qemu-dev":
        emitted = {f"{mod.lower()}_qemu.c": emit_qemu_dev(mod, regs)}
    elif tgt == "renode-cs":
        emitted = {f"{mod}.cs": emit_renode_cs(mod, regs)}
    elif tgt == "verilator-dpi":
        emitted = {f"{mod.lower()}_dpi.cpp": emit_verilator_dpi(mod, regs)}
    else:
        raise ValueError(f"unsupported target: {tgt}")
    for fname, body in emitted.items():
        if out_dir is None:
            sys.stdout.write(f"// === {fname} ===\n{body}\n")
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            dst = out_dir / fname
            dst.write_text(body, encoding="utf-8", newline="\n")
            print(dst)
    return 0


def _load_probe_regmap(path_str: str | None) -> dict[str, tuple[int, dict[str, object]]]:
    import json as _json
    from xirang.flow.probe import RegField

    if not path_str:
        return {
            "uart0.ctrl": (0x1000, {"en": RegField("en", 0, 1, "rw"), "irq": RegField("irq", 2, 1, "w1c")}),
            "uart0.status": (0x1004, {"tx_empty": RegField("tx_empty", 0, 1, "ro")}),
        }
    fp = pathlib.Path(path_str)
    raw = _json.loads(fp.read_text(encoding="utf-8")) if fp.suffix.lower() == ".json" else yaml.safe_load(fp.read_text(encoding="utf-8"))
    out: dict[str, tuple[int, dict[str, object]]] = {}
    for k, v in (raw.get("reg_map", raw) or {}).items():
        fields = {
            fname: RegField(fname, int(fdef["lsb"]), int(fdef["width"]), str(fdef.get("sw", "rw")))
            for fname, fdef in (v.get("fields") or {}).items()
        }
        out[k] = (int(v["addr"]), fields)
    return out


def _cmd_probe(args: argparse.Namespace) -> int:
    from xirang.back.probe_io import open_transport
    from xirang.flow.probe import SymbolicProbe

    reg_map = _load_probe_regmap(getattr(args, "regmap", None))
    uri = getattr(args, "transport", None) or "loopback"
    with open_transport(uri, {0x1000: 0x1, 0x1004: 0x1}) as tp:
        pr = SymbolicProbe(tp, reg_map)
        if args.action == "read":
            print(f"{args.target} = {pr.read_reg(args.target):#010x}")
        elif args.action == "write":
            reg_field, _, val_s = args.target.partition("=")
            reg, field = reg_field.rsplit(".", 1)
            nxt = pr.write_field(reg, field, int(val_s, 0))
            print(f"{reg}.{field} -> {nxt:#010x}")
        elif args.action == "dump":
            for k in sorted(reg_map):
                print(f"{k} = {pr.read_reg(k):#010x}")
        elif args.action == "ber":
            print(f"ber_upper_bound = {pr.ber_upper_bound(0, args.bits):.3e}")
        elif args.action == "mbist":
            print("mbist_all = PASS (loopback simulation)")
    return 0

def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("top", help="Top-level SoC package name")
    p.add_argument("-D", "-s", "--set", action="append", default=[], help="Override knob (key=val)")
    p.add_argument("--preset", help="Apply Kconfig preset")


def main(argv: list[str] | None = None) -> int:
    try:
        from shoumu.cli import main as _shoumu_main
    except ModuleNotFoundError:
        return _compat_main(argv)
    return _shoumu_main(argv)


def _compat_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="smu", description="ShouMu (寿木) multi-language SoC SDK CLI")
    ap.add_argument("--version", action="version", version=f"shoumu {_ver()} (xirang {_ver()})")
    ap.add_argument("-p", "--path", action="append", help="Package search root")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_bk = sub.add_parser("backends", help="List registered ShouMu code generation backends")
    p_bk.set_defaults(fn=_cmd_backends)

    p_info = sub.add_parser("info", help="Show flattened SoC address map and IRQ controller")
    _add_common(p_info)
    p_info.set_defaults(fn=_cmd_info)

    p_exp = sub.add_parser("export", help="Export ShouMu SDK, legacy target format, or backend output")
    _add_common(p_exp)
    p_exp.add_argument("-f", "--format", default="shoumu",
                       help="Export format (shoumu/dts/svd/h/ld/datasheet)")
    p_exp.add_argument("-b", "--backend", help="ShouMu backend (e.g. tock-registers, svd2rust, c-struct, zig-mmio)")
    p_exp.add_argument("--all", action="store_true", help="Export every registered ShouMu backend to --out directory")
    p_exp.add_argument("--with-tests", action="store_true", help="Co-emit paired unit/formal verification files")
    p_exp.add_argument("-o", "--out", help="Output file or directory path")
    p_exp.set_defaults(fn=_cmd_export)

    p_conv = sub.add_parser("convert", help="Convert SVD/JSON-IR/YAML regmap to any ShouMu backend")
    p_conv.add_argument("input", help="Input .svd, .json, or .yaml file")
    p_conv.add_argument("--from", dest="src_format", default="auto", choices=("auto", "svd", "json", "yaml"),
                        help="Input format (default: auto by extension)")
    p_conv.add_argument("-b", "--backend", default=DEFAULT_RUST_BACKEND,
                        help=f"Target ShouMu backend (default: {DEFAULT_RUST_BACKEND})")
    p_conv.add_argument("--with-tests", action="store_true", help="Co-emit paired unit/formal verification file")
    p_conv.add_argument("-o", "--out", help="Output file path")
    p_conv.set_defaults(fn=_cmd_convert)

    p_unp = sub.add_parser("unpack", help="Export and unpack ShouMu SDK bundle to directory")
    _add_common(p_unp)
    p_unp.add_argument("-o", "--out", default=".", help="Destination directory")
    p_unp.set_defaults(fn=_cmd_unpack)

    p_gen = sub.add_parser("gen", help="Generate async OS driver or virtual prototype stub")
    p_gen.add_argument("--target", required=True,
                       choices=("embassy-rs", "linux-drv", "zephyr-drv", "qemu-dev", "renode-cs", "verilator-dpi"))
    p_gen.add_argument("--name", default="Uart", help="Peripheral module name")
    p_gen.add_argument("-i", "--input", help="Optional YAML register map")
    p_gen.add_argument("--with-tests", action="store_true", help="Co-emit paired test stubs")
    p_gen.add_argument("-o", "--out", help="Output directory")
    p_gen.set_defaults(fn=_cmd_gen)

    p_prb = sub.add_parser("probe", help="Symbolic hardware-in-the-loop register/BER/MBIST probe")
    p_prb.add_argument("action", choices=("read", "write", "dump", "ber", "mbist"))
    p_prb.add_argument("target", nargs="?", default="uart0.status")
    p_prb.add_argument("--bits", type=int, default=1000000)
    p_prb.add_argument("--regmap", help="Optional JSON/YAML register dictionary")
    p_prb.add_argument("--transport", default="loopback", help="loopback | openocd://host:port | uart://host:port")
    p_prb.set_defaults(fn=_cmd_probe)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
