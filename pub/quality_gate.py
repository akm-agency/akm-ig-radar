"""Final Instagram feed gate. Stdlib only. The approval registry is separate from the queue."""
import hashlib
import html
import json
from pathlib import Path
import re
import unicodedata
import urllib.parse
import urllib.request

VERSION = "feed-clean-1"
REGISTRY = Path(__file__).with_name("feed_reviews.json")
PINNED = re.compile(r"https://raw\.githubusercontent\.com/akm-agency/akm-ig-radar/[a-f0-9]{40}/m/[A-Za-z0-9_./-]+\.jpe?g")
HEX = re.compile(r"[0-9a-f]{64}")
DOTS = str.maketrans("。｡․﹒•·", "......")
ADDRESS = re.compile(
    r"(?i)(?:https?\s*:|hxxps?\b|ftp:|mailto:|www\s*\.|(?:^|[\s(])//\w|"
    r"\b(?:github(?:usercontent)?|akm[-_ ]?(?:agency|ig[-_ ]?radar)|localhost|linktr|"
    r"t\.me|telegram\.me|bit\.ly|tinyurl|utm_\w+|fbclid|gclid)\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"(?:[\w-]+\s*\.)+(?:com|net|org|io|ru|me|ai|co|to|cc|xyz|app|ly|dev|gg|info|us|"
    r"site|link|uk|de|in|news|tv|biz|online|cloud|store|pro|рф|tech|page|social|media|local|"
    r"png|jpe?g|webp|gif|mov|mp4|pdf|json|txt|md|html|csv|zip)\b)")
LABEL = re.compile(
    r"(?im)(?:\b(?:photo|video|image|picture|music|content|footage|artwork)\s*(?:credit[s]?|courtesy|by\b|via\b|source\b)|"
    r"\b(?:credit(?:s)?(?:\s+to)?|source|original(?: post)?|via|caption|translation|author|"
    r"alt[_ ]?text|draft|notes?|prompt|reference|link|url|filename|ref|перевод|источник|автор|подпись|описание|ссылка)\s*[:=·|]|"
    r"^(?:via|credits?|courtesy of|original by|repost(?:ed)? from|follow us|📸|🎥|🔗|RU|EN)(?:\s|$)|"
    r"\b(?:link in (?:my |our |the )?bio|follow (?:us|me|for more)|subscribe (?:now|to)|dm for (?:credit|removal)|"
    r"all rights (?:reserved|belong)|no copyright|credit goes to|adapted from a photo|cc by|"
    r"placeholder|undefined|null|none provided|lorem ipsum|todo|tbd|fixme|chatgpt|openai|as an ai|"
    r"here(?:'s| is) (?:your|the|a) caption|turn\d+(?:search|view)\d+|slide_\d+|image_\d+|img_\d+|"
    r"watermark|черновик|служебн\w*|вставить|подписывай\w*|промпт|фотокредиты)\b)")
MARKUP = re.compile(r"[\\{}\[\]<>|@#"+chr(96)+r"]|\*{2}|_{2}|~{2}|&(?:#?\w+);|%[a-fA-F0-9]{2}|(?:^|\s)/(?:tmp|home|mnt|users|work|data|pub|outputs)/|(?:^|\s)[a-zA-Z]:/|\ufffd|(?:Ã.|â€|ðŸ)")
DOMAIN = re.compile(r"(?i)(?<!\w)[\w-]{2,}\.[a-z]{2,63}\b")

class Rejected(ValueError):
    """Fixed messages only. Do not copy rejected strings to logs."""


def normalized(raw):
    s = raw
    for _ in range(3):
        s = html.unescape(urllib.parse.unquote(unicodedata.normalize("NFKC",s)))
    s = s.translate(DOTS).casefold()
    return re.sub(r"\s*(?:\[\s*(?:dot|\.)\s*\]|\(\s*(?:dot|\.)\s*\)|\s+dot\s+)\s*", ".", s)


def address(s):
    norm = normalized(s)
    tight = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", norm)
    return bool(ADDRESS.search(norm) or re.search(
        r"https?:[/\\]|www\.|github(?:usercontent)?\.|akm-agency|akm-ig-radar|t\.me/|"
        r"\.(?:com|net|org|io|me|ru|cc|ly|dev|co|app|site|xyz)(?:[/?:#]|$)", tight))


def text(raw, *, alt=False, english=True):
    if (not isinstance(raw,str) or not raw or len(raw) > (1000 if alt else 2200)
            or raw.strip()!=raw or not any(c.isalpha() for c in raw)):
        raise Rejected("QC: пустая, повреждённая или слишком длинная подпись")
    if any(c!='\n' and unicodedata.category(c) in ('Cf','Cc','Cs','Co','Zl','Zp') for c in raw):
        raise Rejected("QC: невидимые символы или код в тексте")
    s = unicodedata.normalize('NFKC',raw)
    if address(s) or (not alt and DOMAIN.search(normalized(s))):
        raise Rejected("QC: ссылка, домен или имя файла")
    if MARKUP.search(s) or any(t in s for t in ("\n\n\n","  "," \n","\n ")):
        raise Rejected("QC: тег, разметка, путь или лишние разделители")
    if english and not alt and re.search("[а-яё]",s,re.I):
        raise Rejected("QC: проверьте язык и служебный перевод")
    if not alt and (LABEL.search(s) or re.search(r"(?i)(?:\b(?:credit[s]?|source|via)|[·•…]|\.{3})\s*$",s)):
        raise Rejected("QC: служебная строка, призыв или обрыв текста")
    if not alt:
        paras=[p.strip().casefold() for p in s.splitlines() if p.strip()]
        if len(set(paras)) != len(paras) or re.search(r"(?i)(\b[\w'’]+(?:\s+[\w'’]+){4,}[.!?])\s+\1",s):
            raise Rejected("QC: повтор текста")


def frame_hashes(files):
    return [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files]


def fingerprint(account, caption, hashes, *, alt=None, identity=None):
    text(caption)
    if not isinstance(account,str) or not re.fullmatch(r'[a-z0-9_.]{1,30}',account):
        raise Rejected("QC: не определён аккаунт")
    if (not isinstance(hashes,list) or not 1<=len(hashes)<=10 or
            not all(isinstance(h,str) and HEX.fullmatch(h) for h in hashes) or
            len(set(hashes))!=len(hashes)):
        raise Rejected("QC: кадры отсутствуют, повторяются или повреждены")
    if alt is not None:
        if not isinstance(alt,list) or len(alt)!=len(hashes):
            raise Rejected("QC: проверьте описания кадров")
        for a in alt:
            text(a,alt=True)
    data = [VERSION,account,caption,hashes,alt,identity]
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def radar_id(row):
    urls = row.get("urls")
    if (row.get("approved") is not True or not row.get("key") or not row.get("ig_id")
            or not isinstance(urls,list) or not 1<=len(urls)<=10 or len(set(urls))!=len(urls)
            or any(not isinstance(u,str) or not PINNED.fullmatch(u) or '/../' in u for u in urls)):
        raise Rejected("QC: нет согласования или постоянной версии JPEG")
    return ["radar",row["key"],str(row["ig_id"]),urls]


def registry(path=None):
    try:
        data=json.loads((path or REGISTRY).read_text('utf8'))
        if data['version']==VERSION and isinstance(data['reviews'],dict):
            return data['reviews']
    except (ValueError,TypeError,KeyError,OSError):
        pass
    raise Rejected("QC: реестр недоступен или устарел")


def require(account,caption,hashes,*,alt=None,identity=None):
    stamp=fingerprint(account,caption,hashes,alt=alt,identity=identity)
    if registry().get(stamp)!=hashes:
        raise Rejected("QC: нет проверки этой версии текста, аккаунта и всех кадров")
    return stamp


def radar(row):
    text(row.get("caption"))
    identity=radar_id(row)
    ids=row.get('frame_ids')
    if not isinstance(ids,list) or len(ids)!=len(row['urls']):
        raise Rejected("QC: нет контрольных сумм всех слайдов")
    for hashes in registry().values():
        if isinstance(hashes,list) and all(isinstance(h,str) for h in hashes) and [h[:24] for h in hashes]==ids:
            require(row['account'],row['caption'],hashes,alt=row.get('alt_texts'),identity=identity)
            return hashes
    raise Rejected("QC: нет проверки всех кадров или нарушен порядок")


def local(account,caption,files):
    hashes=frame_hashes(files)
    require(account,caption,hashes)
    return hashes


def check_hosted(urls,hashes):
    if len(urls)!=len(hashes):
        raise Rejected("QC: неверное число загруженных кадров")
    for n,(url,expected) in enumerate(zip(urls,hashes),1):
        p=urllib.parse.urlsplit(url)
        if p.scheme!='https' or p.hostname!='akm-agency.github.io' or not p.path.startswith('/akm-ig-radar/m/'):
            raise Rejected("QC: неизвестное хранилище")
        with urllib.request.urlopen(url,timeout=25) as response:
            if response.geturl()!=url or hashlib.sha256(response.read(10000001)).hexdigest()!=expected:
                raise Rejected(f"QC: загруженный кадр {n} отличается от проверенного")

