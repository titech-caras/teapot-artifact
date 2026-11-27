"""Shared SPEC configuration, case files, and tracked container entry points."""
import json
import os
from pathlib import Path
import platform
import re
import sys

PACKAGE = Path(__file__).resolve().parent
sys.path.insert(0, str(PACKAGE.parent / 'spec'))
from common import claim, container, logged, read, sha, write

ISAS = {'x64': ('amd64', 'x86_64'), 'aarch64': ('arm64', 'aarch64'),
        'riscv64': ('riscv64', 'riscv64')}
COMPILERS = ('gcc', 'clang')
EXCLUDED_CPUS = set(range(8)) | set(range(96, 104))


def recipes():
    return {p.stem: p for p in sorted((PACKAGE / 'recipes').glob('*.json'))}


def verified(path, digest):
    if sha(path) != digest:
        raise ValueError(f'SHA-256 mismatch: {path}')
    return Path(path)


def beneath(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f'path escapes {root}: {relative}')
    return path


def corpus_data(spec):
    pin = spec.get('corpus')
    if not pin:
        return dict(fixtures={}, items=[])
    return read(verified(beneath(PACKAGE, pin['path']), pin['sha256']))


def source_root(site, spec):
    return Path(site['library_sources'][spec['store']])


def guard(peak_gib=0, inside=False):
    mem = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        name, value = line.split(':', 1)
        if name in ('MemTotal', 'MemAvailable'):
            mem[name] = int(value.split()[0]) * 1024
    if mem['MemAvailable'] - peak_gib * 1024**3 < mem['MemTotal'] * .15:
        raise RuntimeError('Furina RAM headroom is below 15% after the requested reservation')
    cpus = sorted(os.sched_getaffinity(0))
    if inside and (set(cpus) & EXCLUDED_CPUS):
        raise RuntimeError(f'container CPU affinity includes protected CPUs: {cpus}')
    return dict(machine=platform.machine(), cpus=cpus, **mem)


def tracked(site, site_path, family, job, script, args, directory, readonly=()):
    if not site.get('pool_command') or not site.get('cgroup_tracking'):
        raise ValueError('library jobs require tracked pool claims')
    os.sched_setaffinity(0, os.sched_getaffinity(0) - EXCLUDED_CPUS)
    resource = site['resources'][family]
    if family == 'library_run' and not resource.get('whole_cores'):
        raise ValueError('native runs require whole-core claims')
    guard(resource['peak_gib'])
    profile = dict(site, suites={}, writable_overlays=[], readonly_mounts=[
        *site.get('readonly_mounts', []), *site['library_sources'].values(), str(site_path), *map(str, readonly)])
    cap = max(1, round(resource['peak_gib'] * 1024))
    profile['container_args'] = [a for a in site['container_args']
                                 if not a.startswith(('--memory=', '--memory-swap='))]
    profile['container_args'] += [f'--memory={cap}m', f'--memory-swap={cap}m',
                                  '--cap-drop=ALL', '--security-opt=no-new-privileges']
    argv = container(profile, ['python3', '-B', str(PACKAGE / script),
                               '--inside', '--site', str(site_path), *map(str, args)])
    command = claim(profile, family, job, argv)
    helper = site.get('library_claim_helper')
    if helper:
        command[1:2] = ['-B', helper]
    return logged(command, directory)


def capture(argv, **kwargs):
    import subprocess
    return subprocess.check_output(argv, text=True, stderr=subprocess.STDOUT, **kwargs)


def elf(path):
    raw = capture(['readelf', '-W', '-h', '-l', '-d', '-n', '-S', str(path)])
    match = lambda pattern: re.findall(pattern, raw, re.MULTILINE)
    return dict(type='ET_' + match(r'^\s*Type:\s+(\w+)')[0],
                machine=match(r'^\s*Machine:\s+(.+)$')[0],
                abi_flags=match(r'^\s*Flags:\s+(.+)$')[0],
                needed=match(r'\(NEEDED\).*?\[([^]]+)\]'),
                soname=next(iter(match(r'\(SONAME\).*?\[([^]]+)\]')), None),
                build_id=next(iter(match(r'Build ID: (\w+)')), None),
                dwarf=bool(match(r'\s\.(?:z?debug_info)(?:\s|$)')),
                interpreter=next(iter(match(r'Requesting program interpreter: ([^]]+)')), None),
                runpath=match(r'\((?:RUNPATH|RPATH)\).*?\[([^]]+)\]'))


def digest_text(value):
    import hashlib
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
