"""Synthetic evidence checks only; no payment, database, model or SPEED calls."""
import json
import asyncio
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

from jsonschema import ValidationError

from dataflow.payment_metamorphic import (
    RELATIONS, REJECTIONS, MetamorphicSuite, evaluate_pair, make_pair, pair_coverage,
)
from dataflow.runner import payload_for
from dataflow.report import export_html


def specification(relation):
    return dict(relation=relation, card_profile='visa', currency_code='USD', units=10, nanos=25, targets=[])


def evidence(case, success=True, count_before=0):
    payload = payload_for(case)
    tx = case['id']+'-transaction'
    final = {'success': success, 'transaction_id': tx if success else None}
    record = dict(transaction_id=tx, _id=case['id']+'-row', status='success',
                  **{key: payload[key] for key in ['currency_code', 'units', 'nanos']}) if success else None
    return {'id': case['id'], 'case': case, 'payload': payload, 'status': 'pass', 'error': None,
            'checkpoints': [{'step': 'FINAL_ANSWER', 'data': final}],
            'rpc_calls': [{'status': 'ok' if success else 'rpc_error', 'transport': 'real_grpc',
                           'transaction_id': tx if success else None,
                           'request': {'amount': {key: payload[key] for key in ['currency_code', 'units', 'nanos']}}}],
            'persistence': {'verified': True, 'count_before': count_before,
                            'count_after': count_before+int(success), 'record': record}}


class MetamorphicTests(unittest.TestCase):
    def make(self, relation):
        return make_pair(specification(relation), 'synthetic_'+relation, 'deterministic_baseline')

    def executions(self, pair):
        return [evidence(pair['source_case']),
                evidence(pair['followup_case'], pair['relation'] not in REJECTIONS, count_before=1)]

    def test_all_seven_relations_accept_matching_recorded_behavior(self):
        for relation in RELATIONS:
            with self.subTest(relation=relation):
                pair = self.make(relation)
                self.assertEqual(evaluate_pair(pair, self.executions(pair), {})['status'], 'pass')

    def test_transformations_are_bound_and_do_not_mutate_source(self):
        expected_changes = {'query_rewording': {'query'}, 'amount_increase': {'units'},
                            'expired_card': {'expiry'}, 'unsupported_card': {'card_profile'},
                            'negative_units': {'units', 'nanos'}, 'nanos_overflow': {'nanos'}, 'independent_repeat': set()}
        for relation, expected in expected_changes.items():
            pair = self.make(relation)
            keys = {'card_profile', 'expiry', 'currency_code', 'units', 'nanos', 'query'}
            changed = {key for key in keys if pair['source_case'][key] != pair['followup_case'][key]}
            self.assertEqual(changed, expected)
            self.assertEqual(pair['source_case']['units'], 10)
            pair['followup_case']['targets'].append('different')
            self.assertEqual(pair['source_case']['targets'], [])

    def test_only_supported_valid_sources_can_be_generated(self):
        for field, value in [('card_profile', 'empty'), ('units', -1), ('nanos', 1000000000), ('relation', 'execute_code')]:
            spec = specification('amount_increase');spec[field] = value
            with self.assertRaises(ValidationError):
                make_pair(spec, 'bad', 'llm_generated')

    def test_increased_amount_cannot_overflow_case_limit(self):
        spec = specification('amount_increase');spec['units'] = 999999
        self.assertEqual(make_pair(spec, 'max', 'llm_generated')['followup_case']['units'], 1000000)

    def test_query_rewording_reaches_original_runner_payload(self):
        pair = self.make('query_rewording')
        self.assertNotEqual(payload_for(pair['source_case'])['query'], payload_for(pair['followup_case'])['query'])

    def test_accepting_invalid_followup_is_a_violation(self):
        for relation in REJECTIONS:
            pair = self.make(relation)
            tests = [evidence(pair['source_case']), evidence(pair['followup_case'], True, 1)]
            # The relationship must inspect behavior, not trust the individual verdict.
            tests[1]['status'] = 'pass'
            result = evaluate_pair(pair, tests, {})
            self.assertEqual(result['status'], 'fail')
            self.assertFalse(next(c['valid'] for c in result['checks'] if c['name'] == 'transformed_outcome_matches_relation'))

    def test_invalid_followup_rejection_passes_even_if_individual_status_wrong(self):
        pair = self.make('expired_card');tests = self.executions(pair);tests[1]['status'] = 'fail'
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'pass')

    def test_rejection_that_writes_a_record_fails(self):
        pair = self.make('unsupported_card');tests = self.executions(pair)
        tests[1]['persistence']['count_after'] += 1
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'fail')

    def test_success_without_matching_persistence_fails(self):
        pair = self.make('amount_increase');tests = self.executions(pair)
        tests[1]['persistence']['record']['units'] = 10
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'fail')

    def test_query_invariance_does_not_allow_changed_rpc_amount(self):
        pair = self.make('query_rewording');tests = self.executions(pair)
        tests[1]['rpc_calls'][0]['request']['amount']['units'] = 999
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'fail')

    def test_independent_repeat_requires_distinct_transaction_and_row(self):
        pair = self.make('independent_repeat');tests = self.executions(pair)
        tx = tests[0]['checkpoints'][0]['data']['transaction_id']
        tests[1]['checkpoints'][0]['data']['transaction_id'] = tx
        tests[1]['rpc_calls'][0]['transaction_id'] = tx
        tests[1]['persistence']['record']['transaction_id'] = tx
        tests[1]['persistence']['record']['_id'] = tests[0]['persistence']['record']['_id']
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'fail')

    def test_missing_source_or_followup_is_pending(self):
        pair = self.make('query_rewording')
        self.assertEqual(evaluate_pair(pair, [], {})['status'], 'pending')
        self.assertEqual(evaluate_pair(pair, [evidence(pair['source_case'])], {})['status'], 'pending')

    def test_execution_errors_are_inconclusive_not_false_rejections(self):
        pair = self.make('expired_card');tests = self.executions(pair)
        tests[1].update(status='error', error={'type': 'RpcError'})
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'inconclusive')

    def test_failed_source_precondition_is_inconclusive(self):
        pair = self.make('expired_card');tests = self.executions(pair)
        tests[0] = evidence(pair['source_case'], False)
        self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'inconclusive')

    def test_missing_final_or_rpc_evidence_is_inconclusive(self):
        for field in ['checkpoints', 'rpc_calls']:
            pair = self.make('expired_card');tests = self.executions(pair);tests[1][field] = []
            self.assertEqual(evaluate_pair(pair, tests, {})['status'], 'inconclusive')

    def test_followup_coverage_is_relative_to_its_source(self):
        coverage = {'uses': [{'id': 'shared', 'tests': ['s', 'f']}, {'id': 'added', 'tests': ['f', 'earlier_test']},
                             {'id': 'source_only', 'tests': ['s']}, {'id': 'unknown', 'tests': []}]}
        result = pair_coverage(coverage, 's', 'f')['uses']
        self.assertEqual(result, {'total_candidates': 4, 'source_covered': 2, 'followup_covered': 2,
                                  'pair_covered': 3, 'additional_followup_count': 1, 'additional_followup_ids': ['added']})

    def test_baseline_schedules_every_source_immediately_before_followup(self):
        suite = MetamorphicSuite()
        cases = suite.generate(0, {}, None, 1)
        self.assertEqual(len(cases), 14)
        self.assertEqual(len({c['id'] for c in cases}), 14)
        for index, pair in enumerate(suite.pairs):
            self.assertEqual([c['id'] for c in cases[index*2:index*2+2]], [pair['source_id'], pair['followup_id']])

    def test_llm_generates_specs_but_does_not_control_transformations(self):
        class FakeLLM:
            def ask(self, purpose, prompt, schema):
                return {'pairs': [dict(specification('negative_units'), targets=['u1', 'invented'])]}
        suite = MetamorphicSuite();cases = suite.generate(1, {'catalogs': [], 'uses': [{'id': 'u1', 'tests': ['earlier']}]}, FakeLLM(), 1)
        self.assertEqual(cases[1]['units'], -1)
        self.assertEqual(cases[1]['nanos'], 0)
        self.assertEqual(cases[0]['origin'], 'llm_generated')
        self.assertEqual(suite.pairs[0]['invalid_target_ids'], ['invented'])

    def test_pair_analysis_cannot_override_deterministic_verdict_and_runs_once(self):
        class FakeLLM:
            calls = 0
            def ask(self, *args):
                self.calls += 1
                return {'verdict': 'fail', 'explanation': 'Synthetic deliberate disagreement', 'evidence': []}
        suite = MetamorphicSuite();pair = self.make('independent_repeat');suite.pairs = [pair]
        tests = self.executions(pair);llm = FakeLLM()
        suite.after_case(tests, {}, llm);suite.after_case(tests, {}, llm)
        self.assertEqual(llm.calls, 1)
        self.assertFalse(suite.analysis[pair['id']]['agrees_with_oracle'])
        with tempfile.TemporaryDirectory() as directory:
            report = {'tests': tests, 'coverage': {}, 'summary': {'fail': 0}}
            suite.enrich(report, Path(directory))
            self.assertEqual(report['metamorphic']['summary']['pass'], 1)
            self.assertEqual(suite.exit_code(report), 0)
            artifact = json.loads((Path(directory)/'metamorphic_pairs.json').read_text())
            self.assertEqual(artifact['pairs'][0]['status'], 'pass')

    def test_analysis_failure_and_pending_pair_exit_incomplete(self):
        class FailingLLM:
            def ask(self, *args):raise RuntimeError('Synthetic unavailable model')
        suite = MetamorphicSuite();pair = self.make('expired_card');suite.pairs = [pair]
        with tempfile.TemporaryDirectory() as directory:
            report = {'tests': [], 'coverage': {}, 'summary': {'fail': 0}}
            suite.enrich(report, Path(directory));self.assertEqual(suite.exit_code(report), 2)
            report['tests'] = self.executions(pair)
            suite.after_case(report['tests'], {}, FailingLLM())
            suite.enrich(report, Path(directory));self.assertEqual(suite.exit_code(report), 2)
            self.assertEqual(report['metamorphic']['pairs'][0]['status'], 'pass')
            self.assertEqual(report['metamorphic']['pairs'][0]['llm_analysis']['status'], 'error')

    def test_pair_artifacts_are_redacted_and_safely_embedded(self):
        suite = MetamorphicSuite();pair = self.make('query_rewording');suite.pairs = [pair]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory)
            report = {'tests': self.executions(pair), 'coverage': {}, 'summary': {'fail': 0}}
            suite.enrich(report, destination)
            export_html(report, destination/'dashboard.html')
            text = (destination/'dashboard.html').read_text(encoding='utf-8')
            self.assertNotIn('4111111111111111', text)
            self.assertIn('metamorphic-section', text)
            self.assertIn('query_rewording', text)

    def test_runner_writes_paired_reports_using_synthetic_backends_only(self):
        # Exercise the actual run/snapshot hooks without importing or invoking
        # application code, an LLM, gRPC, MongoDB or SLURM.
        from dataflow import runner
        class FakeLLM:
            calls = []
            def __init__(self, *args):pass
            def provenance(self):return {'execution': 'SYNTHETIC_UNIT_TEST'}
            def ask(self, *args):return {'verdict': 'pass', 'explanation': 'Synthetic evidence', 'evidence': []}
        class FakeBridge:
            def __init__(self, *args):self.channel = types.SimpleNamespace(close=lambda: None)
            def charge(self, *args):raise AssertionError('Synthetic runner test must never charge')
        async def fake_execute(case, *args):
            success = runner.expectation(case)['should_succeed']
            test = evidence(case, success, int(case['metamorphic_role'] == 'followup'))
            test.update(llm_analysis={'status': 'completed'}, events=[], workflow=[], elapsed_ms=1,
                        last_known_well=None, first_deviation=None)
            return test
        client = types.SimpleNamespace(admin=types.SimpleNamespace(command=AsyncMock()), close=lambda: None)
        database = types.SimpleNamespace(client=client, transactions_collection=object())
        agent_module = types.SimpleNamespace(PaymentAgent=lambda: object())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory);repo = root/'repo';(repo/'src/paymentservice').mkdir(parents=True)
            (repo/'src/paymentservice/charge.js').write_text('// Synthetic test only')
            catalog = root/'service-catalog.json'
            catalog.write_text(json.dumps({'source_sha256': 'synthetic_hash', 'scope': 'synthetic', 'nodes': [], 'edges': []}))
            args = types.SimpleNamespace(repo=repo, output=root/'results', allow_non_slurm=True,
                mongo_uri='mongodb://synthetic.invalid', service_catalog=catalog, service_events=root/'no-events',
                model='SYNTHETIC', ollama_url='http://synthetic.invalid', llm_timeout=1, context=1,
                max_paths=100, payment_target='synthetic.invalid:1', rounds=0, generated_per_round=1)
            with patch.object(runner, 'source_manifest', return_value={'src/paymentservice/charge.js': 'synthetic_hash'}), \
                 patch.object(runner, 'prepare_python', return_value=(None, [])), \
                 patch.object(runner, 'load_instrumented', return_value=(agent_module, None, None)), \
                 patch.object(runner.importlib, 'import_module', return_value=database), \
                 patch.object(runner, 'Bridge', FakeBridge), patch.object(runner, 'Ollama', FakeLLM), \
                 patch.object(runner, 'execute_case', side_effect=fake_execute), \
                 patch.object(runner.socket, 'gethostname', return_value='synthetic-unit-host'), \
                 patch.dict(runner.os.environ, {}, clear=True):
                code = asyncio.run(runner.run(args, suite=MetamorphicSuite()))
            report_path = next(args.output.glob('*/report.json'))
            report = json.loads(report_path.read_text())
            self.assertEqual(code, 0, report['metadata'].get('error'))
            self.assertEqual(report['summary'], {'pass': 14, 'fail': 0, 'error': 0})
            self.assertEqual(report['metamorphic']['summary'], {'pass': 7, 'fail': 0, 'inconclusive': 0, 'pending': 0})
            self.assertEqual(report['metadata']['test_mode'], 'payment_metamorphic')
            self.assertTrue(report['metadata']['source_unchanged'])
            self.assertTrue((report_path.parent/'metamorphic_pairs.json').exists())
            self.assertTrue((report_path.parent/'dashboard.html').exists())


if __name__ == '__main__':
    unittest.main()
