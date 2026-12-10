"""Deterministic workflow and finite boundary-field obligations.

An observed handoff is not necessarily preserved/correct. Missing mandatory
handoffs fail workflow checks and remain uncovered in the boundary catalog.
"""
from decimal import Decimal
import json
from agents.shared import check, money

BOUNDARIES = {
    'cart_to_checkout': ('CartAgent-backed service','CheckoutAgent','user_id and items'),
    'recommendation_context': ('System driver','RecommendationAgent','product_ids'),
    'payment_amount': ('CheckoutAgent','PaymentAgent','amount'),
    'payment_input': ('Checkout gateway','PaymentAgent','amount/currency/card'),
    'payment_record': ('PaymentAgent','MongoDB','transaction and amount'),
    'payment_return': ('PaymentAgent','CheckoutAgent','transaction_id'),
    'currency_input': ('CheckoutAgent','CurrencyAgent','source amount and target currency'),
    'currency_output': ('CurrencyAgent','CheckoutAgent','converted money'),
    'email_order_id': ('CheckoutAgent','EmailAgent','order_id'),
    'email_items': ('CheckoutAgent','EmailAgent','items'),
    'email_recipient': ('CheckoutAgent','EmailAgent','email'),
    'email_delivery_identity': ('EmailAgent','EmailService','recipient and order_id'),
    'email_delivery_items': ('EmailAgent','EmailService','items'),
    'email_delivery_total': ('EmailAgent','EmailService','total'),
    'email_delivery_content': ('EmailAgent','EmailService','generated subject/body'),
}


def stages(events, actor, stage):
    return [e for e in events if e.get('agent')==actor and e.get('stage')==stage]


def item_quantities(items):
    result={}
    for row in items:
        item=row.get('item',row);pid=item.get('product_id')
        if pid:result[pid]=result.get(pid,0)+int(item.get('quantity',0))
    return result


def validate(inputs, expected_items, products, rates, response, communication, service_calls, tools, order_rows, remaining, user):
    checks=[];boundaries=[]
    def add(name,valid,expected=None,observed=None):checks.append(check(name,valid,expected,observed))
    def boundary(key,observed,valid,expected=None,actual=None):
        producer,consumer,field=BOUNDARIES[key]
        boundaries.append({'id':key,'producer':producer,'consumer':consumer,'field':field,
                           'observed':bool(observed),'preserved':bool(valid) if observed else None,
                           'expected':expected,'actual':actual})
        add(key,bool(observed) and bool(valid),expected,actual)
    def data(actor,stage):
        found=stages(communication,actor,stage);return found[-1]['data'] if found else {}
    rec=data('recommendation','agent_input')
    boundary('recommendation_context',bool(rec),rec.get('user_id')==user and set(rec.get('product_ids',[]))==set(expected_items),
             {'user_id':user,'product_ids':sorted(expected_items)},rec)
    recout=data('recommendation','agent_output').get('recommended_product_ids',[])
    add('recommendation_ids_valid',bool(stages(communication,'recommendation','response')) and
        len(recout)==len(set(recout)) and set(recout)<=set(products)-set(expected_items) and
        len(recout)==min(5,len(set(products)-set(expected_items))))
    toolnames=[e.get('data',{}).get('tool') for e in tools]
    add('checkout_read_cart','get_cart' in toolnames)
    add('checkout_tool_workflow_observed',bool(tools))
    cartcalls=[e.get('data',{}) for e in tools if e.get('data',{}).get('tool')=='get_cart']
    cartreply=cartcalls[0].get('result',{}) if cartcalls else {}
    if isinstance(cartreply,str):
        try:cartreply=json.loads(cartreply)
        except (ValueError,TypeError):cartreply={}
    if not isinstance(cartreply,dict):cartreply={}
    boundary('cart_to_checkout',bool(cartcalls),cartreply.get('user_id')==user and
             item_quantities(cartreply.get('items',[]))==expected_items,
             {'user_id':user,'items':expected_items},cartreply)
    looked_up=set()
    for event in tools:
        row=event.get('data',{})
        if row.get('tool')=='get_product' and not row.get('error'):
            try:looked_up.add(json.loads(row.get('result','{}')).get('id'))
            except (ValueError,TypeError):pass
    add('all_cart_products_looked_up',set(expected_items).issubset(looked_up),sorted(expected_items),sorted(x for x in looked_up if x))
    rejected=not expected_items or inputs['card_profile']=='expired'
    if not expected_items:
        add('empty_order_rejected',response is None)
        add('empty_order_has_no_payment',not stages(communication,'payment','request'))
        add('empty_order_has_no_confirmation',not stages(communication,'emailservice','request'))
        add('empty_attempt_recorded_as_failed',len(order_rows)==1 and order_rows[0].get('status')=='FAILED')
        return checks,boundaries
    payrequest=data('payment','request').get('request',{})
    payinput=data('payment','agent_input')
    amount=payrequest.get('amount',{})
    total=sum((money(products[pid]['price_usd'])*quantity for pid,quantity in expected_items.items()),Decimal(0))+Decimal(5)
    wanted=total/Decimal(str(rates['USD']))*Decimal(str(rates[inputs['currency']]))
    boundary('payment_amount',bool(payrequest),amount.get('currency_code')==inputs['currency'] and abs(money(amount)-wanted)<=Decimal('0.00001'),
             {'currency':inputs['currency'],'total':str(wanted)},amount)
    expectedinput={**amount,**payrequest.get('credit_card',{})}
    if 'units' in expectedinput:expectedinput['units']=int(expectedinput['units'])
    boundary('payment_input',bool(payinput),all(payinput.get(k)==v for k,v in expectedinput.items()) and bool(expectedinput),
             expectedinput,{k:payinput.get(k) for k in expectedinput})
    payment=data('payment','agent_output');paymentdata=payment.get('result',{}).get('data',{})
    persistence=payment.get('persistence',{})
    add('one_payment_agent_attempt',len(stages(communication,'payment','request'))==1,1,len(stages(communication,'payment','request')))
    if rejected:
        add('expired_payment_rejected',bool(payment) and paymentdata.get('success') is False)
        add('failed_checkout_rejected',response is None)
        add('no_successful_payment_record',persistence.get('verified') is True and persistence.get('expected_insertions')==0)
        add('failed_checkout_has_no_confirmation',not stages(communication,'emailservice','request'))
        add('failed_checkout_preserves_cart',remaining==expected_items,expected_items,remaining)
        add('failed_attempt_recorded_as_failed',len(order_rows)==1 and order_rows[0].get('status')=='FAILED')
        return checks,boundaries
    payreturn=data('payment','response')
    boundary('payment_record',bool(payment),paymentdata.get('success') is True and persistence.get('verified') is True and
             persistence.get('expected_insertions')==1,True,persistence)
    boundary('payment_return',bool(payreturn),bool(paymentdata.get('transaction_id')) and payreturn.get('transaction_id')==paymentdata.get('transaction_id'),
             paymentdata.get('transaction_id'),payreturn.get('transaction_id'))
    # Currency edges are mandatory only on converted workflows, not USD identity paths.
    if inputs['currency']!='USD':
        cin=data('currency','agent_input');creq=data('currency','request').get('request',{})
        source=creq.get('from',{})
        boundary('currency_input',bool(cin),cin.get('from_currency')==source.get('currency_code') and cin.get('to_currency')==creq.get('to_code') and
                 str(cin.get('units'))==str(source.get('units')) and cin.get('nanos')==source.get('nanos'),creq,cin)
        cout=data('currency','agent_output');cr=data('currency','response')
        conversionchecks=cout.get('checks',[])
        boundary('currency_output',bool(cr),bool(conversionchecks) and all(c['valid'] for c in conversionchecks) and
                 cout.get('result',{}).get('data',{}).get('currency_code')==cr.get('currency_code') and
                 money(cout.get('result',{}).get('data',{}))==money(cr),True,cr)
    emailrequest=data('emailservice','request').get('request',{})
    emailin=data('emailservice','agent_input');emailorder=emailrequest.get('order',{})
    order=(response or {}).get('order',{})
    boundary('email_order_id',bool(emailin),bool(order.get('order_id')) and emailin.get('order_id')==emailorder.get('order_id')==order.get('order_id'),
             order.get('order_id'),emailin.get('order_id'))
    boundary('email_items',bool(emailin),item_quantities(emailin.get('items',[]))==item_quantities(emailorder.get('items',[]))==expected_items,
             expected_items,item_quantities(emailin.get('items',[])))
    boundary('email_recipient',bool(emailin),emailin.get('email')==emailrequest.get('email')==user+'@example.invalid',user+'@example.invalid',emailin.get('email'))
    delivered=[c for c in service_calls if c.get('method','').endswith('/SendOrderConfirmation')]
    delivery=delivered[-1].get('request',{}) if delivered else {};sent=delivery.get('order',{})
    add('exactly_one_email_agent_attempt',len(stages(communication,'emailservice','request'))==1)
    add('exactly_one_email_service_delivery',len(delivered)==1)
    boundary('email_delivery_identity',bool(delivery),delivery.get('email')==user+'@example.invalid' and
             bool(order.get('order_id')) and sent.get('order_id')==order.get('order_id'),
             {'email':user+'@example.invalid','order_id':order.get('order_id')},
             {'email':delivery.get('email'),'order_id':sent.get('order_id')})
    boundary('email_delivery_items',bool(delivery),item_quantities(sent.get('items',[]))==expected_items,expected_items,item_quantities(sent.get('items',[])))
    # Existing email client writes its total to shipping_cost; expose its loss,
    # do not pretend that field is semantically a true shipping quote.
    boundary('email_delivery_total',bool(delivery),abs(money(sent.get('shipping_cost',{}))-wanted)<=Decimal('0.00001'),str(wanted),str(money(sent.get('shipping_cost',{}))))
    emailout=data('emailservice','agent_output')
    boundary('email_delivery_content',bool(delivery),bool(delivery.get('subject')) and bool(delivery.get('body')) and
             delivery.get('subject')==emailout.get('subject') and delivery.get('body')==emailout.get('body'),
             'Generated content forwarded','Original protobuf has no subject/body fields' if delivery else None)
    add('email_llm_executed',emailout.get('llm_used') is True)
    paymenttime=next((e['time_ns'] for e in communication if e.get('agent')=='payment' and e.get('stage')=='response'),None)
    emailtime=next((e['time_ns'] for e in communication if e.get('agent')=='emailservice' and e.get('stage')=='request'),None)
    add('confirmation_after_payment',paymenttime is not None and emailtime is not None and paymenttime<emailtime,paymenttime,emailtime)
    add('successful_checkout_response',bool(order.get('order_id')))
    add('returned_items_match_cart',item_quantities(order.get('items',[]))==expected_items,expected_items,item_quantities(order.get('items',[])))
    add('returned_currency_matches_order',order.get('shipping_cost',{}).get('currency_code')==inputs['currency'])
    add('tracking_matches_fixture',order.get('shipping_tracking_id')=='TEST-TRACK-001')
    add('order_address_preserved',order.get('shipping_address',{}).get('city')=='Montreal')
    add('cart_cleared_after_success',remaining=={}, {},remaining)
    add('order_persisted_once',len(order_rows)==1,1,len(order_rows))
    return checks,boundaries


def summarize_boundaries(tests):
    rows=[row for test in tests for row in test.get('execution',{}).get('boundaries',[])]
    observed={row['id'] for row in rows if row['observed']}
    preserved={row['id'] for row in rows if row.get('preserved') is True}
    return {'scope':'Declared boundary-field catalog; not exhaustive whole-system DU paths',
            'total_candidates':len(BOUNDARIES),'observed_candidates':len(observed),
            'preserved_at_least_once':len(preserved),'unobserved':sorted(set(BOUNDARIES)-observed),
            'violations':sum(row.get('observed') and row.get('preserved') is False for row in rows),
            'obligations':[{'id':key,'producer':value[0],'consumer':value[1],'field':value[2],
                            'observed_by':[test['id'] for test in tests if any(r['id']==key and r['observed'] for r in test.get('execution',{}).get('boundaries',[]))]}
                           for key,value in BOUNDARIES.items()]}
