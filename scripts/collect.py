#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""새로고침 노출 레이더 수집기

깃허브 액션에서 1시간마다 돈다. 파이썬 표준 라이브러리만 쓴다.
    python3 -I scripts/collect.py <data 폴더>

깃허브 Secrets 에서 들어오는 값 (없으면 그 출처만 건너뜀)
    NAVER_ID, NAVER_SECRET   네이버 검색 키 (NAVER API HUB 키, 예전 개발자센터 키 둘 다 됨)
    KAKAO_KEY                다음 검색 키 (카카오 REST API 키)
    YT_KEY                   유튜브 Data API v3 키
    NTFY_TOPIC               휴대폰 알림 이름 (ntfy 앱)
화면에서 '새로 검색'을 누르면 Q(검색어), RID(요청 번호)가 같이 들어온다.

보관 기준
    네이버 검색 API 약관이 서버 보관을 최대 21일로 정해서, 모든 출처를 같은 기준으로
    '마지막으로 검색에 잡힌 날부터 21일'만 보관한다. 검색에 계속 잡히는 글은 계속 남는다.
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

VER = "0.2"
KST = ZoneInfo("Asia/Seoul")
APP_URL = "https://ds4eqm-lgtm.github.io/brand-radar/"
KEEP_DAYS = 21          # 관련 있는 것: 마지막으로 잡힌 날부터 21일
KEEP_OFF_DAYS = 3       # 관련 없어 접어 둔 것: 3일
OFF_CAP = 400           # 접어 둔 것은 최근 400건까지만
RUN_LOG = 72            # 실행 기록 보관 개수
MAX_KEYWORDS = 20
PAUSE = 0.15            # 호출 사이 쉬는 시간(초)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PROV_ORDER = ["naver", "daum", "youtube", "gnews", "alert"]
PROV_NAME = {"naver": "네이버", "daum": "다음", "youtube": "유튜브",
             "gnews": "구글 뉴스", "alert": "구글 알리미"}
TYPE_NAME = {"news": "뉴스", "blog": "블로그", "cafe": "카페", "kin": "지식iN",
             "web": "웹문서", "video": "영상"}

# (API 이름, 저장할 종류)
NAVER_KINDS = [("news", "news"), ("blog", "blog"), ("cafearticle", "cafe"),
               ("kin", "kin"), ("webkr", "web")]
# (API 이름, 저장할 종류, 한 번에 받는 개수)
KAKAO_KINDS = [("web", "web", 50), ("blog", "blog", 50), ("cafe", "cafe", 50),
               ("vclip", "video", 30)]

DEFAULT_CFG = {
    "keywords": [
        {"q": "새로고침 김희상", "must": [], "on": True},
        {"q": "김희상 대표", "must": ["새로고침", "데코타일", "바닥재", "하프키트"], "on": True},
        {"q": "기업인 김희상", "must": ["새로고침", "데코타일", "바닥재"], "on": True},
        {"q": "주식회사 새로고침", "must": ["김희상", "데코타일", "바닥재", "하프키트", "뉴에코홈"], "on": True},
        {"q": "새로고침 데코타일", "must": [], "on": True},
        {"q": "새로고침", "must": ["데코타일", "바닥재", "김희상", "하프키트", "뉴에코홈"], "on": True},
    ],
    "exclude": ["노조", "노동조합", "클리닉", "신현동", "비교견적"],
    "hide": [],
    "keep": [],
    "alerts": [],
    "quiet": [23, 7],
}


# ---------------------------------------------------------------- 공통

def http(url, headers=None, data=None, timeout=25):
    """(상태 코드, 본문 bytes). 연결 실패는 코드 0."""
    h = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body
    except Exception as e:  # 시간 초과, 연결 끊김
        return 0, str(e).encode("utf-8", "replace")


def jload(body):
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        return None


def now():
    return datetime.now(KST).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(KST).isoformat(timespec="seconds")


def from_iso(s):
    if not s:
        return None
    try:
        if len(s) == 10:
            return datetime.fromisoformat(s).replace(tzinfo=KST)
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=KST)
    except Exception:
        return None


def any_iso(s):
    d = from_iso((s or "").strip())
    return iso(d) if d else ""


def rfc822(s):
    try:
        return iso(parsedate_to_datetime((s or "").strip()))
    except Exception:
        return ""


def ymd(s):
    s = (s or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else ""


TAG = re.compile(r"<[^>]+>")


def clean(s):
    """<b> 같은 꾸밈 태그와 &quot; 같은 기호 이름만 걷어 낸다. 글 내용은 그대로."""
    if not s:
        return ""
    s = html.unescape(str(s))
    s = TAG.sub("", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def squash(s):
    return re.sub(r"\s+", "", s or "").lower()


def host_of(u):
    try:
        h = (urllib.parse.urlsplit(u).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


DROP_Q = re.compile(r"^(utm_[a-z_]+|fbclid|gclid|igshid|oc|ref|ref_src|si|feature)$", re.I)
MOBILE_SAME = {"blog.naver.com", "cafe.naver.com", "post.naver.com", "kin.naver.com",
               "tv.naver.com", "youtube.com"}


def norm_url(u):
    """같은 글인지 가리려고 주소를 한 모양으로 맞춘다 (화면에는 원래 주소를 씀)."""
    u = (u or "").strip()
    try:
        p = urllib.parse.urlsplit(u)
    except Exception:
        return u
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m.") and host[2:] in MOBILE_SAME:
        host = host[2:]
    path = p.path or "/"
    q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
    if host == "blog.naver.com" and path.lower().startswith("/postview"):
        d = dict(q)
        if d.get("blogId") and d.get("logNo"):
            path, q = f"/{d['blogId']}/{d['logNo']}", []
    if host == "youtu.be":
        host, path, q = "youtube.com", "/watch", [("v", p.path.strip("/"))]
    if host == "youtube.com" and path.startswith("/shorts/"):
        q, path = [("v", path.split("/")[2] if len(path.split("/")) > 2 else "")], "/watch"
    q = sorted((k, v) for k, v in q if not DROP_Q.match(k))
    path = path.rstrip("/") or "/"
    return host + path + ("?" + urllib.parse.urlencode(q) if q else "")


def make_id(prov, url):
    return prov[0] + hashlib.sha1(norm_url(url).encode("utf-8")).hexdigest()[:11]


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj, indent=1):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)
        f.write("\n")
    os.replace(tmp, path)


def write_items(path, at, items):
    """한 줄에 한 건씩 (깃 기록이 보기 좋게)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"v":1,"at":' + json.dumps(at) + ',"items":[\n')
        f.write(",\n".join(json.dumps(it, ensure_ascii=False, separators=(",", ":")) for it in items))
        f.write("\n]}\n")
    os.replace(tmp, path)


def load_cfg(path="config.json"):
    raw = read_json(path, None)
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    if not isinstance(raw, dict):
        return cfg
    kws = []
    for k in raw.get("keywords") or []:
        if isinstance(k, str):
            k = {"q": k}
        if not isinstance(k, dict):
            continue
        q = re.sub(r"\s+", " ", str(k.get("q") or "")).strip()
        if not q or any(x["q"] == q for x in kws):
            continue
        must = [str(m).strip() for m in (k.get("must") or []) if str(m).strip()]
        kws.append({"q": q, "must": must, "on": k.get("on", True) is not False})
    if raw.get("keywords") is not None:
        cfg["keywords"] = kws[:MAX_KEYWORDS]
    for key in ("exclude", "hide", "keep", "alerts"):
        if isinstance(raw.get(key), list):
            cfg[key] = [str(x).strip() for x in raw[key] if str(x).strip()]
    qt = raw.get("quiet")
    if isinstance(qt, list) and len(qt) == 2 and all(isinstance(x, int) and 0 <= x <= 24 for x in qt):
        cfg["quiet"] = qt
    return cfg


# ---------------------------------------------------------------- 출처별 가져오기

def gnews(q):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
    code, body = http(url)
    if code != 200:
        return [], f"구글 뉴스 응답 오류 ({code})"
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return [], "구글 뉴스 내용을 못 읽음"
    out = []
    for item in root.iter("item"):
        title = clean(item.findtext("title"))
        src = item.find("source")
        site = clean(src.text) if src is not None and src.text else ""
        if site and title.endswith(" - " + site):
            title = title[: -(len(site) + 3)].rstrip()
        link = (item.findtext("link") or "").strip()
        if title and link:
            out.append({"p": "gnews", "t": "news", "title": title, "desc": "", "url": link,
                        "site": site, "pub": rfc822(item.findtext("pubDate"))})
    return out, ""


def naver_err(code, body):
    d = jload(body) or {}
    msg = d.get("errorMessage") or ((d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else "") or ""
    if code == 401:
        return "키가 맞지 않음 (401)"
    if code == 403:
        return "권한 없음 (403). 검색 API를 골랐는지 확인"
    if code == 429:
        return "오늘 쓸 수 있는 횟수를 넘김 (429)"
    if code == 0:
        return "연결 실패"
    return f"오류 {code} {msg[:60]}".strip()


class Naver:
    """NAVER API HUB 키와 예전 개발자센터 키를 둘 다 받는다. 맞는 쪽을 기억해 둔다."""

    def __init__(self, cid, sec, status):
        self.cid, self.sec, self.status = cid, sec, status

    def get(self, kind, params):
        order = ["hub", "legacy"]
        if self.status.get("naverMode") == "legacy":
            order.reverse()
        last = ""
        for i, m in enumerate(order):
            qs = urllib.parse.urlencode(params)
            if m == "hub":
                url = f"https://naverapihub.apigw.ntruss.com/search/v1/{kind}?{qs}"
                hd = {"X-NCP-APIGW-API-KEY-ID": self.cid, "X-NCP-APIGW-API-KEY": self.sec}
            else:
                url = f"https://openapi.naver.com/v1/search/{kind}.json?{qs}"
                hd = {"X-Naver-Client-Id": self.cid, "X-Naver-Client-Secret": self.sec}
            code, body = http(url, hd)
            if code == 200:
                d = jload(body)
                if not isinstance(d, dict):
                    return None, "응답을 못 읽음", False
                self.status["naverMode"] = m
                return d, "", False
            last = naver_err(code, body)
            if code in (401, 403) and i == 0:
                continue
            return None, last, code in (401, 403, 429)
        return None, last, True

    def search(self, q, deep):
        out, errs = [], []
        for kind, t in NAVER_KINDS:
            pages = 3 if deep and kind != "webkr" else 1
            for pg in range(pages):
                params = {"query": q, "display": 100, "start": 1 + pg * 100}
                if kind != "webkr":
                    params["sort"] = "date"
                d, err, fatal = self.get(kind, params)
                time.sleep(PAUSE)
                if err:
                    errs.append(err)
                    if fatal:
                        return out, err
                    break
                rows = d.get("items") or []
                for r in rows:
                    it = naver_item(kind, t, r)
                    if it:
                        out.append(it)
                if len(rows) < 100:
                    break
        return out, "; ".join(dict.fromkeys(errs))


def naver_item(kind, t, r):
    title = clean(r.get("title"))
    url = (r.get("originallink") or r.get("link") or "").strip() if kind == "news" else (r.get("link") or "").strip()
    if not title or not url:
        return None
    it = {"p": "naver", "t": t, "title": title, "desc": clean(r.get("description")), "url": url}
    if kind == "news":
        it["site"] = host_of(url)
        it["pub"] = rfc822(r.get("pubDate"))
    elif kind == "blog":
        it["site"] = clean(r.get("bloggername"))
        it["pub"] = ymd(r.get("postdate"))
    elif kind == "cafearticle":
        it["site"] = clean(r.get("cafename"))
    elif kind == "kin":
        it["site"] = "지식iN"
    else:
        it["site"] = host_of(url)
    return it


def kakao_search(key, q, deep):
    out, errs = [], []
    for path, t, size in KAKAO_KINDS:
        pages = (2 if path == "vclip" else 3) if deep else 1
        for pg in range(1, pages + 1):
            url = f"https://dapi.kakao.com/v2/search/{path}?" + urllib.parse.urlencode(
                {"query": q, "sort": "recency", "size": size, "page": pg})
            code, body = http(url, {"Authorization": "KakaoAK " + key})
            time.sleep(PAUSE)
            if code != 200:
                if code == 401:
                    return out, "키가 맞지 않음 (401)"
                if code == 403:
                    return out, "권한 없음 (403). 카카오 앱 설정 확인"
                if code == 429:
                    return out, "오늘 쓸 수 있는 횟수를 넘김 (429)"
                errs.append("연결 실패" if code == 0 else f"오류 {code}")
                break
            d = jload(body) or {}
            docs = d.get("documents") or []
            for r in docs:
                title = clean(r.get("title"))
                link = (r.get("url") or "").strip()
                if not title or not link:
                    continue
                it = {"p": "daum", "t": t, "title": title, "desc": clean(r.get("contents")),
                      "url": link, "pub": any_iso(r.get("datetime")),
                      "site": clean(r.get("blogname") or r.get("cafename") or r.get("author")) or host_of(link)}
                if r.get("thumbnail"):
                    it["thumb"] = r["thumbnail"]
                if path == "vclip" and isinstance(r.get("play_time"), int):
                    it["dur"] = r["play_time"]
                out.append(it)
            if (d.get("meta") or {}).get("is_end") or len(docs) < size:
                break
    return out, "; ".join(dict.fromkeys(errs))


def yt_err(code, body):
    d = jload(body) or {}
    err = d.get("error") or {}
    reason = ""
    try:
        reason = (err.get("errors") or [{}])[0].get("reason", "")
    except Exception:
        pass
    if not reason:
        for det in err.get("details") or []:
            reason = det.get("reason") or reason
    if reason == "quotaExceeded":
        return "오늘 쓸 수 있는 양을 다 씀 (내일 오후 5시쯤 다시)", "quota"
    if reason in ("keyInvalid", "API_KEY_INVALID"):
        return "키가 맞지 않음", "fatal"
    if reason in ("accessNotConfigured", "SERVICE_DISABLED"):
        return "YouTube Data API v3 를 켜야 함", "fatal"
    if reason in ("ipRefererBlocked", "API_KEY_HTTP_REFERRER_BLOCKED", "forbidden"):
        return "키 제한 설정 때문에 막힘 (애플리케이션 제한 없음으로)", "fatal"
    if code == 0:
        return "연결 실패", ""
    return f"오류 {code} {reason}".strip(), ""


ISO_DUR = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")


def iso_dur(s):
    m = ISO_DUR.fullmatch(s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def yt_search(key, q):
    url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({
        "part": "snippet", "q": q, "type": "video", "order": "date", "maxResults": 50,
        "relevanceLanguage": "ko", "regionCode": "KR", "key": key})
    code, body = http(url)
    time.sleep(PAUSE)
    if code != 200:
        msg, kind = yt_err(code, body)
        return [], msg, kind
    out = []
    for r in (jload(body) or {}).get("items") or []:
        vid = (r.get("id") or {}).get("videoId")
        sn = r.get("snippet") or {}
        if not vid:
            continue
        th = sn.get("thumbnails") or {}
        out.append({"p": "youtube", "t": "video", "vid": vid, "title": clean(sn.get("title")),
                    "desc": clean(sn.get("description")),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "site": clean(sn.get("channelTitle")), "pub": any_iso(sn.get("publishedAt")),
                    "thumb": (th.get("medium") or th.get("default") or {}).get("url", "")})
    return out, "", ""


def yt_details(key, vids):
    """영상 길이·조회수·제목을 새로 받는다 (영상 하나당 1/50 단위로 싸다)."""
    info = {}
    for i in range(0, len(vids), 50):
        chunk = vids[i:i + 50]
        url = "https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode({
            "part": "snippet,contentDetails,statistics", "id": ",".join(chunk), "key": key})
        code, body = http(url)
        time.sleep(PAUSE)
        if code != 200:
            msg, kind = yt_err(code, body)
            return None, msg, kind
        for v in (jload(body) or {}).get("items") or []:
            sn = v.get("snippet") or {}
            th = sn.get("thumbnails") or {}
            try:
                views = int((v.get("statistics") or {}).get("viewCount") or 0)
            except ValueError:
                views = 0
            info[v.get("id")] = {
                "title": clean(sn.get("title")), "desc": clean(sn.get("description")),
                "site": clean(sn.get("channelTitle")), "pub": any_iso(sn.get("publishedAt")),
                "thumb": (th.get("medium") or th.get("default") or {}).get("url", ""),
                "dur": iso_dur((v.get("contentDetails") or {}).get("duration")), "views": views}
    return info, "", ""


def yt_apply(it, d):
    for k in ("title", "desc", "site", "pub", "thumb", "dur", "views"):
        if d.get(k) not in (None, ""):
            it[k] = d[k]
    text = (it.get("title", "") + " " + it.get("desc", "")).lower()
    short = "#shorts" in text or "#쇼츠" in text or 0 < (it.get("dur") or 0) <= 60
    it["short"] = short
    vid = it.get("vid")
    if vid:
        it["url"] = f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}"


ALERT_HOSTS = {"google.com", "www.google.com", "google.co.kr", "www.google.co.kr"}


def alert_feed(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or (p.hostname or "") not in ALERT_HOSTS or not p.path.startswith("/alerts/feeds/"):
        return [], "구글 알리미 RSS 주소가 아님"
    code, body = http(url)
    time.sleep(PAUSE)
    if code != 200:
        return [], f"구글 알리미 응답 오류 ({code})"
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return [], "구글 알리미 내용을 못 읽음"
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in root.findall("a:entry", ns):
        title = clean(e.findtext("a:title", default="", namespaces=ns))
        el = e.find("a:link", ns)
        href = el.get("href", "") if el is not None else ""
        real = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("url", [href])[0]
        if not title or not real:
            continue
        out.append({"p": "alert", "t": "web", "title": title, "url": real, "site": host_of(real),
                    "desc": clean(e.findtext("a:content", default="", namespaces=ns)),
                    "pub": any_iso(e.findtext("a:published", default="", namespaces=ns))})
    return out, ""


# ---------------------------------------------------------------- 판정·보관

def text_of(it):
    return squash(" ".join([it.get("title", ""), it.get("desc", ""), it.get("site", "")]))


def judge(it, kw, cfg):
    """(관련 있음?, 접어 둔 이유)"""
    tx = text_of(it)
    for w in cfg.get("exclude") or []:
        if squash(w) and squash(w) in tx:
            return False, f"빼는 말 '{w}' 들어 있음"
    if kw is None:  # 구글 알리미는 알리미에서 이미 고른 것
        return True, ""
    must = [m for m in kw.get("must") or [] if m.strip()]
    if must:
        if any(squash(m) in tx for m in must):
            return True, ""
        return False, "같이 보여야 할 말(" + "·".join(must[:5]) + ") 없음"
    toks = [t for t in kw["q"].split() if len(t) >= 2] or [kw["q"]]
    miss = [t for t in toks if squash(t) not in tx]
    if miss and len(toks) > 1 and not it.get("desc") and squash(toks[0]) in tx:
        # 구글 뉴스처럼 제목만 오는 것은 검색에서 이미 낱말이 다 맞은 글이라, 첫 낱말만 제목에 보여도 남김
        return True, ""
    if miss:
        return False, "'" + "·".join(miss) + "' 안 보임"
    return True, ""


def judge_all(store, cfg):
    kws = {k["q"]: k for k in cfg["keywords"]}
    hide = set(cfg.get("hide") or [])
    keep = set(cfg.get("keep") or [])
    for it in store.values():
        if it["id"] in keep:
            it["ok"], it["why"] = True, ""
            continue
        if it["id"] in hide:
            it["ok"], it["why"] = False, "숨김"
            continue
        if it["p"] == "alert":
            it["ok"], it["why"] = judge(it, None, cfg)
            continue
        res = [judge(it, kws[q], cfg) for q in it.get("kw", []) if q in kws]
        if not res:
            continue  # 검색어를 지운 것은 마지막 판정 그대로 두고 21일 뒤 저절로 빠짐
        ok = any(r[0] for r in res)
        it["ok"], it["why"] = ok, ("" if ok else res[0][1])


FIELDS = ("t", "title", "desc", "site", "pub", "thumb", "dur", "views", "short", "vid")


def upsert(store, it, label, base, t):
    iid = make_id(it["p"], it["url"])
    cur = store.get(iid)
    created = cur is None
    if created:
        cur = {"id": iid, "p": it["p"], "first": t, "kw": [], "base": bool(base)}
        store[iid] = cur
    for f in FIELDS:
        v = it.get(f)
        if v not in (None, ""):
            cur[f] = v
    cur["url"] = it["url"]
    cur["last"] = t
    if label not in cur["kw"]:
        cur["kw"].append(label)
    return iid, created


def sort_key(it):
    return it.get("pub") or it.get("first") or ""


def purge(store, t):
    for iid in list(store):
        it = store[iid]
        last = from_iso(it.get("last")) or t
        keep = KEEP_DAYS if it.get("ok") else KEEP_OFF_DAYS
        if t - last > timedelta(days=keep):
            del store[iid]
    offs = sorted((it for it in store.values() if not it.get("ok")),
                  key=lambda x: x.get("last", ""), reverse=True)
    for it in offs[OFF_CAP:]:
        del store[it["id"]]


def in_quiet(h, quiet):
    a, b = quiet
    if a == b:
        return False
    return (h >= a or h < b) if a > b else (a <= h < b)


def push(topic, title, message, click):
    body = json.dumps({"topic": topic, "title": title, "message": message, "click": click,
                       "tags": ["mag"], "priority": 3}).encode("utf-8")
    code, _ = http("https://ntfy.sh/", {"Content-Type": "application/json"}, data=body)
    return code


def notify(status, store, cfg, t, topic):
    pend = [i for i in status.get("pending", []) if i in store and store[i].get("ok")]
    status["pending"] = pend
    if not pend:
        return
    if not topic:
        status["pending"] = []
        return
    if in_quiet(t.hour, cfg["quiet"]):
        return
    its = sorted((store[i] for i in pend), key=sort_key, reverse=True)
    seen, uniq = set(), []
    for it in its:
        k = squash(it.get("title", ""))[:40]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    lines = []
    for it in uniq[:5]:
        kind = "숏츠" if it.get("short") else TYPE_NAME.get(it.get("t"), "")
        lines.append(f"{PROV_NAME.get(it['p'], '')} {kind} · {it.get('title', '')[:60]}")
    if len(uniq) > 5:
        lines.append(f"외 {len(uniq) - 5}건")
    code = push(topic, f"새로고침 노출 새로 {len(uniq)}건", "\n".join(lines), APP_URL)
    if code == 200:
        status["pending"] = []
        status["notified"] = iso(t)
        status.pop("notifyErr", None)
    else:
        status["notifyErr"] = f"휴대폰 알림 실패 ({code})"


# ---------------------------------------------------------------- 실행

def keys_from_env():
    e = os.environ
    return {
        "naver": (e.get("NAVER_ID", "").strip(), e.get("NAVER_SECRET", "").strip()),
        "daum": e.get("KAKAO_KEY", "").strip(),
        "youtube": e.get("YT_KEY", "").strip(),
        "ntfy": re.sub(r"^(https?://)?ntfy\.sh/", "", e.get("NTFY_TOPIC", "").strip()).strip("/ "),
    }


def available(keys, cfg):
    on = {
        "naver": all(keys["naver"]),
        "daum": bool(keys["daum"]),
        "youtube": bool(keys["youtube"]),
        "gnews": True,
        "alert": bool(cfg.get("alerts")),
    }
    why = {"naver": "키 없음", "daum": "키 없음", "youtube": "키 없음", "gnews": "",
           "alert": "알리미 주소 없음"}
    return on, why


def yt_blocked(status, t):
    until = from_iso(status.get("ytBlockUntil"))
    return bool(until and t < until)


def yt_block(status, t):
    nxt = t.replace(hour=17, minute=5, second=0)
    if nxt <= t:
        nxt += timedelta(days=1)
    status["ytBlockUntil"] = iso(nxt)


def fetch(prov, q, deep, keys, status):
    """(목록, 오류, 키 문제로 이 출처를 멈출지)"""
    if prov == "gnews":
        r, e = gnews(q)
        time.sleep(PAUSE)
        return r, e, False
    if prov == "naver":
        r, e = Naver(keys["naver"][0], keys["naver"][1], status).search(q, deep)
        return r, e, any(w in e for w in ("키가", "권한", "횟수"))
    if prov == "daum":
        r, e = kakao_search(keys["daum"], q, deep)
        return r, e, any(w in e for w in ("키가", "권한", "횟수"))
    if prov == "youtube":
        r, e, kind = yt_search(keys["youtube"], q)
        if kind == "quota":
            yt_block(status, now())
        return r, e, kind in ("quota", "fatal")
    return [], "", False


def run_collect(cfg, status, store, keys, mode, t):
    started = time.time()
    on, why = available(keys, cfg)
    deep_all = mode == "manual" or (t.weekday() == 6 and t.hour == 4)
    yt_turn = mode == "manual" or t.hour % 3 == 0
    got, errs, new_ids, stopped = {}, {}, [], set()
    ran = set()

    for kw in [k for k in cfg["keywords"] if k["on"]]:
        for prov in ("naver", "daum", "youtube", "gnews"):
            if not on[prov] or prov in stopped:
                continue
            key = f"{prov}|{kw['q']}"
            first = key not in status["init"]
            if prov == "youtube" and (yt_blocked(status, t) or not (yt_turn or first)):
                continue
            rows, err, stop = fetch(prov, kw["q"], deep_all or first, keys, status)
            ran.add(prov)
            if err:
                errs.setdefault(prov, err)
            if stop:
                stopped.add(prov)
            got[prov] = got.get(prov, 0) + len(rows)
            for it in rows:
                iid, created = upsert(store, it, kw["q"], first, iso(t))
                if created and not first:
                    new_ids.append(iid)
            if not err:
                status["init"][key] = iso(t)

    # 구글 알리미 RSS
    if on["alert"]:
        for url in cfg["alerts"][:20]:
            key = "alert|" + url
            first = key not in status["init"]
            rows, err = alert_feed(url)
            ran.add("alert")
            if err:
                errs.setdefault("alert", err)
            got["alert"] = got.get("alert", 0) + len(rows)
            for it in rows:
                iid, created = upsert(store, it, "구글 알리미", first, iso(t))
                if created and not first:
                    new_ids.append(iid)
            if not err:
                status["init"][key] = iso(t)

    # 유튜브는 모아 둔 영상 전체의 길이·조회수·제목을 새로 받고, 지워진 영상은 뺀다
    if "youtube" in ran and "youtube" not in stopped:
        vids = [it["vid"] for it in store.values() if it["p"] == "youtube" and it.get("vid")]
        if vids:
            info, err, kind = yt_details(keys["youtube"], vids)
            if kind == "quota":
                yt_block(status, t)
            if info is None:
                errs.setdefault("youtube", err)
            else:
                for iid in [i for i, it in store.items() if it["p"] == "youtube" and it.get("vid")]:
                    d = info.get(store[iid]["vid"])
                    if d is None:
                        del store[iid]
                        if iid in new_ids:
                            new_ids.remove(iid)
                    else:
                        yt_apply(store[iid], d)
                        store[iid]["last"] = iso(t)

    judge_all(store, cfg)
    purge(store, t)

    new_ok = [i for i in new_ids if i in store and store[i].get("ok")]
    if mode == "schedule":
        for i in new_ok:
            if i not in status["pending"]:
                status["pending"].append(i)
    notify(status, store, cfg, t, keys["ntfy"])

    prov_state = {}
    for p in PROV_ORDER:
        st = {"on": on[p], "n": sum(1 for it in store.values() if it["p"] == p and it.get("ok"))}
        if not on[p]:
            st["why"] = why[p]
        if p in ran:
            st["last"] = iso(t)
        elif status.get("prov", {}).get(p, {}).get("last"):
            st["last"] = status["prov"][p]["last"]
        if errs.get(p):
            st["err"] = errs[p]
        if p == "youtube" and yt_blocked(status, t):
            st["err"] = st.get("err") or "오늘 쓸 수 있는 양을 다 씀 (오후 5시쯤 다시)"
        prov_state[p] = st
    status["prov"] = prov_state
    status["last"] = iso(t)
    status["lastMode"] = mode
    status["runs"] = ([{"at": iso(t), "mode": mode, "sec": round(time.time() - started, 1),
                        "new": len(new_ok), "got": got, "err": errs}] + status.get("runs", []))[:RUN_LOG]
    return new_ok


def run_search(q, rid, cfg, status, store, keys, t):
    on, _ = available(keys, cfg)
    res = {}
    for prov in ("naver", "daum", "youtube", "gnews"):
        if not on[prov]:
            continue
        if prov == "youtube" and yt_blocked(status, t):
            res[prov] = {"items": [], "err": "오늘 쓸 수 있는 양을 다 씀 (오후 5시쯤 다시)"}
            continue
        rows, err, _ = fetch(prov, q, False, keys, status)
        if prov == "youtube" and rows:
            info, e2, kind = yt_details(keys["youtube"], [r["vid"] for r in rows])
            if kind == "quota":
                yt_block(status, t)
            for r in rows:
                if info and r["vid"] in info:
                    yt_apply(r, info[r["vid"]])
            err = err or e2
        seen, keep = set(), []
        for r in rows:
            r["id"] = make_id(prov, r["url"])
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            r["have"] = r["id"] in store and bool(store[r["id"]].get("ok"))
            keep.append(r)
        res[prov] = {"items": keep[:150], "err": err}
    status["lastSearch"] = {"q": q, "at": iso(t), "rid": rid}
    return {"rid": rid, "q": q, "at": iso(t), "res": res}


def main(argv):
    out = argv[1] if len(argv) > 1 else "out"
    os.makedirs(out, exist_ok=True)
    cfg = load_cfg("config.json")
    doc = read_json(os.path.join(out, "items.json"), {})
    store = {it["id"]: it for it in (doc.get("items") or []) if isinstance(it, dict) and it.get("id")}
    status = read_json(os.path.join(out, "status.json"), {})
    if not isinstance(status, dict):
        status = {}
    for k, v in (("init", {}), ("runs", []), ("prov", {}), ("pending", [])):
        if not isinstance(status.get(k), type(v)):
            status[k] = v
    keys = keys_from_env()
    t = now()
    q = re.sub(r"\s+", " ", os.environ.get("Q", "")).strip()[:80]
    if q:
        rid = re.sub(r"[^0-9A-Za-z_-]", "", os.environ.get("RID", ""))[:40]
        result = run_search(q, rid, cfg, status, store, keys, t)
        write_json(os.path.join(out, "search.json"), result, indent=None)
        print(f"검색 '{q}':", {p: len(v['items']) for p, v in result["res"].items()},
              {p: v["err"] for p, v in result["res"].items() if v["err"]})
    else:
        mode = "manual" if os.environ.get("EVENT") == "workflow_dispatch" else "schedule"
        new_ok = run_collect(cfg, status, store, keys, mode, t)
        items = sorted(store.values(), key=sort_key, reverse=True)
        write_items(os.path.join(out, "items.json"), iso(t), items)
        r = status["runs"][0]
        print(f"수집 {mode}: 새로 {len(new_ok)}건, 받은 수 {r['got']}, 보관 {len(items)}건, 오류 {r['err']}")
    status["ver"] = VER
    write_json(os.path.join(out, "status.json"), status)


if __name__ == "__main__":
    main(sys.argv)
