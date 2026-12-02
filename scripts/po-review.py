#!/usr/bin/env python3
"""
Product-owner review: one read-only reviewer per repository, reading the code itself.

    po-review.py --brief brief.md --repos backend-php,logged-app --base main --session ID

Per repository, in parallel, one `codex exec` (read-only sandbox) or `claude -p` (read and git
tools only) gets a short prompt: the brief, the commit range to review and the severity rules.
It opens whatever code it needs; nothing is pasted in. A hard deadline (180 s by default) ends
every reviewer; the answer has a fixed JSON shape.

    exit 0   PASS
    exit 1   FAIL: a P1 this change introduces or makes worse
    exit 3   round cap reached (3 per session): escalate to the owner
    exit 4   PASS, but a P1 that was already there: fix it in its own commit, then a delta round
    exit 124 a reviewer ran out of time (no verdict for that repository)
    exit 2   bad invocation

Rounds: round 1 reviews `<base>...HEAD` plus uncommitted changes. Each later round of the same
session reviews only what changed since the HEAD the previous round saw (printed and stored),
so a fix round never re-reads the whole branch. The preferred reviewer falls back once to the
other on a quota, login or missing-CLI error; a real verdict, a bad answer or a timeout never
triggers it.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE = Path(os.environ.get('PO_WORKSPACE_ROOT', SCRIPT_DIR.parents[1])).resolve()
LOG_ROOT = Path(os.environ.get('PO_LOG_ROOT', SCRIPT_DIR / 'logs')).resolve()
SESSIONS = LOG_ROOT / 'sessions'

DEFAULT_TIMEOUT = 180
MAX_TIMEOUT = 600
MAX_ROUNDS = 3
MAX_BRIEF_CHARS = 2000
EXIT_PASS, EXIT_FAIL, EXIT_USAGE, EXIT_CAP, EXIT_FIX_OLD, EXIT_TIMEOUT = 0, 1, 2, 3, 4, 124

QUOTA = re.compile(r'usage limit|rate.?limit|quota (?:exceeded|exhausted)|too many requests|\b429\b|insufficient_quota', re.I)
AUTH = re.compile(r'not logged in|log ?in required|run (?:codex |claude )?/?login|invalid api key|unauthori[sz]ed|\b401\b|'
                  r'authentication (?:failed|error|required)|(?:token|credentials?) (?:has |have )?expired', re.I)
OTHER = {'codex': 'claude', 'claude': 'codex'}

FINDING = {
    'type': 'object', 'additionalProperties': False,
    'required': ['severity', 'pre_existing', 'file', 'line', 'title', 'impact'],
    'properties': {
        'severity': {'type': 'string', 'enum': ['P1', 'P2', 'P3']},
        'pre_existing': {'type': 'boolean'},
        'file': {'type': 'string'},
        'line': {'type': 'integer'},
        'title': {'type': 'string'},
        'impact': {'type': 'string'},
    },
}
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['verdict', 'summary', 'findings'],
    'properties': {
        'verdict': {'type': 'string', 'enum': ['PASS', 'FAIL']},
        'summary': {'type': 'string'},
        'findings': {'type': 'array', 'items': FINDING},
    },
}

PROMPT = """You are an independent product-owner and code reviewer for the repository {repo}.
Review this change: {scope}

What was asked and what was built (from the implementer):
{brief}

How to work:
- Read whatever code you need: the diff (`git diff`, `git log`), the changed files, their callers and
  siblings. Nothing is pasted here on purpose.
- Do not run tests, builds, servers or scripts, and do not write files: reading only. The implementer
  has run the tests (see the brief).
- You have about {minutes} minutes. Sweep every changed area once before going deep on one.

Severity:
- P1: wrong results or data loss on realistic input, or a security hole. Mark `pre_existing: true` when
  the bug was already there before this change and the change doesn't make it worse; `false` when this
  change introduces it or makes it worse.
- P2: wrong only on rare or exotic input, or a guarantee broken without visible harm.
- P3: a missing test or a documentation gap.
Verdict FAIL only for a P1 with `pre_existing: false`. Report each problem once, with the file and line
where it is, a short title and its concrete impact (input -> wrong outcome).
Answer with the JSON object the schema describes, nothing else."""


def fail(message, code=EXIT_USAGE):
    print(message, file=sys.stderr, flush=True)
    raise SystemExit(code)


def git(repo, *args):
    done = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    if done.returncode != 0:
        fail(f'{repo.name}: git {" ".join(args)} failed: {done.stderr.strip()[:200]}')
    return done.stdout.strip()


def load_session(session_id):
    path = SESSIONS / f'{session_id}.json'
    return path, (json.loads(path.read_text()) if path.exists() else {'round': 0, 'heads': {}})


def scope_for(repo, base, previous_head):
    """The commit range to review, and whether uncommitted changes are part of it."""
    head = git(repo, 'rev-parse', 'HEAD')
    start = previous_head or git(repo, 'merge-base', base, 'HEAD')
    dirty = git(repo, 'status', '--porcelain') != ''
    if start == head and not dirty:
        return head, None
    text = f'the commits `{start[:12]}..{head[:12]}` (`git diff {start} {head}`)'
    if dirty:
        text += ', plus the uncommitted changes in the working tree (`git diff HEAD`, `git status`)'
    if previous_head:
        text += '. This is a fix round: review only this delta, and whether it resolves the earlier findings listed in the brief'
    return head, text + '.'


def command(reviewer, repo, prompt, schema_file, answer_file, effort):
    if reviewer == 'codex':
        return ['codex', 'exec', '-C', str(repo), '-s', 'read-only', '--ephemeral', '--skip-git-repo-check',
                '--color', 'never', '-c', f'model_reasoning_effort="{effort}"',
                '--output-schema', str(schema_file), '-o', str(answer_file), prompt]
    return ['claude', '-p', prompt, '--output-format', 'json', '--json-schema', json.dumps(SCHEMA),
            '--allowedTools', 'Read,Grep,Glob,Bash(git diff:*),Bash(git log:*),Bash(git show:*),Bash(git status:*)',
            '--permission-mode', 'default']


def parse_answer(reviewer, stdout, answer_file):
    raw = answer_file.read_text() if reviewer == 'codex' and answer_file.exists() else stdout
    if reviewer == 'claude':
        envelope = json.loads(raw)
        raw = envelope.get('structured_output') or envelope.get('result') or ''
        if isinstance(raw, dict):
            return raw
    match = re.search(r'\{.*\}', raw, re.S)
    answer = json.loads(match.group(0)) if match else None
    if not isinstance(answer, dict) or answer.get('verdict') not in ('PASS', 'FAIL') or not isinstance(answer.get('findings'), list):
        raise ValueError('answer does not match the schema')
    return answer


def run_one(reviewer, repo, prompt, log_dir, deadline, effort):
    """One reviewer on one repository; returns (status, answer, reviewer used, seconds)."""
    started = time.monotonic()
    tried = []
    while True:
        tried.append(reviewer)
        if shutil.which(reviewer) is None:
            status, out = 'missing', f'{reviewer} CLI not installed'
        else:
            schema_file = log_dir / 'schema.json'
            answer_file = log_dir / f'{repo.name}.{reviewer}.answer.json'
            (log_dir / f'{repo.name}.prompt.md').write_text(prompt)
            proc = subprocess.Popen(command(reviewer, repo, prompt, schema_file, answer_file, effort), cwd=repo,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    start_new_session=True)
            try:
                out, _ = proc.communicate(timeout=max(1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass  # macOS answers EPERM while the group holds only zombies
                out, _ = proc.communicate()
                (log_dir / f'{repo.name}.{reviewer}.log').write_text(out or '')
                return 'timeout', None, reviewer, time.monotonic() - started
            (log_dir / f'{repo.name}.{reviewer}.log').write_text(out or '')
            try:
                return 'ok', parse_answer(reviewer, out or '', answer_file), reviewer, time.monotonic() - started
            except (ValueError, json.JSONDecodeError):
                status = 'quota' if QUOTA.search(out or '') else 'auth' if AUTH.search(out or '') else 'invalid'
        fallback = OTHER[reviewer]
        if status in ('missing', 'quota', 'auth') and fallback not in tried and FALLBACK:
            print(f'{repo.name}: {reviewer} {status}, falling back to {fallback}', flush=True)
            reviewer = fallback
            continue
        return status, None, reviewer, time.monotonic() - started


def main():
    global FALLBACK
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--brief', required=True, help='what was asked, the plan, what was built, tests run (≤2000 chars)')
    parser.add_argument('--repos', required=True, help='comma-separated repository folders in the workspace')
    parser.add_argument('--base', default='staging', help='branch the change is compared with (round 1)')
    parser.add_argument('--session', required=True, help='stable id for this change: rounds, cap and delta bases')
    parser.add_argument('--reviewer', choices=['codex', 'claude'], default=os.environ.get('PO_REVIEWER', 'codex'))
    parser.add_argument('--fallback', choices=['on', 'off'], default=os.environ.get('PO_FALLBACK', 'on'))
    parser.add_argument('--effort', choices=['low', 'medium', 'high'], default='medium')
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT, help=f'seconds, at most {MAX_TIMEOUT}')
    args = parser.parse_args()
    FALLBACK = args.fallback == 'on'

    brief = Path(args.brief).read_text().strip()
    if not brief or len(brief) > MAX_BRIEF_CHARS:
        fail(f'The brief must be 1–{MAX_BRIEF_CHARS} characters (it is {len(brief)}).')
    if not 0 < args.timeout <= MAX_TIMEOUT:
        fail(f'--timeout must be 1–{MAX_TIMEOUT} seconds.')
    repos = [WORKSPACE / name for name in args.repos.split(',') if name]
    for repo in repos:
        if not (repo / '.git').exists():
            fail(f'{repo} is not a git repository in the workspace.')

    session_file, session = load_session(args.session)
    if session['round'] >= MAX_ROUNDS:
        fail(f'Round cap reached ({MAX_ROUNDS}) for session {args.session}: ESCALATE to the owner.', EXIT_CAP)
    session['round'] += 1

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    log_dir = LOG_ROOT / f'{stamp}-{args.session}-r{session["round"]}'
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / 'schema.json').write_text(json.dumps(SCHEMA))
    deadline = time.monotonic() + args.timeout

    jobs, heads = {}, {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(repos)) as pool:
        for repo in repos:
            head, scope = scope_for(repo, args.base, session['heads'].get(repo.name))
            heads[repo.name] = head
            if scope is None:
                print(f'{repo.name}: nothing new since the last round', flush=True)
                continue
            prompt = PROMPT.format(repo=repo.name, scope=scope, brief=brief, minutes=max(1, args.timeout // 60 - 1))
            jobs[repo.name] = pool.submit(run_one, args.reviewer, repo, prompt, log_dir, deadline, args.effort)

    results, code = {}, EXIT_PASS
    for name, job in jobs.items():
        status, answer, used, seconds = job.result()
        results[name] = {'status': status, 'reviewer': used, 'seconds': round(seconds, 1), 'answer': answer}
        findings = (answer or {}).get('findings', [])
        new_p1 = [f for f in findings if f['severity'] == 'P1' and not f['pre_existing']]
        old_p1 = [f for f in findings if f['severity'] == 'P1' and f['pre_existing']]
        verdict = 'TIMEOUT' if status == 'timeout' else 'ERROR' if status != 'ok' else 'FAIL' if new_p1 else 'PASS'
        print(f'\n{name}: {verdict} ({used}, {seconds:.0f}s){" - " + answer["summary"] if answer else ""}', flush=True)
        for finding in findings:
            tag = finding['severity'] + (' (already there: fix it)' if finding['pre_existing'] and finding['severity'] == 'P1' else '')
            print(f'  [{tag}] {finding["file"]}:{finding["line"]} {finding["title"]}: {finding["impact"]}')
        code = max(code, {'TIMEOUT': EXIT_TIMEOUT, 'ERROR': EXIT_FAIL, 'FAIL': EXIT_FAIL}.get(verdict, EXIT_FIX_OLD if old_p1 else EXIT_PASS),
                   key=lambda c: [EXIT_PASS, EXIT_FIX_OLD, EXIT_FAIL, EXIT_TIMEOUT].index(c))

    session['heads'].update(heads)
    SESSIONS.mkdir(parents=True, exist_ok=True)
    session_file.write_text(json.dumps(session, indent=1))
    (log_dir / 'results.json').write_text(json.dumps(results, indent=1))
    print(f'\nReviewed HEADs: {", ".join(f"{k} {v[:12]}" for k, v in heads.items())}')
    print(f'Round {session["round"]}/{MAX_ROUNDS}. Logs: {log_dir}')
    print('DECISION: ' + {EXIT_PASS: 'PASS', EXIT_FIX_OLD: 'PASS (fix the older P1s, then a delta round)',
                          EXIT_FAIL: 'FAIL', EXIT_TIMEOUT: 'TIMEOUT'}[code])
    return code


FALLBACK = True

if __name__ == '__main__':
    sys.exit(main())
