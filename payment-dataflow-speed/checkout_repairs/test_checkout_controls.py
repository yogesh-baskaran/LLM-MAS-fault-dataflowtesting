"""Synthetic tests of the real contracts; no services, LLM, or application execution.

Load only the actual pure check/item_schema helpers from shared.py so these tests
can also run without grpc/Mongo installed. The contract logic itself is unchanged.
"""
import ast
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as NS, ModuleType
import unittest

ROOT=Path(__file__).resolve().parents[1]


def load_modules():
    shared_path=ROOT/'agents/shared.py'
    parsed=ast.parse(shared_path.read_text(encoding='utf-8'))
    helpers=ast.Module(body=[node for node in parsed.body if isinstance(node,ast.FunctionDef)
                            and node.name in {'check','item_schema'}],type_ignores=[])
    shared=ModuleType('agents.shared')
    exec(compile(helpers,str(shared_path),'exec'),shared.__dict__)
    previous=sys.modules.get('agents.shared')
    sys.modules['agents.shared']=shared
    loaded=[]
    try:
        for name in ['contracts','cases']:
            spec=importlib.util.spec_from_file_location('debug_control_'+name,ROOT/'agents/checkout'/f'{name}.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);loaded.append(module)
    finally:
        if previous is None:sys.modules.pop('agents.shared',None)
        else:sys.modules['agents.shared']=previous
    return loaded


contracts,cases=load_modules()


def fixture():
    response=NS(order=NS(order_id='synthetic-order',shipping_tracking_id='TEST-TRACK-001',
                        shipping_address=NS(city='Montreal'),
                        items=[NS(item=NS(product_id='product-a',quantity=2))]))
    tools=[{'data':{'tool':name,'error':'','result':result}} for name,result in [
        ('get_cart','{}'),('get_product','{"id":"product-a"}'),('empty_cart','{}')]]
    return dict(inputs={},response=response,expected_items={'product-a':2},products={},rates={},
                evidence=[{'method':'/EmailService/SendOrderConfirmation'}],tool_calls=tools,
                order_rows=[{'status':'SUCCESS'}])


class CheckoutContractControls(unittest.TestCase):
    def failed(self,arguments):
        return {item['name'] for item in contracts.validate(**arguments) if not item['valid']}

    def test_correct_evidence_passes_all_current_contracts(self):
        self.assertEqual(self.failed(fixture()),set())

    def test_wrong_quantity_is_detected(self):
        args=fixture();args['response'].order.items[0].item.quantity=1
        self.assertIn('returned_items_match_cart',self.failed(args))

    def test_missing_lookup_is_detected(self):
        args=fixture();args['tool_calls']=[e for e in args['tool_calls'] if e['data']['tool']!='get_product']
        self.assertIn('all_cart_products_looked_up',self.failed(args))

    def test_failed_lookup_does_not_count_as_success(self):
        args=fixture();args['tool_calls'][1]['data']['error']='lookup failed'
        self.assertIn('all_cart_products_looked_up',self.failed(args))

    def test_missing_email_is_detected(self):
        args=fixture();args['evidence']=[]
        self.assertIn('confirmation_service_called',self.failed(args))

    def test_missing_cart_clear_is_detected(self):
        args=fixture();args['tool_calls']=args['tool_calls'][:-1]
        self.assertIn('cart_emptied',self.failed(args))

    def test_wrong_tracking_is_detected(self):
        args=fixture();args['response'].order.shipping_tracking_id='invented'
        self.assertIn('shipment_tracking_matches_service',self.failed(args))

    def test_rejected_valid_cart_fails(self):
        args=fixture();args.update(response=None,order_rows=[{'status':'FAILED'}])
        self.assertIn('invalid_order_rejected',self.failed(args))

    def test_empty_cart_rejection_passes(self):
        args=fixture();args.update(response=None,expected_items={},order_rows=[{'status':'FAILED'}])
        self.assertEqual(self.failed(args),set())

    def test_duplicate_response_items_aggregate(self):
        args=fixture();args['response'].order.items=[NS(item=NS(product_id='product-a',quantity=1)) for _ in range(2)]
        self.assertEqual(self.failed(args),set())

    def test_each_scenario_has_control_and_challenge(self):
        all_cases=cases.baseline_cases();self.assertEqual(len(all_cases),10)
        for scenario in ['single','multiple','converted','empty','repeated_product']:
            pair=[case for case in all_cases if case['pair_id']==scenario]
            self.assertEqual({case['control_role'] for case in pair},{'control','challenge'})


if __name__=='__main__':unittest.main(verbosity=2)
