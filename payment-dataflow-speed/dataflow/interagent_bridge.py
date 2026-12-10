"""Test-only gRPC gateways into original agents, each in its own process.

Checkout's native endpoints are redirected only by the phase-2 launch script.
These gateways are adaptations, not production endpoints or payment fixtures.
"""
from __future__ import annotations
import argparse
import asyncio
from concurrent import futures
from decimal import Decimal
import importlib
import json
import os
from pathlib import Path
import threading
import time
import uuid

import grpc
from agents.shared import Runtime, money, protobuf_dict
from dataflow.common import now, redact, write_json


def payment_input(request):
    amount=request['amount']
    return {'query': 'Process the payment requested by checkout',
            **amount, 'units':int(amount['units']), 'nanos':int(amount.get('nanos',0)), **request['credit_card']}


def email_input(request):
    order = request['order']
    # OrderItem.cost is a unit price. Never substitute fixture items/amounts.
    total = money(order.get('shipping_cost', {}))
    items = []
    currency = order.get('shipping_cost', {}).get('currency_code', 'USD')
    for row in order.get('items', []):
        item = row['item'];price = money(row['cost'])
        total += price*item['quantity']
        items.append({'product_id': item['product_id'], 'name': item['product_id'],
                      'quantity': item['quantity'], 'price': str(price)})
    return {'email_type': 'order_confirmation', 'email': request['email'], 'order_id': order['order_id'],
            'items': items, 'total': float(total), 'currency_code': currency,
            'shipping_address': order.get('shipping_address', {}),
            'shipping_tracking_id': order.get('shipping_tracking_id', '')}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--agent', choices=['payment','currency','emailservice','recommendation'], required=True)
    for name in ['repo','runtime','active-test']:p.add_argument('--'+name, type=Path, required=True)
    for name,default in [('port',50071),('payment-port',50061),('currency-port',50063),('email-port',50064),('recommendation-port',50065)]:
        p.add_argument('--'+name, type=int, default=default)
    p.add_argument('--mongo-uri', required=True);p.add_argument('--database', required=True)
    p.add_argument('--model', required=True);p.add_argument('--ollama-url', required=True)
    p.add_argument('--rpc-timeout', type=int, default=900)
    args = p.parse_args()
    if not os.getenv('SLURM_JOB_ID'):raise RuntimeError('Phase-2 agents require a compute allocation')
    os.environ.update(FAULT_MODE='NONE', BOUNDARY_EVENTS_ENABLED='0', PYTHONDONTWRITEBYTECODE='1',
                      MONGO_URI=args.mongo_uri, MONGO_DB_NAME=args.database,
                      USE_LLM='true', MODEL_NAME=args.model, OLLAMA_BASE_URL=args.ollama_url,
                      EMAILSERVICE_HOST='127.0.0.1', EMAILSERVICE_PORT=str(args.email_port))
    os.environ.pop('BOUNDARY_EVENTS_FILE', None)
    scope = json.loads((Path(__file__).parent.parent/'agents'/args.agent/'scope.json').read_text())
    rt = Runtime(args, scope);rt.prepare()
    directory = args.runtime/('bridge-'+args.agent);directory.mkdir(parents=True, exist_ok=True)
    # Redirect original token logs away from the application's directory.
    os.chdir(directory)
    write_json(directory/'catalog.json', rt.catalogs)
    bridge = collection = database_client = graph = adapter = None
    loop = None;loop_thread = None
    if args.agent == 'payment':
        from dataflow.runner import load_instrumented, Bridge
        module, _, _ = load_instrumented(args.repo, rt.recorder, [(name,code) for name,_,code in rt.prepared])
        rt.load_proto();bridge = Bridge('127.0.0.1:'+str(args.payment_port));module.charge_payment = bridge.charge
        agent = module.PaymentAgent()
        database = importlib.import_module('app.database');collection = database.transactions_collection;database_client = database.client
        loop = asyncio.new_event_loop();loop_thread = threading.Thread(target=loop.run_forever, daemon=True);loop_thread.start()
        async def ping():await database_client.admin.command('ping')
        asyncio.run_coroutine_threadsafe(ping(), loop).result(timeout=30)
    elif args.agent == 'emailservice':
        modules = rt.load_python('emailserviceagent');rt.load_proto();graph = modules['app.graph'].build_graph()
    else:
        adapter = importlib.import_module('agents.'+args.agent+'.adapter').Adapter(rt)
    pb, rpc = rt.pb, rt.stubs

    def record(test_id, span, stage, data, correlation):
        value = {'test_id': test_id, 'span_id': span, 'agent': args.agent, 'phase': 'handoff',
                 'stage': stage, 'timestamp': now(), 'time_ns': time.time_ns(),
                 'correlation_source': correlation, 'data': redact(data)}
        with (directory/'communication.jsonl').open('a', encoding='utf-8') as stream:stream.write(json.dumps(value, default=str)+'\n')

    class PaymentDeclined(Exception):pass

    def invoke(method, request, context, operation):
        supplied = dict(context.invocation_metadata()).get('x-dataflow-test-id')
        test_id = supplied or (args.active_test.read_text().strip() if args.active_test.exists() else '')
        if not test_id or not all(c.isalnum() or c in '_-' for c in test_id):
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, 'Missing test correlation ID')
        correlation = 'metadata' if supplied else 'sequential_active_test'
        span = uuid.uuid4().hex;rt.start_case(test_id)
        event_start = len(rt.recorder.events)
        record(test_id, span, 'request', {'method': method, 'request': protobuf_dict(request)}, correlation)
        try:
            response = operation(request, lambda stage,data: record(test_id,span,stage,data,correlation))
            record(test_id,span,'response',protobuf_dict(response),correlation)
            return response
        except Exception as error:
            record(test_id,span,'error',{'type': type(error).__name__, 'message': str(error)},correlation)
            if isinstance(error,PaymentDeclined):context.abort(grpc.StatusCode.FAILED_PRECONDITION,str(error))
            if isinstance(error, grpc.RpcError):raise
            context.abort(grpc.StatusCode.INTERNAL, 'Agent gateway execution failed; inspect correlated gateway log')
        finally:
            with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:
                for event in rt.recorder.events[event_start:]:stream.write(json.dumps(event)+'\n')

    class Payment(rpc.PaymentServiceServicer):
        def Charge(self, request, context):
            def operation(request, emit):
                from dataflow.runner import verify_persistence
                payload = payment_input(protobuf_dict(request));emit('agent_input',payload)
                bridge.test_id = rt.test_id
                async def charge():
                    before = await collection.count_documents({})
                    result = await agent.run(**payload)
                    persistence = await verify_persistence(collection,result,payload,before)
                    return result,persistence
                result,persistence = asyncio.run_coroutine_threadsafe(charge(),loop).result(timeout=args.rpc_timeout)
                emit('agent_output',{'result':result,'persistence':persistence})
                if result.get('data',{}).get('success') is not True:
                    # A normal rejected payment remains a rejection at checkout.
                    raise PaymentDeclined('PaymentAgent rejected payment')
                return pb.ChargeResponse(transaction_id=result['data']['transaction_id'])
            return invoke('Charge',request,context,operation)

    class Currency(rpc.CurrencyServiceServicer):
        def Convert(self, request, context):
            def operation(request,emit):
                source = getattr(request,'from')
                payload = dict(action='convert',from_currency=source.currency_code,units=source.units,nanos=source.nanos,to_currency=request.to_code)
                emit('agent_input',payload)
                result = adapter.execute({'input':payload})
                emit('agent_output',result)
                data = result['result']['data']
                return pb.Money(currency_code=data['currency_code'],units=int(data['units']),nanos=int(data['nanos']))
            return invoke('Convert',request,context,operation)
        def GetSupportedCurrencies(self,request,context):
            def operation(request,emit):
                result=adapter.agent.run(query='available currencies',action='get_supported_currencies')
                emit('agent_output',result);return pb.GetSupportedCurrenciesResponse(currency_codes=result['data'])
            return invoke('GetSupportedCurrencies',request,context,operation)

    class Email(rpc.EmailServiceServicer):
        def SendOrderConfirmation(self,request,context):
            def operation(request,emit):
                payload=email_input(protobuf_dict(request));emit('agent_input',payload)
                state=graph.invoke({'request':payload})
                fi=importlib.import_module('app.fault_injection')
                if hasattr(fi,'get_lkw'):state['original_lkw']=fi.get_lkw()
                emit('agent_output',state)
                return pb.Empty()
            return invoke('SendOrderConfirmation',request,context,operation)

    class Recommendation(rpc.RecommendationServiceServicer):
        def ListRecommendations(self,request,context):
            def operation(request,emit):
                payload={'user_id':request.user_id,'product_ids':list(request.product_ids)};emit('agent_input',payload)
                result=adapter.agent.get_recommendations(**payload);emit('agent_output',result)
                return pb.ListRecommendationsResponse(product_ids=result['recommended_product_ids'])
            return invoke('ListRecommendations',request,context,operation)

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=1))
    service,register = {
        'payment':(Payment,rpc.add_PaymentServiceServicer_to_server),
        'currency':(Currency,rpc.add_CurrencyServiceServicer_to_server),
        'emailservice':(Email,rpc.add_EmailServiceServicer_to_server),
        'recommendation':(Recommendation,rpc.add_RecommendationServiceServicer_to_server),
    }[args.agent]
    register(service(),server)
    if not server.add_insecure_port('127.0.0.1:'+str(args.port)):raise RuntimeError('Gateway port unavailable')
    server.start();print(args.agent+' original-agent gateway ready',flush=True)
    # Keep default SIGTERM behavior so the owning job can terminate this entire
    # process promptly even when a callback is waiting for downstream work.
    try:server.wait_for_termination()
    finally:
        server.stop(0)
        rt.close()
        if bridge:bridge.channel.close()
        if database_client:database_client.close()
        if loop:loop.call_soon_threadsafe(loop.stop)


if __name__ == '__main__':main()
