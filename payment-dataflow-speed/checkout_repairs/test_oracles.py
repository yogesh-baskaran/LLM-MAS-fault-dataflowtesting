import unittest
from .oracles import calculation_checks


class CheckoutArithmeticControls(unittest.TestCase):
    def fixture(self,amount='82',nanos=960000000):
        products={'a':{'price_usd':{'units':18,'nanos':990000000}},'b':{'price_usd':{'units':19,'nanos':990000000}}}
        tools=[{'data':{'tool':'charge_card','error':'','arguments':'{"amount_units":'+amount+',"amount_nanos":'+str(nanos)+',"currency_code":"USD"}'}}]
        return products,tools

    def test_correct_total_passes(self):
        products,tools=self.fixture()
        self.assertTrue(calculation_checks({'currency':'USD'},{'a':2,'b':2},products,{},tools)[0]['valid'])

    def test_observed_undercount_fails(self):
        products,tools=self.fixture('42',990000000)
        self.assertFalse(calculation_checks({'currency':'USD'},{'a':2,'b':2},products,{},tools)[0]['valid'])

    def test_shipping_omission_fails(self):
        products,tools=self.fixture('77',960000000)
        self.assertFalse(calculation_checks({'currency':'USD'},{'a':2,'b':2},products,{},tools)[0]['valid'])

    def test_extended_price_is_not_unit_price(self):
        products,tools=self.fixture()
        order={'items':[{'item':{'product_id':'a'},'cost':{'currency_code':'USD','units':37,'nanos':980000000}},
                        {'item':{'product_id':'b'},'cost':{'currency_code':'USD','units':0}}],
               'shipping_cost':{'currency_code':'USD','units':5}}
        checks=calculation_checks({'currency':'USD'},{'a':2,'b':2},products,{},tools,order)
        self.assertFalse(next(c for c in checks if c['name']=='returned_unit_prices_match_catalog')['valid'])


if __name__=='__main__':unittest.main(verbosity=2)
