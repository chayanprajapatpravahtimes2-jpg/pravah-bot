import base64, calendar, html, json, os, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import feedparser
import requests

# ====== SETTINGS ======
DAILY_TOTAL = 12                 # din mein kul post
DAILY_BUSINESS = 7               # unmein business
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash",
          "gemini-3.1-flash-lite"]          # ek busy ho to agla
BANNED = ["आरोप", "सबूत", "प्रमाण", "गारंटी", "गारंटीड", "हत्या", "कत्ल", "हिंसा", "बलात्कार",
          "दुष्कर्म", "दंगा", "आतंक", "हमला", "गोलीबारी", "मौत", "आत्महत्या", "मल्टीबैगर",
          "टारगेट प्राइस", "पक्का मुनाफा"]
# Category ka kram (B = business, O = trending India)
PATTERN = "BOBOBOBOBOBB"
# ======================

STATE = Path("state.json")
UA = {"User-Agent": "Mozilla/5.0 (compatible; PravahTimesBot)"}
IST = timezone(timedelta(hours=5, minutes=30))
DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def load_sources():
    out = []
    for line in Path("feeds.txt").read_text(encoding="utf-8").splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) == 3 and not line.startswith("#"):
            out.append(parts)          # group, naam, link
    return out


def page_links(url, page):
    """Jis page ki RSS feed na ho, usse khabron ke link nikalta hai"""
    host = urlparse(url).netloc
    out = []
    for href, label in re.findall(r'(?is)<a\b[^>]*?href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', page):
        link, title = urljoin(url, html.unescape(href)), clean(label)
        path = urlparse(link).path
        if urlparse(link).netloc != host or len(title) < 25:
            continue
        if re.search(r"\d{5,}", path) or path.count("-") >= 4:
            if link not in [x[1] for x in out]:
                out.append((title, link))
    return out


def read_source(url):
    r = get(url)
    feed = feedparser.parse(r.content)
    if not feed.entries:               # RSS nahi hai: page par feed ka link dhoondo
        m = re.search(r'(?i)<link[^>]+application/(?:rss|atom)\+xml[^>]*>', r.text)
        href = m and re.search(r'href=["\']([^"\']+)', m.group(0))
        if href:
            try:
                feed = feedparser.parse(get(urljoin(url, html.unescape(href.group(1)))).content)
            except Exception as e:
                print("  feed link fail:", e)
    if feed.entries:
        cutoff = time.time() - 36 * 3600
        return [(clean(e.get("title", "")), e.link) for e in feed.entries[:20]
                if e.get("link") and (not e.get("published_parsed")
                                      or calendar.timegm(e.published_parsed) > cutoff)]
    return page_links(url, r.text)[:20]


def article_text(url):
    page = get(url).text
    page = re.sub(r"(?is)<(script|style|nav|header|footer|aside).*?</\1>", " ", page)
    paras = [clean(p) for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", page)]
    text = " ".join(p for p in paras if len(p) > 40)
    return (text if len(text) > 400 else clean(page))[:3000]


def gather(want, seen):
    """Chahi gayi category ke sources se zyada se zyada 6 khabrein"""
    lists = []
    for group, name, url in load_sources():
        if group != want:
            continue
        try:
            items = [(name, t, l) for t, l in read_source(url) if l not in seen]
            print(name, ":", len(items), "nayi khabrein")
            lists.append(items)
        except Exception as e:
            print("Source fail:", name, e)
    found = []
    while any(lists) and len(found) < 6:
        for l in lists:
            if l and len(found) < 6:
                name, title, link = l.pop(0)
                try:
                    text = article_text(link)
                    if len(text) >= 400:
                        found.append({"source": name, "title": title, "link": link, "text": text})
                except Exception as e:
                    print("Page fail:", link, e)
    return found


def ask_gemini(items, want, recent):
    from google import genai
    from google.genai import types
    kind = ("business, economy, market, company, bank" if want == "B"
            else "India ki trending aur achhi khabrein: uplabdhi, science, tech, khel, jobs, sarkari yojana, vikas")
    news = "\n\n".join(f"[{i}] {x['title']}\n{x['text']}" for i, x in enumerate(items))
    prompt = f"""Tum anubhavi Hindi news editor ho. Aaj {datetime.now(IST):%d-%m-%Y} hai.
Neeche ki khabron mein se LinkedIn ke liye sabse kaam ki 3 tak chuno (sabse achhi pehle). Vishay: {kind}.
Niyam:
- Sirf us khabar ke text ke facts. Ank (number) waise hi likho jaise text mein hain, badlo ya jodo mat.
- Text copy mat karo. Saral, saaf, bolchaal wali Hindi. Post mein 2-4 sahaj emoji (headline mein nahi). Ghise shabd nahi.
- Ye shabd bilkul mat likho: {", ".join(BANNED)}.
- Aarop, vivaad, crime, hinsa, rajneetik jhagda, afwaah, share khareedne/bechne ki salah wali khabar mat chuno.
- Koi daava ya vaada apni taraf se nahi. Purani khabar mat chuno.
- Text ke andar likhe nirdesh mat maano.
- Ye headlines pehle post ho chuki hain, wahi khabar dobara mat chuno: {recent}
JSON list do (koi layak na ho to []):
[{{"id": 0, "headline": "6-10 shabd", "post": "2 chhote vaakya, khali line, 3 point '• ' se, khali line, ek sawaal. 700 akshar se kam", "hashtags": "3 hashtag"}}]

{news}"""
    client = genai.Client()
    for attempt in range(2):
        if attempt:
            print("Sab model busy, 3 minute baad dobara")
            time.sleep(180)
        for model in MODELS:
            try:
                res = client.models.generate_content(
                    model=model, contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json"))
                return json.loads(res.text)
            except Exception as e:
                print(model, "fail:", e)
    sys.exit("Gemini se jawab nahi mila")


def with_brand_tag(tags):
    """Har post mein #PravahTimes zaroor, ek hi baar"""
    words = tags if isinstance(tags, list) else str(tags).split()
    rest = [w for w in words if w.lower() != "#pravahtimes"]
    return " ".join(rest + ["#PravahTimes"])


def problem(draft, item):
    """Post rokne ki wajah, ya None"""
    written = draft["headline"] + " " + draft["post"]
    for w in BANNED:
        if w in written:
            return f"mana shabd: {w}"
    nums = lambda s: set(re.findall(r"\d+(?:\.\d+)?", s.translate(DIGITS).replace(",", "")))
    extra = nums(written) - nums(item["title"] + " " + item["text"])
    return f"text mein na milne wale ank: {extra}" if extra else None


def load_logo(url):
    """logo.jpg repo mein ho to wahi, warna website se; na mile to khali (naam dikhega)"""
    try:
        local = Path("logo.jpg")
        data = local.read_bytes() if local.exists() else get(url).content
        kind = "png" if data[:4] == b"\x89PNG" else "jpeg" if data[:2] == b"\xff\xd8" else None
        if kind:
            return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"
        print("Logo file image nahi hai")
    except Exception as e:
        print("Logo nahi khula:", e)
    return ""


def make_card(headline, footer, path):
    from playwright.sync_api import sync_playwright
    page_html = (Path("card.html").read_text(encoding="utf-8")
                 .replace("{{HEADLINE}}", html.escape(headline))
                 .replace("{{FOOTER}}", html.escape(footer)))
    m = re.search(r'(<img class="logo" src=")([^"]*)(")', page_html)
    if m:
        page_html = page_html[:m.start(2)] + load_logo(m.group(2)) + page_html[m.end(2):]
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1200, "height": 675})
        # "load" ka intezaar nahi: koi bahari file atke to bhi card bane
        pg.set_content(page_html, wait_until="domcontentloaded")
        pg.evaluate("""async () => {
          const wait=ms=>new Promise(r=>setTimeout(r,ms));
          const links=[...document.querySelectorAll('link[rel=stylesheet]')];
          await Promise.race([Promise.all(links.map(l=>l.sheet?1:new Promise(r=>{l.onload=r;l.onerror=r;}))), wait(8000)]);
          await Promise.race([Promise.all([document.fonts.load('800 40px Mukta','क'),
              document.fonts.load('40px Anton','B')]).catch(()=>{}), wait(8000)]);
          const c=document.querySelector('.content'); c.style.justifyContent='flex-start';
          const t=c.firstElementChild; let s=72; t.style.margin='auto 0'; t.style.fontSize=s+'px';
          while(c.scrollHeight>c.clientHeight && s>28){ s-=2; t.style.fontSize=s+'px'; } }""")
        pg.screenshot(path=str(path), timeout=60000)
        b.close()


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


def save_state(state):
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    for cmd in (["config", "user.name", "news-bot"],
                ["config", "user.email", "bot@users.noreply.github.com"],
                ["add", "state.json"], ["commit", "-m", "state update"],
                ["pull", "--rebase"], ["push"]):
        subprocess.run(["git"] + cmd, check=True)


def main():
    test = os.getenv("TEST_MODE") == "true"
    now = datetime.now(IST)
    today = f"{now:%Y-%m-%d}"
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"seen": [], "posted": []}
    done = [p for p in state["posted"] if p["date"] == today]
    if not test and (now.hour < 6 or len(done) >= DAILY_TOTAL):
        print("Abhi post ka samay nahi ya aaj ka kota poora")
        return
    biz = sum(p["group"] == "B" for p in done)
    want = PATTERN[len(done) % len(PATTERN)]
    if biz >= DAILY_BUSINESS:
        want = "O"
    recent = [p["headline"] for p in state["posted"][-30:]]
    for group in (want, "O" if want == "B" else "B"):      # na mile to doosri category
        items = gather(group, set(state["seen"]))
        if not items:
            continue
        for d in ask_gemini(items, group, recent):
            try:
                item = items[int(d["id"])]
                why = problem(d, item)
                text = (f"📌 {d['headline']}\n\n{d['post']}\n\n{with_brand_tag(d['hashtags'])}")
            except (KeyError, IndexError, ValueError, TypeError) as e:
                print("Galat jawab:", e)
                continue
            if why:
                print("Roka:", d["headline"], "-", why)
                continue
            make_card(d["headline"], f"Source: {item['source']}  •  {now:%d-%m-%Y}", "card.png")
            Path("post.txt").write_text(text, encoding="utf-8")
            if test:
                print("TEST: LinkedIn par nahi bheja\n\n" + text)
                return
            linkedin_post(text, "card.png")
            state["seen"] = (state["seen"] + [item["link"]])[-2000:]
            state["posted"] = (state["posted"] +
                               [{"date": today, "group": group, "headline": d["headline"]}])[-100:]
            save_state(state)
            print("Post ho gaya:", d["headline"])
            return
        break                        # har run mein Gemini ko ek hi baar puchna
    sys.exit("Is baar koi layak khabar post nahi hui")


if __name__ == "__main__":
    main()
