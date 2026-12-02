"""po-review.py against fake reviewer CLIs in a throwaway workspace: no model is called.

Run: python3 -m unittest discover -s scripts/tests
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / 'po-review.py'

# A fake `codex`: answers with $FAKE_ANSWER in the -o file, prints $FAKE_STDOUT, sleeps $FAKE_SLEEP,
# and records its prompt (the last argument) for the test to read.
FAKE_CODEX = textwrap.dedent('''\
    #!/usr/bin/env python3
    import os, sys, time
    args = sys.argv[1:]
    open(os.environ['FAKE_LOG'], 'a').write(args[-1] + '\\n=====\\n')
    time.sleep(float(os.environ.get('FAKE_SLEEP', '0')))
    print(os.environ.get('FAKE_STDOUT', ''))
    if 'FAKE_ANSWER' in os.environ:
        open(args[args.index('-o') + 1], 'w').write(os.environ['FAKE_ANSWER'])
''')
# A fake `claude -p`: prints the JSON envelope with the structured answer.
FAKE_CLAUDE = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os
    print(json.dumps({'structured_output': json.loads(os.environ['FAKE_CLAUDE_ANSWER'])}))
''')


def answer(*findings):
    verdict = 'FAIL' if any(f['severity'] == 'P1' and not f['pre_existing'] for f in findings) else 'PASS'
    return json.dumps({'verdict': verdict, 'summary': 'checked', 'findings': list(findings)})


def finding(severity='P1', pre_existing=False):
    return {'severity': severity, 'pre_existing': pre_existing, 'file': 'a.php', 'line': 1, 'title': 't', 'impact': 'i'}


class PoReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        for cmd in (['init', '-q', '-b', 'staging'], ['config', 'user.email', 't@t'], ['config', 'user.name', 't'],
                    ['config', 'commit.gpgsign', 'false']):
            self.git(*cmd)
        self.commit('base.txt')
        self.git('switch', '-q', '-c', 'feature')
        self.commit('change.txt')
        bin_dir = self.tmp / 'bin'
        bin_dir.mkdir()
        for name, body in (('codex', FAKE_CODEX), ('claude', FAKE_CLAUDE)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        self.brief = self.tmp / 'brief.md'
        self.brief.write_text('Asked: a change. Tests run: none.')
        self.prompts = self.tmp / 'prompts.log'
        self.env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'PO_WORKSPACE_ROOT': str(self.tmp),
                    'PO_LOG_ROOT': str(self.tmp / 'logs'), 'FAKE_LOG': str(self.prompts)}

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True)

    def commit(self, name):
        (self.repo / name).write_text(name)
        self.git('add', name)
        self.git('commit', '-q', '-m', name)

    def run_review(self, timeout=30, **env):
        return subprocess.run([sys.executable, str(RUNNER), '--brief', str(self.brief), '--repos', 'repo', '--base', 'staging',
                               '--session', 's1', '--timeout', str(timeout)],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def test_a_clean_review_passes(self):
        done = self.run_review(FAKE_ANSWER=answer(finding('P3')))
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn('DECISION: PASS', done.stdout)

    def test_a_new_p1_fails_and_an_older_one_asks_for_a_fix(self):
        self.assertEqual(1, self.run_review(FAKE_ANSWER=answer(finding())).returncode)
        self.git('switch', '-q', '-c', 'other')
        self.commit('more.txt')
        done = self.run_review(FAKE_ANSWER=answer(finding(pre_existing=True)))
        self.assertEqual(4, done.returncode, done.stdout)
        self.assertIn('already there: fix it', done.stdout)

    def test_a_fix_round_reviews_only_the_new_commits(self):
        self.run_review(FAKE_ANSWER=answer())
        first_head = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
        self.commit('fix.txt')

        self.run_review(FAKE_ANSWER=answer())

        second_prompt = self.prompts.read_text().split('=====')[1]
        self.assertIn(f'`{first_head[:12]}..', second_prompt)
        self.assertIn('fix round', second_prompt)

    def test_the_fourth_round_is_refused(self):
        for _ in range(3):
            self.commit(f'r{_}.txt')
            self.run_review(FAKE_ANSWER=answer())
        self.commit('r4.txt')
        done = self.run_review(FAKE_ANSWER=answer())
        self.assertEqual(3, done.returncode)
        self.assertIn('ESCALATE', done.stderr)

    def test_a_reviewer_past_the_deadline_times_out(self):
        done = self.run_review(timeout=1, FAKE_SLEEP='5', FAKE_ANSWER=answer())
        self.assertEqual(124, done.returncode, done.stdout)

    def test_a_quota_error_falls_back_once_to_the_other_reviewer(self):
        done = self.run_review(FAKE_STDOUT='Error: usage limit reached', FAKE_CLAUDE_ANSWER=answer())
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn('falling back to claude', done.stdout)
        self.assertIn('(claude,', done.stdout)


if __name__ == '__main__':
    unittest.main()
