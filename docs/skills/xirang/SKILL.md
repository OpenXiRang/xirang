# XiRang

Declarative open-source hardware assembly, contract solver, and native formal verification engine (`AssemblyIR x TickIR -> Lean 4`).
CLI is `xirang`, alias `ran`.

## Install

```console nocheck
$ uv tool install xirang
$ uv tool install git+https://github.com/OpenXiRang/xirang
```

## Commands

| Command | What it does |
| :--: | :--: |
| `ran new` | scaffold a contract-compliant package (`ip/regmap`, `asm`, `lib`, `target`) with `sched.sigma` |
| `ran lock` | resolve dependencies and pin SHA-256 digests into `xirang.lock` |
| `ran lint` | check dependency purity, contract rules, and lockfile freshness |
| `ran check --formal` | run workspace-coupled `XR-SCHED/CDC/PWR/REG/ABI-FORMAL` proofs |
| `ran prove` | lift RTL via Yosys RTLIL to `TickIR`, verify `equiv_induct`, and run Bitwuzla/Z3 proofs |
| `ran solve` | compute Diplomacy negotiation, CDC/sigma cuts, and target fit into frozen `XIR-Solved` |
| `ran export` | project `sdc`, `xdc` (real Xilinx BGA pins), `upf`, `svd`, `dts`, `rdl`, `bsdl`, `kicad`, `lean4` |
| `ran abi` | export PolyglotABI headers for 11 HCL/HDL languages |
| `ran test` | run the IP across its full simulation and formal matrix |
| `ran build` | generate RTL and synthesize |
| `ran asic` | tapeout handoff: flatten, top contract, `ecc`, report |
| `ran tui` | multi-target (`Sky130`/`IHP130`/`ICS55`/`ECP5`/`xc7`) area/power/board workbench |
| `ran npu` | compile ONNX/GraphIR to 64B `OXRN` stream and prove safety via non-circular Z3 `QF_BV` |

## Pitfalls

- Global flags go **before** the subcommand: `ran -p ../libs lint`, never `ran lint -p ../libs`.
- The package directory name must equal the `name` in its manifest.
- Lint with `uv run ruff check`; never run `ruff format`.

## Examples

Help, version, and template list:

```console
$ ran --help
$ ran -V
$ ran new --list
```

Scaffold a regmap IP (run from a scratch directory; `--dir` targets an explicit path):

```console
$ ran new mytimer -t ip/regmap --vcs none
```

Inspect CLI surfaces for solver, formal verification, and constraint export:

```console
$ ran lock --help
$ ran solve --help
$ ran prove --help
$ ran export --help
$ ran abi --help
$ ran npu --help
```

Heavy flows (matrix tests, synthesis, ASIC signoff, interactive TUI, Lean 4 builds) need EDA tools and a workspace - tag those blocks `nocheck`:

```console nocheck
$ ran check mytimer --formal
$ ran prove --pkg mytimer --rtl mytimer.sv --equiv --emit-lean out_lean
$ ran export mytimer -f xdc
$ ran tui --board ax7203 --html budget.html
$ ran npu compile model.onnx --preset edge -o npu_out/
$ ran npu verify npu_out/image.bin --manifest npu_out/manifest.json
$ ran test mytimer
$ ran build mytimer
$ ran asic mytimer
```
