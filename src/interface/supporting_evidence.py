"""Candidate hygiene, not a sentiment classifier or a recommendation ranker."""
import re

GENERIC = {'too bad', 'bad', 'very bad', 'good', 'very good', 'great', 'excellent',
           'nice', 'love it', 'hate it', 'terrible', 'awesome', 'five stars', 'one star', 'ok', 'okay'}
STOP = {'a','an','the','for','and','or','in','to','of','with','my','i','want','need','is','it'}


def informative(quote):
    text=' '.join(re.findall(r"[a-z0-9]+",quote.lower()))
    return bool(text) and text not in GENERIC


def candidate_ids(catalog,item_id,request,limit=8):
    terms=set(re.findall(r'[a-z]+',' '.join(request.get('preferences',[]))+' '+request.get('scenario',''))) - STOP
    rows=[dict(catalog['evidence'][eid],evidence_id=eid) for eid in catalog['by_item'].get(item_id,[])
          if informative(catalog['evidence'][eid]['quote']) and len(catalog['evidence'][eid]['quote'])<=1200]
    rows.sort(key=lambda e:-len(terms & set(re.findall(r'[a-z]+',e['quote'].lower()))))
    unique=[]; seen=set()
    for row in rows:
        text=row['quote'].strip().lower()
        if text not in seen:
            unique.append(row['evidence_id']);seen.add(text)
        if len(unique)>=limit:break
    return unique
