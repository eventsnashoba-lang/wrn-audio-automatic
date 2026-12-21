#!/usr/bin/env python3
"""Turn verified test audio into a manifest. No remote write."""
import argparse, json, pathlib, hashlib, urllib.parse
p=argparse.ArgumentParser()
p.add_argument('report',type=pathlib.Path)
p.add_argument('--base-url',default='',help='Optional HTTPS public prefix, once separately validated')
a=p.parse_args()
if a.base_url:
    u=urllib.parse.urlparse(a.base_url)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment:
        p.error('Only an HTTPS directory prefix accepted')
root=a.report.parent
r=json.loads(a.report.read_text())
tracks=[]
for t in r['results']:
    if t['status'] not in ('converted','cached'): continue
    file=t['file']
    if pathlib.Path(file).name!=file or not file.endswith('.mp3'):
        raise ValueError('Unsafe file name')
    audio=root/file
    if hashlib.sha256(audio.read_bytes()).hexdigest()!=t['sha256']:
        raise RuntimeError('File changed: '+file)
    if t['codec']!='mp3' or t['bitrate']!=320000:
        raise RuntimeError('Format mismatch: '+file)
    tracks.append(dict(id=t['id'], title=t['title'], artist=t['artist'],
        audio_url=(a.base_url.rstrip('/')+'/' if a.base_url else '')+urllib.parse.quote(file),
        duration=t['duration'],bitrate=t['bitrate'],size=t['bytes'],sha256=t['sha256'],
        source=t['youtube'],attribution_url=t['author_page'],
        license=t['license'],license_url=t['license_url'],modified='Transcoded to 320 kbps'))
manifest={'schema':'wrn-hyper-converter-test/1','mode':'local-test' if not a.base_url else 'unverified-remote-prefix','tracks':tracks}
(root/'player_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False))
print(f'Manifest: {len(tracks)} verified tracks; no upload')
