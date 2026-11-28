"""Independent accessory photo discovery. No browser-side searches or catalogue edits."""
import concurrent.futures
import hashlib
import html
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps

ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/'.rv-image-cache'/'accessory-sources-v1'
UA='RetroVault accessory photo index (https://github.com/polamuss/retrovault)'
COMMONS='https://commons.wikimedia.org/w/api.php'
OPENVERSE='https://api.openverse.org/v1/images/'
LICENSES={'by','by-sa','cc0','pdm'}
VERSION={'1.0','2.0','2.5','3.0','4.0'}
BANNED=re.compile(r'\b(?:box|packaging|manual|diagram|logo|poster|advertisement|teardown|motherboard|pcb|replica|comparison|collection|cosplay|screenshot|gameplay|prototype|unboxing|bundle|repair)\b')

def normalize(s):
    s=unicodedata.normalize('NFKD',str(s or '').casefold())
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',''.join(c for c in s if not unicodedata.combining(c))).split())

def exact(text,alias):
    return (' '+alias+' ') in (' '+text+' ')

def names(p,config):
    vals=[p['name'],*config.get('aliases',{}).get(p['name'],[])]
    m=p.get('model','')
    if re.fullmatch(r'[A-Z]{2,5}[- ]?\d{2,5}[A-Z]?',m,re.I): vals.append(m)
    return sorted(set(normalize(x) for x in vals if len(normalize(x))>=5),key=lambda x:(-len(x),x))

def score(title,p,config,owners):
    t=normalize(title)
    if BANNED.search(t): return 0
    if p.get('category')!='accessoire' and re.search(r'\b(?:controller|adapter|memory card|joystick|cable|camera|charger|power supply|gamepad|remote|motherboard|board)\b',t) and not re.search(r'\b(?:console|computer|handheld|system|set)\b',t): return 0
    a=names(p,config)
    hits=[v for v in a if exact(t,v)]
    if not hits: return 0
    best=max(hits,key=len)
    if owners.get(best,set())!={p['name']}: return 0
    # Reject a different accessory whose more specific name appears in the same title.
    for other,keys in owners.items():
        if len(other)>len(best) and p['name'] not in keys and exact(t,other): return 0
    if len(best.split())<2 and best not in ('pocketstation','intellivoice','jogcon','negcon','turbotap','wavebird','wiimote','satellaview','wondergate'): return 0
    return len(best)*4+5*bool(re.search(r'\b(?:front|controller|adapter|accessory|joystick|camera|cable)\b',t))

def read_cache(path,default):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return default

def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')),encoding='utf-8')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
OPENER=urllib.request.build_opener(NoRedirect())

def fetch(url,hosts,limit=4*1024*1024):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or p.hostname not in hosts or p.username or p.password or p.port: raise ValueError('URL hors liste autorisee')
    with OPENER.open(urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'*/*'}),timeout=25) as r:
        data=r.read(limit+1)
    if len(data)>limit: raise ValueError('reponse trop grande')
    return data

def api(base,params):
    return json.loads(fetch(base+'?'+urllib.parse.urlencode(params),{urllib.parse.urlsplit(base).hostname}))

def commons(params):
    return api(COMMONS,{'action':'query','format':'json','formatversion':'2','maxlag':'5',**params})

def vanamo(platforms,config,owners):
    cache=CACHE/'vanamo.json'
    data=read_cache(cache,{})
    if not data.get('files') or time.time()-data.get('at',0)>30*86400:
        # Enumerate the photographer's gallery pages once instead of a search per accessory.
        gallery=[]
        cont={}
        for _ in range(5):
            q=commons({'list':'allpages','apnamespace':'2','apprefix':'Evan-Amos/','aplimit':'500',**cont})
            if 'error' in q: raise ValueError(str(q['error']))
            gallery.extend(p['title'] for p in q.get('query',{}).get('allpages',[]) if p.get('title','').startswith('User:Evan-Amos/'))
            cont=q.get('continue',{})
            if not cont: break
            time.sleep(1.2)
        files=set()
        for i in range(0,len(gallery),15):
            cont={}
            for _ in range(5):
                q=commons({'titles':'|'.join(gallery[i:i+15]),'prop':'images','imlimit':'500',**cont})
                if 'error' in q: raise ValueError(str(q['error']))
                files.update(im['title'].removeprefix('File:') for p in q.get('query',{}).get('pages',[]) for im in p.get('images',[]) if im.get('title','').startswith('File:'))
                cont=q.get('continue',{})
                if not cont: break
                time.sleep(1.2)
            time.sleep(1.2)
        if files:
            data={'files':sorted(files),'at':time.time()}
            save(cache,data)
    result=[]
    for p in platforms:
        hits=[(score(Path(f).stem,p,config,owners),f) for f in data.get('files',[]) if Path(f).suffix.lower() in ('.jpg','.jpeg','.png','.webp')]
        result.extend((p['name'],f) for n,f in sorted(hits,reverse=True)[:3] if n)
    return result

def openverse(platforms,config,owners):
    file=CACHE/'openverse-v2.json'
    cached=read_cache(file,{})
    results={}
    requests=0
    for p in platforms:
        name=p['name']
        old=cached.get(name,{})
        if time.time()-old.get('at',0)<14*86400:
            results[name]=old.get('rows',[])
            continue
        if requests>=60: continue
        aliases=names(p,config)
        if not aliases: continue
        # Search the shortest sufficiently distinctive documented name to avoid overlong queries.
        query=next((x for x in aliases if len(x)>=8 and len(x.split())>=2 and x!=normalize(name)),aliases[0])
        try:
            q=api(OPENVERSE,{'q':query,'license':'by,by-sa,cc0,pdm','source':'flickr,wikimedia','page_size':'20','mature':'false'})
            requests+=1
            rows=[]
            for row in q.get('results',[]):
                if not isinstance(row,dict) or row.get('mature') is not False: continue
                if row.get('license') not in LICENSES or row.get('license_version') not in VERSION: continue
                n=score(row.get('title',''),p,config,owners)
                if n: rows.append((n,row))
            rows=[r for _,r in sorted(rows,key=lambda x:-x[0])[:4]]
            cached[name]={'at':time.time(),'rows':rows}
            results[name]=rows
            save(file,cached)
            time.sleep(6)
        except Exception as e:
            print('Openverse:',name,str(e))
            if getattr(e,'code',None) in (401,403,429,503): break
            time.sleep(6)
    return results,requests

def start_discovery(platforms,images,config):
    owners={}
    for p in platforms:
        if p.get('category')=='logiciel': continue
        for n in names(p,config): owners.setdefault(n,set()).add(p['name'])
    targets=[p for p in platforms if p.get('category')!='logiciel' and key(p['name']) not in images]
    targets.sort(key=lambda p:(p.get('category')=='accessoire',p['name']))
    pool=concurrent.futures.ThreadPoolExecutor(max_workers=2)
    return pool,pool.submit(vanamo,targets,config,owners),pool.submit(openverse,targets,config,owners)

def key(name):
    return json.dumps(['hardware',name],ensure_ascii=False,separators=(',',':'))

def commons_name(row):
    u=urllib.parse.urlsplit(row.get('foreign_landing_url') or '')
    if u.scheme=='https' and u.hostname=='commons.wikimedia.org' and u.path.startswith('/wiki/File:'):
        return urllib.parse.unquote(u.path[len('/wiki/File:'):]).replace('_',' ')

def resolve_discovery(tasks):
    pool,van,ov=tasks
    try: common=van.result()
    except Exception as e:
        print('Vanamo:',str(e))
        common=[]
    try: rows,requests=ov.result()
    except Exception as e:
        print('Openverse:',str(e))
        rows,requests={},0
    pool.shutdown()
    vcount=len(common)
    for name,items in rows.items():
        for row in items:
            if photo:=commons_name(row): common.append((name,photo))
    return common,rows,{'vanamo_candidates':vcount,'openverse_requests':requests,'openverse_candidates':sum(map(len,rows.values()))}

def flickr_photo(row):
    # Verify the original Flickr page still displays the same reusable licence.
    src=row.get('foreign_landing_url') or ''
    u=urllib.parse.urlsplit(src)
    if u.scheme!='https' or u.hostname not in ('www.flickr.com','flickr.com') or not re.fullmatch(r'/photos/[^/]+/\d+/?',u.path): return None
    if row.get('source')!='flickr': return None
    lic=row.get('license')
    version=row.get('license_version')
    if lic not in LICENSES or version not in VERSION: return None
    if lic=='cc0': expected='https://creativecommons.org/publicdomain/zero/1.0/'
    elif lic=='pdm': expected='https://creativecommons.org/publicdomain/mark/1.0/'
    else: expected='https://creativecommons.org/licenses/'+lic+'/'+version+'/'
    page=fetch(src,{'www.flickr.com','flickr.com'},5*1024*1024).decode('utf-8','replace')
    page=html.unescape(page).replace('\\/','/').replace('http://creativecommons.org/','https://creativecommons.org/')
    # Only an explicitly marked licence link is accepted, not a random CC link elsewhere on a page.
    links=re.findall(r'<(?:a|link)\b[^>]*\brel=["\'][^"\']*\blicense\b[^"\']*["\'][^>]*>',page,re.I)
    if not any(expected in tag for tag in links): return None
    author=str(row.get('creator') or '').strip()
    if lic in ('by','by-sa') and not author: return None
    url=row.get('url') or ''
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or not p.hostname or not (p.hostname=='live.staticflickr.com' or re.fullmatch(r'farm\d+\.staticflickr\.com',p.hostname)): return None
    if not re.fullmatch(r'/\d+/\d+_[a-f0-9]+(?:_[a-z])?\.(?:jpg|jpeg|png)',p.path,re.I): return None
    blob=fetch(url,{p.hostname},15*1024*1024)
    with Image.open(BytesIO(blob)) as raw:
        if raw.width*raw.height>40_000_000: return None
        image=ImageOps.exif_transpose(raw).convert('RGBA')
        image.thumbnail((480,480),Image.Resampling.LANCZOS)
        buf=BytesIO()
        image.save(buf,format='AVIF',quality=55,speed=6)
    return {'source':src,'license':lic+' '+version,'license_url':expected,'credit':('Flickr - '+author+' - '+expected+' - redimensionnee et convertie en AVIF')[:500]},buf.getvalue()

def publish_external(out,images,rows):
    count=0
    cache=CACHE/'external'
    cache.mkdir(parents=True,exist_ok=True)
    # Restore previously checked files, even if a later API search is unavailable.
    for name in set(rows)|{m.get('name') for p in cache.glob('*.json') if (m:=read_cache(p,{})).get('name')}:
        k=key(name)
        if k in images: continue
        token=hashlib.sha256(name.encode()).hexdigest()
        meta=cache/(token+'.json')
        binfile=cache/(token+'.avif')
        m=read_cache(meta,{})
        blob=None
        if m.get('name')==name and binfile.is_file():
            try:
                raw=binfile.read_bytes()
                if hashlib.sha256(raw).hexdigest()==m.get('digest'): blob=raw
            except OSError: pass
        if blob is None:
            for row in rows.get(name,[]):
                try:
                    got=flickr_photo(row)
                    if not got: continue
                    m,blob=got
                    m.update(name=name,digest=hashlib.sha256(blob).hexdigest())
                    binfile.write_bytes(blob)
                    save(meta,m)
                    break
                except Exception as e:
                    print('Flickr:',name,str(e))
                    if getattr(e,'code',None) in (429,503): return count
                finally: time.sleep(1.2)
        if blob is not None:
            rel='media/'+m['digest']+'.avif'
            dest=out/rel
            if not dest.is_file(): dest.write_bytes(blob)
            images[k]={**{field:m[field] for field in ('source','license','license_url','credit')},'path':rel}
            count+=1
    return count
