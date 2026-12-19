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
def discover(track):
    import os
    key=os.environ.get("YOUTUBE_API_KEY")
    if not key:
        print("YouTube API key missing")
        return []
    query=urllib.parse.urlencode({"key":key,"part":"snippet","type":"video","q":track["title"],"maxResults":5})
    with urllib.request.urlopen("https://www.googleapis.com/youtube/v3/search?"+query,timeout=30) as response:
        data=json.load(response)
    candidates=[{"title":i["snippet"]["title"],"channel":i["snippet"]["channelTitle"],"url":"https://www.youtube.com/watch?v="+i["id"]["videoId"]} for i in data.get("items",[]) if i.get("id",{}).get("videoId")]
    (ROOT/("youtube-"+str(int(track["id"]))+".json")).write_text(json.dumps(candidates,ensure_ascii=False,indent=2))
    print("YouTube candidates:",len(candidates),track["title"])
    # Watch URLs are not downloadable audio sources. Use separately authorized media.
    return []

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
