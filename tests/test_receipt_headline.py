"""Result labels are presentation only; fake CLIs and no model calls."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import leadview

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env, ROOT


@pytest.mark.parametrize(('extra', 'headline'), [
    ({'kind': 'check_failed', 'check': {'passed': False}}, 'CHECK_FAILED'),
    ({'check': {'passed': False}}, 'CHECK_FAILED'),
    ({'kind': 'check_broken', 'check': {'passed': False}}, 'CHECK_BROKEN'),
    ({'check': {'passed': None, 'status': 'check_broken'}}, 'CHECK_BROKEN'),
    ({'status': 'partial'}, 'PARTIAL'),
    ({'status': 'blocked'}, 'BLOCKED'),
    ({'max_usd': {'cap': 1}}, 'STOPPED'),
    ({'review': {'verdict': 'issues'}}, 'REVIEW_ISSUES'),
    ({'review': {'verdict': 'not-run'}}, 'PARTIAL'),
    ({'kind': 'ok_self_checked'}, 'SELF_CHECKED'),
    ({'check': None}, 'UNVERIFIED'),
    ({'ok': False}, 'FAILED'),
    ({}, 'DONE'),
])
def test_compact_headline_preserves_existing_fields(extra, headline):
    receipt = {'run_id': 'r', 'ok': True, 'status': 'done', 'check': {'passed': True}, **extra}
    original = dict(receipt)
    encoded = leadview.dumps(receipt, True)
    assert encoded.startswith('{"headline":"' + headline + '"')
    result = json.loads(encoded)
    assert result.pop('headline') == headline
    assert result == original == receipt
    assert len(encoded.splitlines()) == 1
    assert json.loads(leadview.dumps(receipt, False)) == original


def tries(*rungs, **more):
    """A record that was given to claude sonnet, with an attempt on each of these."""
    return {'requested_agent': 'claude', 'requested_model': 'sonnet',
            'attempts': [dict(zip(('agent', 'model'), r.split()), **({'substituted_for': r.split()[2]} if r.count(' ') > 1 else {})) for r in rungs], **more}


CHEAP = 'cheap-first dispatch: starts on claude:haiku:low, then the planned rungs'
BUDGET = 'daily budget: claude:sonnet:low skipped, starts on codex:gpt:low'
PAID = 'paid use past the plan: claude:sonnet:low skipped, starts on codex:gpt:low'
OTHER = 'security.allowed_models: codex:x:high left out of the plan (codex allows: gpt)'
OWN = 'security.allowed_models: claude:sonnet:low left out of the plan (claude allows: opus)'
QUOTA, MIDWAY = {'quota_fallback': {'from': 'claude', 'to': 'codex'}}, {'takeover': {'from': 'claude', 'to': 'codex'}}


@pytest.mark.parametrize(('record', 'said'), [
    (tries('claude sonnet'), None),
    (tries(), None),                                                                    # nobody has started yet
    ({'attempts': [{'agent': 'codex', 'model': 'gpt'}]}, None),                         # an older record
    ({**tries('claude opus'), 'requested_model': None}, None),                          # no model was named
    (tries('claude haiku', 'claude sonnet', rung_why={'changes': [CHEAP]}), None),
    (tries('claude sonnet', 'codex gpt', **QUOTA), 'claude was out of quota'),
    (tries('claude sonnet', 'codex gpt', **MIDWAY), 'claude stopped midway'),
    (tries('claude sonnet', 'claude opus', takeover={'from': 'claude', 'to': None}), 'an earlier try did not pass'),
    (tries('claude sonnet', 'claude opus', rung_why={'changes': [OTHER]}), 'an earlier try did not pass'),
    (tries('claude sonnet', 'claude opus', 'codex gpt', **QUOTA), 'claude was out of quota; an earlier try did not pass'),
    ({**(two := tries('claude sonnet', 'codex gpt', 'antigravity gem')), 'attempts': [
        {**two['attempts'][0], 'kind': 'auth', 'login_refused': True}, {**two['attempts'][1], 'kind': 'quota'}, two['attempts'][2]],
      'takeover': {'from': 'claude', 'to': 'codex', 'logged_out': True}, 'quota_fallback': {'from': 'codex', 'to': 'antigravity'}},
     'claude was logged out; codex was out of quota'),                                  # each once, in the order they had it
    ({**two, 'attempts': [{**two['attempts'][0], 'kind': 'quota'}, {**two['attempts'][1], 'kind': 'capacity'}, two['attempts'][2]],
      'capacity_recovery': [{'from': 'codex:gpt:low', 'to': 'antigravity:gem:low'}], **QUOTA},
     'claude was out of quota; codex:gpt:low was at capacity'),
    (tries('codex gpt', resumed_from='r0', hands_before=[{'agent': 'claude', 'end': 'capacity'}, {'agent': 'codex', 'end': 'ok'}]),
     "claude's model was at capacity"),                                                 # the entry stays with the earlier run
    (tries('claude haiku', 'claude sonnet', 'claude opus', rung_why={'changes': [CHEAP]}), CHEAP + '; an earlier try did not pass'),
    (tries('claude sonnet', 'codex gpt', capacity_recovery=[{'from': 'claude:sonnet:low', 'to': 'codex:gpt:low'}, {'from': 'codex:gpt:low', 'to': None}]),
     'claude:sonnet:low was at capacity'),
    (tries('claude opus claude:sonnet:low'), 'claude:sonnet:low is not available on this account'),
    (tries('claude sonnet', 'claude opus claude:sonnet:low'), 'claude:sonnet:low is not available on this account'),
    (tries('claude haiku claude:sonnet:low', 'claude haiku claude:sonnet:low', 'claude opus'),
     'claude:sonnet:low is not available on this account; an earlier try did not pass'),
    (tries('claude'), None),                                                            # its model is not on record
    (tries('codex gpt', rung_why={'changes': [BUDGET]}), BUDGET),
    (tries('codex gpt', rung_why={'changes': [PAID]}), PAID),
    (tries('claude opus', rung_why={'changes': [OTHER, OWN]}), OWN),
    (tries('codex gpt', resumed_from='r0'), 'it changed in an earlier round'),
    (tries('codex gpt'), 'the reason is not on record'),
])
def test_who_did_it_instead_and_why(record, said):
    last = (record['attempts'] or [{}])[-1]
    by = last.get('agent'), last.get('model')
    assert leadview.who_changed(record, *by) == (said and f'given to claude sonnet, went to {by[0]} {by[1]}: {said}')


@pytest.mark.parametrize('damaged', [
    {'attempts': 5}, {'attempts': ['x', None]}, {'attempts': [{'agent': 'claude', 'kind': []}, {'agent': 'codex', 'model': 'gpt'}]},
    {'hands_before': [{'agent': 'claude', 'end': {}}, {'agent': 'codex'}]}, *({k: v} for k in ('rung_why', 'capacity_recovery', 'quota_fallback', 'takeover', 'requested_model')
                                                  for v in (5, 'x', ['x', 5, None], {'changes': 5, 'to': 'codex'}, {'changes': [5]}))])
def test_a_damaged_record_is_still_shown(damaged):
    leadview.who_changed({**tries('codex gpt'), **damaged}, 'codex', 'gpt')


def test_who_did_it_comes_right_after_the_label():
    receipt = {'run_id': 'r', 'ok': True, 'status': 'done', 'check': {'passed': True}, 'who_changed': 'given to a, went to b: c'}
    assert leadview.dumps(receipt, True).startswith('{"headline":"DONE","who_changed":"given to a, went to b: c","run_id"')
    assert list(leadview.with_headline(receipt))[:2] == ['headline', 'who_changed']


def test_serializing_again_recomputes_a_stale_headline():
    receipt = {'headline': 'DONE', 'ok': True, 'status': 'partial', 'check': {'passed': False}}
    encoded = leadview.dumps(receipt, True)
    assert encoded.startswith('{"headline":"CHECK_FAILED"')
    assert leadview.dumps(json.loads(encoded), True) == encoded
    assert receipt['headline'] == 'DONE'


class TestReceiptCommand(Env):
    def test_p4_failed_check_is_first_and_not_ok_outside_repository(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/eval/p4_receipt.py'), 'run', '--from', 'user',
             '--to', 'codex', '--model', 'gpt-6-luna', '--effort', 'low', '--mode', 'read',
             '--no-ab', '--no-escalate', '--no-fallback', '--review', 'off',
             '--check', 'python -c "raise SystemExit(1)"', 'Read the parser'],
            cwd=self.work, env={**self.env, 'CCX_P4_ROOT': str(ROOT), 'FAKE_STATUS': 'partial'},
            capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith('{"headline":"CHECK_FAILED"'), result.stdout)
        out = json.loads(result.stdout)
        self.assertIs(out['ok'], False)
        self.assertEqual(out['status'], 'partial')
        self.assertFalse(out['check']['passed'])
        self.assertEqual(len(result.stdout.splitlines()), 1)
        whole = json.loads(self.ccx('show', out['run_id']).stdout)
        self.assertEqual(whole['kind'], 'check_failed')
        self.assertIs(whole['ok'], False)                 # `ccx show` says the same

    def test_native_compact_output_starts_with_done(self):
        result = self.ccx('run', '--from', 'user', '--to', 'codex', '--model', 'gpt-6-luna',
                          '--effort', 'low', '--mode', 'read', '--no-ab', '--review', 'off',
                          '--check', 'python -c pass', 'Read the parser', env={'CCX_LEAD_VIEW': 'line'})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith('{"headline":"DONE"'), result.stdout)
        self.assertEqual(json.loads(result.stdout)['view'], 'line')
