"""Pyxbit etkilesim botu (resmi Instagram API, sadece bize gelenlere cevap verir).

1) Yorumdan DM: reels.e "LINK" (ya da WORLD / SHOP) yazan kisiye, o reels'teki tasarimin KENDI Etsy urun linki
   ozel mesajla gider (kisi basina bir kez, yorumdan sonraki 7 gun icinde) + yoruma kisa bir herkese acik cevap.
2) Gelen DM'ler: anahtar kelimeye gore (fiyat, link, kargo, olcu) kisa, samimi sablon cevap. Eslesmeyen mesaj Dogukan'a kalir.
Baskalarina ilk mesaj atmaz, baskalarinin gonderilerine yorum yapmaz.

  python instagram/engage.py            bir tur calisir
  python instagram/engage.py --dry      hicbir sey gondermez, ne yapacagini yazar
"""
import json, re, sys, random
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish import api, user_id, git, ROOT, QUEUE, STATE

ENG = ROOT / "instagram" / "engage.json"
SHOP = "https://pyxbit.etsy.com"
KEY = re.compile(r"\b(world|link|shop|want|need|where|buy)\b", re.I)
DRY = "--dry" in sys.argv

PUBLIC = ["sent it to your DMs ✨", "check your DMs 👾", "just sent you the link ✨", "it's in your DMs 🎮"]

def listing_url(lid):
    return f"https://www.etsy.com/listing/{lid}"

def dm_text(item):
    L = item.get("listing") or []
    if len(L) == 1:
        name, lid = L[0]
        return (f"hey! here's your world 👾\n\n{name} · XL pixel art desk mat (16x32 in)\n{listing_url(lid)}\n\n"
                f"a new pixel world drops every day, thanks for watching ✨")
    if L:
        lines = "\n".join(f"{i + 1}. {n}: {listing_url(l)}" for i, (n, l) in enumerate(L))
        return f"hey! here are both worlds 👾\n\n{lines}\n\nXL pixel art desk mats (16x32 in) ✨"
    return f"hey! here's the shop with all our pixel worlds 👾\n{SHOP}"

DM_RULES = [
    (re.compile(r"price|cost|how much|\$|usd", re.I),
     "hi! 👾 our XL pixel art desk mats (16x32 in) are on our Etsy shop, the current price is always shown there: " + SHOP),
    (re.compile(r"ship|deliver|arriv|country|europe|canada|uk\b", re.I),
     "hi! 👾 every mat is printed to order and ships from the USA. delivery options and times for your address show at checkout: " + SHOP),
    (re.compile(r"size|dimension|big|small|inch|cm\b", re.I),
     "hi! 👾 it's XL: 16 x 32 in (41 x 81 cm), room for a full keyboard and mouse. soft neoprene with a non-slip base: " + SHOP),
    (re.compile(r"link|shop|buy|where|etsy|store|order|purchase", re.I),
     "hi! 👾 here's our shop with all the pixel worlds: " + SHOP + "\n\nwhich one caught your eye? I can send you its direct link ✨"),
]

def load():
    return json.loads(ENG.read_text()) if ENG.exists() else {"comments": {}, "commenters": [], "dms": {}}

def save(E, msg):
    ENG.write_text(json.dumps(E, indent=1, ensure_ascii=False) + "\n")
    git("add", "instagram/engage.json")
    if git("status", "--porcelain", "instagram/engage.json"):
        git("commit", "-m", msg); git("pull", "--rebase"); git("push")

def comments_pass(E, me):
    queue = {q["id"]: q for q in json.loads(QUEUE.read_text())}
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = datetime.now(timezone.utc); n = 0
    for key, st in state.items():
        q = queue.get(key)
        if not q or q.get("type") not in ("reel", "image", "carousel") or st.get("status") != "published": continue
        at = datetime.fromisoformat(st["at"]) if st.get("at") else now
        if now - at > timedelta(days=7): continue
        try:
            data = api("GET", f"{st['media_id']}/comments", fields="id,text,username,timestamp,from", limit=50).get("data", [])
        except Exception as e:
            print("yorumlar okunamadi", key, str(e)[:200]); continue
        for c in data:
            cid = c["id"]; who = (c.get("from") or {}).get("id") or c.get("username")
            if cid in E["comments"] or c.get("username") == "pyxbit": continue
            if not KEY.search(c.get("text", "")):
                E["comments"][cid] = "skip"; continue
            if f"{who}:{key}" in E["commenters"]:
                E["comments"][cid] = "zaten"; continue                       # ayni kisiye ayni reels icin bir kez
            ts = datetime.fromisoformat(c["timestamp"].replace("+0000", "+00:00"))
            if now - ts > timedelta(days=7):
                E["comments"][cid] = "eski"; continue
            text = dm_text(q)
            if DRY:
                print("DM ->", c.get("username"), "|", text.splitlines()[0]); continue
            try:
                try:
                    api("POST", f"{me}/messages", recipient=json.dumps({"comment_id": cid}), message=json.dumps({"text": text}))
                except Exception:                                            # yedek: bagli Facebook Sayfasi uzerinden
                    api("POST", f"{PAGE_ID}/messages", _token=page_token(), recipient=json.dumps({"comment_id": cid}), message=json.dumps({"text": text}))
                E["comments"][cid] = "dm"; E["commenters"].append(f"{who}:{key}"); n += 1
                try: api("POST", f"{cid}/replies", message=random.choice(PUBLIC))
                except Exception as e: print("herkese acik cevap olmadi:", str(e)[:150])
            except Exception as e:
                E["comments"][cid] = "hata: " + str(e)[:200]
    return n

PAGE_ID = "1530401393488517"   # Pyxbit Facebook Sayfasi (@pyxbit'e bagli; DM'ler sayfa uzerinden)

def page_token():
    return api("GET", PAGE_ID, fields="access_token")["access_token"]

def dm_pass(E, me):
    try:
        pt = page_token()
        convs = api("GET", f"{PAGE_ID}/conversations", _token=pt, platform="instagram",
                    fields="id,updated_time,messages.limit(3){id,message,from,created_time}").get("data", [])
    except Exception as e:
        print("DM'ler okunamadi:", str(e)[:250]); return 0
    now = datetime.now(timezone.utc); n = 0
    for cv in convs:
        msgs = (cv.get("messages") or {}).get("data", [])
        if not msgs: continue
        last = msgs[0]; frm = last.get("from") or {}
        if frm.get("id") == me or frm.get("username") == "pyxbit": continue          # son mesaj bizden: bekle
        if last["id"] in E["dms"]: continue
        ts = datetime.fromisoformat(last["created_time"].replace("+0000", "+00:00"))
        if now - ts > timedelta(hours=23): E["dms"][last["id"]] = "eski"; continue  # 24 saat penceresi
        reply = next((r for rx, r in DM_RULES if rx.search(last.get("message") or "")), None)
        if not reply:
            E["dms"][last["id"]] = "dogukan"; continue                               # elle cevaplanacak
        if DRY: print("DM cevap ->", frm.get("username"), "|", reply[:60]); continue
        try:
            api("POST", f"{PAGE_ID}/messages", _token=pt, recipient=json.dumps({"id": frm["id"]}), message=json.dumps({"text": reply}))
            E["dms"][last["id"]] = "cevap"; n += 1
        except Exception as e:
            E["dms"][last["id"]] = "hata: " + str(e)[:200]
    return n

if __name__ == "__main__":
    me = user_id(); E = load()
    a = comments_pass(E, me); b = dm_pass(E, me)
    print(f"yorumdan DM: {a} · DM cevap: {b}")
    if not DRY: save(E, f"instagram: etkilesim ({a} link DM, {b} DM cevap)")
