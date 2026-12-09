"""DTB / FDT 编译与 U-Boot FIT（`.its` / `.itb`）镜像导出。"""
import pathlib
import shutil
import subprocess
import tempfile

from xirang_core.manifest import Bad

from .dts import to_dts
from .target import Ctx, target


def compile_dtb(dts_text: str) -> bytes:
    """调用 `dtc` 将 DTS 编译为二进制 DTB（FDT），语法错误直接报错。"""
    dtc = shutil.which("dtc")
    if not dtc:
        raise Bad("XR-DT-001 找不到 dtc（device-tree-compiler），无法编译 DTB/FDT")
    res = subprocess.run(
        [dtc, "-I", "dts", "-O", "dtb", "-o", "-"],
        input=dts_text.encode("utf-8"),
        capture_output=True,
    )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise Bad(f"XR-DT-001 dtc 编译失败：{err}")
    return res.stdout


def render_its(top: str, dtb_name: str) -> str:
    """生成 U-Boot FIT Image Tree Source（`.its`）。"""
    return "\n".join([
        "/dts-v1/;",
        "",
        "/ {",
        f'\tdescription = "OpenXiRang {top} FIT image";',
        "\t#address-cells = <1>;",
        "",
        "\timages {",
        "\t\tfdt-1 {",
        f'\t\t\tdescription = "OpenXiRang {top} DTB";',
        f'\t\t\tdata = /incbin/("{dtb_name}");',
        '\t\t\ttype = "flat_dt";',
        '\t\t\tarch = "riscv";',
        '\t\t\tcompression = "none";',
        "\t\t\thash-1 {",
        '\t\t\t\talgo = "sha256";',
        "\t\t\t};",
        "\t\t};",
        "\t};",
        "",
        "\tconfigurations {",
        '\t\tdefault = "conf-1";',
        "\t\tconf-1 {",
        f'\t\t\tdescription = "OpenXiRang {top} default configuration";',
        '\t\t\tfdt = "fdt-1";',
        "\t\t};",
        "\t};",
        "};",
        "",
    ])


@target(name="dtb", ext=".dtb", desc="编译后的二进制设备树（DTB / FDT）")
def to_dtb(ctx: Ctx) -> bytes:
    return compile_dtb(to_dts(ctx))


@target(name="fdt", ext=".dtb", desc="Flattened Device Tree 二进制（同 dtb）")
def to_fdt(ctx: Ctx) -> bytes:
    return compile_dtb(to_dts(ctx))


@target(name="its", ext=".its", desc="U-Boot FIT 镜像描述源（Image Tree Source）")
def to_its(ctx: Ctx) -> str:
    return render_its(ctx.res.top, f"{ctx.res.top}.dtb")


@target(name="fit", ext=".itb", desc="U-Boot FIT 打包镜像（经 dtc 与 mkimage 生成）")
def to_fit(ctx: Ctx) -> bytes:
    mkimage = shutil.which("mkimage")
    if not mkimage:
        raise Bad("XR-DT-002 找不到 mkimage（u-boot-tools），无法生成 FIT 镜像")
    dtb_bytes = compile_dtb(to_dts(ctx))
    with tempfile.TemporaryDirectory() as td:
        tdir = pathlib.Path(td)
        dtb_name = f"{ctx.res.top}.dtb"
        (tdir / dtb_name).write_bytes(dtb_bytes)
        its_file = tdir / f"{ctx.res.top}.its"
        itb_file = tdir / f"{ctx.res.top}.itb"
        its_file.write_text(render_its(ctx.res.top, dtb_name), encoding="utf-8")
        res = subprocess.run(
            [mkimage, "-f", str(its_file), str(itb_file)],
            cwd=tdir,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise Bad(f"XR-DT-002 mkimage 打包 FIT 失败：{res.stderr.strip()}")
        return itb_file.read_bytes()
