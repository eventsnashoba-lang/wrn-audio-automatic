#!/usr/bin/env python3
"""WRN isolated vocal queue: only explicitly verified, complete licensed sources."""
import hashlib, json, os, pathlib, re, subprocess, tempfile, urllib.parse
from publish_test_catalog import call
from hyper_converter import probe, validate, digest
import base64

PREFIX='hyper-x1-test/vocal-catalog/'
BUCKET='wrn-audio-cloud'
SAFE_CAP=100_000_000
TARGET_CAP=3_000_000_000
ROOT=pathlib.Path(__file__).parent

def storage_cap():
    p=json.loads((ROOT/'hyper-x1'/'storage-policy.json').read_text())
    if p.get('test_prefix')!=PREFIX or p.get('current_safe_cap_bytes')!=SAFE_CAP or p.get('target_cap_bytes')!=TARGET_CAP:
        raise RuntimeError('Invalid storage policy; publication stopped')
    if p.get('provider_spending_caps_verified') is True and p.get('account_usage_verified') is True:
        return TARGET_CAP
    return SAFE_CAP
def read(name): return json.loads((ROOT/'hyper-x1'/name).read_text())['tracks']
def url_ok(value):
    p=urllib.parse.urlsplit(value)
    return p.scheme=='https' and p.hostname and not p.username and not p.password and not p.query and not p.fragment and p.port in (None,443)
def pending_jobs(approved, existing, limit=5):
    """Select the next new unique recordings, not just the first five entries."""
    pending=[]
    names=set(existing)
    for t in approved:
        ident='v-'+hashlib.sha256((str(t['number'])+'|'+t['artist']+'|'+t['title']).encode()).hexdigest()[:20]
        name=PREFIX+ident+'.mp3'
        if name in names:
            continue
        names.add(name)
        pending.append((t,ident,name))
        if len(pending)>=limit:
            break
    return pending

def approved_sources():
    candidates={x['number']:x for x in read('vocal-candidates.json')}
    tracks=read('approved-vocal-sources.json')
    approved=[]
    for t in tracks:
        c=candidates.get(t.get('number'))
        if not c or (t.get('title'),t.get('artist'))!=(c['title'],c['artist']): raise ValueError('Candidate mismatch')
        if not all(t.get(k) is True for k in ('vocal_verified','full_recording_verified','free_download_verified','transcoding_verified','public_radio_streaming_verified','rights_reviewed')): raise ValueError('Missing rights or vocals verification')
        if not all(isinstance(t.get(k),str) and url_ok(t[k]) for k in ('direct_audio_url','rights_evidence_url','source_page')): raise ValueError('Invalid source or evidence URL')
        host=urllib.parse.urlsplit(t['direct_audio_url']).hostname.lower()
        if any(host==d or host.endswith('.'+d) for d in ('youtube.com','youtu.be','googlevideo.com','tiktok.com','tiktokcdn.com','spotify.com','apple.com')): raise ValueError('Streaming platform source forbidden')
        if not isinstance(t.get('license'),str) or not t['license'].strip() or not 60<=float(t['duration_seconds'])<=900: raise ValueError('Invalid license/duration')
        approved.append(t)
    print('Candidates:',len(candidates),'Approved sources:',len(approved))
    return approved

def retrieve(t,src,dst):
    subprocess.run(['curl','--fail','--silent','--show-error','--proto','=https','--max-time','60','--max-filesize','30000000','-o',str(src),t['direct_audio_url']],check=True,timeout=70)
    original=probe(src)
    if abs(original['duration']-float(t['duration_seconds']))>3: raise RuntimeError('Recording duration mismatch')
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-i',str(src),'-map','0:a:0','-vn','-map_metadata','-1','-c:a','libmp3lame','-b:a','320k','-ac','2','-ar','44100','-metadata','title='+t['title'],'-metadata','artist='+t['artist'],'-metadata','comment='+t['license']+'; '+t['rights_evidence_url']+'; transcoded to 320 kbps',str(dst)],check=True,timeout=120)
    info=validate(dst,original)
    return info

def retrieve_only(approved):
    if not approved:
        print('BLOCKED_NO_APPROVED_AUDIO: no authorized recording to retrieve; no upload.')
        return
    failures=0
    for t,ident,name in pending_jobs(approved,{},limit=5):
        try:
            with tempfile.TemporaryDirectory() as d:
                src=pathlib.Path(d)/'source.audio';dst=pathlib.Path(d)/'out.mp3'
                info=retrieve(t,src,dst)
                print('Retrieved and decoded:',t['title'],info['duration'],'seconds',info['bitrate'],'bps',digest(dst))
        except Exception as exc:
            failures+=1
            print('Retrieval failed:',t['title'],type(exc).__name__)
    if failures: raise RuntimeError('One or more approved recordings could not be retrieved')
    print('Retrieval-only test complete; no upload.')

def main():
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('--retrieve-only',action='store_true',help='Test retrieval and decoding independently of Backblaze; temporary files only')
    args=p.parse_args()
    approved=approved_sources()
    if args.retrieve_only:
        return retrieve_only(approved)
    if not approved:
        print('No approved sources; no download or upload attempted.')
        return
    key=os.environ['B2_KEY_ID']+':'+os.environ['B2_APPLICATION_KEY']
    auth=call('https://api.backblazeb2.com/b2api/v3/b2_authorize_account',{'Authorization':'Basic '+base64.b64encode(key.encode()).decode()})
    s=auth['apiInfo']['storageApi']; a=s.get('allowed',s)
    h={'Authorization':auth['authorizationToken'],'Content-Type':'application/json'}
    def api(name,body):
        return call(s['apiUrl']+'/b2api/v3/'+name,h,json.dumps(body).encode())
    bucket=a.get('bucketId')
    if bucket and a.get('bucketName')!=BUCKET: raise RuntimeError('Wrong bucket')
    if not bucket:
        matches=api('b2_list_buckets',{'accountId':auth['accountId'],'bucketName':BUCKET})['buckets']
        if len(matches)!=1: raise RuntimeError('Wrong bucket')
        bucket=matches[0]['bucketId']
    if not {'listFiles','writeFiles'}.issubset(a['capabilities']): raise RuntimeError('Writer must list and write files')
    existing={}
    cursor=None; seen_cursors=set()
    for _ in range(25):
        params={'bucketId':bucket,'prefix':PREFIX,'maxFileCount':1000}
        if cursor: params['startFileName']=cursor
        listing=api('b2_list_file_names',params)
        for f in listing['files']:
            if not f['fileName'].startswith(PREFIX): raise RuntimeError('Wrong catalog prefix')
            existing[f['fileName']]=f
        cursor=listing.get('nextFileName')
        if not cursor: break
        if not isinstance(cursor,str) or not cursor.startswith(PREFIX) or cursor in seen_cursors: raise RuntimeError('Invalid catalog cursor')
        seen_cursors.add(cursor)
    else: raise RuntimeError('Catalog pagination safety limit')
    # Count retained versions, not just visible current files, before new uploads.
    cap=storage_cap()
    pending=pending_jobs(approved,existing)
    used=0; cursor=None; file_id=None; seen=set(); versions=set()
    for _ in range(25):
        params={'bucketId':bucket,'prefix':PREFIX,'maxFileCount':1000}
        if cursor: params['startFileName']=cursor
        if file_id: params['startFileId']=file_id
        page=api('b2_list_file_versions',params)
        for f in page['files']:
            if not f['fileName'].startswith(PREFIX): raise RuntimeError('Wrong storage prefix')
            if f['fileId'] in versions: continue
            versions.add(f['fileId'])
            used+=int(f.get('contentLength',0))
        cursor=page.get('nextFileName'); file_id=page.get('nextFileId')
        if not cursor: break
        if not cursor.startswith(PREFIX) or (cursor,file_id) in seen: raise RuntimeError('Invalid versions cursor')
        seen.add((cursor,file_id))
    else: raise RuntimeError('Storage version pagination safety limit')
    print('Effective catalog byte cap:',cap,'Retained bytes:',used)
    if used>cap: raise RuntimeError('Existing storage exceeds safe cap; no upload')
    print('New recordings selected for this batch:',len(pending))
    for t,ident,name in pending:
        with tempfile.TemporaryDirectory() as d:
            src=pathlib.Path(d)/'source.audio';dst=pathlib.Path(d)/'out.mp3'
            info=retrieve(t,src,dst);data=dst.read_bytes()
            if used+len(data)>cap: raise RuntimeError('Vocal test storage cap reached')
            sha=digest(dst)
            meta=dict(id=ident,title=t['title'],artist=t['artist'],license=t['license'],license_url=t['rights_evidence_url'],author_page=t['source_page'],duration=info['duration'],bitrate=320000,sha256=sha,modified='Transcoded to 320 kbps',vocal_verified=True,rights_reviewed=True)
            encoded=urllib.parse.quote(json.dumps(meta,ensure_ascii=True,separators=(',',':')),safe='')
            if len(encoded)>5000: raise ValueError('Metadata too large')
            upload=api('b2_get_upload_url',{'bucketId':bucket})
            receipt=call(upload['uploadUrl'],{'Authorization':upload['authorizationToken'],'X-Bz-File-Name':name,'Content-Type':'audio/mpeg','X-Bz-Content-Sha1':hashlib.sha1(data).hexdigest(),'X-Bz-Info-wrnmeta':encoded},data)
            assert receipt['fileName']==name and receipt['contentLength']==len(data) and receipt['contentSha1']==hashlib.sha1(data).hexdigest()
            used+=len(data);existing[name]=receipt
            print('Published:',t['title'],len(data),'bytes')
    print('Vocal test storage:',used,'bytes')
if __name__=='__main__':main()
