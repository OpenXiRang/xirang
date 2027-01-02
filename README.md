<div align="center">

<img src="docs/banner.svg" width="382" alt="息壤 XiRang">

<a href="https://pypi.org/project/xirang/"><img alt="pypi" src="https://img.shields.io/badge/pypi%200.7.8-3B4252?style=flat-square"></a>
<a href="pyproject.toml"><img alt="python" src="https://img.shields.io/badge/python%203.14+-2E3440?style=flat-square"></a>
<a href="https://github.com/OpenXiRang/xrspec"><img alt="spec" src="https://img.shields.io/badge/spec%20v2.1.0-4C6A92?style=flat-square"></a>
<a href="LICENSE-MIT"><img alt="MIT" src="https://img.shields.io/badge/MIT-5E81AC?style=flat-square"></a>
<a href="LICENSE-APACHE"><img alt="Apache-2.0" src="https://img.shields.io/badge/Apache--2.0-6D8CB5?style=flat-square"></a>
<a href="LICENSE-MULAN"><img alt="MulanPSL-2.0" src="https://img.shields.io/badge/MulanPSL--2.0-8FC6D6?style=flat-square"></a>

<sub>Pick · Wire · Chip</sub>

</div>

[Homepage](https://openxirang.github.io/xirang/) · [PyPI](https://pypi.org/project/xirang/) · [ShouMu](https://openxirang.github.io/shoumu/) · [OpenXiRang](https://openxirang.github.io/)

<hr>

### Install

```console nocheck
$ uv tool install xirang
$ uv tool install shoumu           # optional companion 16-backend SoC SDK (smu)
```

<sub>Single wheel <samp>xirang</samp> on PyPI; full command <samp>xirang</samp>, alias <samp>ran</samp>, LSP <samp>xirang-lsp</samp>.</sub>
<hr>

### Quick Commands

```console nocheck
$ ran new mytimer -t ip/regmap     # scaffold a new repo
$ ran config uart -s fifoDepth=16  # resolve knobs and area
$ ran test uart                    # run full test matrix
$ ran build soc-mcu                # generate and synthesize
$ ran solve soc-mcu                # check sched cuts, VCs, and capabilities
$ ran check uart --formal          # verify AssemblyIR x TickIR compiler theorems
$ ran prove --rtl pipe.sv --equiv --emit-lean out/ --build-lean
$ ran abi uart --lang chisel       # emit PolyglotABI boundary header
$ ran export soc-mcu -f lean4      # export zero-shadow Lean 4 proof & C simulator
$ ran npu compile model.onnx --preset edge -o npu_out/
$ ran npu verify npu_out/image.bin --manifest npu_out/manifest.json
```

<details>
<summary><sub>Provenance & matrix output</sub></summary>

<br />

```console nocheck
$ ran config soc-mcu --why gpiob.numPins
gpiob.numPins = 8
  cascade (low to high, bottom wins):
      bsv-default  32   gpio/ip.yaml (default)
    ✔ instance     8    soc-mcu/ip.yaml:12

$ ran test emac
emac  matrix 7 pts
  ✔ Default                bufWords=512  promisc=False
  ✔ BufWords1024PromiscOn  bufWords=1024 promisc=True
    same as PromiscOff     resolved identical to Default
5 measured, 0 failed
```

</details>
<hr>

### Manifests

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>File</small></small></th><th align="center" valign="middle"><small><small>Contents</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small><code>ip.yaml</code></small></small></td><td align="center" valign="middle"><small><small>Identity · contracts · knobs · price · deps; <code>instances</code> marks an assembly</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>regmap.yaml</code></small></small></td><td align="center" valign="middle"><small><small>Registers &amp; fields aligned with SystemRDL 2.0 and ShouMu</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>workspace.yaml</code></small></small></td><td align="center" valign="middle"><small><small>Active packages in the workspace</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.lock</code></small></small></td><td align="center" valign="middle"><small><small>Resolved closure &amp; content digests pinned to the assembly</small></small></td></tr>
</table>
</div>

<details>
<summary><sub>Manifest examples</sub></summary>

<br />

```yaml
name: uart
kind: ip
lang: bsv
params:
  fifoDepth: { type: int, default: 8, range: [1, 64] }
features:
  parity:
    type: bool
    default: false
    area: { points: { '1': 23.52 }, per: fifoDepth }
```

```yaml
name: soc-switch
bus: apb4
instances:
  - name: sw0
    of: eswitch
    with: { ports: 4, macEntries: 16, vlan: false }
    addr: 0x10000000
deps: { xrabi: ^0.1, xrchan: ^0.1, amba: ^0.1 }
```

Assemblies contain no RTL. See [`xrspec/regmap.md`](https://github.com/OpenXiRang/xrspec/blob/main/regmap.md) for full schema.

</details>
<hr>

### Export Targets

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Target</small></small></th><th align="center" valign="middle"><small><small>Output</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small><code>lean4</code></small></small></td><td align="center" valign="middle"><small><small>Zero-shadow Lean 4.37.1 proof &amp; native C simulator bundle</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>rdl</code></small></small></td><td align="center" valign="middle"><small><small>SystemRDL 2.0</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>ipxact</code></small></small></td><td align="center" valign="middle"><small><small>IP-XACT 1685</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>sdc</code> / <code>upf</code></small></small></td><td align="center" valign="middle"><small><small>Multi-clock SDC/XDC &amp; IEEE 1801 UPF constraints</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>bsdl</code> / <code>kicad-sym</code></small></small></td><td align="center" valign="middle"><small><small>IEEE 1149.1 BSDL, ballmap &amp; KiCad v8 schematic symbols</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>core</code></small></small></td><td align="center" valign="middle"><small><small>FuseSoC CAPI2</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>kconfig</code></small></small></td><td align="center" valign="middle"><small><small>Kconfig menu tree</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>bsp</code></small></small></td><td align="center" valign="middle"><small><small>C headers · DTS · SVD · linker script · CMake</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>shoumu</code></small></small></td><td align="center" valign="middle"><small><small>ShouMu tri-lang SDK bundle (C · Rust · Zig)</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>resolved</code> / <code>tar</code></small></small></td><td align="center" valign="middle"><small><small>Resolved configuration provenance &amp; source tarball</small></small></td></tr>
</table>
</div>
<hr>

### Gates

<details>
<summary><sub>Contract &amp; formal gates</sub></summary>

<br />

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Gate</small></small></th><th align="center" valign="middle"><small><small>Catches</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small>Dead input / Unused method</small></small></td><td align="center" valign="middle"><small><small>Pin input never read or register interface method never wired</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Address overlap</small></small></td><td align="center" valign="middle"><small><small>Two registers collide under any valid configuration</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Schedule &amp; CDC</small></small></td><td align="center" valign="middle"><small><small>Rule conflicts, undeclared <code>sched.sigma</code> feedthrough, or unsynchronized clock crossings</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>AssemblyIR x TickIR Formal</small></small></td><td align="center" valign="middle"><small><small>Five native SMT theorems (<code>XR-SCHED/CDC/PWR/REG/ABI-FORMAL</code>), <code>equiv_induct</code> miter, non-circular Z3 <code>QF_BV</code> NPU stream proof &amp; zero-sorry Lean 4 extraction (<code>OxrLean.{SailRiscv,BurchDill,CohDir,OooRob,MultiArch,SocCompose,NpuMorph}</code>)</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Price &amp; Matrix</small></small></td><td align="center" valign="middle"><small><small>Stale price, unpriced knob, untested feature, flat curve, or area underestimate</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Workspace</small></small></td><td align="center" valign="middle"><small><small>Manifest, sources, and lockfile out of sync</small></small></td></tr>
</table>
</div>

</details>
<hr>

### Architecture

<details>
<summary><sub>Single wheel, nine acyclic internal subpackages (XR-PY-001)</sub></summary>

<br />

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Subpackage</small></small></th><th align="center" valign="middle"><small><small>Level</small></small></th><th align="center" valign="middle"><small><small>Owns</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.core</code></small></small></td><td align="center" valign="middle"><small><small>0</small></small></td><td align="center" valign="middle"><small><small>Schema · cascade &amp; resolve · frozen <code>TickIR</code> / <code>AsyncTickMachine</code> · lock</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.back</code></small></small></td><td align="center" valign="middle"><small><small>0</small></small></td><td align="center" valign="middle"><small><small>11-HDL synthesis, simulation, SPICE, and SMT/Lean 4 tool drivers</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.solve</code></small></small></td><td align="center" valign="middle"><small><small>1</small></small></td><td align="center" valign="middle"><small><small>ParamLattice Diplomacy · two-phase CDC/sigma cuts · VC deadlock · tech fit</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.gen</code></small></small></td><td align="center" valign="middle"><small><small>1</small></small></td><td align="center" valign="middle"><small><small>Regmap -> BSV / C / TB · late-bound assembly · padring · 6/7-view parity</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.area</code></small></small></td><td align="center" valign="middle"><small><small>2</small></small></td><td align="center" valign="middle"><small><small>Multi-target PriceABI tables · leave-one-out upper-bound prediction</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.out</code></small></small></td><td align="center" valign="middle"><small><small>2</small></small></td><td align="center" valign="middle"><small><small>Pure projectors: SystemRDL · IP-XACT · SDC/UPF · BSDL/KiCad · ShouMu</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.formal</code></small></small></td><td align="center" valign="middle"><small><small>1</small></small></td><td align="center" valign="middle"><small><small>11-HDL RTLIL lifter · bidirectional equiv · 5 contract theorems · Lean 4 &amp; Burch-Dill</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.ws</code></small></small></td><td align="center" valign="middle"><small><small>3</small></small></td><td align="center" valign="middle"><small><small>Recursive workspace members · index lookup · supply-chain status</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.flow</code></small></small></td><td align="center" valign="middle"><small><small>3</small></small></td><td align="center" valign="middle"><small><small>Incremental DAG orchestration: leaf · assembly · matrix · ASIC signoff</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang.{cli,tui,lsp}</code></small></small></td><td align="center" valign="middle"><small><small>4</small></small></td><td align="center" valign="middle"><small><small><code>ran</code> / <code>xirang</code> CLI · 4-target TUI budget workbench · stdio JSON-RPC LSP</small></small></td></tr>
</table>
</div>

</details>
<hr>

### Development

```console nocheck
$ git clone --recurse-submodules https://github.com/OpenXiRang/xirang && cd xirang
$ uv sync && uv run pytest -q && uv run ruff check .
```

<hr>

### Related

[`xrspec`](https://github.com/OpenXiRang/xrspec) spec · [`shoumu`](https://github.com/OpenXiRang/shoumu) SDK · [`xrskel`](https://github.com/OpenXiRang/xrskel) templates
<hr>

### License

Choose any of:
<a href="LICENSE-MIT">MIT</a> ·
<a href="LICENSE-APACHE">Apache 2.0</a> ·
<a href="LICENSE-MULAN">MulanPSL-2.0</a>
