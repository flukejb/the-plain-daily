"""Pick one photo per story from the outlets' feeds and keep a copy, so the page never loads anything from outside."""
import hashlib
import ipaddress
import socket
import struct
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .feeds import HEADERS

MAX_BYTES = 5_000_000
MIN_WIDTH, MIN_HEIGHT = 200, 110
MAX_PIXELS = 25_000_000  # larger ones are slow to draw on a phone


class _Refused(OSError):
    pass


def _check_address(url):
    """Feeds are not trusted: never let one point this machine at something on the home network."""
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise _Refused("not an https address")
    if urllib.request.getproxies().get("https"):
        return  # the proxy looks the name up and decides
    for info in socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise _Refused("not a public address")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_address(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def measure(data):
    """Return (extension, width, height) read from the file itself, or None if it is not a JPEG, PNG or WebP."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return ("png", *struct.unpack(">II", data[16:24]))
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            kind = data[12:16]
            if kind == b"VP8X":
                return "webp", int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
            if kind == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return "webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if kind == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return "webp", w & 0x3FFF, h & 0x3FFF
        if data[:2] == b"\xff\xd8":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    return None
                mark = data[i + 1]
                if mark == 0xFF:
                    i += 1
                elif 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return "jpg", w, h
                elif mark == 0x01 or 0xD0 <= mark <= 0xD7:
                    i += 2
                else:
                    i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except struct.error:
        pass
    return None


def download(url, folder):
    """Return (file name, width, height). Raises OSError or ValueError if the picture cannot be used."""
    name = hashlib.sha256(url.encode()).hexdigest()[:16]
    for old in folder.glob(name + ".*"):
        size = measure(old.read_bytes())
        if size:
            return old.name, size[1], size[2]
    _check_address(url)
    opener = urllib.request.build_opener(_Redirects)
    with opener.open(urllib.request.Request(url, headers={**HEADERS, "Accept": "image/webp,image/jpeg,image/png"}),
                     timeout=15) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("larger than 5 MB")
    size = measure(data)
    if not size:
        raise ValueError("not a JPEG, PNG or WebP")
    kind, w, h = size
    if w < MIN_WIDTH or h < MIN_HEIGHT or w * h > MAX_PIXELS or not 0.4 < w / h < 3.2:
        raise ValueError(f"unsuitable size {w}x{h}")
    part = folder / f"{name}.part"
    part.write_bytes(data)
    part.replace(folder / f"{name}.{kind}")
    return f"{name}.{kind}", w, h


def _candidates(story, articles):
    """Photos from articles the summary cites come first. Known small ones come last."""
    cited = [i for f in story["facts"] for i in f["articles"]]
    order = sorted(story["articles"], key=lambda a: cited.index(a["id"]) if a["id"] in cited else 999)
    found = [{**image, "source": a["source"]} for a in order for image in articles[a["id"]]["images"]]
    return sorted(found, key=lambda c: 0 < c["width"] < 600)[:6]


def _best(job):
    candidates, folder = job
    fallback = None
    for c in candidates:
        try:
            name, w, h = download(c["url"], folder)
        except (OSError, ValueError):
            continue
        got = {"file": name, "width": w, "height": h, "alt": c["alt"], "credit": c["credit"], "source": c["source"]}
        if w >= 600:
            return got
        fallback = fallback or got
    return fallback


def add(cfg, stories, articles):
    """Give each story an "image", or None. A picture that fails never stops the edition."""
    folder = cfg["data_dir"] / "images"
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(_best, [(_candidates(s, articles), folder) for s in stories]))
    used = set()
    for story, image in zip(stories, found):
        # The same picture on two stories is a stock graphic or a shared file photo: keep the first.
        story["image"] = image if image and image["file"] not in used else None
        if image:
            used.add(image["file"])
    return sum(1 for s in stories if s["image"])


def prune(cfg, editions):
    """Delete pictures that no saved edition uses."""
    keep = {s["image"]["file"] for stories in editions for s in stories if s.get("image")}
    folder = cfg["data_dir"] / "images"
    if folder.is_dir():
        for f in folder.iterdir():
            if f.name not in keep:
                f.unlink()
