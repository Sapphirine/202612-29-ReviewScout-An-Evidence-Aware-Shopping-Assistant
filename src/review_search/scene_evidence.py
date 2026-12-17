"""Conservative, inspectable evidence policy for supported shopping aspects."""
import re
from functools import lru_cache

LABELS = {'quiet_typing': 'quiet typing', 'call_microphone': 'clear microphone pickup on calls'}

KEYS = r'(?:typing|typ(?:e|es|ed)|key(?:s|strokes?|press(?:es)?)?|switch(?:es)?|keyboard|spacebar)'
QUIET = r'(?:quiet(?:er)?|silent|almost inaudible|barely audible|hardly audible|low[- ]noise|not loud)'
LOUD = r'(?:loud|noisy|clicky|clacky|rattl\w*|not (?:very |really )?(?:quiet|silent)|too much noise)'
MIC = r'(?:mic(?:rophone)?|mic pickup|voice pickup)'
CALL = r'(?:calls?|meetings?|zoom|teams|conference|phone chats?)'
CLEAR = r'(?:clear(?:ly)?|crisp|easy to hear)'
BAD = r'(?:muffled|garbled|distorted|cuts? out|cutting out|too quiet|not clear|unintelligible|inaudible|terrible|poor)'
HEAR_ME = r'(?:hear (?:me|my voice) clearly|my voice (?:is|was|sounds?|came through) clear(?:ly)?|others? (?:could|can) hear me|people (?:could|can) hear me)'
WRONG_QUIET = r'\b(?:fans?|motor|mouse|speakers?|room|office|headphones?|laptop fans?)\b'


@lru_cache(maxsize=16)
def pattern(left, right, distance):
    gap = r'[^.!?;]{0,' + str(distance) + '}'
    return re.compile(r'\b' + left + r'\b' + gap + r'\b' + right + r'\b|\b' +
                      right + r'\b' + gap + r'\b' + left + r'\b')


def nearby(left, right, text, distance=40):
    return bool(pattern(left,right,distance).search(text))


@lru_cache(maxsize=32768)
def verdict(aspect, quote):
    text = quote.casefold().replace('’', "'")
    clauses = re.split(r'[.!?;]+|\b(?:but|however|whereas|although)\b', text)
    positive, negative = False, False
    for clause in clauses:
        if aspect == 'quiet_typing':
            neutral_not_loud = re.sub(r'\bnot (?:too )?loud\b','quiet',clause)
            bad = nearby(KEYS, LOUD, neutral_not_loud)
            explicit = nearby(KEYS, QUIET, neutral_not_loud)
            explicit |= bool(re.search(r'\b(?:can(?:not|\x27t)|hardly|barely)\s+(?:even\s+)?hear (?:me )?(?:typ\w*|the keys)',clause))
            # A match in a clause about another noise source is ambiguous.
            explicit &= not bool(re.search(WRONG_QUIET,clause))
        else:
            bad = nearby(r'(?:'+MIC+r'|my voice)', BAD, clause) or bool(re.search(r"\b(?:can(?:not|'t)|could(?: not|n't)) hear (?:me|my voice)\b",clause))
            explicit = nearby(MIC, CLEAR, clause) or bool(re.search(HEAR_ME,clause))
            explicit &= not bool(re.search(r'\b(?:speakers?|playback|music|game audio)\b',clause))
        positive |= explicit and not bad
        negative |= bad
    if negative:
        return 'conflicting' if positive else 'negative'
    return 'supports' if positive else 'unrelated'


def request_aspect(query):
    terms = ' '.join([query.get('scenario',''), *query.get('preferences',[])]).casefold()
    if query['category']=='keyboard' and ('quiet_typing' in query.get('catalog_features',{})
             or re.search(r'quiet|silent|low[- ]noise|barely audible',terms)):
        return 'quiet_typing'
    if query['category'] in ('earbuds','headphones') and re.search(r'\b(?:calls?|meetings?|conference|zoom|microphone|mic)\b',terms):
        return 'call_microphone'
    return None
