"""Small checks for recipe contracts, report flags and exact fixture oracles."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from build import expand, flag_summary
from flags_report import distro_sections
from run import canonical_stream, check_bytes, thread_calls
from support import beneath, corpus_data, read, recipes


class LibraryHarnessTests(unittest.TestCase):
    def test_recipe_contracts(self):
        for name, path in recipes().items():
            with self.subTest(name=name):
                recipe = read(path)
                self.assertEqual(recipe['name'], name)
                self.assertEqual(len(recipe['structures']), 1)
                self.assertIn(recipe['structures'][0], ('component', 'static'))
                self.assertRegex(recipe['source']['sha256'], r'^[0-9a-f]{64}$')
                self.assertTrue(recipe['source']['version'])
                self.assertTrue(recipe['source']['tag'])
                for field in ('release_date', 'release_checked_on'):
                    self.assertRegex(recipe['source'][field], r'^\d{4}-\d{2}-\d{2}$')
                self.assertTrue(recipe['drivers'])
                self.assertTrue(recipe['libraries']['component'])
                cases = recipe['cases']
                if cases['format'] == 'inline':
                    corpus = corpus_data(cases)
                    items = [*cases['items'], *corpus['items']]
                    self.assertEqual(cases['expected_count'], len(items))
                    fixtures = recipe.get('fixtures', {}) | corpus['fixtures']
                    for case in items:
                        self.assertIn(case['driver'], recipe['drivers'])
                        for fixture, digest in case['inputs'].items():
                            self.assertEqual(digest, fixtures[fixture]['sha256'])

    def test_flags_keep_their_origins(self):
        trace = [dict(phase='build', compile=True, link=False, target=['-mabi=lp64d'],
                      project=['-O3', '-fPIC', 'foo.c'], added=['-g'])]
        self.assertEqual(flag_summary(trace)[0], dict(phase='build', compile=True, link=False,
                         target=('-mabi=lp64d',), project=('-O3', '-fPIC'), added=('-g',), count=1))
        self.assertEqual(expand(['-I{source}', 'one arg'], {'source': '/tmp/work'}), ['-I/tmp/work', 'one arg'])

    def test_only_an_exact_path_is_substituted(self):
        expected = dict(stdout_sha256=hashlib.sha256(b'loaded /frozen/case\n').hexdigest())
        self.assertTrue(check_bytes('stdout', b'loaded /relocated/case\n', expected,
                                    {'/frozen/case': '/relocated/case'}))
        self.assertFalse(check_bytes('stdout', b'failed /relocated/case\n', expected,
                                     {'/frozen/case': '/relocated/case'}))
        self.assertFalse(check_bytes('stdout', b'more data', {'stdout': ''}, {}))

    def test_release_output_normalization_preserves_diagnostics(self):
        timing = 'openssl-corpus-time'
        diagnostic = b'# CORPUS_FILE file_idx=0 size=3 path=/fixture\n'
        self.assertEqual(canonical_stream(diagnostic+b'# corpus_time: 0.012345\n', {}, timing),
                         diagnostic+b'# corpus_time: <seconds>\n')
        malformed = b'# corpus_time: missing\n'
        self.assertEqual(canonical_stream(diagnostic+malformed, {}, timing), diagnostic+malformed)
        extra_line = diagnostic+b'# corpus_time: 0.012345\nextra\n'
        self.assertEqual(canonical_stream(extra_line, {}, timing), extra_line)

        mode = 'libyaml-parser-argv0'
        diagnostic = b"[0] Parsing '/build/run-parser': FAILURE (0 events)\n"
        fixture_output = b"[1] Parsing '/input.yaml': SUCCESS (2 events)\n"
        self.assertEqual(canonical_stream(diagnostic+fixture_output, {}, mode, '/build/run-parser'),
                         b"[0] Parsing '<driver>': FAILURE (0 events)\n"+fixture_output)
        self.assertEqual(canonical_stream(diagnostic+fixture_output, {}, mode, '/other/run-parser'),
                         diagnostic+fixture_output)

    def test_distro_log_annotation(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'DISTRO-FLAGS.md'
            path.write_text('## 2. Library settings\n\n### 2.1 foo\n\nUses -Og.\n'
                            '## Appendix A\n**foo** — log: https://example.org/foo\n')
            _, notes = distro_sections(path)
            self.assertIn('Uses -Og.', notes['foo'])
            self.assertIn('https://example.org/foo', notes['foo'])
            with self.assertRaises(ValueError):
                beneath(root, '../escape')

    def test_thread_audit_counts_successful_clone_and_clone3(self):
        with tempfile.TemporaryDirectory() as root:
            trace = Path(root)/'clone.strace'
            trace.write_text(
                '11 clone3({flags=CLONE_THREAD|CLONE_VM}, 88) = -1 ENOSYS\n'
                '11 clone(flags=CLONE_THREAD|CLONE_VM <unfinished ...>\n'
                '12 clone(flags=SIGCHLD) = 14\n'
                '11 <... clone resumed>) = 12\n'
                '12 clone3({flags=CLONE_THREAD|CLONE_VM}, 88) = 13\n')
            self.assertEqual([call['created'] for call in thread_calls(trace)], [False, True, True])


if __name__ == '__main__':
    unittest.main()
