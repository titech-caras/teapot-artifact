"""Stage source-built dependencies and record the selected ELF closure."""
from pathlib import Path
import re
import shutil

from support import beneath, read, recipes, sha, verified


def is_external(soname):
    return bool(re.fullmatch(
        r'lib(?:c|m|pthread|dl|rt|gcc_s|stdc\+\+)\.so\.[0-9]+|ld(?:-linux[^/]*|64)?\.so\.[0-9]+',
        soname))


def export_sdk(recipe, variables, cell, outputs):
    exports = recipe.get('exports', {})
    for item in exports.get('headers', []):
        directory = Path(item['directory'].format_map(variables))
        for file in sorted(directory.glob(item['pattern'])):
            if not file.is_file():
                continue
            relative = Path('sdk/include')/item.get('into', '')/file.relative_to(directory)
            target = beneath(cell, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
            outputs[str(relative)] = dict(kind='sdk', sha256=sha(target))
    for key, flags in exports.get('pkgconfig', {}).items():
        relative = Path('sdk/lib/pkgconfig')/f'{key}.pc'
        target = beneath(cell, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            'prefix=${pcfiledir}/../..\nlibdir=${prefix}/lib\nincludedir=${prefix}/include\n\n'
            f'Name: {key}\nDescription: Source-built {key}\nVersion: {recipe["source"]["version"]}\n'
            f'Libs: -L${{libdir}} {flags["libs"]}\nCflags: -I${{includedir}}{flags.get("cflags", "")}\n')
        outputs[str(relative)] = dict(kind='sdk', sha256=sha(target))


def dependency_cells(site, recipe, isa, compiler, attempt, overrides):
    root = Path(site['output_root'])/'builds'
    return {name: root/name/isa/compiler/'component'/overrides.get(name, attempt)/'cell'
            for name in recipe.get('component_dependencies', [])}


def stage_dependencies(cells, prefix, isa, compiler):
    artifacts = {}
    for name, cell in cells.items():
        manifest = read(cell/'manifest.json')
        recipe = read(recipes()[name])
        if (manifest['status'], manifest['library'], manifest['isa'], manifest['compiler'],
                manifest['structure'], manifest['recipe']['source']['sha256']) != (
                'pass', name, isa, compiler, 'component', recipe['source']['sha256']):
            raise ValueError(f'dependency cell does not match {name}/{isa}/{compiler}')
        for input_name, row in manifest['outputs'].items():
            if row['kind'] == 'sdk':
                relative = Path(input_name).relative_to('sdk')
            elif row['kind'] in ('library', 'symlink'):
                relative = Path(input_name)
                artifacts[str(relative)] = dict(row, owner=row.get('owner', name))
            else:
                continue
            target = beneath(prefix, relative)
            original = verified(beneath(cell, input_name), row['sha256'])
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                verified(target, row['sha256'])
            elif row['kind'] == 'symlink':
                target.symlink_to(row['target'])
            else:
                shutil.copy2(original, target)
    return artifacts


def install_dependencies(prefix, cell, outputs, deps):
    """Select only dependency DSOs reachable from the evaluated binaries."""
    by_soname = {row['soname']: name for name, row in {**outputs, **deps}.items()
                 if row['kind'] == 'library'}
    closure = {}
    pending = [(path, row) for path, row in outputs.items() if row['kind'] in ('driver', 'library')]
    for parent, row in pending:
        for soname in row.get('needed', []):
            if is_external(soname):
                continue
            path = by_soname.get(soname)
            if path is None:
                raise ValueError(f'{parent} needs an undeclared source component: {soname}')
            if path in deps and path not in outputs:
                library = deps[path]
                target = beneath(cell, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(verified(beneath(prefix, path), library['sha256']), target)
                outputs[path] = library
                for alias, info in deps.items():
                    if (info['kind'] == 'symlink' and Path(alias).parent == Path(path).parent
                            and info['target'] == Path(path).name):
                        beneath(cell, alias).symlink_to(info['target'])
                        outputs[alias] = info
                pending.append((path, library))
            if path not in closure:
                library = outputs[path]
                closure[path] = dict(soname=soname, sha256=library['sha256'],
                                     owner=library.get('owner'), needed_by=[])
            closure[path]['needed_by'].append(parent)
    for path, row in outputs.items():
        if row['kind'] == 'library' and path not in closure:
            closure[path] = dict(soname=row['soname'], sha256=row['sha256'],
                                 owner=row.get('owner'), needed_by=[])
    return closure
