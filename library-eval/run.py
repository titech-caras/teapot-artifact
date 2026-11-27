#!/usr/bin/env python3
"""Verify a built x64 cell against its pinned case oracles inside the SPEC image."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from support import (COMPILERS, PACKAGE, beneath, corpus_data, guard, read, recipes, sha,
                     source_root, tracked, verified, write)


def accepted_cases(site, spec, structure):
    old_root = Path(spec['origin'])
    for ledger in spec['authority']:
        root = source_root(site, ledger)
        ledger_path = verified(beneath(root, ledger['path']), ledger['sha256'])
        origin = ledger_path.parent
        manifest = read(ledger_path)
        side = {}
        if 'side_ledger' in spec:
            key, name = spec['side_ledger']
            side = {row['case']: {name: row['sha256']} for row in manifest.get(key, [])
                    if row['structure'] == structure}
        for row in manifest['cases']:
            if row['structure'] != structure:
                continue
            name = row.get('id', row.get('case'))
            program = Path(row.get('program', row.get('binary'))).name
            has_program = 'program' in row
            args = row['argv'][1:] if has_program else row['argv']
            inputs = {}
            for item in row.get('inputs', []):
                inputs[item['path']] = item['sha256']
            if row.get('input') is not None:
                inputs[row['input']] = row['input_sha256']
            stdin = row.get('stdin')
            if stdin is None and row.get('stdin_sha256'):
                if len(inputs) == 1 and row['stdin_sha256'] == next(iter(inputs.values())):
                    stdin = next(iter(inputs))
                elif row['stdin_sha256'] != hashlib.sha256(b'').hexdigest():
                    raise ValueError(f'unknown stdin for {name}')
            if stdin is not None:
                inputs[stdin] = row['stdin_sha256']
            mapping = {}
            for original, digest in inputs.items():
                relative = Path(original)
                if relative.is_absolute():
                    relative = relative.relative_to(old_root)
                mapping[original] = str(verified(beneath(origin, relative), digest))
            files = side.get(name, {})
            if 'side_file' in spec:
                file, field = spec['side_file']
                files[file] = row[field]
                old_output = str(Path(row['cwd']) / file)
                args = [file if a == old_output else a for a in args]
            yield dict(id=name, driver=program, argv=[mapping.get(a, a) for a in args],
                       stdin=mapping.get(stdin), inputs=inputs, substitutions=mapping,
                       variant=row.get('variant') if structure == 'component' and spec.get('library_variant') else None,
                       oracle=dict(exit=row['expected_exit'], stdout_sha256=row['stdout_sha256'],
                                   stderr_sha256=row['stderr_sha256'], files=files))


def inline_cases(cell, spec, corpus_items=(), corpus_oracles=None):
    for definition in [*spec['items'], *corpus_items]:
        case = dict(definition)
        inputs = {}
        substitutions = {}
        for name, digest in case.get('inputs', {}).items():
            path = verified(beneath(cell/'fixtures', name), digest)
            substitutions['@'+name] = str(path)
            inputs[str(path)] = digest
        case.update(argv=[substitutions.get(a, a) for a in case.get('argv', [])],
                    stdin=substitutions.get(case.get('stdin')), inputs=inputs)
        if 'oracle' not in definition:
            case['substitutions'] = {'/fixtures/'+name: substitutions['@'+name]
                                     for name in definition['inputs']}
            if corpus_oracles is None:
                case.update(observe=True, oracle=dict(files=dict.fromkeys(case['output_files'])))
            else:
                case['oracle'] = corpus_oracles[case['id']]
                if case['oracle']['files'].keys() != set(case['output_files']):
                    raise ValueError(f'wrong corpus output files for {case["id"]}')
        yield case


def corpus_oracle(manifest, items, observe):
    current = read(recipes()[manifest['library']])['cases']
    spec = manifest['recipe']['cases']
    if observe and not items:
        raise ValueError('no corpus in this build to observe')
    if observe or not items:
        return None, None
    if current['corpus'] != spec['corpus'] or current['expected_count'] != spec['expected_count']:
        raise ValueError('build and corpus expectations use different cases')
    pin = current['corpus_oracle']
    ledger = read(verified(beneath(PACKAGE, pin['path']), pin['sha256']))
    if (ledger['source_sha256'] != manifest['recipe']['source']['sha256']
            or ledger['corpus_sha256'] != spec['corpus']['sha256']
            or ledger['structure'] != manifest['structure']):
        raise ValueError('corpus expectation does not match the build')
    if ledger['cases'].keys() != {case['id'] for case in items}:
        raise ValueError('corpus expectation has different case IDs')
    return ledger['cases'], pin


def canonical_stream(data, mapping, normalization=None, driver=None):
    for original, replacement in sorted(mapping.items(), key=lambda pair: -len(pair[1])):
        if original != replacement and Path(original).is_absolute():
            data = data.replace(os.fsencode(replacement), os.fsencode(original))
    if normalization == 'openssl-corpus-time':
        data = re.sub(rb'(?m)^# corpus_time: [0-9]+\.[0-9]{6}\n\Z',
                      b'# corpus_time: <seconds>\n', data)
    elif normalization == 'libyaml-parser-argv0':
        prefix = b"[0] Parsing '" + os.fsencode(driver) + b"':"
        if data.startswith(prefix):
            data = b"[0] Parsing '<driver>':" + data[len(prefix):]
    elif normalization is not None:
        raise ValueError(f'unknown output normalization: {normalization}')
    return data


def check_bytes(stream, actual, oracle, mapping, normalization=None, driver=None):
    if stream + '_sha256' in oracle:
        data = canonical_stream(actual, mapping, normalization, driver)
        return hashlib.sha256(data).hexdigest() == oracle[stream+'_sha256']
    if stream + '_contains' in oracle:
        return oracle[stream+'_contains'].encode() in actual
    return oracle.get(stream, '').encode() == actual


def canonical_file(data, name, substitution):
    if substitution and name == substitution[0]:
        old, new = (os.fsencode(value) for value in substitution[1:])
        data = data.replace(b'[file '+old+b'/', b'[file '+new+b'/')
    return data


def apply_release_oracle(manifest, cases):
    current = read(recipes()[manifest['library']])
    pin = current['cases'].get('release_oracle')
    if not pin:
        return None
    scope = dict(source_sha256=manifest['recipe']['source']['sha256'],
                 isa=manifest['isa'], structure=manifest['structure'])
    if scope != pin['scope']:
        return None
    built_cases = manifest['recipe']['cases']
    if ({key: value for key, value in built_cases.items() if key != 'release_oracle'}
            != {key: value for key, value in current['cases'].items() if key != 'release_oracle'}):
        raise ValueError('build and release oracle use different frozen cases')
    ledger = read(verified(beneath(PACKAGE, pin['path']), pin['sha256']))
    if ledger['scope'] != scope:
        raise ValueError('release oracle scope does not match the build')
    by_id = {case['id']: case for case in cases}
    for name, update in ledger['cases'].items():
        case = by_id[name]
        oracle = case['oracle']
        for field, digest in update.get('sha256', {}).items():
            if field not in ('stdout', 'stderr') and field not in oracle['files']:
                raise ValueError(f'release oracle cannot replace {field} for {name}')
            if not re.fullmatch(r'[0-9a-f]{64}', digest):
                raise ValueError(f'invalid release oracle hash for {name}: {field}')
            if field in ('stdout', 'stderr'):
                oracle[field+'_sha256'] = digest
            else:
                oracle['files'][field] = digest
        normalizations = update.get('normalize', {})
        if not normalizations.keys() <= (update.get('sha256', {}).keys() & {'stdout', 'stderr'}):
            raise ValueError(f'normalization requires a matching stream hash for {name}')
        case['normalize'] = normalizations
        if 'roundtrip_input_sha256' in update:
            digest = update['roundtrip_input_sha256']
            if list(case['inputs'].values()) != [digest]:
                raise ValueError(f'round-trip input does not match frozen case {name}')
            case['roundtrip_input_sha256'] = digest
    return pin


def thread_calls(trace):
    """Collect clone calls carrying CLONE_THREAD, including resumed calls."""
    pending = {}
    calls = []
    for line in trace.read_text().splitlines():
        pid, _, call = line.partition(' ')
        call = call.lstrip()
        if call.startswith(('<... clone resumed>', '<... clone3 resumed>')):
            if pid not in pending:
                continue
            call = pending.pop(pid) + ' ' + call
        elif not re.match(r'clone3?\(', call) or 'CLONE_THREAD' not in call:
            continue
        if call.endswith('<unfinished ...>'):
            pending[pid] = call
            continue
        result = re.search(r'\s=\s(-?\d+)(?:\s|$)', call)
        calls.append(dict(pid=pid, call=call, created=bool(result and int(result[1]) > 0)))
    if pending:
        raise ValueError(f'incomplete thread calls in {trace}')
    return calls


def trace_command(tracer, trace):
    return [str(tracer), '-f', '-qq', '-e', 'trace=clone,clone3', '-o', str(trace), '--']


def start_thread_audit(site, out, summary):
    pin = site['thread_audit']
    tracer = verified(beneath(source_root(site, pin), pin['executable']), pin['executable_sha256'])
    version = subprocess.check_output([tracer, '-V'], text=True).splitlines()[0]
    control = out/'thread-control.strace'
    child = 'import threading; t=threading.Thread(target=lambda: None); t.start(); t.join()'
    subprocess.run([*trace_command(tracer, control), sys.executable, '-c', child],
                   check=True, timeout=15)
    calls = thread_calls(control)
    if not any(row['created'] for row in calls):
        raise ValueError('thread tracer missed the positive control')
    summary['thread_audit'] = dict(tool=dict(pin, version=version),
                                   control=dict(path=control.name, sha256=sha(control), calls=calls),
                                   cases_with_threads=[], cases_with_attempts=[])
    return tracer


def execute_case(cell, directory, case, file_substitution=None, tracer=None):
    directory.mkdir()
    lib = cell/'lib'
    if case.get('variant'):
        lib = beneath(lib, case['variant'])
    argv = [str(beneath(cell/'bin', case['driver'])), *case['argv']]
    env = dict(PATH=os.defpath, LC_ALL='C', TZ='UTC', LD_LIBRARY_PATH=str(lib),
               OPENSSL_CONF='/dev/null', HOME=str(directory), TMPDIR=str(directory))
    oracle = case['oracle']
    stdin = Path(case['stdin']).read_bytes() if case.get('stdin') else b''
    trace = directory/'clone.strace'
    command = [*trace_command(tracer, trace), *argv] if tracer else argv
    try:
        result = subprocess.run(command, cwd=directory, env=env, input=stdin, capture_output=True,
                                timeout=case.get('timeout', 90))
        stdout, stderr, code = result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired as timeout:
        stdout, stderr, code = timeout.stdout or b'', timeout.stderr or b'', None
    (directory/'stdout').write_bytes(stdout)
    (directory/'stderr').write_bytes(stderr)
    observe = case.get('observe')
    checks = dict(exit=(code is not None and code >= 0) if observe else code == oracle['exit'])
    if not observe:
        for stream, data in (('stdout', stdout), ('stderr', stderr)):
            checks[stream] = check_bytes(stream, data, oracle, case.get('substitutions', {}),
                                         case.get('normalize', {}).get(stream), argv[0])
    observed_files = {}
    for name, expected in oracle.get('files', {}).items():
        path = beneath(directory, name)
        observed_files[name] = sha(path) if path.is_file() else None
        actual = observed_files[name]
        if actual is not None and file_substitution and name == file_substitution[0]:
            data = canonical_file(path.read_bytes(), name, file_substitution)
            actual = hashlib.sha256(data).hexdigest()
        checks[name] = actual is not None if observe else actual == expected
    record = dict(id=case['id'], argv=argv, cwd=str(directory), stdin=case.get('stdin'),
                  inputs=case['inputs'], oracle=oracle, checks=checks, exit=code,
                  stdout_sha256=sha(directory/'stdout'), stderr_sha256=sha(directory/'stderr'),
                  files=observed_files, status='pass' if all(checks.values()) else 'failed')
    if 'roundtrip_input_sha256' in case:
        decoder = [argv[0], '-d', '-q', '-c', '-']
        decode_trace = directory/'roundtrip.strace'
        decode_command = [*trace_command(tracer, decode_trace), *decoder] if tracer else decoder
        decoded = subprocess.run(decode_command, cwd=directory, env=env, input=stdout,
                                 capture_output=True, timeout=case.get('timeout', 90))
        expected = case['roundtrip_input_sha256']
        actual = hashlib.sha256(decoded.stdout).hexdigest()
        checks['roundtrip'] = decoded.returncode == 0 and actual == expected
        record['roundtrip'] = dict(argv=decoder, exit=decoded.returncode,
                                   expected_input_sha256=expected, output_sha256=actual)
        if not checks['roundtrip']:
            record['status'] = 'failed'
    if tracer:
        calls = thread_calls(trace)
        record['thread_trace'] = dict(path=trace.name, sha256=sha(trace), calls=calls)
        if 'roundtrip' in record:
            record['roundtrip']['thread_trace'] = dict(
                path=decode_trace.name, sha256=sha(decode_trace), calls=thread_calls(decode_trace))
    return record


def run(site, cell, out, thread_audit=False, observe_corpus=False):
    out.mkdir()
    manifest_path = cell/'manifest.json'
    manifest = read(manifest_path)
    summary = dict(build_manifest_sha256=sha(manifest_path), status='failed', cases=[])
    try:
        summary['resources'] = guard(inside=True)
        if summary['resources']['machine'] != 'x86_64' or manifest['isa'] != 'x64' or manifest['status'] != 'pass':
            raise ValueError('native validation requires a successful x64 build on x86-64')
        tracer = start_thread_audit(site, out, summary) if thread_audit else None
        for name, item in manifest['outputs'].items():
            verified(beneath(cell, name), item['sha256'])
            if item['kind'] == 'symlink' and os.readlink(cell/name) != item['target']:
                raise ValueError(f'artifact symlink target changed: {name}')
        recipe = manifest['recipe']
        spec = recipe['cases']
        corpus_items = corpus_data(spec)['items']
        corpus_expectations, corpus_pin = corpus_oracle(manifest, corpus_items, observe_corpus)
        if corpus_pin:
            summary['corpus_oracle'] = corpus_pin
        summary['observe_corpus'] = observe_corpus
        cases = (list(accepted_cases(site, spec, manifest['structure'])) if spec['format'] == 'accepted'
                 else list(inline_cases(cell, spec, corpus_items, corpus_expectations)))
        if len(cases) != spec['expected_count'] or len({c['id'] for c in cases}) != len(cases):
            raise ValueError(f'case count/identity mismatch: expected {spec["expected_count"]}, found {len(cases)}')
        release_oracle = apply_release_oracle(manifest, cases)
        if release_oracle:
            summary['release_oracle'] = release_oracle
        selected = recipe.get('static_driver') if manifest['structure'] == 'static' else None
        file_substitution = None
        if spec.get('source_log_prefix') or 'side_file' in spec:
            trace = (cell/'compiler.jsonl').read_text().splitlines()
            source = next(Path(arg).parents[1] for line in trace for arg in json.loads(line)['project']
                          if arg.endswith('/htp/htp_request.c') and Path(arg).is_absolute())
            file_substitution = ('application.log', str(source), spec.get('source_log_prefix', spec['origin']+'/source'))
            summary['file_substitution'] = file_substitution
        for case in cases:
            if selected and case['driver'] != selected:
                continue
            guard(inside=True)
            case_out = out/f'{len(summary["cases"])+1:03d}'
            record = execute_case(cell, case_out, case, file_substitution, tracer)
            write(case_out/'receipt.json', record)
            summary['cases'].append(record)
            if tracer:
                calls = (record['thread_trace']['calls']
                         + record.get('roundtrip', {}).get('thread_trace', {}).get('calls', []))
                if calls:
                    audit = summary['thread_audit']
                    audit['cases_with_attempts'].append(record['id'])
                    if any(row['created'] for row in calls):
                        audit['cases_with_threads'].append(record['id'])
        summary['counts'] = dict(Counter(row['status'] for row in summary['cases']))
        if (summary['cases'] and not summary['counts'].get('failed')
                and not summary.get('thread_audit', {}).get('cases_with_threads')):
            summary['status'] = 'pass'
    except (OSError, KeyError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f'native run failed: {error}', flush=True)
        summary['failure'] = str(error)
    finally:
        write(out/'run.json', summary)
    return int(summary['status'] != 'pass')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--library', choices=recipes(), required=True)
    parser.add_argument('--isa', default='x64', choices=['x64'])
    parser.add_argument('--compiler', choices=COMPILERS, required=True)
    parser.add_argument('--structure', choices=('component', 'static'))
    parser.add_argument('--attempt', default='initial')
    parser.add_argument('--run-attempt', default='initial')
    parser.add_argument('--observe-corpus', action='store_true',
                        help='capture corpus output before establishing expectations')
    parser.add_argument('--thread-audit', action='store_true',
                        help='trace clone and clone3 with the site-pinned strace')
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value) for value in (args.attempt, args.run_attempt)):
        parser.error('attempts must be single directory names')
    site_path = args.site.resolve()
    site = read(site_path)
    if args.structure is None:
        args.structure, = read(recipes()[args.library])['structures']
    root = Path(site['output_root'])/'builds'/args.library/args.isa/args.compiler/args.structure/args.attempt
    cell = root/'cell'
    out = root/'runs'/args.run_attempt
    if args.inside:
        return run(site, cell, out/'cases', args.thread_audit, args.observe_corpus)
    if read(cell/'manifest.json')['status'] != 'pass':
        parser.error(f'build did not pass: {cell}')
    return tracked(site, site_path, 'library_run',
                   f'libraries-run-{args.library}-{args.compiler}-{args.structure}-{args.attempt}-{args.run_attempt}',
                   'run.py', ['--library', args.library, '--compiler', args.compiler,
                              '--structure', args.structure, '--attempt', args.attempt,
                              '--run-attempt', args.run_attempt,
                              *(['--thread-audit'] if args.thread_audit else []),
                              *(['--observe-corpus'] if args.observe_corpus else [])],
                   out/'execution', readonly=[cell])


if __name__ == '__main__':
    raise SystemExit(main())
