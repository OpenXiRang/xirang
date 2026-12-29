<div align="center">

<img src="docs/banner.svg" width="382" alt="息壤 XiRang">

<a href="pyproject.toml"><img alt="python" src="https://img.shields.io/badge/python%203.14+-2E3440?style=flat-square"></a>
<a href="https://github.com/OpenXiRang/xrspec"><img alt="spec" src="https://img.shields.io/badge/spec%20v2.0.0-4C6A92?style=flat-square"></a>
<a href="LICENSE-MIT"><img alt="MIT" src="https://img.shields.io/badge/MIT-5E81AC?style=flat-square"></a>
<a href="LICENSE-APACHE"><img alt="Apache-2.0" src="https://img.shields.io/badge/Apache--2.0-6D8CB5?style=flat-square"></a>
<a href="LICENSE-MULAN"><img alt="MulanPSL-2.0" src="https://img.shields.io/badge/MulanPSL--2.0-8FC6D6?style=flat-square"></a>

<sub>Pick · Wire · Chip</sub>

</div>

[Homepage](https://openxirang.github.io/xirang/) · [PyPI](https://pypi.org/project/xirang/) · [ShouMu](https://openxirang.github.io/shoumu/) · [OpenXiRang](https://openxirang.github.io/)

<hr>

### Install

```console nocheck
$ uv tool install --from 'git+https://github.com/OpenXiRang/xirang#subdirectory=packages/xirang' xirang
```

<sub>Full command <samp>xirang</samp>, alias <samp>ran</samp>.</sub>
<hr>

### Quick Commands

```console nocheck
$ ran new mytimer -t ip/regmap     # scaffold a new repo
$ ran config uart -s fifoDepth=16  # resolve knobs and area
$ ran test uart                    # run full test matrix
$ ran build soc-mcu                # generate and synthesize
$ ran solve soc-mcu                # check sched cuts, VCs, and capabilities
$ ran abi uart --lang chisel       # emit PolyglotABI boundary header
$ ran export soc-mcu -f rdl        # export SystemRDL 2.0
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
<tr><td align="center" valign="middle"><small><small><code>regmap.yaml</code></small></small></td><td align="center" valign="middle"><small><small>Registers &amp; fields aligned with SystemRDL 2.0</small></small></td></tr>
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
<tr><td align="center" valign="middle"><small><small><code>rdl</code></small></small></td><td align="center" valign="middle"><small><small>SystemRDL 2.0</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>ipxact</code></small></small></td><td align="center" valign="middle"><small><small>IP-XACT 1685</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>core</code></small></small></td><td align="center" valign="middle"><small><small>FuseSoC CAPI2</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>kconfig</code></small></small></td><td align="center" valign="middle"><small><small>Kconfig menu tree</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>bsp</code></small></small></td><td align="center" valign="middle"><small><small>C headers · DTS · SVD · linker script · CMake</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>shoumu</code></small></small></td><td align="center" valign="middle"><small><small>ShouMu tri-lang SDK bundle (C · Rust · Zig)</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>resolved</code></small></small></td><td align="center" valign="middle"><small><small>Resolved configuration &amp; provenance</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>tar</code></small></small></td><td align="center" valign="middle"><small><small>Self-contained source tarball</small></small></td></tr>
</table>
</div>
<hr>

### Gates

<details>
<summary><sub>Ten gates</sub></summary>

<br />

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Gate</small></small></th><th align="center" valign="middle"><small><small>Catches</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small>Dead input</small></small></td><td align="center" valign="middle"><small><small>Pin input driven into module but never read</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Unused method</small></small></td><td align="center" valign="middle"><small><small>Exposed register interface method never used</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Address overlap</small></small></td><td align="center" valign="middle"><small><small>Two registers collide under any valid configuration</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Schedule</small></small></td><td align="center" valign="middle"><small><small>Rule conflicts reported by <code>bsc</code> on Verilog emit</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Stale price</small></small></td><td align="center" valign="middle"><small><small>Price table measured against outdated RTL</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Unpriced knob</small></small></td><td align="center" valign="middle"><small><small>Changing a knob leaves area estimate unchanged</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Untested feature</small></small></td><td align="center" valign="middle"><small><small>Priced feature never exercised in matrix tests</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Flat curve</small></small></td><td align="center" valign="middle"><small><small>Parameter varies yet measured area stays constant</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Underestimate</small></small></td><td align="center" valign="middle"><small><small>Predicted area falls below silicon measurement</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Workspace</small></small></td><td align="center" valign="middle"><small><small>Manifest, sources, and lockfile out of sync</small></small></td></tr>
</table>
</div>

</details>
<hr>

### Packages

<details>
<summary><sub>Nine packages and their change drivers</sub></summary>

<br />

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Package</small></small></th><th align="center" valign="middle"><small><small>Owns</small></small></th><th align="center" valign="middle"><small><small>Changes when</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-core</code></small></small></td><td align="center" valign="middle"><small><small>Schema · cascade &amp; resolve · deps &amp; lock · matrix</small></small></td><td align="center" valign="middle"><small><small>Spec version bumps</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-gen</code></small></small></td><td align="center" valign="middle"><small><small>Regmap → BSV / C / TB · assembly · 11-lang ABI</small></small></td><td align="center" valign="middle"><small><small>Target HDL or contract shape</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-solve</code></small></small></td><td align="center" valign="middle"><small><small>Comb-loop cuts · VC deadlock · socket &amp; tech fit</small></small></td><td align="center" valign="middle"><small><small>Solver rules or constraints</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-area</code></small></small></td><td align="center" valign="middle"><small><small>Price tables · area prediction · backfill</small></small></td><td align="center" valign="middle"><small><small>Area model</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-back</code></small></small></td><td align="center" valign="middle"><small><small>Synthesis &amp; simulator tool drivers</small></small></td><td align="center" valign="middle"><small><small>EDA tools &amp; versions</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-out</code></small></small></td><td align="center" valign="middle"><small><small>Export targets &amp; importers</small></small></td><td align="center" valign="middle"><small><small>External formats</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-ws</code></small></small></td><td align="center" valign="middle"><small><small>Workspace members &amp; <code>status</code></small></small></td><td align="center" valign="middle"><small><small>Product layout</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang-flow</code></small></small></td><td align="center" valign="middle"><small><small>Orchestration: leaf · assembly · matrix</small></small></td><td align="center" valign="middle"><small><small>Quality policy</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small><code>xirang</code></small></small></td><td align="center" valign="middle"><small><small>CLI</small></small></td><td align="center" valign="middle"><small><small>User interface</small></small></td></tr>
</table>
</div>

</details>
<hr>

### Development

```console nocheck
$ git clone --recurse-submodules https://github.com/OpenXiRang/xirang && cd xirang
$ uv sync --all-packages && uv run pytest -q && uv run ruff check .
```

<hr>

### Related

[`xrspec`](https://github.com/OpenXiRang/xrspec) spec · [`xrskel`](https://github.com/OpenXiRang/xrskel) templates
<hr>

### License

Choose any of:
<a href="LICENSE-MIT">MIT</a> ·
<a href="LICENSE-APACHE">Apache 2.0</a> ·
<a href="LICENSE-MULAN">MulanPSL-2.0</a>
