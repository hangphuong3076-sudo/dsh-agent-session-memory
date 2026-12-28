"""Synthetic, offline checks of package defaults and the two data boundaries."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import memory
import redact

ROOT = Path(__file__).resolve().parent
AWS_ID = 'AKIAIOSFODNN7EXAMPLE'
AWS_EXAMPLE = 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'
FAKE = 'sk-test-1234567890abcdefABCDEF123456'


class PackageChecks(unittest.TestCase):
    def test_installed_patch_does_not_force_path_python(self):
        with tempfile.TemporaryDirectory() as dest:
            subprocess.run([shutil.which('npm.cmd' if os.name == 'nt' else 'npm'), 'pack',
                            '--ignore-scripts', '--offline', '--silent', '--pack-destination', dest],
                           cwd=ROOT, check=True, capture_output=True, timeout=60)
            with tarfile.open(next(Path(dest).glob('*.tgz'))) as pkg:
                config = pkg.extractfile('package/cordis.patch.yml').read().decode()
                self.assertIn('name: dsh-agent-session-memory', config)
                self.assertNotRegex(config, r'(?m)^\s*python\s*:\s*[\x22\x27]?python\b')

    def test_python_error_offers_a_real_option(self):
        text = (ROOT / 'search-worker.js').read_text(encoding='utf-8')
        self.assertNotIn('在设置中填写', text)
        self.assertIn('AGENT_MEMORY_PYTHON', text)

    def test_readme_states_the_local_view_exception(self):
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn('敏感信息默认不扩散', text)
        self.assertIn('复制原话', text)
        self.assertIn('看原话', text)
        self.assertIn('memory_*', text)
        self.assertIn('AGENT_MEMORY_PYTHON', text)


class OutboundChecks(unittest.TestCase):
    def test_aws_labels_and_pairs_without_equals(self):
        for prefix in ('secret access key ', 'AWS_SECRET_ACCESS_KEY ', AWS_ID + ' ', AWS_ID + ', '):
            with self.subTest(prefix=prefix):
                value, count = redact.mask(prefix + AWS_EXAMPLE + '。')
                self.assertNotIn(AWS_ID, value)
                self.assertNotIn(AWS_EXAMPLE, value)
                self.assertEqual(count, 1 + int(prefix.startswith(AWS_ID)))
        text = 'Compare the secret access key policy. 样品编号 A123，token 数量 150，硅片 520.7。'
        self.assertEqual(redact.mask(text), (text, 0))

    def test_tools_mask_structured_output_and_local_view_stays_original(self):
        for op in ('vectors', 'evidence', 'search', 'compare_choices', 'select', 'quote'):
            item = {'session':'codex:abc123', 'reference':'example#123', 'offset':3,
                    'text':'说明：' + FAKE + '。', 'nearby':[{'quote':'secret access key ' + AWS_EXAMPLE}]}
            with self.subTest(op=op), patch.object(memory.index_store, 'check_authority'), \
                    patch.object(memory, '_dispatch', return_value=item):
                clean = memory.dispatch(dict(op=op, outbound=True), None, None)
                self.assertNotIn(FAKE, json.dumps(clean))
                self.assertNotIn(AWS_EXAMPLE, json.dumps(clean))
                for key in ('reference', 'offset', 'session'):
                    self.assertEqual(clean[key], item[key])
                self.assertIn(FAKE, memory.dispatch(dict(op='evidence'), None, None)['text'])

    def test_bearer_matched_words_and_cli_query_do_not_reveal_the_quote(self):
        secret = 'abcdef1234567890'
        item = {'candidates':[{'matched':['测量',secret], 'hit':{'quote':'测量 Authorization: Bearer '+secret}}]}
        args = dict(op='pair_search', query=secret, echo_query=True)
        with patch.dict(os.environ, AGENT_MEMORY_CLI='1'), patch.object(memory.index_store, 'check_authority'), \
                patch.object(memory, '_dispatch', return_value=item):
            clean = memory.dispatch(args, None, None)
        self.assertNotIn(secret, json.dumps(clean))
        self.assertEqual(clean['query'], redact.MARK)
        self.assertEqual(clean['candidates'][0]['matched'], ['测量',redact.MARK])

    def test_cli_masks_values_query_echo_and_usage_errors(self):
        with tempfile.TemporaryDirectory() as root:
            sys.path.insert(0, str(ROOT/'scripts'))
            try:
                from isolated import environment
            finally:
                sys.path.pop(0)
            env = environment(Path(root))
            env['AGENT_MEMORY_PYTHON'] = sys.executable
            for args in (['--text', 'search', FAKE], ['--pretty', 'call', 'redact', '--args',
                         json.dumps({'text':FAKE})], ['--json', '--unknown=' + FAKE],
                         ['--json', '--python', FAKE, 'status']):
                with self.subTest(args=args):
                    result = subprocess.run(['node', 'headless.js', *args], env=env, cwd=ROOT,
                                            text=True, encoding='utf-8', capture_output=True, timeout=30)
                    self.assertNotIn(FAKE, result.stdout + result.stderr)
                    if args[0] == '--pretty':
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(json.loads(result.stdout)['text'], redact.MARK)

