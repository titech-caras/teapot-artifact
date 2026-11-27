# Library binary evaluation

This package builds the ROB-250 library workloads and the 12 additional libraries
selected for the November evaluation. It stages a shared library and a public or
small fixture driver for each component cell. A cell identifies the library, ISA,
compiler, structure, and attempt. Native validation runs the x64 cells against
their pinned cases in the same image used to build them.

## Configure

Copy `site.example.json` to a site file outside the repository and fill in the
repository, output root, accepted source store, release cache, and Furina claim
paths. The image ID, target triples, compiler commands, and sysroot settings use
the same keys as `evaluation/spec/site.example.json`. The November validation used
the image and toolchains from SPEC's combined-freeze site. Set the cgroup evidence
root inside this evaluation's output directory.

Create the output and release-cache directories. The accepted source store is
the published `fpga-shared-baseline-20261008-01` bundle. It supplies original
sources, driver sources, fixtures and case ledgers. Each recipe identifies the
source archive or file inventory and the ledgers by SHA-256. The build copies
sources into a fresh scratch directory. The runner uses the prior manifests for
inputs and oracles. No old executable or library enters a new cell. The recipes
record the official release and the date the project’s release listing was
checked. The flags report matches build evidence to the current source hash.

For libhtp, place the pinned Autotools overlay from the release-update evidence
beside its official source archive in the release cache. The recipe records
the overlay SHA-256 and the tool versions used to generate it.

Fetch the additional releases and the image-matched libssh development
dependencies, then run the toolchain probes.

```sh
python3 -B evaluation/libraries/fetch.py --site /path/to/site.json
python3 -B evaluation/libraries/preflight.py --site /path/to/site.json
```

The build and run launchers use Docker with networking disabled and SPEC's
tracked cgroup and Furina pool helpers. Each native run claims a whole core. The
harness checks for protected CPUs and at least 15% available RAM. Resource
reservations and their measurement basis are in the site file. The output
`claims/` tree holds the measured cgroup peaks and admission receipts.

## Build and run

```sh
python3 -B evaluation/libraries/build.py --site /path/to/site.json \
  --library expat --isa x64 --compiler gcc --structure component
python3 -B evaluation/libraries/run.py --site /path/to/site.json \
  --library expat --compiler gcc --structure component
python3 -B evaluation/libraries/matrix.py --site /path/to/site.json --lanes 4
```

`matrix.py` takes the single selected structure from each recipe and
enumerates three ISAs and two compilers. It continues after individual failures and returns a failing exit status if any
build or native run failed. Use `--library`, `--isa` and `--compiler` to select a
subset. `--build-only` skips native runs. Pass a fresh `--attempt` name to keep
previous build evidence. `run.py` also accepts `--run-attempt` to record another
run of the same build. A recipe can retain build steps for the other structure.
The approved selection is static for jsmn, QuickJS, Mbed TLS and yyjson.

Use `build.py --reuse-build-path-from <attempt>` when checking whether a build
produces the same bytes as an earlier cell. The build recreates the earlier
scratch path inside its fresh container because DWARF can contain absolute paths.

Each attempt is under
`builds/<library>/<isa>/<compiler>/<structure>/<attempt>/`. It contains:

- `execution/log` with the configure, build, install and link output.
  `execution/command.json` and `execution/status.json` retain the launch and exit.
- `cell/manifest.json` with the source and recipe pins, compiler probes, Ubuntu
  flag output, actual flag combinations, ELF machine, type, ABI, NEEDED, SONAME,
  build ID, DWARF presence and staged output hashes. `cell/compiler.jsonl` holds
  full compiler-driver argv and identifies harness additions on each command.
- `cell/bin`, `cell/lib` and any new `cell/fixtures`. The run mounts the cell
  read-only and records stdout, stderr, output files and comparisons under
  `runs/<run-attempt>/cases/`. The libhtp comparison substitutes the exact
  source path prefix in its application log. The raw log is retained.

Cross builds use the pinned image's compiler sysroots. The board runtime sysroot
entries in the site file are provenance references. Native tests use the image's
x64 loader and system libraries.

Each selected attempt has a sibling `rewriter/` directory with the ELF
inputs and their hashes. The build keeps the original ELF files in `cell/`
with debug information for human inspection. It makes the copies with
`objcopy --strip-debug` and checks that they contain no DWARF debug sections.
The copies retain the symbol table and unwind sections. Use them without
`--debug-source`. To stage copies for an existing attempt, pass its library,
ISA, compiler, structure, and attempt to `rewriter_inputs.py` with the same
site file.

Corpus recipes pin the fixed inputs, their release provenance, and their
hashes under `corpora/`. `run.py --observe-corpus` captures fresh observations.
The validated run uses the separately pinned expected exit, stdout, stderr
and file hashes. Corpus stream hashes replace the exact staged fixture path
with its corpus path so the same expectation can be used across cells.

## Release-specific native expectations

A recipe can pin a release oracle in `oracles/`. The runner applies it to a
build with the same source SHA-256, ISA, structure and frozen case definitions.
The oracle changes only the listed output hashes. Each changed hash agreed in
two native runs per compiler after the specified path or timing substitutions.
Run receipts identify the oracle and retain the original captured output for
review. Exit status and untouched file and stream hashes come from the frozen
case ledger. For the LZ4 encode cases, the runner also decodes the captured
output with the same built driver and checks its SHA-256 against the original
input.

## Audit thread creation

For `run.py --thread-audit`, extract the Noble strace package listed in
`site.example.json` into `thread-audit/` under the configured release cache.
Verify the package SHA-256 in the site file before extracting it with
`dpkg-deb -x`. The runner verifies the tracer executable SHA-256, checks that the
tracer detects a known thread creation, then traces `clone` and `clone3` for
each case. The normal output checks still run. Each case keeps its raw trace,
and `run.json` lists cases with successful `CLONE_THREAD` calls as well as
cases that attempted them.

## Flag report

```sh
python3 -B evaluation/libraries/flags_report.py \
  --output-root /path/to/library-evaluation-output \
  --distro-flags /path/to/DISTRO-FLAGS.md \
  --output /path/to/library-evaluation-output/FLAGS.md
```

The report joins recipe versions, Noble release-pocket package versions, the
compiler probes, Ubuntu packaging evidence, and actual project and harness flags.
Raw build manifests preserve the recipe snapshot used for each attempt. Ubuntu
package rules and build-log references are evidence for comparison. The baseline
policy is recorded at the top of the generated report.

## Add a library

Add one file under `recipes/`. Supply a source pin, a build system, literal
command arguments, the output paths and SONAMEs, the drivers, and the cases.
A command can specify its working directory and environment. Use placeholders
such as `{source}`, `{build}`, `{cc}`, `{target}`, `{install}`, and `{jobs}`.
An empty install phase is valid for targets collected directly from the build
tree. The source store name selects a site-configured directory. A release input
can name a file inside the verified archive or provide fixed bytes in the recipe.
The result oracle can compare streams, exit status, and generated file hashes.
`fixture_main.h` provides a standalone entry point for compatible upstream
fuzz targets over a fixed fixture.

```sh
python3 -B evaluation/libraries/test_harness.py
```
