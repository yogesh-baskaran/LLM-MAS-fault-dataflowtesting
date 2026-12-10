"""Synthetic handoff evidence, not local execution of production agents."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import types
import unittest
from jsonschema import validate as validate_schema
from agents.shared import Runtime
from agents.system.cases import baseline_cases,SCHEMA
from agents.system.contracts import validate,summarize_boundaries,item_quantities
from dataflow.interagent_bridge import email_input,payment_input


def fixture():
    inputs={'currency':'USD','card_profile':'visa'}
    products={'P':{'price_usd':{'currency_code':'USD','units':10,'nanos':750000000}}}
    amount={'currency_code':'USD','units':15,'nanos':750000000}
    card={'credit_card_number':'[REDACTED]','credit_card_cvv':'[REDACTED]','credit_card_expiration_year':2030,'credit_card_expiration_month':12}
    order={'order_id':'O','shipping_tracking_id':'TEST-TRACK-001','shipping_cost':{'currency_code':'USD','units':5,'nanos':0},
           'shipping_address':{'city':'Montreal'},'items':[{'item':{'product_id':'P','quantity':1},'cost':products['P']['price_usd']}]}
    request={'email':'U@example.invalid','order':order}
    events=[]
    def event(actor,stage,data):events.append({'agent':actor,'stage':stage,'data':data,'time_ns':len(events)+1})
    event('recommendation','agent_input',{'user_id':'U','product_ids':['P']})
    event('recommendation','agent_output',{'recommended_product_ids':[]})
    event('recommendation','response',{'product_ids':[]})
    event('payment','request',{'request':{'amount':amount,'credit_card':card}})
    event('payment','agent_input',payment_input({'amount':amount,'credit_card':card}))
    event('payment','agent_output',{'result':{'data':{'success':True,'transaction_id':'TX'}},'persistence':{'verified':True,'expected_insertions':1}})
    event('payment','response',{'transaction_id':'TX'})
    event('emailservice','request',{'request':request})
    event('emailservice','agent_input',email_input(request))
    event('emailservice','agent_output',{'subject':'Order O','body':'Order O confirmed','llm_used':True})
    delivery=deepcopy(request);delivery['order']['shipping_cost']=amount
    calls=[{'method':'/hipstershop.EmailService/SendOrderConfirmation','request':delivery}]
    return dict(inputs=inputs,expected_items={'P':1},products=products,rates={'USD':1},response={'order':order},communication=events,
                service_calls=calls,tools=[{'data':{'tool':'get_cart','result':json.dumps({'user_id':'U','items':[{'product_id':'P','quantity':1}]})}},{'data':{'tool':'get_product','result':'{"id":"P"}'}}],order_rows=[{'user_id':'U'}],remaining={},user='U')


class InteragentTests(unittest.TestCase):
    def test_system_baselines_are_schema_valid_and_include_rejections(self):
        cases=baseline_cases()
        for case in cases:validate_schema(case['input'],SCHEMA)
        self.assertTrue(any(c['input']['card_profile']=='expired' for c in cases))
        self.assertTrue(any(not c['input']['product_indices'] for c in cases))

    def test_payment_mapping_preserves_amount_currency_and_card(self):
        request={'amount':{'currency_code':'CAD','units':2,'nanos':3},'credit_card':{'credit_card_number':'[REDACTED]','credit_card_expiration_year':2030}}
        mapped=payment_input(request)
        for key,value in {**request['amount'],**request['credit_card']}.items():self.assertEqual(mapped[key],value)
        request['amount']['units']='2'  # Protobuf JSON represents int64 as strings.
        self.assertEqual(payment_input(request)['units'],2)
        self.assertIsInstance(payment_input(request)['units'],int)

    def test_email_mapping_computes_total_from_real_items_and_shipping(self):
        value=fixture()['communication'][-2]['data']
        self.assertEqual(value['total'],15.75)
        self.assertEqual(value['items'][0]['product_id'],'P')
        self.assertEqual(value['items'][0]['quantity'],1)
        self.assertEqual(value['order_id'],'O')
        order=fixture()['response']['order'];order['items'][0]['item']['quantity']=2
        self.assertEqual(email_input({'email':'x@example.invalid','order':order})['total'],26.5)

    def test_actual_protobuf_content_gap_remains_a_failure(self):
        checks,boundaries=validate(**fixture())
        failures=[c['name'] for c in checks if not c['valid']]
        self.assertEqual(failures,['email_delivery_content'])
        content=next(b for b in boundaries if b['id']=='email_delivery_content')
        self.assertTrue(content['observed']);self.assertFalse(content['preserved'])

    def test_missing_payment_is_not_silently_filled_by_fixture(self):
        sample=fixture();sample['communication']=[e for e in sample['communication'] if e['agent']!='payment']
        checks,boundaries=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='one_payment_agent_attempt'))
        self.assertFalse(next(b['observed'] for b in boundaries if b['id']=='payment_amount'))

    def test_payment_amount_tampering_is_detected(self):
        sample=fixture()
        for e in sample['communication']:
            if e['agent']=='payment' and e['stage']=='request':e['data']['request']['amount']['units']=99
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='payment_amount'))

    def test_email_before_payment_is_a_workflow_violation(self):
        sample=fixture()
        for e in sample['communication']:
            if e['agent']=='emailservice' and e['stage']=='request':e['time_ns']=0
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='confirmation_after_payment'))

    def test_duplicate_payment_attempts_fail(self):
        sample=fixture();sample['communication'].append(deepcopy(next(e for e in sample['communication'] if e['agent']=='payment' and e['stage']=='request')))
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='one_payment_agent_attempt'))

    def test_empty_cart_requires_rejection_without_payment_and_failed_attempt_record(self):
        sample=fixture();sample.update(expected_items={},response=None,order_rows=[{'status':'FAILED'}],remaining={})
        sample['tools'][0]['data']['result']=json.dumps({'user_id':'U','items':[]})
        sample['communication']=[e for e in sample['communication'] if e['agent']=='recommendation']
        for e in sample['communication']:
            if e['stage']=='agent_input':e['data']['product_ids']=[]
            if e['stage']=='agent_output':e['data']['recommended_product_ids']=['P']
        checks,_=validate(**sample)
        self.assertTrue(all(c['valid'] for c in checks),checks)
        sample['response']={'order':{'order_id':'invented'}}
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='empty_order_rejected'))

    def test_expired_workflow_must_preserve_cart_and_skip_confirmation(self):
        sample=fixture();sample['inputs']['card_profile']='expired';sample.update(response=None,order_rows=[{'status':'FAILED'}],remaining={'P':1})
        sample['communication']=[e for e in sample['communication'] if e['agent']!='emailservice' and not(e['agent']=='payment' and e['stage']=='response')]
        for e in sample['communication']:
            if e['agent']=='payment' and e['stage']=='agent_output':
                e['data']={'result':{'data':{'success':False}},'persistence':{'verified':True,'expected_insertions':0}}
        checks,_=validate(**sample)
        self.assertTrue(all(c['valid'] for c in checks),checks)
        sample['remaining']={}
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='failed_checkout_preserves_cart'))

    def test_boundary_observation_is_separate_from_preservation(self):
        _,boundaries=validate(**fixture())
        report=summarize_boundaries([{'id':'T','execution':{'boundaries':boundaries}}])
        self.assertEqual(report['violations'],1)
        self.assertGreater(report['observed_candidates'],report['preserved_at_least_once'])
        self.assertIn('currency_input',report['unobserved'])

    def test_converted_workflow_requires_currency_agent_and_preserved_response(self):
        sample=fixture();sample['inputs']['currency']='CAD';sample['rates']['CAD']=1
        for e in sample['communication']:
            if e['agent']=='payment' and e['stage']=='request':e['data']['request']['amount']['currency_code']='CAD'
            if e['agent']=='payment' and e['stage']=='agent_input':e['data']['currency_code']='CAD'
        sample['response']['order']['shipping_cost']['currency_code']='CAD'
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='currency_input'))
        converted={'currency_code':'CAD','units':15,'nanos':750000000}
        sample['communication'] += [
            {'agent':'currency','stage':'request','data':{'request':{'from':{'currency_code':'USD','units':'15','nanos':750000000},'to_code':'CAD'}}},
            {'agent':'currency','stage':'agent_input','data':{'from_currency':'USD','units':15,'nanos':750000000,'to_currency':'CAD'}},
            {'agent':'currency','stage':'agent_output','data':{'result':{'data':converted},'checks':[{'valid':True}]}},
            {'agent':'currency','stage':'response','data':{**converted,'units':'15'}}]
        checks,_=validate(**sample)
        self.assertTrue(next(c['valid'] for c in checks if c['name']=='currency_input'))
        self.assertTrue(next(c['valid'] for c in checks if c['name']=='currency_output'))
        sample['communication'][-1]['data']['units']='999'
        checks,_=validate(**sample)
        self.assertFalse(next(c['valid'] for c in checks if c['name']=='currency_output'))

    def test_frame_names_do_not_collide_between_agent_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ['one.jsonl','two.jsonl']:
                (root/name).write_text(json.dumps({'test_id':'T','frame':'python:1','node':'N','phase':'node'})+'\n')
            rt=Runtime(types.SimpleNamespace(repo=root,runtime=root),{'event_files':['one.jsonl','two.jsonl'],'frame_namespace_by_file':True})
            rt.recorder=types.SimpleNamespace(events=[])
            events=rt.events('T')
            self.assertEqual(len({e['frame'] for e in events}),2)
            self.assertEqual(rt.events('other'),[])


if __name__=='__main__':unittest.main()
