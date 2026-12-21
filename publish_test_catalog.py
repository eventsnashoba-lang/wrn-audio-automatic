#!/usr/bin/env python3
"""Publish a small verified, deduplicated batch to the private B2 test prefix."""
import os, json, base64, hashlib, pathlib, urllib.request, urllib.error, urllib.parse
from hyper_converter import catalog, Engine, atomic_json

PREFIX='hyper-x1-test/catalog/'
BUCKET='wrn-audio-cloud'
IDS=['RJqoB25PKcU','cVzNlhXGNg4','d5TEafLZIP0']
MAX_BYTES=100_000_000

def call(url,headers,data=None):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or not p.hostname or not p.hostname.endswith(('.backblazeb2.com','.backblaze.com')):
        raise RuntimeError('Invalid B2 host')
    req=urllib.request.Request(url,headers=headers,data=data)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=45) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError('B2 HTTP '+str(e.code)) from None

def main():
    key=os.environ['B2_KEY_ID']+':'+os.environ['B2_APPLICATION_KEY']
    auth=call('https://api.backblazeb2.com/b2api/v3/b2_authorize_account',{'Authorization':'Basic '+base64.b64encode(key.encode()).decode()})
    s=auth['apiInfo']['storageApi']; allowed=s.get('allowed',s)
    h={'Authorization':auth['authorizationToken'],'Content-Type':'application/json'}
    def api(name,body):
        return call(s['apiUrl']+'/b2api/v3/'+name,h,json.dumps(body).encode())
    bucket=allowed.get('bucketId')
    if bucket and allowed.get('bucketName')!=BUCKET: raise RuntimeError('Wrong bucket')
    if not bucket:
        matches=api('b2_list_buckets',{'accountId':auth['accountId'],'bucketName':BUCKET})['buckets']
        if len(matches)!=1: raise RuntimeError('Wrong bucket')
        bucket=matches[0]['bucketId']
    if not {'listFiles','writeFiles'}.issubset(allowed['capabilities']): raise RuntimeError('Writer must list and write files')
    listing=api('b2_list_file_names',{'bucketId':bucket,'prefix':PREFIX,'maxFileCount':100})
    if listing.get('nextFileName'): raise RuntimeError('Test catalog limit exceeded')
    existing={f['fileName']:f for f in listing['files']}
    used=sum(f['contentLength'] for f in existing.values())
    if used>MAX_BYTES: raise RuntimeError('Test storage cap reached')
    pending=[i for i in IDS if PREFIX+i+'.mp3' not in existing]
    if not pending:
        print('All three authorized test tracks already present; no upload')
        return
    out=pathlib.Path('catalog_output');out.mkdir(exist_ok=True)
    index,_=catalog(out/'publisher_catalog.json')
    report=Engine(out,index,500_000_000).batch(['https://youtu.be/'+i for i in pending],2)
    for t in report:
        if t['status']!='converted' or t['codec']!='mp3' or t['bitrate']!=320000 or not t['decoded_without_errors']:
            print('Source not published:',t.get('id'),t.get('status'))
            continue
        data=(out/t['file']).read_bytes()
        if hashlib.sha256(data).hexdigest()!=t['sha256'] or used+len(data)>MAX_BYTES: raise RuntimeError('Integrity or storage cap')
        name=PREFIX+t['id']+'.mp3'
        info={k:t[k] for k in ('id','title','artist','license','license_url','author_page','youtube','duration','sha256')}
        info['modified']='Transcoded to 320 kbps'
        info['bitrate']=320000
        upload=api('b2_get_upload_url',{'bucketId':bucket})
        receipt=call(upload['uploadUrl'],{'Authorization':upload['authorizationToken'],'X-Bz-File-Name':name,'Content-Type':'audio/mpeg','X-Bz-Content-Sha1':hashlib.sha1(data).hexdigest(),'X-Bz-Info-wrnmeta':urllib.parse.quote(json.dumps(info,ensure_ascii=True,separators=(',',':')),safe='')},data)
        assert receipt['fileName']==name and receipt['contentLength']==len(data) and receipt['contentSha1']==hashlib.sha1(data).hexdigest()
        used+=len(data)
        print('Published:',t['title'],len(data),'bytes')
    final=api('b2_list_file_names',{'bucketId':bucket,'prefix':PREFIX,'maxFileCount':100})
    names={f['fileName'] for f in final['files']}
    if any(PREFIX+i+'.mp3' not in names for i in IDS): raise RuntimeError('Not all three tracks published')
    print('Three authorized tracks verified in B2 listing; total test prefix bytes:',used)
if __name__=='__main__':main()
