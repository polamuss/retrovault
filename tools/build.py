"""Build public RetroVault data. Run only on the maintainer/build machine, never in browsers.
The image input is a whitelist of local files that the publisher is entitled to redistribute.
No ROM downloads. Only licensed hardware photos are published. Game indexes contain references, not copied artwork.
"""
import argparse, concurrent.futures, hashlib, json, re, shutil, urllib.error, urllib.parse, urllib.request, unicodedata, xml.etree.ElementTree as ET, zipfile
from collections import defaultdict
from pathlib import Path
from art_index import index_games, discover_hardware, search_missing_hardware
from launchbox_index import apply_index
from fixed_photos import build_fixed_photos
from gametdb_index import index_gametdb
from openvgdb_index import index_openvgdb
from accessory_sources import start_discovery, resolve_discovery, publish_external
ROOT=Path(__file__).resolve().parents[1]
BASE='https://raw.githubusercontent.com/libretro/libretro-database/master/'

def read_json(p): return json.loads(p.read_text(encoding='utf-8'))
def write_json(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
def norm(s): return ' '.join(re.sub(r'[^\w]+',' ',unicodedata.normalize('NFKD',s.casefold()),flags=re.UNICODE).split())
def valid(n): return isinstance(n,str) and 0<len(n)<=300 and not any(ord(c)<32 for c in n)
def get(url,limit=80*1024*1024):
    req=urllib.request.Request(url,headers={'User-Agent':'RetroVault public catalogue builder'})
    with urllib.request.urlopen(req,timeout=45) as r:
        b=r.read(limit+1)
    if len(b)>limit: raise ValueError('source trop grande')
    return b.decode('utf-8-sig',errors='replace')
def parse_dat(text):
    if text.lstrip().startswith(('<datafile','<?xml')):
        return {x.get('name') for x in ET.fromstring(text).iter() if x.tag in ('game','machine') and valid(x.get('name'))}
    return {n for m in re.finditer(r'(?:^|\n)\s*(?:game|machine)\s*\(\s*name\s+"((?:[^"\\]|\\.)*)"',text) if valid(n:=re.sub(r'\\(["\\])',r'\1',m[1]))}
def download(path):
    try:
        names=parse_dat(get(BASE+urllib.parse.quote(path,safe='/')))
        if not names: raise ValueError('catalogue vide')
        return path,names,None
    except Exception as e: return path,set(),str(e)
def extract_array(html,marker):
    start=html.index(marker)+len(marker)
    return json.JSONDecoder().raw_decode(html[start:])[0]
def is_mobile_system(n): return isinstance(n,str) and bool(re.fullmatch(r'^(?:Mobile\s*-\s*(?:J2ME|Palm OS|Symbian|Android|iOS|iPhone|Windows Phone|Windows Mobile|BlackBerry)|Android|iOS|iPhone|J2ME|Palm OS|Symbian|Windows Phone|Windows Mobile|BlackBerry)(?:\s*\(.*\))?$',n,re.I))
def is_rom_hack(n):
    # Do not exclude legitimate titles like Hack// or Hack 'n' Slash.
    if not isinstance(n,str): return False
    if re.search(r'[\[(](?!\s*req\b)[^\])]*(?<![\w\x27])(?:hack(?:ed)?|randomi[sz]er)\b[^\])]*[\])]|^Geometry Dash Advance(?:\s*\(|\s*\[|$)',n,re.I): return True
    return bool(re.search(r'\brom[\s_-]*hack(?:s|ed)?\b|\[(?:h|cr|m|p)\d*(?:\s+[^\]]*)?\]|\((?:hack(?:ed)?|rom hack|pirate|fan translation|translation patch|trainer)(?:\b[^)]*)?\)',n,re.I) or re.search(r'\bbanjo[\s-]*kazooie\s+ft\.?\s+minecraft\b',n,re.I))

def catalog_title(s):
    while True:
        new=re.sub(r'\s*\[(?:(?:cr|tr|t|f|h|m|p|o|u|v|b|a|c)\d*(?:\s+[^\]]*)?|!|T[+-][^\]]*|aka\s+[^\]]+)\]\s*$','',s,flags=re.I)
        if new!=s: s=new; continue
        new=re.sub(r'\s*\((?:(?:usa|europe|japan|world|asia|france|germany|spain|italy|australia|brazil|canada|korea|china|taiwan|hong kong|united kingdom|uk|netherlands|sweden|norway|denmark|finland|russia|portugal|greece|poland|argentina|mexico|scandinavia|latin america|unknown|unl|unlicensed)(?:\s*,\s*[^)]*)?|(?:en|fr|de|es|it|ja|ko|zh|pt|nl|sv|no|da|fi|ru|pl|cs|hu|el|tr|ar)(?:\s*,\s*(?:en|fr|de|es|it|ja|ko|zh|pt|nl|sv|no|da|fi|ru|pl|cs|hu|el|tr|ar))*|(?:rev(?:ision)?\b|v\d|version\s+\d|disc\s+\d|disk\s+\d|side\s+[ab]|tape\s+\d|proto(?:type)?\b|beta\b|alpha\b|demo\b|sample\b|preview\b|promo\b|virtual console\b|switch online\b|psn\b|eshop\b|digital\b|aftermarket\b|homebrew\b|bios\b|sgb enhanced\b|gb compatible\b|gba enhanced\b|nintendo power\b|\d{4}-\d\d-\d\d).*)\)\s*$','',s,flags=re.I)
        if new==s: break
        s=new
    m=re.match(r'^(.*), (The|A|An)(?=\s*[-:]|$)(.*)$',s,re.I)
    if m: s=m[2]+' '+m[1]+m[3]
    s=''.join(c for c in unicodedata.normalize('NFKD',s.casefold()) if not unicodedata.combining(c)).replace('œ','oe').replace('æ','ae')
    return ''.join(c for c in s if c.isalnum())

def base_title(s): return catalog_title(s)
def merge_launchbox(path,merged,platforms):
    # LaunchBox entries identify games, not precise physical editions. Do not fabricate editions.
    platformmap={}
    for p in platforms:
        if p.get('system'):
            for a in (p['system'],p['name'],p.get('brand','')+' '+p['name']): platformmap[norm(a)]=p['system']
    for a,b in {'Nintendo Entertainment System':'Nintendo - Nintendo Entertainment System','Super Nintendo Entertainment System':'Nintendo - Super Nintendo Entertainment System','Nintendo Game Boy Advance':'Nintendo - Game Boy Advance','Nintendo 64':'Nintendo - Nintendo 64','Nintendo Game Boy':'Nintendo - Game Boy','Nintendo Game Boy Color':'Nintendo - Game Boy Color','Nintendo GameCube':'Nintendo - GameCube','Nintendo Wii':'Nintendo - Wii','Sega Genesis':'Sega - Mega Drive - Genesis','Sony PlayStation':'Sony - PlayStation','Sony PlayStation 2':'Sony - PlayStation 2'}.items(): platformmap[norm(a)]=b
    known={k:{base_title(n) for n in names} for k,names in merged.items()}
    result={'matched_titles':0,'added_titles':0,'unmatched_platform':0,'duplicate_rows':0}
    z=None
    if path.suffix.lower()=='.zip':
        z=zipfile.ZipFile(path)
        candidates=[i for i in z.infolist() if Path(i.filename).name.lower()=='metadata.xml' and i.file_size<=3*1024**3]
        if len(candidates)!=1: raise ValueError('Metadata.xml unique et de taille acceptable requis')
        stream=z.open(candidates[0])
    else: stream=path.open('rb')
    seen=set()
    try:
        stack=[]
        for event,el in ET.iterparse(stream,events=('start','end')):
            if event=='start': stack.append(el); continue
            tag=el.tag.rsplit('}',1)[-1]
            if tag=='Game':
                child={c.tag.rsplit('}',1)[-1]:(c.text or '').strip() for c in el}
                title=child.get('Name') or child.get('Title'); sys=platformmap.get(norm(child.get('Platform','')))
                if valid(title) and sys and not is_mobile_system(sys) and not is_rom_hack(title):
                    key=(sys,base_title(title))
                    if key in seen: result['duplicate_rows']+=1
                    else:
                        seen.add(key)
                        if key[1] in known.setdefault(sys,set()): result['matched_titles']+=1
                        else:
                            merged[sys].add(title); known[sys].add(key[1]); result['added_titles']+=1
                elif valid(title): result['unmatched_platform']+=1
            # Retain children only while parsing a Game. Remove finished top-level records.
            if len(stack)==2 or tag=='Game':
                el.clear()
                if len(stack)>1: stack[-2].remove(el)
            stack.pop()
    finally:
        stream.close()
        if z: z.close()
    return result

def build_media(out,manifest):
    """Explicit key-to-photo associations. Reject files outside approved-assets directory."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS=40_000_000
    rows=read_json(manifest) if manifest.exists() else []
    assets=(manifest.parent/'approved-assets').resolve()
    images={}; unique={}; duplicates=0
    for row in rows:
        if row.get('redistribution_authorized') is not True: raise ValueError('image sans autorisation explicite')
        file=(assets/row['file']).resolve()
        if not file.is_relative_to(assets) or not file.is_file(): raise ValueError('image hors dossier autorisé')
        if file.stat().st_size>30*1024**2: raise ValueError('image trop grande')
        key=row['key']; kind=row.get('kind','cover')
        if not isinstance(key,list) or len(key)!=2 or not all(valid(x) for x in key): raise ValueError('clé image invalide')
        if not row.get('credit'): raise ValueError('source et crédit requis')
        with Image.open(file) as raw:
            im=ImageOps.exif_transpose(raw).convert('RGBA')
            if im.width*im.height>40_000_000: raise ValueError('image trop grande')
            if kind!='pcb': im.thumbnail((480,480),Image.Resampling.LANCZOS)
            from io import BytesIO
            buf=BytesIO()
            if kind=='pcb': im.save(buf,format='WEBP',lossless=True,method=6); ext='webp'
            else: im.save(buf,format='AVIF',quality=55,speed=6); ext='avif'
            blob=buf.getvalue()
        digest=hashlib.sha256(blob).hexdigest(); rel=f'media/{digest}.{ext}'
        if digest in unique: duplicates+=1
        else: (out/rel).write_bytes(blob);unique[digest]=len(blob)
        images[json.dumps(key,ensure_ascii=False,separators=(',',':'))]={'path':rel,'credit':str(row['credit'])[:700]}
    return images,{'image_references':len(images),'unique_images':len(unique),'deduplicated_images':duplicates,'image_bytes':sum(unique.values())}

def fetch_public_hardware(out, platforms, images):
    """Publish explicitly identified and freely licensed Commons photos with attribution.
    Reuse converted content across builds. No guessing artwork, no external browser requests."""
    from PIL import Image, ImageOps
    from io import BytesIO
    import html as htmlmod
    import time
    cache=ROOT/'.rv-image-cache'
    cache.mkdir(exist_ok=True)
    api='https://commons.wikimedia.org/w/api.php'
    ua='RetroVault catalogue image builder (https://github.com/polamuss/retrovault)'
    stats={'commons_candidates':0,'commons_published':0,'commons_skipped':0,'commons_errors':0,'commons_cache_hits':0}
    files={}
    def add(photo,name):
        if not valid(photo) or not valid(name): return
        if Path(photo).suffix.lower() not in ('.png','.jpg','.jpeg','.webp'): return
        key=json.dumps(['hardware',name],ensure_ascii=False,separators=(',',':'))
        if key not in images and key not in files.setdefault(photo,[]): files[photo].append(key)
    for p in platforms: add(p.get('photo'),p.get('name'))
    for p in platforms:
        for alt in p.get('photoAlternates',[]): add(alt.get('file'),p.get('name'))
    def free_license(license):
        return license in ('public domain','cc0','cc0 1.0','cc0 1.0 universal') or bool(re.fullmatch(r'cc by(?:-sa)? [1-4]\.[05]',license))
    def license_url(license):
        if license=='public domain': return 'https://creativecommons.org/publicdomain/mark/1.0/'
        if license.startswith('cc0'): return 'https://creativecommons.org/publicdomain/zero/1.0/'
        match=re.fullmatch(r'cc (by(?:-sa)?) ([1-4]\.[05])',license)
        return 'https://creativecommons.org/licenses/'+match[1]+'/'+match[2]+'/' if match else ''

    mapping=read_json(ROOT/'tools'/'hardware-articles.json')
    for name,photo in discover_hardware(platforms,mapping): add(photo,name)
    config=read_json(ROOT/'tools'/'hardware-search.json')
    for name,photos in config.get('files',{}).items():
        for photo in photos: add(photo,name)
    stats['commons_candidates']=sum(map(len,files.values()))
    last_request=0.0
    def request(url,limit):
        nonlocal last_request
        time.sleep(max(0,4.0-(time.monotonic()-last_request)))
        last_request=time.monotonic()
        req=urllib.request.Request(url,headers={'User-Agent':ua,'Accept':'*/*'})
        with urllib.request.urlopen(req,timeout=30) as r:
            if urllib.parse.urlparse(r.geturl()).hostname not in ('commons.wikimedia.org','upload.wikimedia.org'):
                raise ValueError('hote non autorise')
            data=r.read(limit+1)
        if len(data)>limit: raise ValueError('fichier trop volumineux')
        return data
    def cached(photo):
        token=hashlib.sha256(photo.encode()).hexdigest()
        meta=cache/(token+'.json')
        if not meta.is_file(): return None
        try:
            m=read_json(meta)
            if m.get('file')!=photo or not free_license(m.get('license','')): return None
            blob=(cache/(token+'.avif')).read_bytes()
            if hashlib.sha256(blob).hexdigest()!=m.get('digest'): return None
            return m,blob
        except (OSError,ValueError,KeyError): return None
    def publish(photo,m,blob):
        rel='media/'+m['digest']+'.avif'
        dest=out/rel
        if not dest.is_file(): dest.write_bytes(blob)
        for key in files[photo]:
            if key in images: continue
            images[key]={'path':rel,'credit':m['credit'],'source':m['source'],'license':m['license'],'license_url':license_url(m['license'])}
            stats['commons_published']+=1
    def process_files():
        pending=[]
        for photo in files:
            if all(key in images for key in files[photo]): continue
            hit=cached(photo)
            if hit:
                publish(photo,*hit)
                stats['commons_cache_hits']+=1
            else: pending.append(photo)
        for offset in range(0,len(pending),15):
            group=pending[offset:offset+15]
            params={'action':'query','format':'json','formatversion':'2','redirects':'1','prop':'imageinfo','iiprop':'url|size|mime|extmetadata','iiurlwidth':'640','iiextmetadatafilter':'LicenseShortName|Artist|Copyrighted','titles':'|'.join('File:'+p for p in group),'maxlag':'5'}
            try:
                payload=json.loads(request(api+'?'+urllib.parse.urlencode(params),4*1024*1024))
                if 'error' in payload: raise ValueError(str(payload['error']))
                query=payload.get('query',{})
                aliases={x['from']:x['to'] for k in ('normalized','redirects') for x in query.get(k,[])}
                pages={p['title']:p for p in query.get('pages',[])}
            except Exception as e:
                stats['commons_errors']+=len(group)
                print('Commons API:',str(e))
                if isinstance(e,urllib.error.HTTPError) and e.code in (429,503): return False
                continue
            for photo in group:
                if all(key in images for key in files[photo]): continue
                try:
                    title='File:'+photo
                    for _ in range(5):
                        if title not in aliases: break
                        title=aliases[title]
                    info=pages.get(title,{}).get('imageinfo',[])
                    if not info:
                        stats['commons_skipped']+=1
                        continue
                    info=info[0]
                    meta=info.get('extmetadata',{})
                    license=meta.get('LicenseShortName',{}).get('value','').strip().lower()
                    if not free_license(license):
                        stats['commons_skipped']+=1
                        continue
                    if license=='public domain' and meta.get('Copyrighted',{}).get('value','').lower()=='true':
                        stats['commons_skipped']+=1
                        continue
                    # Commons can omit descriptionurl or return a thumbnail on a different host.
                    # Use the canonical File page supplied by the API and only trusted original/thumbnail URLs.
                    source='https://commons.wikimedia.org/wiki/'+urllib.parse.quote(title.replace(' ','_'),safe=':')
                    def trusted_image(value):
                        try:
                            u=urllib.parse.urlsplit(value or '')
                            return u.scheme=='https' and u.hostname=='upload.wikimedia.org' and not u.username and not u.password and not u.port and u.path.startswith('/wikipedia/commons/')
                        except ValueError: return False
                    original=info.get('url','')
                    thumb=info.get('thumburl','')
                    urls=[u for u in dict.fromkeys((thumb,original)) if trusted_image(u)]
                    if not urls:
                        stats['commons_skipped']+=1
                        print('Commons URL absente ou non autorisee:',photo)
                        continue
                    url=urls[0]
                    if info.get('mime') not in ('image/png','image/jpeg','image/webp') or (url==original and info.get('size',0)>30*1024*1024):
                        stats['commons_skipped']+=1
                        continue
                    if url==original and info.get('width',0)*info.get('height',0)>40_000_000:
                        stats['commons_skipped']+=1
                        continue
                    try:
                        data=request(url,30*1024*1024)
                    except (OSError,ValueError) as error:
                        if getattr(error,'code',None) in (429,503) or len(urls)<2 or info.get('size',0)>30*1024*1024 or info.get('width',0)*info.get('height',0)>40_000_000: raise
                        time.sleep(1)
                        data=request(urls[1],30*1024*1024)
                    with Image.open(BytesIO(data)) as raw:
                        if raw.width*raw.height>40_000_000: raise ValueError('dimensions trop grandes')
                        im=ImageOps.exif_transpose(raw).convert('RGBA')
                        im.thumbnail((480,480),Image.Resampling.LANCZOS)
                        buf=BytesIO()
                        im.save(buf,format='AVIF',quality=55,speed=6)
                    blob=buf.getvalue()
                    author=htmlmod.unescape(re.sub(r'<[^>]+>','',meta.get('Artist',{}).get('value',''))).strip()
                    if license.startswith('cc by') and not author: continue
                    m={'file':photo,'license':license,'source':source,'credit':('Wikimedia Commons - '+author+' - '+license+' - '+license_url(license)+' - redimensionnee et convertie en AVIF - '+source)[:700],'digest':hashlib.sha256(blob).hexdigest()}
                    token=hashlib.sha256(photo.encode()).hexdigest()
                    (cache/(token+'.avif')).write_bytes(blob)
                    write_json(cache/(token+'.json'),m)
                    publish(photo,m,blob)
                    time.sleep(0.5)
                except Exception as e:
                    stats['commons_errors']+=1
                    print('Commons image:',photo,str(e))
                    if isinstance(e,urllib.error.HTTPError) and e.code in (429,503): return False
            time.sleep(1)
        return True
    if process_files():
        tasks=start_discovery(platforms,dict(images),config)
        files.clear()
        candidates,search_stats=search_missing_hardware(platforms,images,free_license,config)
        stats.update(search_stats)
        for name,photo in candidates: add(photo,name)
        stats['commons_candidates']+=sum(map(len,files.values()))
        commons_ok=process_files()
        files.clear()
        common,external,source_stats=resolve_discovery(tasks)
        stats.update(source_stats)
        for name,photo in common: add(photo,name)
        if commons_ok: process_files()
        stats['flickr_accessories_published']=publish_external(out,images,external)
    else:
        stats['flickr_accessories_published']=publish_external(out,images,{})
    # Reuse a known photo only for explicitly documented common exterior designs.
    # This is not a claim that the pictured internal revision was identified.
    shared=0
    for target,source in config.get('shared_chassis',{}).items():
        target_key=json.dumps(['hardware',target],ensure_ascii=False,separators=(',',':'))
        source_key=json.dumps(['hardware',source],ensure_ascii=False,separators=(',',':'))
        if target_key in images or source_key not in images: continue
        entry=images[source_key]
        if entry.get('illustrative'): continue
        images[target_key]={**entry,'illustrative':True,'credit':('Chassis commun, revision exacte non identifiee. Photo de '+source+' - '+entry.get('credit',''))}
        shared+=1
    stats['console_shared_chassis_photos']=shared
    consoles=[p for p in platforms if p.get('category') not in ('accessoire','logiciel')]
    stats['consoles_total']=len(consoles)
    stats['consoles_with_photo']=sum(json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) in images for p in consoles)
    stats['consoles_without_photo']=stats['consoles_total']-stats['consoles_with_photo']
    stats['consoles_photo_percent']=round(100*stats['consoles_with_photo']/max(1,stats['consoles_total']),2)
    stats['consoles_missing_names']=[p['name'] for p in consoles if json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) not in images]
    print('Consoles sans photo:',json.dumps(stats['consoles_missing_names'],ensure_ascii=False))
    stats['hardware_with_photo']=sum(json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) in images for p in platforms if p.get('category')!='logiciel')
    stats['hardware_without_photo']=sum(json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) not in images for p in platforms if p.get('category')!='logiciel')
    accessories=[p for p in platforms if p.get('category')=='accessoire']
    stats['accessories_total']=len(accessories)
    stats['accessories_with_photo']=sum(json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) in images for p in accessories)
    stats['accessories_without_photo']=stats['accessories_total']-stats['accessories_with_photo']
    stats['accessories_photo_percent']=round(100*stats['accessories_with_photo']/max(1,stats['accessories_total']),2)
    stats['accessories_missing_names']=[p['name'] for p in accessories if json.dumps(['hardware',p['name']],ensure_ascii=False,separators=(',',':')) not in images]
    print('Accessoires sans photo:',json.dumps(stats['accessories_missing_names'],ensure_ascii=False))
    return stats

def write_image_credits(out,images):
    from html import escape
    rows=[]
    for key,entry in images.items():
        name=' / '.join(json.loads(key))
        credit=escape(entry.get('credit',''))
        source=entry.get('source','')
        license=entry.get('license_url','')
        link=(' <a href="'+escape(source,quote=True)+'">Fichier original</a>') if source.startswith(('https://commons.wikimedia.org/','https://www.flickr.com/photos/','https://flickr.com/photos/')) else ''
        terms=(' <a href="'+escape(license,quote=True)+'">Licence</a>') if license.startswith('https://creativecommons.org/') else ''
        rows.append('<li>'+escape(name)+' - '+credit+link+terms+'</li>')
    (out/'credits.html').write_text('<!doctype html><html lang="fr"><meta charset="utf-8"><title>Credits images RetroVault</title><h1>Credits des images</h1><p>Photos redimensionnees et converties. Les licences libres de chaque image, y compris partage a l identique, restent applicables aux images modifiees.</p><ul>'+''.join(rows)+'</ul></html>',encoding='utf-8')

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'dist');p.add_argument('--fetch',action='store_true');p.add_argument('--launchbox',type=Path);p.add_argument('--media-manifest',type=Path,default=ROOT/'tools'/'approved-images.json');args=p.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True);(out/'media').mkdir(exist_ok=True)
    html=(ROOT/'index.html').read_text(encoding='utf-8'); platforms=extract_array(html,'const explorePlatforms='); offline=extract_array(html,'const offlineCatalog=')
    merged=defaultdict(set); count=0
    for p in platforms:
        if p.get('system'):
            for n in p.get('seeds',[]):
                if valid(n): merged[p['system']].add(n);count+=1
    for sys,names in offline.items():
        for n in names:
            if valid(n): merged[sys].add(n);count+=1
    failed=[]; succeeded=0
    if args.fetch:
        paths=read_json(ROOT/'tools/catalog_paths.json')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for path,names,error in pool.map(download,paths):
                if error: failed.append({'path':path,'error':error});continue
                succeeded+=1; merged[Path(path).stem].update(names);count+=len(names)
        if not succeeded: raise RuntimeError('Aucun catalogue distant accessible. Déploiement interrompu.')
    removed_mobile=sum(len(names) for sys,names in merged.items() if is_mobile_system(sys))
    for sys in list(merged):
        if is_mobile_system(sys): del merged[sys]
    platforms=[p for p in platforms if not is_mobile_system(p.get('system',''))]
    removed_hacks=0
    excluded_examples=[]
    for sys,names in merged.items():
        excluded={n for n in names if is_rom_hack(n)}
        names.difference_update(excluded)
        excluded_examples.extend([sys,n] for n in sorted(excluded) if re.search(r'[\[(](?!\s*req\b)[^\])]*(?<![\w\x27])(?:hack(?:ed)?|randomi[sz]er)\b[^\])]*[\])]|^Geometry Dash Advance(?:\s*\(|\s*\[|$)',n,re.I))
        removed_hacks+=len(excluded)
    lb=merge_launchbox(args.launchbox,merged,platforms) if args.launchbox else None
    lbart,lb_groups,lb_stats=apply_index(out,merged,platforms,base_title,norm,write_json,is_rom_hack) if args.fetch else ({},{},{})
    count+=lb_stats.get('launchbox_added_titles',0)
    # Final enforcement after all title-producing sources, before catalogue publication.
    for sys in list(merged):
        if is_mobile_system(sys):
            removed_mobile+=len(merged.pop(sys))
            continue
        excluded={n for n in merged[sys] if is_rom_hack(n)}
        merged[sys].difference_update(excluded)
        removed_hacks+=len(excluded)
    index={}
    for sys,names in sorted(merged.items()):
        if not names: continue
        filename=hashlib.sha256(sys.encode()).hexdigest()[:16]+'.json'; rel='data/catalog/'+filename
        write_json(out/rel,sorted(names,key=lambda x:(x.casefold(),x)));index[sys]=rel
    images,media_report=build_media(out,args.media_manifest)
    media_report.update(build_fixed_photos(out,ROOT/'tools'/'fixed-photos',platforms,images))
    if args.fetch:
        media_report.update(fetch_public_hardware(out,platforms,images))
    paths={v['path'] for v in images.values()}
    media_report.update(image_references=len(images),unique_images=len(paths),deduplicated_images=len(images)-len(paths),image_bytes=sum((out/p).stat().st_size for p in paths))
    write_image_credits(out,images)
    alias_maps={sys:read_json(out/path) for sys,path in lb_groups.items()}
    # The catalogue has already been built using the original rules. Image enrichment must not change it.
    if args.fetch:
        before_catalog={sys:frozenset(names) for sys,names in merged.items()}
        extra_art,extra_aliases,extra_stats=apply_index(out,merged,platforms,base_title,norm,write_json,is_rom_hack,images_only=True,previous_art=lbart)
        if before_catalog!={sys:frozenset(names) for sys,names in merged.items()}:
            raise RuntimeError('La recherche d images a modifie le catalogue')
        lbart.update(extra_art)
        for sys,mapping in extra_aliases.items():
            current=alias_maps.setdefault(sys,{})
            for key,owner in mapping.items():
                if key not in current: current[key]=owner
        media_report['launchbox_image_only']=extra_stats
    art,art_stats=index_games(out,merged,base_title,write_json,alias_maps) if args.fetch else ({},{})
    gtdb,gtdb_stats=index_gametdb(out,merged,base_title,write_json,alias_maps) if args.fetch else ({},{})
    media_report.update(art_stats)
    media_report.update(lb_stats)
    media_report.update(gtdb_stats)
    ovdb,ov_stats=index_openvgdb(out,merged,base_title,write_json,alias_maps) if args.fetch else ({},{})
    media_report.update(ov_stats)
    media_report['rom_hacks_removed']=removed_hacks+lb_stats.get('launchbox_hacks_removed_from_catalog',0)
    media_report['mobile_editions_removed']=removed_mobile
    media_report['explicit_hack_tag_removals']=len(excluded_examples)
    write_json(out/'data/catalog-cleanup.json',{'explicit_hack_tag_removals':excluded_examples,'mobile_editions_removed':removed_mobile})
    covered=0
    gametdb_only=0
    ovdb_only=0
    ovdb_group_only=0
    covers=0
    system_counts={}
    snapshot={}
    grouped=0
    grouped_covered=0
    overlap=0
    for sys,names in merged.items():
        lr=read_json(out/art[sys]).get('rows',{}) if sys in art else {}
        launch=read_json(out/lbart[sys]) if sys in lbart else {}
        local={json.loads(k)[1] for k in images if json.loads(k)[0]==sys}
        third=read_json(out/gtdb[sys]) if sys in gtdb else {}
        fourth=read_json(out/ovdb[sys]) if sys in ovdb else {}
        before=(set(lr)|set(launch)|set(third)|local)&names
        union=(before|set(fourth))&names
        ovdb_only+=len(union-before)
        covered+=len(union)
        gametdb_only+=len((set(third)-set(lr)-set(launch)-local)&names)
        overlap+=len(set(lr)&set(launch)&names)
        covers+=sum(n in local or (n in lr and lr[n][0]==0) or n in third or n in fourth or any(row[1] in (0,1) for row in launch.get(n,[])) for n in union)
        aliases=read_json(out/lb_groups[sys]) if sys in lb_groups else {}
        def group_key(n):
            key=base_title(n)
            return aliases.get(key,key)
        keys={group_key(n) for n in names}
        grouped+=len(keys)
        grouped_covered+=len({group_key(n) for n in union})
        ovdb_group_only+=len({group_key(n) for n in union}-{group_key(n) for n in before})
        if names:
            system_counts[sys]={'games':len(keys),'editions':len(names)}
            snapshot[sys]=[sorted(names,key=lambda x:(x.casefold(),x)),aliases]
    media_report.update(game_editions_with_image_reference=covered,game_editions_with_cover_reference=covers,game_reference_overlap=overlap,game_title_groups=grouped,game_title_groups_with_image_reference=grouped_covered)
    total=sum(len(a) for a in merged.values())
    media_report['gametdb_additional_reference_matches']=gametdb_only
    media_report['openvgdb_additional_reference_matches']=ovdb_only
    media_report['openvgdb_additional_title_groups']=ovdb_group_only
    snapshot_bytes=json.dumps(snapshot,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    snapshot_path='data/catalog/all-'+hashlib.sha256(snapshot_bytes).hexdigest()[:24]+'.json'
    (out/snapshot_path).write_bytes(snapshot_bytes)
    media_report['game_editions_without_image_reference']=total-covered
    media_report['game_cover_reference_percent']=round(100*covers/max(total,1),2)
    media_report['game_image_reference_percent']=round(100*covered/max(total,1),2)
    if args.fetch and before_catalog!={sys:frozenset(names) for sys,names in merged.items()}:
        raise RuntimeError('Image enrichment changed the catalog')
    report={'status':'fetched' if args.fetch else 'starter','platforms':len(index),'editions':total,'duplicate_entries_removed':max(0,count+(lb or {}).get('added_titles',0)-total),'sources_success':succeeded,'sources_failed':failed,'launchbox':lb,**media_report}
    write_json(out/'data/index.json',{'version':1,'platforms':index,'images':images,'art':art,'launchbox_art':lbart,'gametdb_art':gtdb,'openvgdb_art':ovdb,'groups':lb_groups,'system_counts':system_counts,'catalog_snapshot':snapshot_path,'report':report})
    write_json(out/'data/report.json',report)
    if out!=ROOT: shutil.copy2(ROOT/'index.html',out/'index.html')
    (out/'.nojekyll').touch()
    for _ in range(3):
        report['site_bytes']=sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
        write_json(out/'data/report.json',report)
        write_json(out/'data/index.json',{'version':1,'platforms':index,'images':images,'art':art,'launchbox_art':lbart,'gametdb_art':gtdb,'openvgdb_art':ovdb,'groups':lb_groups,'system_counts':system_counts,'catalog_snapshot':snapshot_path,'report':report})
    print(json.dumps(report,ensure_ascii=False,indent=2))
    size=sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
    if size>950_000_000: raise RuntimeError('Site supérieur à 950 Mo. Réduire les images ou choisir un hébergement adapté.')
if __name__=='__main__': main()
