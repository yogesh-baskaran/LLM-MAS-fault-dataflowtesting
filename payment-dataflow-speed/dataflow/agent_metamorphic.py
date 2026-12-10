"""Bound transformations and deterministic per-agent metamorphic oracles.

All real execution remains in agent_worker and the existing original-agent
adapters. Recommendations and generated text are never compared for equality.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import importlib

from jsonschema import validate
from agents.shared import item_schema, money
from dataflow.payment_metamorphic import MetamorphicSuite, pair_coverage
from dataflow.runner import compact_targets
import json

RELATIONS = {
    'cart': {'split_addition':'Split and combined additions produce the same quantities.',
             'reorder_additions':'Reorder independent product additions; preserve final cart.',
             'clear_idempotence':'Clearing an already empty cart preserves emptiness.'},
    'currency': {'identity_increment':'Identity conversion preserves each amount and a one-unit increment.',
                 'linear_scale':'Doubling the input doubles converted money within rounding tolerance.',
                 'zero_conversion':'Changing the amount to zero produces zero in the target currency.'},
    'emailservice': {'fractional_total':'Increase total by 75 cents; delivery preserves both totals and their difference.',
                     'add_item':'Add one item; delivered item counts match each input.',
                     'email_type':'Change confirmation to update; preserve the requested type without exact text matching.'},
    'recommendation': {'context_permutation':'Reorder context; preserve eligibility and response count, not random IDs.',
                       'duplicate_context':'Duplicate context; preserve eligibility and response count.',
                       'get_vs_explain':'Change action; both results respect the same recommendation constraints.'},
    'checkout': {'item_permutation':'Reorder products; preserve returned product quantities.',
                 'equivalent_quantities':'Duplicate product entries and one combined quantity produce equivalent orders.',
                 'independent_order':'Repeat inputs as an independent order with its own order ID and stored record.'},
}


def spec_schema(agent):
    fields={'relation':{'enum':list(RELATIONS[agent])}}
    if agent=='cart':fields.update(quantity={'type':'integer','minimum':1,'maximum':4},product_index={'type':'integer','minimum':0,'maximum':2})
    elif agent=='currency':fields.update(units={'type':'integer','minimum':1,'maximum':1000},nanos={'type':'integer','minimum':0,'maximum':400000000},target={'enum':['CAD','EUR']})
    elif agent=='emailservice':fields.update(total_cents={'type':'integer','minimum':100,'maximum':50000})
    else:fields.update(product_index={'type':'integer','minimum':0,'maximum':2})
    return item_schema(fields)


def baseline_specs(agent):
    values={'cart':dict(quantity=2,product_index=0),'currency':dict(units=10,nanos=250000000,target='EUR'),
            'emailservice':dict(total_cents=1000),'recommendation':dict(product_index=0),'checkout':dict(product_index=0)}[agent]
    return [dict(relation=relation,**values) for relation in RELATIONS[agent]]


def make_pair(agent, spec, pair_id, origin):
    validate(spec,spec_schema(agent));relation=spec['relation'];index=spec.get('product_index',0)
    if agent=='cart':
        q=spec['quantity']
        def op(action,product=index,quantity=1):return dict(action=action,user='a',product_index=product,quantity=quantity)
        if relation=='split_addition':
            source={'operations':[op('add',quantity=q),op('add',quantity=q+1),op('get')]}
            follow={'operations':[op('add',quantity=2*q+1),op('get')]}
        elif relation=='reorder_additions':
            additions=[op('add',quantity=q),op('add',(index+1)%3,q+1)]
            source={'operations':additions+[op('get')]};follow={'operations':list(reversed(additions))+[op('get')]}
        else:
            source={'operations':[op('add',quantity=q),op('get'),op('clear'),op('get')]}
            follow={'operations':[op('add',quantity=q),op('get'),op('clear'),op('clear'),op('get')]}
    elif agent=='currency':
        source=dict(action='convert',from_currency='USD',to_currency=spec['target'],units=spec['units'],nanos=spec['nanos'])
        follow=deepcopy(source)
        if relation=='identity_increment':source['to_currency']=follow['to_currency']='USD';follow['units']+=1
        elif relation=='linear_scale':follow.update(units=source['units']*2,nanos=source['nanos']*2)
        else:follow.update(units=0,nanos=0)
    elif agent=='emailservice':
        source=dict(user_name='Alice',email_type='order_confirmation',total_cents=spec['total_cents'],item_count=1)
        follow=deepcopy(source)
        if relation=='fractional_total':follow['total_cents']+=75
        elif relation=='add_item':follow['item_count']+=1
        else:follow['email_type']='order_update'
    elif agent=='recommendation':
        source=dict(action='get_recommendations',product_indices=[index,(index+1)%3]);follow=deepcopy(source)
        if relation=='context_permutation':follow['product_indices'].reverse()
        elif relation=='duplicate_context':follow['product_indices'].append(index)
        else:follow['action']='explain_recommendations'
    else:
        source=dict(product_indices=[index],quantity=1,currency='USD');follow=deepcopy(source)
        if relation=='item_permutation':
            source['product_indices']=[index,(index+1)%3];follow['product_indices']=list(reversed(source['product_indices']))
        elif relation=='equivalent_quantities':source['product_indices']=[index,index];follow['quantity']=2
    schema=importlib.import_module('agents.'+agent+'.cases').SCHEMA
    validate(source,schema);validate(follow,schema)
    def case(role,inputs):
        return dict(id=pair_id+'_'+role,title=relation+' / '+role,input=deepcopy(inputs),origin=origin,targets=[],
                    metamorphic_pair=pair_id,metamorphic_role=role)
    source_case,follow_case=case('source',source),case('followup',follow)
    return dict(id=pair_id,agent=agent,relation=relation,description=RELATIONS[agent][relation],origin=origin,
                source_id=source_case['id'],followup_id=follow_case['id'],source_case=source_case,followup_case=follow_case)


def result(test):return test.get('execution',{}).get('result')


def evaluate(pair,tests,coverage):
    by_id={t['id']:t for t in tests}
    row={key:pair[key] for key in ['id','agent','relation','description','origin','source_id','followup_id']}
    row.update(status='pending',checks=[],coverage=pair_coverage(coverage,pair['source_id'],pair['followup_id']))
    a,b=by_id.get(pair['source_id']),by_id.get(pair['followup_id'])
    if a is None or b is None:row['reason']='Waiting for both executions.';return row
    if any(t.get('status')=='error' or t.get('error') for t in [a,b]):
        row.update(status='inconclusive',reason='Execution error; not a relationship violation.');return row
    if any(result(t) is None or not any(c.get('transport')=='real_grpc' for c in t.get('rpc_calls',[])) for t in [a,b]):
        row.update(status='inconclusive',reason='Missing result or real RPC evidence.');return row
    agent,relation=pair['agent'],pair['relation'];checks=row['checks']
    def add(name,valid,expected=None,observed=None):checks.append(dict(name=name,valid=bool(valid),expected=expected,observed=observed))
    def contract(test,names=None):
        actual=test.get('execution',{}).get('checks',[])
        if names is None:return bool(actual) and all(c.get('valid') is True for c in actual)
        return all(any(c.get('name')==name and c.get('valid') is True for c in actual) for name in names)
    try:
        if agent in {'cart','currency','recommendation','checkout'}:
            add('source_independent_contract',contract(a));add('followup_independent_contract',contract(b))
        if agent=='cart':
            def final_cart(t):
                snapshots=result(t)
                if not isinstance(snapshots,list) or not snapshots:raise ValueError('Missing cart snapshots')
                return {i['product_id']:i['quantity'] for i in snapshots[-1].get('items',[])}
            left,right=final_cart(a),final_cart(b)
            add('final_cart_equivalence',left==right,left,right)
            if relation=='clear_idempotence':add('both_carts_empty',left==right=={})
        elif agent=='currency':
            left,right=result(a)['data'],result(b)['data'];x,y=money(left),money(right)
            add('target_currency_invariant',left['currency_code']==right['currency_code']==a['case']['input']['to_currency'])
            if relation=='linear_scale':add('proportional_amount',abs(y-2*x)<=Decimal('0.000003'),str(2*x),str(y))
            elif relation=='zero_conversion':add('zero_maps_to_zero',y==0,'0',str(y))
            else:
                add('identity_preserves_source',x==money(a['case']['input']))
                add('identity_preserves_followup',y==money(b['case']['input']))
                add('one_unit_increment',y-x==1,'1',str(y-x))
        elif agent=='recommendation':
            left,right=result(a),result(b)
            add('same_excluded_context',set(left['input_product_ids'])==set(right['input_product_ids']))
            add('same_response_count',len(left['recommended_product_ids'])==len(right['recommended_product_ids']))
            for role,value in [('source',left),('followup',right)]:
                ids=value['recommended_product_ids']
                add(role+'_no_duplicates',len(ids)==len(set(ids)))
                add(role+'_context_excluded',not(set(ids)&set(value['input_product_ids'])))
            # Exact randomized recommendations may legitimately differ.
        elif agent=='emailservice':
            required=['llm_generation_completed','nonempty_subject','nonempty_body','order_id_in_generated_content']
            add('source_generation_evidence',contract(a,required));add('followup_generation_evidence',contract(b,required))
            def delivery(t):
                calls=[c for c in t.get('service_evidence',[]) if c.get('method','').endswith('/SendOrderConfirmation')]
                add(t['id']+'_one_delivery',len(calls)==1,1,len(calls))
                return calls[0].get('request',{}).get('order',{}) if calls else {}
            left,right=delivery(a),delivery(b)
            if relation=='fractional_total':
                x,y=money(left.get('shipping_cost',{})),money(right.get('shipping_cost',{}))
                add('source_total_preserved',x==Decimal(a['case']['input']['total_cents'])/100)
                add('followup_total_preserved',y==Decimal(b['case']['input']['total_cents'])/100)
                add('75_cent_difference',y-x==Decimal('0.75'),'0.75',str(y-x))
            elif relation=='add_item':
                x,y=len(left.get('items',[])),len(right.get('items',[]))
                add('source_items_preserved',x==a['case']['input']['item_count'])
                add('followup_items_preserved',y==b['case']['input']['item_count'])
                add('one_item_added',y-x==1,1,y-x)
            else:
                add('source_email_type',result(a).get('email_type')==a['case']['input']['email_type'])
                add('followup_email_type',result(b).get('email_type')==b['case']['input']['email_type'])
        else:
            left,right=result(a)['order'],result(b)['order']
            def quantities(order):return {r['item']['product_id']:r['item']['quantity'] for r in order.get('items',[])}
            add('equivalent_order_items',quantities(left)==quantities(right),quantities(left),quantities(right))
            add('independent_order_ids',bool(left.get('order_id')) and bool(right.get('order_id')) and left['order_id']!=right['order_id'])
            rowsa,rowsb=a['execution'].get('order_records',[]),b['execution'].get('order_records',[])
            add('independent_order_records',len(rowsa)==len(rowsb)==1 and bool(rowsa[0].get('_id')) and
                bool(rowsb[0].get('_id')) and rowsa[0]['_id']!=rowsb[0]['_id'])
    except (KeyError,TypeError,ValueError,IndexError,InvalidOperation,AttributeError) as error:
        # RPC execution did occur; malformed/missing output violates the selected
        # agent contract. No fabricated comparison or matching empty defaults.
        add('well_formed_relation_output',False,'Required output fields',str(error))
    row.update(status='pass' if checks and all(c['valid'] for c in checks) else 'fail',
               reason='Deterministic relation checks; individual contract results remain separately visible.')
    return row


class AgentMetamorphicSuite(MetamorphicSuite):
    def __init__(self,agent):
        if agent not in RELATIONS:raise ValueError('Unsupported agent metamorphic mode: '+agent)
        super().__init__();self.agent=agent

    def metadata(self):
        return dict(test_mode=self.agent+'_metamorphic',metamorphic_contract=RELATIONS[self.agent],
                    metamorphic_limits=['Independent executions use distinct test/user/order IDs.',
                                        'Text and randomized recommendations are not required to match exactly.',
                                        'Passing a relation does not override a failed individual contract.',
                                        'Checkout uses the payment-success fixture; no payment validation.',
                                        'Statement DU coverage is bounded and intraprocedural; no full-system claim.'])

    def evaluate(self,pair,tests,coverage):return evaluate(pair,tests,coverage)

    def generate(self,round_no,coverage,llm,generated_per_round):
        if round_no==0:specs=baseline_specs(self.agent)
        else:
            schema=item_schema({'pairs':{'type':'array','minItems':1,'maxItems':20,'items':spec_schema(self.agent)}})
            answer=llm.ask('metamorphic_generation:'+self.agent+':'+str(round_no),
                'Generate up to '+str(generated_per_round)+' diverse metamorphic specifications. '
                'Only select allowed relations and parameters; the harness constructs immutable source/follow-up inputs. '
                'No code, fault injection or invented execution evidence. Targets are measured separately.\n'+
                json.dumps({'agent':self.agent,'relations':RELATIONS[self.agent],'uncovered':compact_targets(coverage),
                            'prior_relations':[p['relation'] for p in self.pairs]}),schema)
            specs=answer['pairs'][:generated_per_round]
        cases=[]
        for index,spec in enumerate(specs,1):
            pair=make_pair(self.agent,spec,f'mr_{self.agent}_r{round_no}_{index}_{spec["relation"]}',
                           'deterministic_baseline' if round_no==0 else 'llm_generated')
            self.pairs.append(pair);cases.extend([pair['source_case'],pair['followup_case']])
        return cases
