"""Development fixture only. No Amazon records or actual effectiveness claims."""
import argparse,random
from pathlib import Path
from ranking.io import write_json,write_rows,manifest

def make(out):
    out=Path(out)
    if out.exists():raise FileExistsError(out)
    rng=random.Random(7);products=[];evidence=[];ratings=[]
    for j in range(60):
        i=f'SYN{j:04d}';cat='keyboard' if j<30 else 'earbuds';quiet=j%3==0
        text=('Quiet in our shared office.' if quiet else 'Not quiet in our shared office.') if cat=='keyboard' else ('Secure fit for running and long battery life.' if quiet else 'Poor fit for running. Not secure.')
        products.append(dict(item_id=i,category=cat,title=f'Synthetic {cat} {j}',price_usd=20+j*2,product_text=f'{cat} '+('quiet full size number pad' if quiet else 'compact wireless'),detail_asin=i,image_url=None,product_url=None,attributes={'number_pad':{'value':j%2==0,'source_field':'synthetic_spec','source_text':'Synthetic number-pad declaration'}}))
        evidence.append(dict(item_id=i,evidence_id=f'e{j}',review_id=f'r{j}',variant_asin=i,timestamp_ms=100,raw_text=text,quote=text,start=0,end=len(text)))
    users=[f'u{j:03d}' for j in range(48)];cold=users[-8:]
    for uidx,u in enumerate(users):
        items=rng.sample(range(60),24)
        for t,j in enumerate(items):
            rating=5 if j%3==uidx%3 else (2 if j%3==(uidx+1)%3 else 3)
            # Ensure future positives, without using them in any training feature.
            if t>=20:rating=5
            ts=1000+t if t<18 else (2100+t if t<20 else 3100+t)
            ratings.append(dict(user_id=u,item_id=f'SYN{j:04d}',rating=rating,timestamp_ms=ts))
    mapping=[dict(kind='user',external_id=u,int_id=j) for j,u in enumerate(users)]+[dict(kind='item',external_id=p['item_id'],int_id=j) for j,p in enumerate(products)]
    write_rows(out/'catalog/products.parquet',products);write_rows(out/'catalog/evidence.parquet',evidence)
    write_rows(out/'training/ratings.parquet',ratings);write_rows(out/'training/mapping.parquet',mapping)
    write_json(out/'training/split.json',dict(train_end_ms=2000,valid_end_ms=3000,boundary_rule='train_lt_valid_lt_test',cold_user_ids=cold,seed=7))
    write_json(out/'catalog/source.json',dict(synthetic=True,source='seeded programmatic test fixture, not Amazon',seed=7))
    manifest(out/'catalog','synthetic-catalog',[],{'seed':7},True);manifest(out/'training','synthetic-training',[],{'seed':7},True)
    write_json(out/'release.json',dict(release_id='synthetic-pilot-v1',catalog_package_id='synthetic-catalog',training_package_id='synthetic-training',synthetic=True))
    print(dict(products=len(products),ratings=len(ratings),users=len(users),heldout_cold=len(cold),synthetic=True))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);make(p.parse_args().out)
