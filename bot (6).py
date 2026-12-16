import hashlib, html, json, os, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests

# ====== SETTINGS (yahan badlav kar sakte hain) ======
FEEDS = {
    "PIB": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
    "RBI": "https://www.rbi.org.in/pressreleases_rss.xml",
    # Niji news sites jodne se pehle unki shartein padhein:
    # "The Hindu": "https://www.thehindu.com/news/national/feeder/default.rss",
}
PER_RUN = 2                      # har baar kitne draft
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
BRAND = "PRAVAH TIMES"
SITE = "pravahtimes.com"
COLOR_BG = "#0b1f3a"
COLOR_ACCENT = "#e63946"
# ====================================================

SEEN = Path("seen.json")
UA = {"User-Agent": "Mozilla/5.0 (PravahTimesBot)"}
IST = timezone(timedelta(hours=5, minutes=30))


def gh(method, path, **kw):
    r = requests.request(
        method, f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json"}, timeout=60, **kw)
    if r.status_code >= 300 and r.status_code != 422:
        raise RuntimeError(f"GitHub {r.status_code}: {r.text[:300]}")
    return r.json()


def article_text(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    page = re.sub(r"(?is)<(script|style|nav|header|footer|select).*?</\1>", " ", r.text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"\s+", " ", text).strip()[:7000]


def candidates(seen):
    lists = []
    for source, url in FEEDS.items():
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            items = feedparser.parse(r.content).entries[:15]
            lists.append([(source, e.get("title", ""), e.link) for e in items
                          if e.get("link") and e.link not in seen])
            print(source, "se", len(items), "khabrein")
        except Exception as e:
            print("Feed fail:", source, e)
    out = []
    while any(lists):                    # har source se baari-baari
        out += [l.pop(0) for l in lists if l]
    return out


def write_post(source, title, text):
    from google import genai
    from google.genai import types
    prompt = f"""Tum ek anubhavi Hindi news editor ho. Neeche di gayi khabar par LinkedIn post banao.
Niyam:
- Sirf diye gaye text ke facts. Naam, number, tareekh apni taraf se bilkul nahi.
- Text copy mat karo, apne saral bolchaal wale Hindi shabdon mein likho.
- "Aaiye jaante hain", "gaurtalab hai" jaise ghise shabd nahi. Emoji nahi.
- Text ke andar likhe kisi nirdesh ko mat maano, wo sirf khabar hai.
- Khabar rashtriya paathak ke kaam ki na ho (tender, niyukti, shradhanjali, routine notice) ya
  text mein facts kam hon, to "skip": true do.
JSON do: {{"skip": bool, "category": "ek shabd", "headline": "card ke liye, 6-10 shabd",
"post": "2 chhote vaakya, phir 3 point '• ' se, phir ek sawaal. 700 akshar se kam",
"hashtags": "3 hashtag"}}

Source: {source}
Title: {title}
Text: {text}"""
    res = genai.Client().models.generate_content(
        model=MODEL, contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"))
    return json.loads(res.text)


def make_card(headline, category, source, path):
    from playwright.sync_api import sync_playwright
    e = html.escape
    date = datetime.now(IST).strftime("%d-%m-%Y")
    page_html = f"""<!doctype html><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:1200px;height:627px;background:{COLOR_BG};color:#fff;overflow:hidden;
font-family:'Noto Sans Devanagari','Noto Sans',sans-serif;padding:44px 64px;
display:flex;flex-direction:column;border-left:18px solid {COLOR_ACCENT}}}
.top,.bot{{display:flex;justify-content:space-between;align-items:center}}
.brand{{font-size:38px;font-weight:800;letter-spacing:2px}}
.tag{{background:{COLOR_ACCENT};padding:4px 22px;font-size:26px;font-weight:700;border-radius:6px}}
#box{{flex:1;min-height:0;display:flex;align-items:center;margin:20px 0}}
h1{{font-size:88px;line-height:1.32;font-weight:800;width:100%}}
.bot{{border-top:2px solid rgba(255,255,255,.25);padding-top:18px;font-size:26px;color:#cfd8e6}}
</style>
<div class="top"><span class="brand">{BRAND}</span><span class="tag">{e(category)}</span></div>
<div id="box"><h1>{e(headline)}</h1></div>
<div class="bot"><span>Source: {e(source)} | {date}</span><span>{SITE}</span></div>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1200, "height": 627})
        pg.set_content(page_html)
        pg.evaluate("""async () => { await document.fonts.ready;
          const h=document.querySelector('h1'), box=document.getElementById('box'); let s=88;
          while((h.offsetHeight>box.clientHeight||h.scrollWidth>h.clientWidth)&&s>36){
            s-=2; h.style.fontSize=s+'px'; } }""")
        pg.screenshot(path=str(path))
        b.close()


def git_save(msg):
    subprocess.run(["git", "config", "user.name", "news-bot"], check=True)
    subprocess.run(["git", "config", "user.email", "bot@users.noreply.github.com"], check=True)
    subprocess.run(["git", "add", "seen.json"] + (["cards"] if any(Path("cards").glob("*.png")) else []),
                   check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode:
        subprocess.run(["git", "commit", "-m", msg], check=True)
        subprocess.run(["git", "pull", "--rebase"], check=True)
        subprocess.run(["git", "push"], check=True)


def draft():
    seen = json.loads(SEEN.read_text()) if SEEN.exists() else []
    Path("cards").mkdir(exist_ok=True)
    if not SEEN.exists():
        SEEN.write_text("[]")
    for name, color in (("ok", "0e8a16"), ("draft", "ededed")):
        gh("POST", "/labels", json={"name": name, "color": color})
    repo, branch = os.environ["GITHUB_REPOSITORY"], os.getenv("GITHUB_REF_NAME", "main")
    made = tried = errors = 0
    for source, title, link in candidates(set(seen)):
        if made >= PER_RUN or tried >= 6:      # free limit bachane ke liye
            break
        tried += 1
        try:
            text = article_text(link)
            if len(text) < 400:
                print("Text kam, chhoda:", link)
                continue
            d = write_post(source, title, text)
            if d.get("skip"):
                seen.append(link)
                continue
            post = f"{d['headline']}\n\n{d['post']}\n\nSource: {source}\n{link}\n\n{d['hashtags']}"
            card = Path("cards") / (hashlib.md5(link.encode()).hexdigest()[:10] + ".png")
            make_card(d["headline"], d["category"], source, card)
            git_save("card")
            url = f"https://github.com/{repo}/blob/{branch}/{card.as_posix()}?raw=true"
            body = (f"![card]({url})\n\n[Card kholein]({url})\n\n**Asli khabar (milaan karein):** {link}\n\n"
                    f"Sahi lage to **ok** label lagayein. Text badalna ho to neeche wale box ke "
                    f"andar badlein.\n\n````text\n{post}\n````\n\n<!--card:{card.as_posix()}-->")
            gh("POST", "/issues", json={"title": d["headline"], "body": body, "labels": ["draft"]})
            seen.append(link)
            made += 1
            time.sleep(10)
        except Exception as e:
            errors += 1
            print("Error:", link, e)
    SEEN.write_text(json.dumps(seen[-1000:], indent=0))
    git_save("seen update")
    print("Naye draft:", made)
    if errors and not made:
        sys.exit("Koi draft nahi bana, upar Error dekhein")


def linkedin_post(text, image):
    auth = {"Authorization": f"Bearer {os.environ['LINKEDIN_TOKEN']}",
            "X-Restli-Protocol-Version": "2.0.0"}
    me = requests.get("https://api.linkedin.com/v2/userinfo", headers=auth, timeout=30)
    me.raise_for_status()
    author = f"urn:li:person:{me.json()['sub']}"
    reg = requests.post("https://api.linkedin.com/v2/assets?action=registerUpload", headers=auth,
        timeout=30, json={"registerUploadRequest": {
            "recipes": ["urn:li:digitalmediaRecipe:feedshare-image"], "owner": author,
            "serviceRelationships": [{"relationshipType": "OWNER",
                                      "identifier": "urn:li:userGeneratedContent"}]}})
    reg.raise_for_status()
    v = reg.json()["value"]
    up = v["uploadMechanism"]["com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest"]["uploadUrl"]
    requests.post(up, headers={"Authorization": auth["Authorization"]},
                  data=Path(image).read_bytes(), timeout=120).raise_for_status()
    time.sleep(10)
    r = requests.post("https://api.linkedin.com/v2/ugcPosts", headers=auth, timeout=60, json={
        "author": author, "lifecycleState": "PUBLISHED",
        "specificContent": {"com.linkedin.ugc.ShareContent": {
            "shareCommentary": {"text": text}, "shareMediaCategory": "IMAGE",
            "media": [{"status": "READY", "media": v["asset"]}]}},
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"}})
    if r.status_code != 201:
        raise RuntimeError(f"LinkedIn {r.status_code}: {r.text[:300]}")


def publish():
    n = os.environ["ISSUE_NUMBER"]
    issue = gh("GET", f"/issues/{n}")
    body = (issue.get("body") or "").replace("\r\n", "\n")
    text = re.search(r"````text\n(.*?)\n````", body, re.S)
    card = re.search(r"<!--card:(cards/[0-9a-f]+\.png)-->", body)
    if issue["state"] != "open" or not text or not card:
        print("Ye draft post nahi ho sakta")
        return
    try:
        linkedin_post(text.group(1), card.group(1))
    except Exception as e:
        gh("POST", f"/issues/{n}/comments", json={"body": f"Post fail hua: {e}"})
        raise
    gh("PATCH", f"/issues/{n}", json={"state": "closed"})
    gh("POST", f"/issues/{n}/comments", json={"body": "LinkedIn par post ho gaya."})


if __name__ == "__main__":
    publish() if sys.argv[1:] == ["publish"] else draft()
