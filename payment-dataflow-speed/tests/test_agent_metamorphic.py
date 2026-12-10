"""Synthetic oracle/runner checks. No actual agents, services or models execute."""
import asyncio
from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch
from jsonschema import ValidationError

from dataflow.agent_metamorphic import RELATIONS,AgentMetamorphicSuite,baseline_specs,make_pair,evaluate
from dataflow.coverage import build_coverage
from dataflow.suite import combine


def money_dict(value,currency='USD'):
    units=int(value);return dict(currency_code=currency,units=units,nanos=int((value-units)*10**9))


def synthetic_execution(agent,case):
    inputs=case['input'];checks=[{'name':'independent_contract','valid':True}];extras={}
    if agent=='cart':
        state={}
        for op in inputs['operations']:
            pid='P'+str(op['product_index'])
            if op['action']=='add':state[pid]=state.get(pid,0)+op['quantity']
            elif op['action']=='clear':state={}
        result=[{'user_id':case['id']+'_a','items':[dict(product_id=k,quantity=v) for k,v in state.items()]}]
    elif agent=='currency':
        value=Decimal(inputs['units'])+Decimal(inputs['nanos'])/Decimal(10**9)
        value*=dict(USD=Decimal(1),EUR=Decimal('0.9'),CAD=Decimal('1.3'))[inputs['to_currency']]
        result={'data':money_dict(value,inputs['to_currency'])}
    elif agent=='recommendation':
        excluded=['P'+str(i) for i in inputs['product_indices']]
        candidates=[p for p in ['P'+str(i) for i in range(9)] if p not in excluded]
        result={'input_product_ids':excluded,'recommended_product_ids':candidates[:5],'action':inputs['action']}
    elif agent=='emailservice':
        result={'email_type':inputs['email_type'],'subject':'Synthetic subject '+case['id'],'body':'Synthetic body '+case['id']}
        checks=[{'name':k,'valid':True} for k in ['llm_generation_completed','nonempty_subject','nonempty_body','order_id_in_generated_content']]
        extras['service_evidence']=[{'method':'/hipstershop.EmailService/SendOrderConfirmation','request':{'order':{
            'shipping_cost':money_dict(Decimal(inputs['total_cents'])/100),'items':[{} for _ in range(inputs['item_count'])]}}}]
    else:
        items={}
        for index in inputs['product_indices']:items['P'+str(index)]=items.get('P'+str(index),0)+inputs['quantity']
        result={'order':{'order_id':case['id']+'-order','items':[{'item':dict(product_id=k,quantity=v)} for k,v in items.items()]}}
        extras['order_records']=[{'_id':case['id']+'-record'}]
    return {'result':result,'checks':checks,**extras}


def synthetic_test(agent,case):
    execution=synthetic_execution(agent,case)
    return dict(id=case['id'],case=case,status='pass',error=None,execution=execution,
                rpc_calls=[{'transport':'real_grpc','status':'ok'}],service_evidence=execution.get('service_evidence',[]))


class AgentMetamorphicTests(unittest.TestCase):
    def pair(self,agent,relation=None):
        spec=next(s for s in baseline_specs(agent) if relation is None or s['relation']==relation)
        return make_pair(agent,spec,'synthetic_'+agent+'_'+spec['relation'],'deterministic_baseline')

    def executions(self,pair):return [synthetic_test(pair['agent'],pair[k]) for k in ['source_case','followup_case']]

    def test_all_fifteen_baseline_relations_accept_correct_synthetic_evidence(self):
        for agent in RELATIONS:
            for spec in baseline_specs(agent):
                with self.subTest(agent=agent,relation=spec['relation']):
                    pair=make_pair(agent,spec,'T_'+spec['relation'],'deterministic_baseline')
                    self.assertEqual(evaluate(pair,self.executions(pair),{})['status'],'pass')

    def test_baseline_generation_has_unique_adjacent_pairs(self):
        for agent in RELATIONS:
            suite=AgentMetamorphicSuite(agent);cases=suite.generate(0,{},None,1)
            self.assertEqual(len(cases),6)
            self.assertEqual(len({c['id'] for c in cases}),6)
            for i,pair in enumerate(suite.pairs):
                self.assertEqual(cases[2*i]['id'],pair['source_id']);self.assertEqual(cases[2*i+1]['id'],pair['followup_id'])
                self.assertLessEqual(len(pair['followup_id']),95)

    def test_sources_and_followups_do_not_share_mutable_state(self):
        pair=self.pair('cart');original=deepcopy(pair['source_case'])
        pair['followup_case']['input']['operations'][0]['quantity']=99
        self.assertEqual(pair['source_case'],original)

    def test_parameters_outside_bound_domain_are_rejected(self):
        spec=baseline_specs('cart')[0];spec['quantity']=100
        with self.assertRaises(ValidationError):make_pair('cart',spec,'bad','llm_generated')
        with self.assertRaises(ValueError):AgentMetamorphicSuite('system')

    def test_cart_wrong_final_state_is_detected(self):
        pair=self.pair('cart');tests=self.executions(pair);tests[1]['execution']['result'][0]['items'][0]['quantity']+=1
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_currency_wrong_scaling_and_wrong_zero_are_detected(self):
        for relation in ['linear_scale','zero_conversion','identity_increment']:
            pair=self.pair('currency',relation);tests=self.executions(pair);tests[1]['execution']['result']['data']['units']+=2
            self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_malformed_money_becomes_a_recorded_failure(self):
        pair=self.pair('currency','linear_scale');tests=self.executions(pair)
        tests[1]['execution']['result']['data']['units']='not_a_number'
        result=evaluate(pair,tests,{})
        self.assertEqual(result['status'],'fail')
        self.assertTrue(any(c['name']=='well_formed_relation_output' for c in result['checks']))

    def test_random_recommendations_need_not_match(self):
        pair=self.pair('recommendation');tests=self.executions(pair)
        tests[1]['execution']['result']['recommended_product_ids'].reverse()
        self.assertEqual(evaluate(pair,tests,{})['status'],'pass')

    def test_recommendation_contract_failure_cannot_be_hidden_by_equal_counts(self):
        pair=self.pair('recommendation');tests=self.executions(pair)
        tests[1]['execution']['checks'].append({'name':'input_products_excluded','valid':False})
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_identical_email_loss_does_not_pass_the_item_relation(self):
        pair=self.pair('emailservice','add_item');tests=self.executions(pair)
        for test in tests:test['service_evidence'][0]['request']['order']['items']=[]
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_truncated_email_totals_fail_fractional_relation(self):
        pair=self.pair('emailservice','fractional_total');tests=self.executions(pair)
        tests[1]['service_evidence'][0]['request']['order']['shipping_cost']['nanos']=0
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_email_text_variation_is_not_exact_compared(self):
        pair=self.pair('emailservice','email_type');tests=self.executions(pair)
        tests[1]['execution']['result']['body']='Different valid generated update text'
        self.assertEqual(evaluate(pair,tests,{})['status'],'pass')

    def test_relation_pass_does_not_override_ordinary_contract_failure(self):
        pair=self.pair('emailservice','email_type');suite=AgentMetamorphicSuite('emailservice');suite.pairs=[pair]
        tests=self.executions(pair);tests[0]['status']='fail'
        suite.analysis[pair['id']]={'status':'completed'}
        with tempfile.TemporaryDirectory() as directory:
            report={'tests':tests,'coverage':{},'summary':{'fail':1}}
            suite.enrich(report,Path(directory))
            self.assertEqual(report['metamorphic']['pairs'][0]['status'],'pass')
            self.assertEqual(suite.exit_code(report),1)

    def test_checkout_missing_tool_execution_does_not_pass(self):
        pair=self.pair('checkout');tests=self.executions(pair)
        for test in tests:test['execution']['checks'].append({'name':'native_checkout_used_tools','valid':False})
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_checkout_reused_order_identity_fails(self):
        pair=self.pair('checkout','independent_order');tests=self.executions(pair)
        tests[1]['execution']['result']['order']['order_id']=tests[0]['execution']['result']['order']['order_id']
        self.assertEqual(evaluate(pair,tests,{})['status'],'fail')

    def test_errors_or_missing_execution_evidence_are_inconclusive(self):
        for agent in RELATIONS:
            pair=self.pair(agent);tests=self.executions(pair)
            self.assertEqual(evaluate(pair,tests[:1],{})['status'],'pending')
            tests[1]['rpc_calls']=[]
            self.assertEqual(evaluate(pair,tests,{})['status'],'inconclusive')
            tests=self.executions(pair);tests[1]['status']='error'
            self.assertEqual(evaluate(pair,tests,{})['status'],'inconclusive')

    def test_llm_parameters_are_transformed_by_the_harness(self):
        class FakeLLM:
            def ask(self,*args):return {'pairs':[dict(relation='linear_scale',units=7,nanos=3,target='CAD')]}
        suite=AgentMetamorphicSuite('currency');cases=suite.generate(1,build_coverage([],[]),FakeLLM(),1)
        self.assertEqual(cases[0]['input']['units'],7);self.assertEqual(cases[1]['input']['units'],14)
        self.assertEqual(cases[1]['input']['nanos'],6)

    def test_combined_report_preserves_agent_pairs_and_counts(self):
        reports={}
        for agent in ['cart','currency']:
            pair=self.pair(agent)
            reports[agent]={'metadata':{},'tests':[],'coverage':build_coverage([],[]),'sources':{},
                            'metamorphic':{'pairs':[evaluate(pair,self.executions(pair),{})]}}
        report=combine(reports,{})
        self.assertEqual(report['metamorphic']['summary']['pass'],2)
        self.assertEqual({p['agent'] for p in report['metamorphic']['pairs']},{'cart','currency'})

    def test_worker_executes_bound_pairs_without_renaming_pair_ids(self):
        from dataflow import agent_worker as worker
        original_import=worker.importlib.import_module
        class FakeRuntime:
            def __init__(self,args,scope):self.repo=args.repo;self.catalogs=[];self.sources={};self.rpc_calls=[];self.checkpoints=[]
            def prepare(self):pass
            def start_case(self,test_id):self.rpc_calls=[];self.checkpoints=[]
            def events(self,test_id):return [{'node':'synthetic_only','test_id':test_id,'frame':'fake','phase':'node'}]
            def evidence(self):return []
            def close(self):pass
        class FakeAdapter:
            def __init__(self,runtime):self.rt=runtime
            def execute(self,case):
                self.rt.rpc_calls=[{'transport':'real_grpc','status':'ok'}]
                return synthetic_execution('cart',case)
        class FakeLLM:
            def __init__(self,*args):self.calls=[];self.actions={}
            def provenance(self):return {'execution':'SYNTHETIC_UNIT_TEST'}
            def ask(self,purpose,prompt,schema):
                if purpose.startswith('workflow:'):
                    index=self.actions.get(purpose,0);self.actions[purpose]=index+1
                    return {'tool':['execute','inspect','finish'][index],'reason':'Synthetic'}
                return {'verdict':'pass','explanation':'Synthetic','evidence':[],'last_known_well':None,'first_deviation':None}
        def imports(name):return types.SimpleNamespace(Adapter=FakeAdapter) if name=='agents.cart.adapter' else original_import(name)
        previous=Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            args=worker.parser().parse_args(['--agent','cart','--repo',str(root),'--output',str(root/'out'),
                '--runtime',str(root),'--active-test',str(root/'active.txt'),'--rounds','0','--metamorphic'])
            try:
                with patch.object(worker,'Runtime',FakeRuntime),patch.object(worker,'Ollama',FakeLLM), \
                     patch.object(worker.importlib,'import_module',side_effect=imports), \
                     patch.dict(os.environ,{'SLURM_JOB_ID':'SYNTHETIC_UNIT_TEST'}), \
                     patch.object(worker.socket,'gethostname',return_value='synthetic-unit-host'):
                    code=worker.run(args)
            finally:os.chdir(previous)
            self.assertEqual(code,0)
            report=json.loads((root/'out/report.json').read_text())
            self.assertEqual(report['metamorphic']['summary']['pass'],3)
            self.assertEqual(len(report['tests']),6)
            self.assertTrue(all(p['source_id'] in {t['id'] for t in report['tests']} for p in report['metamorphic']['pairs']))


if __name__=='__main__':unittest.main()
