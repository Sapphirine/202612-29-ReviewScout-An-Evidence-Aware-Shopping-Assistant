"""80 deterministic filter cases, separate from independent evaluation tasks."""
import pytest
from ranking_adapter import eligible


@pytest.mark.parametrize('category',['keyboard','headphones'])
@pytest.mark.parametrize('price',[None,0,59.99,60,60.01])
@pytest.mark.parametrize('operator',['lt','lte'])
@pytest.mark.parametrize('attribute',[None,False,True,'missing'])
def test_filter_matrix(category,price,operator,attribute):
    attrs={} if attribute=='missing' else {'number_pad':{'value':attribute}}
    product=dict(category=category,price_usd=price,attributes=attrs)
    request=dict(category='keyboard',budget_usd=60,budget_op=operator,
                 must=[{'field':'number_pad','op':'eq','value':True}])
    expected=category=='keyboard' and attribute is True and price is not None and (price<60 or (operator=='lte' and price==60))
    assert eligible(product,request)==expected
