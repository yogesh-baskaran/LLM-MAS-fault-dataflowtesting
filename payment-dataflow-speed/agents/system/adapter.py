from datetime import datetime,timezone
import grpc
from pymongo import MongoClient
from agents.shared import checkpoint, check, load_products, protobuf_dict, read_events
from .contracts import validate,item_quantities
from checkout_repairs.oracles import calculation_checks
import json


class Adapter:
    def __init__(self,runtime):
        self.rt=runtime;runtime.load_proto()
        self.cart=runtime.stub('CartService',runtime.args.cart_port)
        self.checkout=runtime.stub('CheckoutService',runtime.args.checkout_port)
        self.recommendation=runtime.stub('RecommendationService',runtime.args.phase2_recommendation_port)
        self.products={p['id']:p for p in load_products(runtime.repo)};self.ids=list(self.products)
        self.rates=json.loads((runtime.repo/'src/currencyservice/data/currency_conversion.json').read_text())
        self.mongo=MongoClient(runtime.args.mongo_uri,serverSelectionTimeoutMS=10000);self.mongo.admin.command('ping')

    def execute(self,case):
        rt=self.rt;pb=rt.pb;inputs=case['input'];user=rt.test_id;expected={}
        rt.checkpoints=[checkpoint('WORKFLOW_START',case['input'],[check('phase2_no_faults',True)])]
        for index in inputs['product_indices']:
            pid=self.ids[index%len(self.ids)];expected[pid]=expected.get(pid,0)+inputs['quantity']
            rt.call(self.cart,'AddItem',pb.AddItemRequest(user_id=user,item=pb.CartItem(product_id=pid,quantity=inputs['quantity'])))
        rt.call(self.recommendation,'ListRecommendations',pb.ListRecommendationsRequest(user_id=user,product_ids=list(expected)))
        year=datetime.now(timezone.utc).year+(-1 if inputs['card_profile']=='expired' else 2)
        request=pb.PlaceOrderRequest(user_id=user,user_currency=inputs['currency'],email=user+'@example.invalid',
            address=pb.Address(street_address='1 Test Street',city='Montreal',state='QC',country='CA',zip_code=12345),
            credit_card=pb.CreditCardInfo(credit_card_number='4111111111111111',credit_card_cvv=123,
                                         credit_card_expiration_year=year,credit_card_expiration_month=12))
        response=None;rpc_failure=None
        try:response=protobuf_dict(rt.call(self.checkout,'PlaceOrder',request))
        except grpc.RpcError as error:
            if error.code() in {grpc.StatusCode.UNAVAILABLE,grpc.StatusCode.DEADLINE_EXCEEDED}:raise
            if error.code() not in {grpc.StatusCode.INVALID_ARGUMENT,grpc.StatusCode.FAILED_PRECONDITION,grpc.StatusCode.INTERNAL}:raise
            rpc_failure={'code':error.code().name,'details':error.details()}
        remaining=protobuf_dict(rt.call(self.cart,'GetCart',pb.GetCartRequest(user_id=user)))
        rows=list(self.mongo.checkout_agent_db.orders.find({'user_id':user},{'_id':1,'user_id':1,'status':1}))
        communication=[]
        for name in ['payment','currency','emailservice','recommendation']:
            communication.extend(read_events(rt.args.runtime/('bridge-'+name)/'communication.jsonl',user))
        communication.sort(key=lambda e:e['time_ns'])
        tools=[e for e in read_events(rt.args.runtime/'checkout/events.jsonl',user) if e.get('phase')=='checkpoint']
        checks,boundaries=validate(inputs,expected,self.products,self.rates,response,communication,rt.evidence(),tools,rows,
                                   item_quantities(remaining.get('items',[])),user)
        if expected and inputs['card_profile']!='expired':
            checks.append(check('checkout_response_success',response is not None,True,rpc_failure))
            checks.extend(calculation_checks(inputs,expected,self.products,self.rates,tools,(response or {}).get('order')))
        for boundary in boundaries:
            rt.checkpoints.append(checkpoint('HANDOFF_'+boundary['id'],boundary,[check(boundary['id'],boundary['observed'] and boundary['preserved'] is True)]))
        rt.checkpoints.append(checkpoint('WORKFLOW_COMPLETE',response or {'rejected':True},checks))
        return {'result':response or {'rejected':True,'rpc_failure':rpc_failure},'checks':checks,'communication':communication,
                'boundaries':boundaries,'fixtures':['catalog','shipping'],'tool_calls':tools,
                'correlation':'Sequential workflow ID; metadata where available, active-test fallback otherwise',
                'routing':'Checkout service RPCs enter original payment/currency/email agents via test-only gateways'}

    def close(self):self.mongo.close()
