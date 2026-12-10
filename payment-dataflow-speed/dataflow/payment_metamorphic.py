"""Paired payment experiments. Only the existing SPEED runner executes agents.

Relationship oracles are deterministic; LLM explanations never set verdicts.
Public synthetic card profiles only; no fault injection or production edits.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import logging
import sys

from .common import redact, write_json
from .runner import compact_targets, create_parser, run


RELATIONS = {
    'query_rewording': 'Reword the query; preserve acceptance, amount and persistence.',
    'amount_increase': 'Increase units by one; both independent payments preserve their own amounts.',
    'expired_card': 'Change future expiry to expired; reject without a new successful record.',
    'unsupported_card': 'Replace a supported card with Amex; reject without a new successful record.',
    'negative_units': 'Change units to -1 and nanos to zero; reject under the nonnegative-payment contract.',
    'nanos_overflow': 'Change nanos to 1000000000; reject under the Money-format contract.',
    'independent_repeat': 'Repeat as a new independent payment; require distinct transactions and records.',
}
REJECTIONS = {'expired_card', 'unsupported_card', 'negative_units', 'nanos_overflow'}
SPEC_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['relation', 'card_profile', 'currency_code', 'units', 'nanos', 'targets'],
    'properties': {
        'relation': {'enum': list(RELATIONS)},
        'card_profile': {'enum': ['visa', 'mastercard']},
        'currency_code': {'enum': ['USD', 'CAD', 'EUR', 'GBP']},
        'units': {'type': 'integer', 'minimum': 1, 'maximum': 999999},
        'nanos': {'type': 'integer', 'minimum': 0, 'maximum': 999999999},
        'targets': {'type': 'array', 'maxItems': 20, 'items': {'type': 'string'}},
    },
}
GENERATION_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['pairs'],
                     'properties': {'pairs': {'type': 'array', 'minItems': 1, 'maxItems': 20, 'items': SPEC_SCHEMA}}}
ANALYSIS_SCHEMA = {'type': 'object', 'additionalProperties': False,
                   'required': ['verdict', 'explanation', 'evidence'],
                   'properties': {'verdict': {'enum': ['pass', 'fail', 'inconclusive']},
                                  'explanation': {'type': 'string', 'maxLength': 2000},
                                  'evidence': {'type': 'array', 'maxItems': 15, 'items': {'type': 'string'}}}}


def make_pair(spec, pair_id, origin):
    # Validate even deterministic specifications; transformations are bound here,
    # never accepted as arbitrary executable code or arbitrary LLM payloads.
    from jsonschema import validate
    validate(spec, SPEC_SCHEMA)
    relation = spec['relation']
    source = {key: spec[key] for key in ['card_profile', 'currency_code', 'units', 'nanos', 'targets']}
    source.update(id=pair_id+'_source', title=relation+' / source', expiry='future',
                  query='Process payment for this test order', origin=origin,
                  metamorphic_pair=pair_id, metamorphic_role='source')
    follow = deepcopy(source)
    follow.update(id=pair_id+'_followup', title=relation+' / follow-up', metamorphic_role='followup')
    if relation == 'query_rewording':
        follow['query'] = 'Please complete the payment for this test order using the supplied payment details.'
    elif relation == 'amount_increase':
        follow['units'] += 1
    elif relation == 'expired_card':
        follow['expiry'] = 'expired'
    elif relation == 'unsupported_card':
        follow['card_profile'] = 'amex'
    elif relation == 'negative_units':
        follow.update(units=-1, nanos=0)
    elif relation == 'nanos_overflow':
        follow['nanos'] = 1000000000
    return {'id': pair_id, 'relation': relation, 'description': RELATIONS[relation],
            'origin': origin, 'source_id': source['id'], 'followup_id': follow['id'],
            'source_case': source, 'followup_case': follow}


def outcome(test):
    """Read the actual final result, not the ordinary test's oracle verdict."""
    for cp in reversed(test.get('checkpoints', [])):
        if cp.get('step') == 'FINAL_ANSWER':
            return cp.get('data', {})
    for step in reversed(test.get('workflow', [])):
        if step.get('action', {}).get('tool') == 'charge_payment':
            return step.get('observation', {})
    return {}


def execution_checks(test):
    """Check actual RPC and Mongo evidence against each execution's own input."""
    final = outcome(test)
    success = final.get('success')
    persistence = test.get('persistence', {})
    calls = test.get('rpc_calls', [])
    payload = test.get('payload', {})
    checks = []
    def add(name, valid, expected=None, observed=None):
        checks.append({'name': name, 'valid': bool(valid), 'expected': expected, 'observed': observed})
    add('one_real_payment_rpc', len(calls) == 1 and calls[0].get('transport') == 'real_grpc', 1, len(calls))
    add('boolean_final_outcome', type(success) is bool, 'boolean', success)
    if calls:
        amount = calls[0].get('request', {}).get('amount', {})
        expected_amount = {key: payload.get(key) for key in ['currency_code', 'units', 'nanos']}
        add('rpc_preserves_input_amount', amount == expected_amount, expected_amount, amount)
        add('rpc_matches_final_outcome', (calls[0].get('status') == 'ok') is success,
            success, calls[0].get('status'))
    before, after = persistence.get('count_before'), persistence.get('count_after')
    delta = after-before if type(before) is int and type(after) is int else None
    add('persistence_verified', persistence.get('verified') is True, True, persistence.get('verified'))
    add('record_delta_matches_outcome', delta == (1 if success is True else 0), 1 if success is True else 0, delta)
    if success is True:
        record = persistence.get('record') or {}
        expected = {key: payload.get(key) for key in ['currency_code', 'units', 'nanos']}
        add('stored_amount_matches_input', all(record.get(k) == v for k, v in expected.items()),
            expected, {key: record.get(key) for key in expected})
        tx = final.get('transaction_id')
        add('transaction_identity_consistent', bool(tx) and bool(record.get('_id')) and
            record.get('transaction_id') == tx and bool(calls) and calls[0].get('transaction_id') == tx,
            tx, record.get('transaction_id'))
    return checks


def pair_coverage(coverage, source_id, followup_id):
    """Use the same static catalog for source, follow-up, union and added hits."""
    result = {}
    for key in ['definitions', 'uses', 'du_paths']:
        items = coverage.get(key, [])
        source = {item['id'] for item in items if source_id in item.get('tests', [])}
        follow = {item['id'] for item in items if followup_id in item.get('tests', [])}
        result[key] = {'total_candidates': len(items), 'source_covered': len(source),
                       'followup_covered': len(follow), 'pair_covered': len(source | follow),
                       'additional_followup_count': len(follow-source),
                       'additional_followup_ids': sorted(follow-source)}
    return result


def evaluate_pair(pair, tests, coverage):
    by_id = {test['id']: test for test in tests}
    result = {key: pair[key] for key in ['id', 'relation', 'description', 'origin', 'source_id', 'followup_id']}
    result.update(status='pending', checks=[], coverage=pair_coverage(coverage, pair['source_id'], pair['followup_id']))
    source, follow = by_id.get(pair['source_id']), by_id.get(pair['followup_id'])
    if source is None or follow is None:
        result['reason'] = 'Waiting for both recorded executions.'
        return result
    if any(t.get('status') == 'error' or t.get('error') for t in [source, follow]):
        result.update(status='inconclusive', reason='An execution errored; this is not a metamorphic violation.')
        return result
    if any(type(outcome(t).get('success')) is not bool or len(t.get('rpc_calls', [])) != 1 for t in [source, follow]):
        result.update(status='inconclusive', reason='Missing final outcome or unambiguous RPC execution evidence.')
        return result
    source_checks = execution_checks(source)
    result['checks'] = [{**c, 'name': 'source_'+c['name']} for c in source_checks]
    if outcome(source).get('success') is not True or not all(c['valid'] for c in source_checks):
        result.update(status='inconclusive', reason='The valid source payment did not establish the relation precondition.')
        return result
    result['checks'].extend({**c, 'name': 'followup_'+c['name']} for c in execution_checks(follow))
    accepted = outcome(follow).get('success') is True
    should_accept = pair['relation'] not in REJECTIONS
    result['checks'].append({'name': 'transformed_outcome_matches_relation', 'valid': accepted == should_accept,
                             'expected': should_accept, 'observed': accepted})
    if should_accept and accepted:
        source_tx, follow_tx = outcome(source).get('transaction_id'), outcome(follow).get('transaction_id')
        source_row, follow_row = source.get('persistence', {}).get('record') or {}, follow.get('persistence', {}).get('record') or {}
        result['checks'].append({'name': 'independent_transactions_and_records',
                                 'valid': bool(source_tx) and bool(follow_tx) and source_tx != follow_tx and
                                 bool(source_row.get('_id')) and bool(follow_row.get('_id')) and source_row['_id'] != follow_row['_id'],
                                 'expected': 'Distinct transaction IDs and MongoDB records',
                                 'observed': {'source': source_tx, 'followup': follow_tx}})
    result['status'] = 'pass' if all(c['valid'] for c in result['checks']) else 'fail'
    result['reason'] = 'Deterministic comparison of both executions; no LLM verdict used.'
    return result


class MetamorphicSuite:
    def __init__(self):
        self.pairs = []
        self.analysis = {}

    def metadata(self):
        return {'test_mode': 'payment_metamorphic', 'metamorphic_contract': RELATIONS,
                'metamorphic_limits': ['Independent requests, not retry/idempotency testing.',
                                       'Negative-unit rejection is an explicit nonnegative-payment test requirement.',
                                       'Relationship coverage is separate from statement-level DU coverage.',
                                       'No cross-execution or inter-agent DU-path coverage claim.']}

    def evaluate(self, pair, tests, coverage):
        return evaluate_pair(pair, tests, coverage)

    def generate(self, round_no, coverage, llm, generated_per_round):
        if round_no == 0:
            specs = [dict(relation=name, card_profile='visa', currency_code='USD', units=10, nanos=250000000, targets=[])
                     for name in RELATIONS]
        else:
            answer = llm.ask('metamorphic_generation:'+str(round_no),
                'Propose up to '+str(generated_per_round)+' paired payment specifications using the allowed relations. '
                'Every source must be a valid supported, future-expiry payment. The harness binds transformations; '
                'never provide card numbers, executable code, or arbitrary changes. Target IDs are intentions, not evidence. '
                'Diversify amount/currency/card and relations across rounds.\n'+json.dumps({
                    'relations': RELATIONS, 'uncovered_du_pairs': compact_targets(coverage),
                    'prior_pairs': [{key: p['source_case'].get(key) for key in ['card_profile', 'units', 'nanos', 'currency_code']} |
                                    {'relation': p['relation']} for p in self.pairs]}), GENERATION_SCHEMA)
            specs = answer['pairs'][:generated_per_round]
        cases = []
        valid_targets = {item['id'] for item in coverage.get('uses', [])}
        for index, spec in enumerate(specs, 1):
            pair = make_pair(spec, f'mr_r{round_no}_{index}_{spec["relation"]}',
                             'deterministic_baseline' if round_no == 0 else 'llm_generated')
            pair['invalid_target_ids'] = [target for target in spec['targets'] if target not in valid_targets]
            self.pairs.append(pair)
            cases.extend([pair['source_case'], pair['followup_case']])
        return cases

    def after_case(self, tests, coverage, llm):
        for pair in self.pairs:
            if pair['id'] in self.analysis:
                continue
            result = self.evaluate(pair, tests, coverage)
            if result['status'] == 'pending':
                continue
            endpoints = [test for test in tests if test['id'] in {pair['source_id'], pair['followup_id']}]
            evidence = [{key: test.get(key) for key in ['id', 'payload', 'status', 'checkpoints', 'rpc_calls', 'persistence', 'error', 'execution', 'service_evidence']}
                        for test in endpoints]
            try:
                answer = llm.ask('metamorphic_analysis:'+pair['id'],
                    'Explain this executed metamorphic pair using only the supplied evidence. '
                    'Distinguish an inconclusive execution/precondition from an observed relationship violation. '
                    'Do not claim coverage or a production defect beyond the measured scope.\n'+
                    json.dumps(redact({'relationship': result, 'executions': evidence})), ANALYSIS_SCHEMA)
                self.analysis[pair['id']] = {'status': 'completed', 'result': answer,
                                             'agrees_with_oracle': answer['verdict'] == result['status']}
            except Exception as error:
                self.analysis[pair['id']] = {'status': 'error', 'error': redact(str(error))}

    def enrich(self, report, out):
        pairs = [self.evaluate(pair, report['tests'], report['coverage']) for pair in self.pairs]
        for pair in pairs:
            pair['llm_analysis'] = self.analysis.get(pair['id'], {'status': 'pending'})
        report['metamorphic'] = {'summary': {status: sum(pair['status'] == status for pair in pairs)
                                            for status in ['pass', 'fail', 'inconclusive', 'pending']}, 'pairs': pairs,
                                'note': 'Test counts describe executions; relationship counts describe source/follow-up pairs.'}
        write_json(out/'metamorphic_pairs.json', report['metamorphic'])
        write_json(out/'metamorphic_specs.json', self.pairs)

    def exit_code(self, report):
        summary = report['metamorphic']['summary']
        if summary['pending'] or summary['inconclusive'] or any(
                self.analysis.get(pair['id'], {}).get('status') != 'completed' for pair in self.pairs):
            return 2
        return 1 if summary['fail'] or report['summary']['fail'] else 0


def main():
    parser = create_parser('Payment metamorphic experiments (SPEED)')
    args = parser.parse_args()
    if not 0 <= args.rounds <= 10 or not 1 <= args.generated_per_round <= 20 or args.max_paths < 1:
        parser.error('rounds=0..10, generated-per-round=1..20, max-paths>=1 required')
    logging.basicConfig(level=logging.WARNING)
    sys.exit(asyncio.run(run(args, suite=MetamorphicSuite())))


if __name__ == '__main__':
    main()
