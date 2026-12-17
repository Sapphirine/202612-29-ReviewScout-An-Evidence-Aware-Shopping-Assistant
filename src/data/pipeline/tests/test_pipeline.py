import unittest
from data_pipeline.transform import product, evidence, review_key, split_ratings, clean_price

class DataTests(unittest.TestCase):
    def test_child_page_image_binding_preserves_guard(self):
        raw=dict(parent_asin='X',title='Router',categories=['Electronics','Networking Products'],details={'Item model number':'M'},images=[dict(variant='MAIN',hi_res='https://m.media-amazon.com/images/I/old.jpg')])
        v={'X':dict(detail_asin='CHILD',expected_model='M',expected_image_url='https://m.media-amazon.com/images/I/old.jpg',display_image_url='https://m.media-amazon.com/images/I/new.jpg')}
        p,_=product(raw,v,scope='electronics')
        self.assertEqual(p['image_url'],v['X']['display_image_url'])
        self.assertEqual(p['detail_asin'],'CHILD')
        v['X']['expected_model']='WRONG'
        with self.assertRaises(ValueError):product(raw,v,scope='electronics')
    def meta(self, **kw):
        return dict(parent_asin='K1',title='Office Keyboard',categories=['Electronics','Keyboards'],features=['Number pad included'],price='59.99',**kw)

    def test_product_contract_and_unknown_variant(self):
        p, audit = product(self.meta())
        self.assertEqual(p['category'],'keyboard')
        self.assertEqual(p['attributes']['number_pad']['value'],True)
        self.assertIsNone(p['detail_asin'])
        self.assertIsNone(p['product_url'])
        self.assertEqual(audit['variant_status'],'unverified')

    def test_exclude_accessory_and_wired_earbud(self):
        for title in ['Keyboard Cover for Laptop','Replacement Keycaps','Wired Earbuds','Ear Tips for Wireless Earbuds']:
            p,_ = product(dict(parent_asin='X',title=title,categories=[],features=[]))
            self.assertIsNone(p)
        p,_=product(dict(parent_asin='X',title='Bluetooth Wireless Earbuds',categories=['Earbud & In-Ear Headphones']))
        self.assertEqual(p['category'],'earbuds')

    def test_price_missing_not_zero(self):
        self.assertIsNone(clean_price('Unavailable'))
        self.assertIsNone(clean_price('$10 - $20'))
        self.assertIsNone(clean_price(float('nan')))
        self.assertEqual(clean_price('$1,234.50'),1234.5)

    def test_reject_misleading_category_and_compatibility_title(self):
        for title,cats in [('USB 3.0 Extension Cable for Keyboard',['USB Cables']),('Travel Case fit Microsoft Keyboard',['Keyboards']),('HP Desktop PC with Wireless Keyboard',['Towers']),('Bone Conduction Wireless Earphones',['Earbud Headphones']),('Case with Keyboard for Tablet',['Keyboards'])]:
            p,_=product(dict(parent_asin='X',title=title,categories=cats))
            self.assertIsNone(p,title)

    def test_components_are_not_complete_products(self):
        for title in ['Cherry MX RGB Switch Mute Gray Switch (10PCS)','Keyboard PCB Foam Sound Dampeners','Mechanical Keyboard Switch Puller','Keyboard Stabilizer Set','USB Foot Switch Control Pedal','Yamaha PSR S900 Workstation Keyboard','New Laptop Keyboard for Compaq Presario','Numeric Keypad PC for Laptop Notebook']:
            self.assertIsNone(product(dict(parent_asin='X',title=title,categories=['Keyboards']))[0],title)
        for title in ['Bluetooth Earphone Upgrade Cable','Battery Replacement for Wireless Earphones','Music Beanie Hat with Bluetooth Earphone','FiiO Amplifier Bluetooth Earbuds Hook','Car Stereo Bluetooth Receiver with Earbuds']:
            self.assertIsNone(product(dict(parent_asin='X',title=title,categories=['Electronics']))[0],title)

    def test_real_earbuds_with_charging_case_are_not_accessories(self):
        p,_=product(dict(parent_asin='X',title='Wireless Earbuds with Charging Case and Extra Ear Tips',categories=['Earbud Headphones']))
        self.assertEqual(p['category'],'earbuds')

    def test_product_text_excludes_future_aggregate_fields(self):
        p,_=product(self.meta(details={'Brand':'BrandA','Best Sellers Rank':{'Electronics':12},'Customer Reviews':'4.9 out of 5','Number of Keys':'19'}))
        self.assertNotIn('Best Sellers Rank',p['product_text'])
        self.assertNotIn('Customer Reviews',p['product_text'])

    def test_full_keyboard_with_numeric_pad_remains_in_scope(self):
        p,_=product(dict(parent_asin='V',title='Verbatim Slimline Wired Keyboard Numeric Keypad Full-Size Computer Keyboard Compatible with PC',categories=['Keyboards']))
        self.assertEqual(p['category'],'keyboard')

    def test_stale_model_binding_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'Stale verified variant'):
            product(self.meta(details={'Item model number':'NEW'}),{'K1':dict(detail_asin='CHILD',basis='test',expected_model='OLD')})

    def test_offsets_unicode_and_stable_id(self):
        r=dict(user_id='u',parent_asin='K1',asin='V1',timestamp=1234,rating=4,text='😀 Quiet.\nNot quiet in the office!')
        es=evidence(r, max_chars=15)
        self.assertGreater(len(es),1)
        for e in es:
            self.assertEqual(e['quote'],e['raw_text'][e['start']:e['end']])
            self.assertEqual(e['review_id'],review_key(r))
        self.assertEqual(es,evidence(dict(reversed(list(r.items()))),max_chars=15))

    def test_g1_data_semantics(self):
        prices=[59.99,60.,45.,52.]
        texts=['Quiet in our shared office.','Quiet keys.','Easy to connect.','Not quiet in our shared office.']
        ps=[]
        for i in range(4):
            pid='G00000000'+str(i+1)
            feature='USB keyboard' if i==2 else 'Number pad included'
            raw=dict(parent_asin=pid,title=['Desk One','Desk Two','Desk Three','Desk Four'][i],categories=['Keyboards'],features=[feature],price=prices[i])
            p,_=product(raw,{pid:dict(detail_asin=pid,basis='G1 synthetic single-model declaration')})
            ps.append(p)
            e=evidence(dict(parent_asin=pid,asin=pid,user_id='U1',rating=5,timestamp=1600000000001+i,text=texts[i]))
            self.assertEqual(len(e),1)
            self.assertEqual(e[0]['end'],[27,11,16,31][i])
            self.assertEqual(p['product_text'],raw['title']+' '+feature)
        self.assertEqual(ps[2]['attributes'],{})
        self.assertEqual([p['item_id'] for p in ps if p['price_usd']<60 and p['attributes'].get('number_pad',{}).get('value') is True],['G000000001','G000000004'])

    def test_latest_within_each_window_no_future_overwrite(self):
        rows=[dict(user_id='u',item_id='i',rating=v,timestamp_ms=t,stable_key=str(t)) for t,v in [(1,2),(4,3),(5,4),(9,1),(10,5)]]
        ratings,mapping,split=split_ratings(rows,5,10,cold_fraction=0)
        self.assertEqual([r['rating'] for r in ratings],[3,1,5])
        self.assertEqual(split['train_end_ms_exclusive'],5)
        self.assertEqual(len(mapping),2)

    def test_cold_users_excluded_from_mapping_and_deterministic(self):
        rows=[dict(user_id='u'+str(i),item_id='i',rating=5,timestamp_ms=1,stable_key=str(i)) for i in range(30)]
        out=split_ratings(rows,5,10,cold_fraction=.5,seed=7)
        self.assertEqual(out,split_ratings(list(reversed(rows)),5,10,cold_fraction=.5,seed=7))
        cold=set(out[2]['cold_user_ids'])
        mapped={r['external_id'] for r in out[1] if r['kind']=='user'}
        self.assertTrue(cold)
        self.assertFalse(cold & mapped)
        self.assertEqual(len(cold|mapped),30)

if __name__=='__main__': unittest.main()
