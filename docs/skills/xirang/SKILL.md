# XiRang

Declarative open-source hardware assembly: manifests in, contracts and budgets out.
CLI is `xirang`, alias `ran`.

## Install

```console nocheck
$ uv tool install --from 'git+https://github.com/OpenXiRang/xirang#subdirectory=packages/xirang' xirang
```

## Commands

| Command | What it does |
| :-- | :-- |
| `ran new` | scaffold a package from a template (`ip/regmap`, `asm`, `target`, …) |
| `ran lock` | resolve dependencies and pin them into `xirang.lock` |
| `ran lint` | check deps, contract purity, and lockfile freshness |
| `ran solve` | schedule cuts, VCs, socket/tech fit → frozen `XIR-Solved` |
| `ran abi` | export PolyglotABI headers for 11 HCL/HDL languages |
| `ran test` | run the IP across its full test matrix |
| `ran build` | generate RTL and synthesize |
| `ran asic` | tapeout handoff: flatten, top contract, ecc, report |
| `ran tui` | multi-target area/power budget workbench |

## Pitfalls

- Global flags go **before** the subcommand: `ran -p ../libs lint`, never `ran lint -p ../libs`.
- The package directory name must equal the `name` in its manifest.
- Lint with `uv run ruff check`; never run `ruff format`.

## Examples

Help and template list:

```console
$ ran --help
$ ran new --list
```

Scaffold a regmap IP (run from a scratch directory; `--dir` targets an explicit path):

```console
$ ran new mytimer -t ip/regmap --vcs none
```

Inspect the CLI surface of other commands:

```console
$ ran lock --help
$ ran solve --help
$ ran abi --help
```

Heavy flows (matrix tests, synthesis, asic, tui) need tools and a real workspace — tag those blocks `nocheck`:

```console nocheck
$ ran test mytimer
$ ran build mytimer
$ ran asic mytimer
$ ran tui
```
