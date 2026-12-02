"""yt-dlp falso para probar la cola sin internet (DJHUB_YTDLP=tests/fake_ytdlp.py).

Playlists: https://soundcloud.com/x/sets/<nombre>-n<canciones>-f<números que fallan, separados por punto>
Cada canción baja en ~3 s con progreso y se crea copiando tests/fixtures/sample.m4a.
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "fixtures" / "sample.m4a"


def playlist(url):
    import re
    slug = urlsplit(url).path.rstrip("/").split("/")[-1]          # techno-n4-f2.3
    name = slug.split("-n")[0]
    m = re.search(r"-n(\d+)", slug)
    n = int(m.group(1)) if m else 3
    m = re.search(r"-f([\d.]+)", slug)
    fail = set(m.group(1).split(".")) if m else set()
    entries = []
    for i in range(1, n + 1):
        tid = f"{name}{i:03d}"
        entries.append({"id": tid, "title": f"Artista {i} - Tema {name} {i}", "duration": 90,
                        "url": f"https://soundcloud.com/fake/{tid}" + ("-fail" if str(i) in fail else "")})
    return name, entries


def main(argv):
    url = argv[-1]
    if "--dump-single-json" in argv:
        name, entries = playlist(url)
        print(json.dumps({"title": name, "entries": entries, "playlist_count": len(entries)}))
        return 0
    if "--dump-json" in argv:
        urls = Path(argv[argv.index("-a") + 1]).read_text("utf-8").split()
        for u in urls:
            tid = urlsplit(u).path.split("/")[-1].replace("-fail", "")
            print(json.dumps({"id": tid, "title": f"Tema {tid}", "uploader": "Artista Falso", "duration": 90,
                              "webpage_url": u, "extractor_key": "Soundcloud"}))
        return 0
    tid = urlsplit(url).path.split("/")[-1].replace("-fail", "")
    home = next(a.split(":", 1)[1] for a in argv if a.startswith("home:"))
    archive = Path(argv[argv.index("--download-archive") + 1])
    tpl_on = "--progress-template" in argv
    for k in range(1, 6):
        time.sleep(0.5)
        if tpl_on:
            print(f"[djhub] {k * 200000};1000000;NA;{400000 + k * 1000};{(5 - k) * 0.5}", flush=True)
        if url.endswith("-fail") and k == 3:
            print(f"ERROR: [soundcloud] {tid}: This track is not available in your country", flush=True)
            return 1
    shutil.copy(SAMPLE, Path(home) / f"Artista Falso - Tema {tid} [{tid}].m4a")
    with open(archive, "a", encoding="utf-8") as f:
        f.write(f"soundcloud {tid}\n")
    print(f"[download] 100% of 1.00MiB", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
