#!/usr/bin/env python3
"""WRN HYPER CONVERTER X1: standalone approved-source batch engine."""
import argparse, concurrent.futures as cf, hashlib, json, os, re, subprocess, sys
import tempfile, time, threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

ROOT = 'https://incompetech.com/music/royalty-free/'
CATALOG = ROOT + 'pieces.json'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'
PICKS = ['sMcWOaJFuw0','QzgopTQ3_sc','Vh8z1Hiu9tM','nEMXCn9BGIc','mFmkZOpUY3k']
MAX_DOWNLOAD = 100_000_000

def youtube_id(url):
    try:
        p = urlparse(str(url))
        if p.scheme != 'https' or p.port or p.username or p.password:
            return None
        if p.hostname == 'youtu.be':
            v = p.path.strip('/')
        elif p.hostname in ('youtube.com','www.youtube.com','m.youtube.com') and p.path == '/watch':
            v = parse_qs(p.query).get('v',[''])[0]
        else:
            return None
        return v if re.fullmatch(r'[A-Za-z0-9_-]{11}',v) else None
    except ValueError:
        return None

def run(cmd, timeout=100):
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)

def download(url,destination,maxsize):
    # All URLs here are built from the publisher's documented public download catalog.
    # No user-provided destination URL is fetched.
    run(['curl','-fsSL','--proto','=https','--proto-redir','=https',
         '--max-redirs','3','--connect-timeout','10','--max-time','55',
         '--max-filesize',str(maxsize),'--retry','1','--retry-delay','2',
         '-o',str(destination),url],timeout=130)

def atomic_json(path,obj):
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(tmp,path)

def catalog(cache, fresh=False):
    if fresh or not cache.exists() or time.time()-cache.stat().st_mtime>86400:
        with tempfile.TemporaryDirectory() as d:
            raw=Path(d)/'catalog.json'
            download(CATALOG,raw,10_000_000)
            data=json.loads(raw.read_text())
            if not isinstance(data,list) or not data:
                raise RuntimeError('Catalogue invalide')
            atomic_json(cache,data)
    data=json.loads(cache.read_text())
    out={}
    for t in data:
        if not isinstance(t,dict): continue
        vid=youtube_id(t.get('video'))
        filename=t.get('filename')
        isrc=t.get('isrc')
        if not (vid and isinstance(filename,str) and filename.lower().endswith('.mp3')
                and '/' not in filename and '\\' not in filename
                and re.fullmatch(r'[A-Z0-9]{12}',str(isrc))):
            continue
        out[vid]=dict(title=str(t.get('title','')),artist='Kevin MacLeod',isrc=isrc,
            source=ROOT+'mp3-royaltyfree/'+quote(filename,safe=''),
            author_page=ROOT+'index.html?isrc='+isrc,
            license='CC BY 4.0',license_url=LICENSE,video='https://youtu.be/'+vid,
            duration_label=t.get('length'),genre=t.get('genre'),bpm=t.get('bpm'))
    # Verified mappings published by Scott Buckley: official announcement with
    # YouTube URL and direct full-mix download on the artist's official page.
    for vid, title, slug, month in (
        ("RJqoB25PKcU","Reawakening","reawakening","2023/05"),
        ("cVzNlhXGNg4","Effervescence","effervescence","2023/07"),
        ("d5TEafLZIP0","Cirrus","cirrus","2023/03"),
    ):
        out[vid]=dict(title=title,artist="Scott Buckley",file_key="SB-"+vid,
            source="https://www.scottbuckley.com.au/library/wp-content/uploads/"+month+"/"+title+".mp3",
            author_page="https://www.scottbuckley.com.au/library/"+slug+"/",
            license="CC BY 4.0",license_url=LICENSE,video="https://youtu.be/"+vid,
            duration_label=None,genre=None,bpm=None)
    return out, len(data)

def probe(f):
    a=json.loads(run(['ffprobe','-v','error','-select_streams','a:0','-show_entries',
                      'stream=codec_name,bit_rate,sample_rate,channels:format=duration,size',
                      '-of','json',str(f)]).stdout)
    s=a['streams'][0]; fmt=a['format']
    return dict(codec=s['codec_name'],bitrate=int(s.get('bit_rate',0)),
                sample_rate=int(s['sample_rate']),channels=int(s['channels']),
                duration=float(fmt['duration']),bytes=int(fmt['size']))

def digest(f):
    h=hashlib.sha256()
    with f.open('rb') as r:
        for chunk in iter(lambda:r.read(1048576),b''): h.update(chunk)
    return h.hexdigest()

def validate(f,orig=None):
    info=probe(f)
    if (info['codec'],info['bitrate'],info['channels'],info['sample_rate'])!=('mp3',320000,2,44100):
        raise RuntimeError('Format ou débit incorrect')
    if orig and abs(info['duration']-orig['duration'])>0.15:
        raise RuntimeError('Durée altérée')
    run(['ffmpeg','-v','error','-xerror','-nostdin','-threads','1','-i',str(f),'-f','null','-'])
    return info

def choose_tracks(index,total):
    # Prioritize the initial five and then short dance/electronic recordings
    # according to catalog metadata, not listening-based musical selection.
    def seconds(t):
        try:
            h,m,s=map(int,t['duration_label'].split(':'))
            return 3600*h+60*m+s
        except (ValueError,AttributeError): return 100000
    ranking=[id for id in PICKS if id in index]
    def eligible(t):
        try: return 90<=int(t['bpm'])<=145 and 90<=seconds(t)<=300
        except (ValueError,TypeError): return False
    ranking.extend(v for v,t in index.items() if v not in ranking and eligible(t))
    ranking.extend(v for v,t in index.items() if v not in ranking and 90<=seconds(t)<=300)
    return ['https://youtu.be/'+v for v in ranking[:total]]

class Engine:
    def __init__(self,out,index,limit):
        self.out=out
        self.index=index
        self.limit=limit
        self.lock=threading.Lock()
        self.reserved=0
        self.state_path=out/'state.json'
        self.state=json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
    def existing_bytes(self):
        return sum(f.stat().st_size for f in self.out.glob('*.mp3'))
    def reserve(self,amount):
        with self.lock:
            if self.existing_bytes()+self.reserved+amount>self.limit:
                raise RuntimeError('Plafond local de stockage atteint')
            self.reserved+=amount
    def release(self,amount):
        with self.lock: self.reserved-=amount
    def job(self,vid):
        t=self.index[vid]; start=time.monotonic()
        result={'id':vid,'title':t['title'],'artist':t['artist'],'license':t['license'],'license_url':t['license_url'],'source':t['source'],
                'author_page':t['author_page'],'youtube':t['video']}
        path=self.out/((t.get("file_key") or t["isrc"])+".mp3")
        prev=self.state.get(vid,{})
        if path.exists() and prev.get('sha256') and prev['sha256']==digest(path):
            return dict(result,status='cached',file=path.name,**probe(path),
                        sha256=prev['sha256'],elapsed=round(time.monotonic()-start,3))
        # Up to 100 MB download, no huge queue in RAM. Reserve likely encoded output
        # plus margin, then reconcile actual duration and bytes before atomic publish.
        try:
            h,m,s=map(int,t['duration_label'].split(':'))
            estimate=(h*3600+m*60+s)*40000+1_000_000
        except (ValueError,AttributeError):
            estimate=MAX_DOWNLOAD
        estimate=max(1_000_000,estimate)
        reserved=False
        try:
            self.reserve(estimate);reserved=True
            with tempfile.TemporaryDirectory(dir=self.out) as temp:
                src=Path(temp)/'input.mp3'; dst=Path(temp)/'verified.mp3'
                download(t['source'],src,MAX_DOWNLOAD)
                orig=probe(src)
                if orig['duration']<=0: raise RuntimeError('Audio vide')
                src_sha=digest(src)
                run(['ffmpeg','-v','error','-nostdin','-y','-threads','1','-i',str(src),
                    '-map','0:a:0','-vn','-map_metadata','-1','-c:a','libmp3lame',
                    '-b:a','320k','-ac','2','-ar','44100',
                    '-metadata','title='+t['title'],'-metadata','artist='+t['artist'],
                    '-metadata','comment='+t['license']+' '+LICENSE+'; '+t['author_page']+'; transcoded to 320 kbps',str(dst)])
                info=validate(dst,orig); sha=digest(dst)
                with self.lock:
                    other=next((k for k,v in self.state.items() if k!=vid and v.get('source_sha256')==src_sha and (self.out/v.get('file','')).is_file()),None)
                    if other: return dict(result,status='duplicate_audio',same_as=other,elapsed=round(time.monotonic()-start,3))
                    if self.existing_bytes()-(path.stat().st_size if path.exists() else 0)+info['bytes']+self.reserved-estimate>self.limit:
                        raise RuntimeError('Plafond de stockage atteint')
                    os.replace(dst,path)
                    self.state[vid]=dict(file=path.name,sha256=sha,source_sha256=src_sha)
                    atomic_json(self.state_path,self.state)
                return dict(result,status='converted',file=path.name,source_bitrate=orig['bitrate'],
                    source_duration=orig['duration'],**info,sha256=sha,
                    decoded_without_errors=True,elapsed=round(time.monotonic()-start,3))
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
            if isinstance(e,subprocess.CalledProcessError):
                reason=e.stderr.decode(errors='replace')[-300:]
            else: reason=str(e)
            return dict(result,status='error',reason=reason,elapsed=round(time.monotonic()-start,3))
        finally:
            if reserved: self.release(estimate)
    def batch(self,urls,workers):
        results=[]; seen=set(); queue=[]
        for url in urls:
            vid=youtube_id(url)
            if vid not in self.index:
                results.append(dict(url=url,status='unresolved',reason='Aucune correspondance publique autorisée dans le catalogue'))
            elif vid in seen:
                results.append(dict(url=url,status='duplicate_request'))
            else: seen.add(vid);queue.append(vid)
        with cf.ThreadPoolExecutor(max_workers=workers) as pool:
            jobs={pool.submit(self.job,k):k for k in queue}
            for f in cf.as_completed(jobs):
                r=f.result();results.append(r)
                print(f"{r.get('status')}: {r.get('title')} ({r.get('elapsed')} s)",file=sys.stderr,flush=True)
        return results

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,default=Path('output'))
    p.add_argument('--workers',type=int,default=4,choices=range(1,7))
    p.add_argument('--limit-gb',type=float,default=9.0)
    p.add_argument('--fresh-catalog',action='store_true')
    q=p.add_mutually_exclusive_group(required=True)
    q.add_argument('--test',type=int,choices=(5,25,100))
    q.add_argument('--queue',type=Path,help='JSON array of YouTube URLs')
    q.add_argument('--list',action='store_true')
    a=p.parse_args()
    if not 0<a.limit_gb<=10: p.error('Choose a local cap up to 10 GB')
    a.out.mkdir(parents=True,exist_ok=True)
    index,entries=catalog(a.out/'publisher_catalog.json',a.fresh_catalog)
    if a.list:
        print(json.dumps({'tracks':len(index),'catalog_entries':entries,'links':[t['video'] for t in index.values()]},indent=2)); return
    urls=choose_tracks(index,a.test) if a.test else json.loads(a.queue.read_text())
    if not isinstance(urls,list) or any(not isinstance(x,str) for x in urls) or len(urls)>100:
        p.error('Queue must have at most 100 URL strings')
    start=time.monotonic()
    e=Engine(a.out,index,int(a.limit_gb*1_000_000_000))
    results=e.batch(urls,a.workers);elapsed=round(time.monotonic()-start,3)
    c=dict(Counter(r['status'] for r in results))
    report=dict(date=datetime.now(timezone.utc).isoformat(),catalog_entries=entries,matched_links=len(index),
                requested=len(urls),parallel_workers=a.workers,status_counts=c,elapsed_seconds=elapsed,
                total_mp3_bytes=e.existing_bytes(),results=results)
    atomic_json(a.out/f'report_{a.test or "queue"}.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='results'},indent=2))
if __name__=='__main__':main()
