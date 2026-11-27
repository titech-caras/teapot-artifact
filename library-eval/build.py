#!/usr/bin/env python3
"""Build one source-pinned library cell in the configured SPEC image."""
import argparse
import base64
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

from support import (COMPILERS, ISAS, PACKAGE, beneath, capture, corpus_data, digest_text,
                     elf, guard, read, recipes, sha, source_root, tracked, verified, write)
from provenance import capture as probe
from rewriter_inputs import stage as stage_rewriter_inputs
from components import dependency_cells, export_sdk, install_dependencies, stage_dependencies

PHASES = ('configure', 'build', 'install', 'driver')
CLEAN_ENV = ('CFLAGS', 'CXXFLAGS', 'CPPFLAGS', 'LDFLAGS', 'LIBS', 'ASFLAGS',
             'CMAKE_BUILD_TYPE', 'MAKEFLAGS', 'LD_PRELOAD', 'LD_LIBRARY_PATH')
MACHINES = {'x64': 'Advanced Micro Devices X86-64', 'aarch64': 'AArch64', 'riscv64': 'RISC-V'}


def stage_source(site, pin, destination):
    root = source_root(site, pin)
    destination.mkdir(parents=True, exist_ok=True)
    if 'archive' in pin:
        archive = verified(beneath(root, pin['archive']), pin['sha256'])
        with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
            import tarfile
            with tarfile.open(archive) as tar:
                tar.extractall(staging, filter='data')
            src = Path(staging)
            for _ in range(pin.get('strip', 0)):
                children = list(src.iterdir())
                if len(children) != 1 or not children[0].is_dir():
                    raise ValueError(f'archive has no single root: {archive}')
                src = children[0]
            shutil.copytree(src, destination, dirs_exist_ok=True)
        return

    manifest = read(verified(beneath(root, pin['inventory_from']), pin['inventory_manifest_sha256']))
    inventory = manifest
    for key in pin['inventory_key']:
        inventory = inventory[key]
    if digest_text(inventory) != pin['sha256']:
        raise ValueError(f'source inventory hash mismatch: {pin["inventory_from"]}')
    for name, digest in inventory.items():
        path = verified(beneath(root / pin['tree'], name), digest)
        output = beneath(destination, name)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, output)


def toolchain(site, isa, compiler):
    tools = site['toolchains'][isa]
    cc = shlex.split(tools[compiler]['cc'])
    cxx = shlex.split(tools[compiler]['cxx'])
    flags = []
    if compiler == 'clang':
        flags = ['--target='+tools['target'], '--sysroot='+tools['sysroot'],
                 '--gcc-toolchain='+tools['gcc_toolchain']]
    elif tools['sysroot'] != '/':
        flags = ['--sysroot='+tools['sysroot']]
    isa_flags = []
    if isa == 'riscv64' and site.get('library_policy', {}).get('rv64gc_lp64d', True):
        isa_flags = ['-march=rv64gc', '-mabi=lp64d']
    return tools, cc, cxx, flags, isa_flags


def provenance(site, isa, compiler):
    tools, cc, cxx, target, isa_flags = toolchain(site, isa, compiler)
    source = '#include <features.h>\nint main(void) { return 0; }\n'
    commands = {}
    for language, compiler_argv in (('c', cc), ('c++', cxx)):
        base = [*compiler_argv, *target]
        commands[language] = dict(version=probe([*compiler_argv, '--version']),
            defaults=probe([*base, '-###', '-x', language, '-'], source),
            optimized_defaults=probe([*base, '-O2', '-###', '-x', language, '-'], source),
            non_pie_link=probe([*base, *isa_flags, '-O2', '-###', '-no-pie', '-x', language, '-'], source),
            macros=probe([*base, '-O2', '-dM', '-E', '-x', language, '-'], source))
    commands['sysroot'] = probe([*cc, *target, '-print-sysroot'])
    commands['search_dirs'] = probe([*cc, *target, '-print-search-dirs'])
    if compiler == 'gcc':
        commands['gcc_target'] = probe([*cc, *target, '-Q', '--help=target'])
        commands['gcc_common'] = probe([*cc, *target, '-O2', '-Q', '--help=common'])
    sysroot_files = {}
    for name in ('crt1.o', 'Scrt1.o', 'libc.so', 'libgcc_s.so'):
        path = Path(capture([*cc, *target, '-print-file-name='+name]).strip())
        if path.is_absolute() and path.is_file():
            sysroot_files[str(path)] = sha(path)
    compiler_files = {}
    for argv in (cc, cxx):
        path = Path(shutil.which(argv[0]) or argv[0]).resolve(strict=True)
        compiler_files[str(path)] = sha(path)
    return dict(image=site['image'], image_tag=site.get('image_tag'), configured=tools,
                runtime_sysroots=site.get('sysroots', {}), executable_sha256=compiler_files,
                sysroot_file_sha256=sysroot_files,
                target_flags=target, isa_flags=isa_flags, commands=commands,
                operating_system=Path('/etc/os-release').read_text())


def ubuntu_flags():
    return {arch: probe(['env', 'DEB_HOST_ARCH='+arch, 'dpkg-buildflags', '--status'])
            for arch, _ in ISAS.values()}


def expand(words, variables):
    return [word.format_map(variables) for word in words]


def execute_steps(spec, phase, variables, env):
    for step in spec.get(phase, []):
        guard(inside=True)
        cwd = step.get('cwd', '{work}').format_map(variables)
        argv = expand(step['argv'], variables)
        addition = {k: v.format_map(variables) for k, v in step.get('env', {}).items()}
        if phase == 'configure' and variables['isa'] == 'x64' and 'CMAKE_PREFIX_PATH' in env:
            addition['LD_LIBRARY_PATH'] = variables['components']+'/lib'
        print(f'[{phase}] cd {shlex.quote(cwd)} && {shlex.join(argv)}', flush=True)
        subprocess.run(argv, cwd=cwd, env=dict(env, LIBRARY_PHASE=step.get('phase', phase)) | addition, check=True)


def driver_link(driver, structure, variables, env):
    if isinstance(driver.get('link'), dict):
        link = driver['link'][structure]
        execute_steps({'driver': [link]}, 'driver', variables, env)


def stage_artifact(pattern, destination, variables):
    import glob
    files = [Path(p) for p in glob.glob(pattern.format_map(variables)) if Path(p).is_file()]
    real = sorted(set(p.resolve() for p in files))
    if len(real) != 1:
        raise ValueError(f'expected one artifact for {pattern}: {real}')
    output = destination / real[0].name
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(real[0], output)
    return output


def outputs(recipe, structure, isa, variables, cell):
    rows = {}
    selected = recipe['libraries'][structure]
    for item in selected:
        root = cell / item.get('directory', 'lib')
        output = stage_artifact(item['path'], root, variables)
        if structure == 'static':
            rows[str(output.relative_to(cell))] = dict(kind='archive', sha256=sha(output))
            continue
        meta = elf(output)
        if meta['type'] != 'ET_DYN' or meta['soname'] != item['soname']:
            raise ValueError(f'expected shared library with SONAME {item["soname"]}: {output}: {meta}')
        rows[str(output.relative_to(cell))] = dict(kind='library', sha256=sha(output), **meta)
        for alias in {item['soname'], *item.get('aliases', [])} - {output.name}:
            (root / alias).symlink_to(output.name)
            rows[str((root/alias).relative_to(cell))] = dict(kind='symlink', target=output.name, sha256=sha(output))
    for name, driver in recipe['drivers'].items():
        if structure not in driver['paths']:
            continue
        source = stage_artifact(driver['paths'][structure], cell / 'bin', variables)
        output = source.rename(source.with_name(name)) if source.name != name else source
        meta = elf(output)
        if structure == 'component':
            if meta['type'] != 'ET_EXEC':
                raise ValueError(f'component driver must be ET_EXEC: {output}')
            if not set(meta['needed']).intersection(d['soname'] for d in selected if not d.get('dependency')):
                raise ValueError(f'component driver has no selected DSO in NEEDED: {output}')
        else:
            component_sonames = {item['soname'] for item in recipe['libraries'].get('component', [])
                                 if not item.get('dependency')}
            unexpected = component_sonames.intersection(meta['needed'])
            if unexpected:
                raise ValueError(f'static driver needs a project DSO: {output}: {sorted(unexpected)}')
        rows[str(output.relative_to(cell))] = dict(kind='driver', sha256=sha(output), **meta)
    for path, row in rows.items():
        if row['kind'] not in ('library', 'driver'):
            continue
        if row['machine'] != MACHINES[isa] or (isa == 'riscv64' and 'double-float ABI' not in row['abi_flags']):
            raise ValueError(f'wrong machine or ABI: {path}: {row}')
        if any(re.match(r'lib(?:asan|ubsan|tsan|msan|lsan|hwasan)', soname) for soname in row['needed']):
            raise ValueError(f'sanitizer runtime in NEEDED: {path}')
    return rows


def flag_summary(trace):
    def flags(args):
        return tuple(a for a in args if a.startswith('-'))
    combinations = Counter(
        (row['phase'], row['compile'], row['link'], flags(row['target']),
         flags(row['project']), flags(row['added']))
        for row in trace if row['phase'] in ('build', 'install', 'driver') and (row['compile'] or row['link']))
    return [dict(phase=phase, compile=compile_, link=link, target=target,
                 project=project, added=added, count=count)
            for (phase, compile_, link, target, project, added), count in combinations.items()]


@contextmanager
def scratch_directory(previous_cell):
    """Recreate an earlier container path to preserve absolute paths in DWARF."""
    if previous_cell is None:
        with tempfile.TemporaryDirectory(prefix='library-build-') as directory:
            yield Path(directory)
        return

    previous = read(previous_cell/'manifest.json')
    if previous['status'] != 'pass':
        raise ValueError('the earlier build must have passed')
    directory = previous.get('work_directory')
    if directory is None:
        trace = verified(previous_cell/'compiler.jsonl', previous['compiler_trace_sha256'])
        roots = set()
        for line in trace.read_text().splitlines():
            match = re.match(r'^(/tmp/library-build-[A-Za-z0-9_-]+)(?:/|$)', json.loads(line)['cwd'])
            if match:
                roots.add(match[1])
        if len(roots) != 1:
            raise ValueError(f'expected one scratch directory in {trace}')
        directory = roots.pop()
    if not re.fullmatch(r'/tmp/library-build-[A-Za-z0-9_-]+', directory):
        raise ValueError(f'invalid earlier container path: {directory}')
    work = Path(directory)
    work.mkdir(mode=0o700)
    try:
        yield work
    finally:
        shutil.rmtree(work)


def build(site, recipe_path, isa, compiler, structure, cell, previous_cell=None, component_cells=None):
    recipe = read(recipe_path)
    spec = recipe['build']
    policy = site.get('library_policy', {})
    cell.mkdir()
    manifest = dict(schema=1, library=recipe_path.stem, isa=isa, compiler=compiler,
                    structure=structure, recipe_sha256=sha(recipe_path), recipe=recipe,
                    status='failed')
    try:
        manifest['resources'] = guard(inside=True)
        write(cell / 'recipe.json', recipe)
        manifest['toolchain'] = provenance(site, isa, compiler)
        manifest['ubuntu'] = ubuntu_flags()
        tools, cc, cxx, tool_flags, isa_flags = toolchain(site, isa, compiler)
        with scratch_directory(previous_cell) as work:
            manifest['work_directory'] = str(work)
            if previous_cell is not None:
                manifest['previous_build_manifest_sha256'] = sha(previous_cell/'manifest.json')
            source = work / 'source'
            trace_path = work / 'compiler.jsonl'
            try:
                stage_source(site, recipe['source'], source)
                prefix_dir = work/'components'
                available_components = stage_dependencies(component_cells or {}, prefix_dir, isa, compiler)
                manifest['component_inputs'] = {
                    name: dict(path=str(path/'manifest.json'), sha256=sha(path/'manifest.json'))
                    for name, path in (component_cells or {}).items()}
                for name, pin in recipe.get('dependencies', {}).items():
                    if 'debs' in pin:
                        for package in pin['debs'][ISAS[isa][0]]:
                            artifact = verified(beneath(source_root(site, pin), package['archive']), package['sha256'])
                            subprocess.run(['dpkg-deb', '-x', str(artifact), str(work/name)], check=True)
                    else:
                        stage_source(site, pin, work / name)
                for name, pin in recipe.get("source_overlays", {}).items():
                    stage_source(site, pin, beneath(work, name))
                for name, item in recipe.get("source_files", {}).items():
                    original = verified(beneath(source_root(site, item), item["path"]), item["sha256"])
                    shutil.copy2(original, beneath(work, name))
                for name, text in recipe.get('generated', {}).items():
                    path = beneath(work, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                tool_bin = work / 'tools'
                tool_bin.mkdir()
                for name in ('cc', 'cxx'):
                    (tool_bin / name).symlink_to(PACKAGE / 'compiler.py')
                for name in ('build', 'install', 'bin'):
                    (work/name).mkdir()
                prefix = '' if isa == 'x64' else tools['target']+'-'
                variables = dict(work=str(work), source=str(source), build=str(work/'build'),
                                 install=str(work/'install'), bin=str(work/'bin'), package=str(PACKAGE),
                                 cc=str(tool_bin/'cc'), cxx=str(tool_bin/'cxx'), isa=isa,
                                 machine=ISAS[isa][1], target=tools['target'], prefix=prefix,
                                 shared='ON' if structure == 'component' else 'OFF',
                                 static='ON' if structure == 'static' else 'OFF',
                                 shared_switch='--enable-shared' if structure == 'component' else '--disable-shared',
                                 static_switch='--enable-static' if structure == 'static' else '--disable-static',
                                 jobs=str(len(os.sched_getaffinity(0))), structure=structure,
                                 openssl_target=spec.get('targets', {}).get(isa, ''),
                                 components=str(prefix_dir),
                                 find_root=tools['libraries'][0].removesuffix('/lib') if prefix else '/')
                if component_cells:
                    variables['find_root'] = f'{prefix_dir};'+variables['find_root']
                variables.update(spec.get("variables", {}).get(structure, {}))
                variables.update(spec.get("isa_variables", {}).get(isa, {}))
                config = dict(cc=cc, cxx=cxx, target_flags=[*tool_flags, *isa_flags], trace=str(trace_path),
                              component_prefix=str(prefix_dir) if component_cells else None,
                              debug=policy.get('debug', True), optimize_if_unset=spec.get('optimize_if_unset', False),
                              non_pie_drivers=([driver.get('link_output', name) for name,driver in recipe['drivers'].items()
                                                if structure in driver['paths']] if structure == 'component' else []))
                env = {k: v for k, v in os.environ.items() if k not in CLEAN_ENV and not k.startswith('DEB_')}
                env.update(CC=variables['cc'], CXX=variables['cxx'], AR=prefix+'ar', NM=prefix+'nm',
                           RANLIB=prefix+'ranlib', LC_ALL='C', TZ='UTC', PYTHONDONTWRITEBYTECODE='1',
                           LIBRARY_COMPILER_CONFIG=json.dumps(config))
                env.update({k: v.format_map(variables) for k, v in spec.get('environment', {}).items()})
                if prefix:
                    env.update(PKG_CONFIG_LIBDIR=f'/usr/lib/{tools["target"]}/pkgconfig:/usr/{tools["target"]}/lib/pkgconfig',
                               PKG_CONFIG_PATH='')
                env.update(PKG_CONFIG_LIBDIR=str(prefix_dir/'lib/pkgconfig'), PKG_CONFIG_PATH='')
                if component_cells:
                    env.update(CMAKE_PREFIX_PATH=str(prefix_dir),
                               CPPFLAGS=f'-I{prefix_dir}/include',
                               LDFLAGS=f'-L{prefix_dir}/lib -Wl,-rpath-link,{prefix_dir}/lib')
                for phase in PHASES:
                    execute_steps(spec, phase, variables, env)
                    execute_steps(spec.get(structure, {}), phase, variables, env)
                for driver in recipe['drivers'].values():
                    if structure in driver['paths']:
                        driver_link(driver, structure, variables, env)
                artifacts = outputs(recipe, structure, isa, variables, cell)
                for row in artifacts.values():
                    if row['kind'] == 'library':
                        row['owner'] = recipe_path.stem
                manifest['components'] = install_dependencies(prefix_dir, cell, artifacts, available_components)
                export_sdk(recipe, variables, cell, artifacts)
                fixtures = dict(recipe.get('fixtures', {}))
                fixtures.update(corpus_data(recipe['cases'])['fixtures'])
                for name, fixture in fixtures.items():
                    path = beneath(cell/'fixtures', name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if 'base64' in fixture:
                        path.write_bytes(base64.b64decode(fixture['base64'], validate=True))
                    else:
                        origin = source
                        if 'dependency' in fixture:
                            dependency = fixture['dependency']
                            if dependency not in recipe.get('dependencies', {}):
                                raise ValueError(f'unknown fixture dependency: {dependency}')
                            origin = beneath(work, dependency)
                        shutil.copy2(beneath(origin, fixture['source']), path)
                    verified(path, fixture['sha256'])
                    artifacts[str(path.relative_to(cell))] = dict(kind='fixture', sha256=fixture['sha256'])
                manifest['outputs'] = artifacts
                for input_file in ('CMakeCache.txt', 'config.log', 'configdata.pm'):
                    path = work / 'build' / input_file
                    if path.exists():
                        shutil.copy2(path, cell / input_file)
                stage_rewriter_inputs(site, cell, manifest)
                manifest['status'] = 'pass'
            finally:
                if trace_path.exists():
                    shutil.copy2(trace_path, cell / 'compiler.jsonl')
                    trace = [json.loads(line) for line in trace_path.read_text().splitlines()]
                    manifest['flags'] = flag_summary(trace)
                    manifest['compiler_trace_sha256'] = sha(cell/'compiler.jsonl')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        manifest['status'] = 'failed'
        manifest['failure'] = str(error)
        print(f'build failed: {error}', flush=True)
    finally:
        write(cell / 'manifest.json', manifest)
    return int(manifest['status'] != 'pass')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--library', choices=recipes(), required=True)
    parser.add_argument('--isa', choices=ISAS, required=True)
    parser.add_argument('--compiler', choices=COMPILERS, required=True)
    parser.add_argument('--structure', choices=('component', 'static'))
    parser.add_argument('--attempt', default='initial')
    parser.add_argument('--reuse-build-path-from', metavar='ATTEMPT',
                        help='recreate an earlier cell’s scratch path inside the container')
    parser.add_argument('--component-attempt', action='append', default=[], metavar='LIBRARY=ATTEMPT')
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    attempts = [args.attempt] if args.reuse_build_path_from is None else [args.attempt, args.reuse_build_path_from]
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value) for value in attempts):
        parser.error('attempts must be single directory names')
    if args.attempt == args.reuse_build_path_from:
        parser.error('the earlier build and new build need different attempt names')
    site_path = args.site.resolve()
    site = read(site_path)
    recipe = recipes()[args.library]
    selections = read(recipe)['structures']
    if args.structure is None:
        args.structure, = selections
    if args.structure not in selections:
        parser.error(f'{args.structure} is unavailable for {args.library}')
    root = Path(site['output_root'])/'builds'/args.library/args.isa/args.compiler/args.structure/args.attempt
    previous_cell = root.parent/args.reuse_build_path_from/'cell' if args.reuse_build_path_from else None
    overrides = {}
    for item in args.component_attempt:
        name, sep, attempt = item.partition('=')
        if (not sep or name not in read(recipe).get('component_dependencies', [])
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', attempt)):
            parser.error(f'invalid dependency override: {item}')
        overrides[name] = attempt
    imports = dependency_cells(site, read(recipe), args.isa, args.compiler, args.attempt, overrides)
    if args.inside:
        return build(site, recipe, args.isa, args.compiler, args.structure, root/'cell',
                     previous_cell, imports)
    job = '-'.join(('libraries-build', args.library, args.isa, args.compiler, args.structure, args.attempt))
    reuse = ['--reuse-build-path-from', args.reuse_build_path_from] if previous_cell else []
    return tracked(site, site_path, 'library_build', job, 'build.py',
                   ['--library', args.library, '--isa', args.isa, '--compiler', args.compiler,
                    '--structure', args.structure, '--attempt', args.attempt, *reuse,
                    *(arg for value in args.component_attempt for arg in ('--component-attempt', value))],
                   root/'execution', readonly=[*imports.values(), *([previous_cell] if previous_cell else [])])


if __name__ == '__main__':
    raise SystemExit(main())
