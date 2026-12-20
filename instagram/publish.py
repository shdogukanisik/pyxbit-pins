"""Pyxbit Instagram yayinlayici (resmi API, Unified Login sistem kullanicisi).

  python instagram/publish.py                 zamani gelen kayitlari yayinlar
  python instagram/publish.py --check         baglantiyi dener, hicbir sey paylasmaz

Gizli deger: IG_TOKEN (sistem kullanicisi anahtari)
"""
import argparse, json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "instagram" / "queue.json"
STATE = ROOT / "instagram" / "state.json"
API = "https://graph.facebook.com/" + os.environ.get("GRAPH_VERSION", "v26.0")
MAX_LATE = timedelta(hours=12)


def api(method, path, _token=None, **params):
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url, data = f"{API}/{path}", None
    if method == "GET":
        url += "?" + query
    else:
        data = query.encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": "Bearer " + (_token or os.environ["IG_TOKEN"])})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode(errors='replace')[:600]}")


def user_id():
    # @pyxbit hesap kimligi (gizli bilgi degil)
    return os.environ.get("IG_USER_ID", "17841410491195835")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def save(state, message):
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    git("add", "-A", "instagram")
    if git("status", "--porcelain", "instagram"):
        git("commit", "-m", message)
        git("pull", "--rebase")
        git("push")


def media_url(path):
    base = os.environ.get("MEDIA_BASE") or \
        f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{git('rev-parse', 'HEAD')}"
    return f"{base}/{urllib.parse.quote(path)}"


def wait_ready(container):
    for _ in range(60):
        r = api("GET", container, fields="status_code,status")
        if r["status_code"] == "FINISHED":
            return
        if r["status_code"] in ("ERROR", "EXPIRED"):
            raise RuntimeError("Instagram videoyu/gorseli isleyemedi: " + str(r.get("status")))
        time.sleep(10)
    raise RuntimeError("Instagram 10 dakikada isleyemedi")


def make_container(user, item):
    kind, files, caption = item["type"], item["files"], item.get("caption", "")
    if kind == "reel":
        params = dict(media_type="REELS", video_url=media_url(files[0]), caption=caption,
                      thumb_offset=item.get("cover_ms"), share_to_feed="true",
                      cover_url=media_url(item["cover"]) if item.get("cover") else None)
    elif kind == "story":
        key = "video_url" if files[0].lower().endswith((".mp4", ".mov")) else "image_url"
        params = {"media_type": "STORIES", key: media_url(files[0])}
    elif kind == "image":
        params = dict(image_url=media_url(files[0]), caption=caption)
    elif kind == "carousel":
        children = []
        for f in files:
            child = api("POST", f"{user}/media", image_url=media_url(f), is_carousel_item="true")["id"]
            wait_ready(child)
            children.append(child)
        params = dict(media_type="CAROUSEL", children=",".join(children), caption=caption)
    else:
        raise RuntimeError("bilinmeyen tur: " + kind)
    container = api("POST", f"{user}/media", **params)["id"]
    wait_ready(container)
    return container


def run():
    user = None
    queue = json.loads(QUEUE.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now, failed = datetime.now(timezone.utc), False
    for item in queue:
        key = item["id"]
        if key in state and state[key].get("status") != "retry":
            continue
        due = datetime.fromisoformat(item["publish_at"])
        if due > now:
            continue
        if now - due > MAX_LATE:
            state[key] = {"status": "missed"}
            save(state, f"instagram: {key} kacirildi")
            failed = True
            continue
        try:
            user = user or user_id()
            try:
                container = make_container(user, item)
            except Exception:
                if not item.get("cover"):
                    raise
                # Kapak kabul edilmezse kapaksiz (videonun ilk karesi) yeniden dene.
                container = make_container(user, {k: v for k, v in item.items() if k != "cover"})
        except Exception as e:
            # Gecici hatalar (medya indirilemedi vb.) sonraki turda 3 kez daha denenir.
            tries = state.get(key, {}).get("tries", 0) + 1
            state[key] = {"status": "retry" if tries < 4 else "failed", "tries": tries, "error": str(e)}
            save(state, f"instagram: {key} hazirlanamadi ({tries}. deneme)")
            failed = True
            continue
        # Once kaydi isaretle: yayin yarida kalirsa ayni sey iki kez paylasilmasin.
        state[key] = {"status": "publishing"}
        save(state, f"instagram: {key} yayinlaniyor")
        try:
            media = api("POST", f"{user}/media_publish", creation_id=container)["id"]
        except Exception as e:
            state[key] = {"status": "unknown", "error": str(e)}
            save(state, f"instagram: {key} sonucu belirsiz, elle kontrol et")
            failed = True
            continue
        state[key] = {"status": "published", "media_id": media, "at": now.isoformat()}
        # Ilk yorum (@pyxbit olarak). Story'lere yorum yapilamaz. Hata paylasimi bozmaz.
        if item.get("first_comment") and item["type"] != "story":
            try:
                state[key]["comment_id"] = api("POST", f"{media}/comments", message=item["first_comment"])["id"]
            except Exception as e:
                state[key]["comment_error"] = str(e)
        # Yayinlanan dosyayi sil (baska bekleyen kayit kullanmiyorsa).
        still_needed = {f for q in queue if state.get(q["id"], {}).get("status") != "published"
                        for f in q["files"] + ([q["cover"]] if q.get("cover") else [])}
        for f in item["files"] + ([item["cover"]] if item.get("cover") else []):
            path = (ROOT / f).resolve()
            if f not in still_needed and path.is_relative_to(ROOT / "instagram" / "media"):
                path.unlink(missing_ok=True)
        save(state, f"instagram: {key} yayinlandi")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    if a.check:
        print(api("GET", user_id(), fields="username"))
        print(api("GET", f"{user_id()}/content_publishing_limit", fields="quota_usage,config"))
        try:
            print("izinler:", [p["permission"] for p in api("GET", "me/permissions")["data"] if p.get("status") == "granted"])
        except Exception as e:
            print("izinler okunamadi:", e)
    else:
        run()
