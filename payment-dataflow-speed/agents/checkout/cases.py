from agents.shared import item_schema
SCHEMA=item_schema({'product_indices':{'type':'array','minItems':0,'maxItems':3,'items':{'type':'integer','minimum':0,'maximum':2}},
                    'quantity':{'type':'integer','minimum':1,'maximum':3},'currency':{'enum':['USD','CAD','EUR']}})


def baseline_cases():
    # Controls are valid expectations, not guaranteed successful LLM executions.
    pairs = [
        ('single', ([0],1,'USD'), ([0],3,'USD'), 'larger quantity'),
        ('multiple', ([0],1,'USD'), ([0,1],2,'USD'), 'two product lookups'),
        ('converted', ([1],1,'USD'), ([1],1,'CAD'), 'currency conversion'),
        ('empty', ([0],1,'USD'), ([],1,'USD'), 'expected empty-cart rejection'),
        ('repeated_product', ([0],2,'USD'), ([0,0],1,'USD'), 'duplicate additions with equivalent quantity'),
    ]
    cases=[]
    for name,control,challenge,description in pairs:
        for role,(indices,quantity,currency) in [('control',control),('challenge',challenge)]:
            cases.append({'id':name+'_'+role,
                          'title':name+': '+role+(' — '+description if role=='challenge' else ' — valid reference'),
                          'pair_id':name,'control_role':role,
                          'expected_outcome':'reject_empty_cart' if not indices else 'successful_checkout',
                          'input':dict(product_indices=indices,quantity=quantity,currency=currency)})
    return cases
