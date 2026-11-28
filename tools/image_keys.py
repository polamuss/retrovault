"""Conservative image-only title equivalences. Never use for catalog discovery."""
import re
import unicodedata
from collections import defaultdict

ROMAN={'II':'2','III':'3','IV':'4','VI':'6','VII':'7','VIII':'8','IX':'9','XI':'11','XII':'12'}
YEAR=re.compile(r'\s*\((?:19\d{2}|20\d{2}|19\d[?x]|20\d[?x])(?:-\d{2}(?:-\d{2})?)?(?:\s*[-,]\s*[^()]*)?\)(?:\s*\([^()]*\))*\s*(?:\[[^\[\]]*\]\s*)*$',re.I)
ARCADE=re.compile(r'\s*\((?:(?:World|US|USA|Japan|Europe|Asia|Korea|Taiwan|Hong Kong|China|Export|International)(?:\s+[^()]*)?|set\s+\d+|rev(?:ision)?\s+[^()]+|version\s+[^()]+)\)\s*$',re.I)
MARKS=re.compile(r'[™®©]')
def image_key(title,base_title,arcade=False):
    title=YEAR.sub('',title)
    if arcade:
        while True:
            new=ARCADE.sub('',title)
            if new==title: break
            title=new
    title=MARKS.sub('',title)
    title=re.sub(r'\b(?:II|III|IV|VI|VII|VIII|IX|XI|XII)\b',lambda m:ROMAN[m[0]],title)
    title=title.replace('&',' and ')
    return base_title(title)

def arcade_system(system):
    return system in ('MAME','Arcade','FBNeo - Arcade Games','Sega - Naomi','Sega - Naomi 2','Sammy - Atomiswave')

def alternate_index(rows,base_title,arcade=False):
    """rows is (source title, payload); reject keys shared by distinct source titles."""
    pools=defaultdict(list)
    owners=defaultdict(set)
    for title,payload in rows:
        key=image_key(title,base_title,arcade)
        if len(key)<5: continue
        pools[key].append(payload)
        owners[key].add(base_title(title))
    return {k:v for k,v in pools.items() if len(owners[k])==1}

def alternate_hits(index,title,base_title,arcade=False):
    key=image_key(title,base_title,arcade)
    return index.get(key,[]) if len(key)>=5 else []
