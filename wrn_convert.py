import json, pathlib, subprocess, tempfile, urllib.request, urllib.parse
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "audio"
OUT.mkdir(exist_ok=True)
def run(*args):
    return subprocess.check_output(args, stderr=subprocess.STDOUT, text=True)
def duration(p):
    return float(run("ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(p)).strip())
run("ffmpeg","-version")
run("ffprobe","-version")
import unicodedata
def norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().split())
def discover(track):
    # Jamendo provides full tracks with explicit download permission.
    # Require exact artist/title and CC0 or CC BY for radio reuse.
    import os
    client=os.environ.get("JAMENDO_CLIENT_ID")
    if not client: return []
    artist, sep, title=track["title"].partition(" – ")
    if not sep: return []
    query=urllib.parse.urlencode({"client_id":client,"format":"json","search":title,"limit":100,"include":"licenses"})
    with urllib.request.urlopen("https://api.jamendo.com/v3.0/tracks/?"+query,timeout=30) as response:
        data=json.load(response)
    urls=[]
    for item in data.get("results",[]):
        if norm(item.get("artist_name",""))!=norm(artist) or norm(item.get("name",""))!=norm(title): continue
        license_url=item.get("license_ccurl","")
        if not (license_url.startswith("https://creativecommons.org/licenses/by/") or license_url.startswith("https://creativecommons.org/publicdomain/zero/")): continue
        if not item.get("audiodownload_allowed"): continue
        url=item.get("audiodownload","")
        if url.startswith("https://"):
            urls.append(url)
            print("Licensed source:",item.get("id"),license_url,artist,title)
    return urls[:3]

catalog=[]
for track in json.loads((ROOT/"queue.json").read_text()):
    sources=track.get("sources",[]) if track.get("authorized") else []
    if not sources:
        try: sources=discover(track)
        except Exception as exc: print("Discovery failed:",type(exc).__name__)
    if not sources:
        print("No licensed source:",track["title"])
        continue
    ident=str(int(track["id"]))
    dest=OUT/(ident+".mp3")
    for url in sources[:3]:
        if urllib.parse.urlparse(url).scheme != "https": continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                src=pathlib.Path(tmp)/"source"
                converted=pathlib.Path(tmp)/"converted.mp3"
                with urllib.request.urlopen(url,timeout=60) as response, src.open("wb") as f:
                    if response.headers.get_content_type()=="text/html": raise ValueError("Not media")
                    while chunk:=response.read(1048576):
                        f.write(chunk)
                        if f.tell()>200*1024*1024: raise ValueError("File too large")
                original=duration(src)
                run("ffmpeg","-nostdin","-v","error","-i",str(src),"-vn","-c:a","libmp3lame","-b:a","320k",str(converted))
                actual=duration(converted)
                if actual<1 or abs(original-actual)>2: raise ValueError("Duration mismatch")
                run("ffmpeg","-v","error","-xerror","-i",str(converted),"-f","null","-")
                converted.replace(dest)
                catalog.append({"id":ident,"url":"audio/"+dest.name,"duration":actual})
                break
        except Exception as exc:
            print("Track",ident,"source failed:",type(exc).__name__)
(ROOT/"catalog.json").write_text(json.dumps(catalog,indent=2))
print("Verified tracks:",len(catalog))
