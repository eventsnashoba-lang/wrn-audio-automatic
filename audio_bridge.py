"""Manual test bridge. No deployment, no extraction from YouTube."""
import json, pathlib, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parent
def main():
    queue = json.loads((ROOT / "queue.json").read_text())
    # Existing converter accepts explicitly authorized direct media URLs only.
    subprocess.run([sys.executable, str(ROOT / "wrn_convert.py")], check=True)
    converted = {str(x["id"]): x for x in json.loads((ROOT / "catalog.json").read_text())}
    result = []
    for track in queue:
        ident = str(int(track["id"]))
        entry = {"id": ident, "title": track["title"], "status": "source_required"}
        if ident in converted:
            entry.update(converted[ident])
            entry["status"] = "verified_audio"
        else:
            candidates = ROOT / ("youtube-" + ident + ".json")
            if candidates.exists():
                entry["youtube_candidates_unverified"] = json.loads(candidates.read_text())
        result.append(entry)
    (ROOT / "bridge-test.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print("Verified audio:", len(converted), "/", len(queue))
if __name__ == "__main__":
    main()
