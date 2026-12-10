from agents.shared import check
import json


def validate(inputs,response,expected_items,products,rates,evidence,tool_calls,order_rows):
    methods=[c['method'].split('/')[-1] for c in evidence]
    successful=[e.get('data',{}) for e in tool_calls if not e.get('data',{}).get('error')]
    tools=[e.get('tool') for e in successful]
    looked_up=set()
    for event in successful:
        if event.get('tool')=='get_product':
            try: looked_up.add(json.loads(event.get('result','{}')).get('id'))
            except (ValueError,TypeError): pass
    checks=[check('native_checkout_used_tools',bool(tools),'>0',len(tools)),
            check('cart_was_read','get_cart' in tools),
            check('checkout_record_persisted',len(order_rows)==1,1,len(order_rows))]
    if response is None:
        return checks+[check('invalid_order_rejected',not expected_items), check('rejection_recorded_as_failed',len(order_rows)==1 and order_rows[0].get('status')=='FAILED')]
    checks.append(check('all_cart_products_looked_up',set(expected_items).issubset(looked_up),sorted(expected_items),sorted(x for x in looked_up if x)))
    order=response.order
    actual={}
    for item in order.items: actual[item.item.product_id]=actual.get(item.item.product_id,0)+item.item.quantity
    checks.extend([check('nonempty_order_id',bool(order.order_id)),check('returned_items_match_cart',actual==expected_items,expected_items,actual),
                   check('shipment_tracking_matches_service',order.shipping_tracking_id=='TEST-TRACK-001','TEST-TRACK-001',order.shipping_tracking_id),
                   check('order_address_preserved',order.shipping_address.city=='Montreal'),
                   check('confirmation_service_called','SendOrderConfirmation' in methods),
                   check('cart_emptied','empty_cart' in tools)])
    return checks
