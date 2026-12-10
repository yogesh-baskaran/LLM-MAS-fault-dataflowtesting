"""Independent checkout-owned arithmetic checks; no LLM or payment verdict reuse."""
from decimal import Decimal
import json


def money(value):
    return Decimal(str(value.get('units',0)))+Decimal(str(value.get('nanos',0)))/Decimal(10**9)


def calculation_checks(inputs,expected_items,products,rates,tools,order=None):
    if not expected_items:return []
    currency=inputs['currency']
    factor=Decimal(1) if currency=='USD' else Decimal(str(rates[currency]))/Decimal(str(rates['USD']))
    subtotal=sum((money(products[pid]['price_usd'])*quantity for pid,quantity in expected_items.items()),Decimal(0))
    wanted=(subtotal+Decimal(5))*factor  # Declared shipping fixture, independent of model arithmetic.
    tolerance=Decimal('0.00001')
    successful=[e.get('data',{}) for e in tools if not e.get('data',{}).get('error')]
    charges=[e for e in successful if e.get('tool')=='charge_card']
    observed=None;valid=False
    if len(charges)==1:
        try:
            args=json.loads(charges[0]['arguments'])
            observed={'currency':args.get('currency_code'),'total':str(money({'units':args.get('amount_units',0),'nanos':args.get('amount_nanos',0)}))}
            valid=observed['currency']==currency and abs(Decimal(observed['total'])-wanted)<=tolerance
        except (ValueError,TypeError,KeyError):pass
    checks=[{'name':'checkout_charge_total_includes_all_items_and_shipping','valid':valid,
             'expected':{'currency':currency,'total':str(wanted)},'observed':observed}]
    if order is not None:
        actual={};valid=True
        for row in order.get('items',[]):
            pid=row.get('item',{}).get('product_id');cost=row.get('cost',{})
            actual[pid]=cost
            if pid not in products or cost.get('currency_code')!=currency or abs(money(cost)-money(products[pid]['price_usd'])*factor)>tolerance:valid=False
        checks.append({'name':'returned_unit_prices_match_catalog','valid':valid and set(actual)==set(expected_items),
                       'expected':{pid:str(money(products[pid]['price_usd'])*factor) for pid in expected_items},'observed':actual})
        shipping=order.get('shipping_cost',{})
        checks.append({'name':'returned_shipping_matches_quote','valid':shipping.get('currency_code')==currency and abs(money(shipping)-Decimal(5)*factor)<=tolerance,
                       'expected':str(Decimal(5)*factor),'observed':shipping})
    return checks
