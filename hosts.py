"""Under which names the pages answer when they are open without a password.

A browser lets a page of the internet talk only to the server of its own name. A page can cheat: it has its name pointed at an address inside the
home network (DNS rebinding), the browser takes the application for a part of that page and hands over everything that anybody in the network
may see. The application can tell, because such a request asks for a name nobody has given it. An address in numbers cannot be used like that,
nor can a name that exists only inside a network. Every other name, a domain behind a reverse proxy, has to be allowed once. Jupyter,
Transmission or qBittorrent do the same.

Only browsers are asked: a program is not led by somebody's page. Nothing here belongs to one application (HB Cluster can take the file as it is)
and refused() never touches the disk, so the loop of the server may call it."""
import ipaddress
import json
import os
import re
import threading
import time

# last parts of names that do not exist on the internet: RFC 6761, RFC 6762 (appendix G), RFC 8375, .internal (reserved by ICANN)
INSIDE = ("localhost", "local", "lan", "home", "home.arpa", "internal", "intranet", "private", "corp", "localdomain", "test")
LABEL = re.compile(r"^(?!-)[a-z0-9_-]{1,63}(?<!-)$")
WAITING = 10                       # names shown for a decision at most


def name_of(value):
    """The name from Host or X-Forwarded-Host, without its port: "Film.Example.org:8443" → film.example.org, "[::1]:8484" → ::1. None = it is not one."""
    s = str(value or "").strip().lower()
    if s.startswith("["):
        s = s[1:].split("]")[0]
    elif s.count(":") == 1:
        s = s.split(":")[0]
    s = s.rstrip(".")
    try:
        return str(ipaddress.ip_address(s))
    except ValueError:
        pass
    try:
        s = s.encode("ascii").decode() if s.isascii() else s.encode("idna").decode()
    except UnicodeError:
        return None
    return s if s and len(s) <= 253 and all(LABEL.match(x) for x in s.split(".")) else None


def typed(value):
    """The name a person has written down, maybe as a whole address: https://Film.example.org:8443/x → film.example.org"""
    return name_of(re.sub(r"^[a-z]+://", "", str(value or "").strip(), flags=re.I).split("/")[0])


def is_inside(name):
    """An address, a name without a dot (nas), or a name that exists only inside a network (nas.local)."""
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return "." not in name or any(name.endswith("." + x) for x in INSIDE)


def from_browser(headers):
    """Two signs that do not depend on each other: a page in Firefox may change User-Agent, but no page can take Accept-Language away."""
    agent = headers.get("user-agent") or ""
    return any(headers.get(k) is not None for k in ("origin", "sec-fetch-site", "accept-language")) or "Mozilla/" in agent and "PowerShell/" not in agent


def asked(headers):
    """All names a request came for, as they were written: the address of the browser and what a proxy on the way says about it."""
    many = getattr(headers, "getlist", None)
    get = many if many else lambda k: [headers[k]] if headers.get(k) else []
    out = [*get("host")[:1]]
    for v in get("x-forwarded-host"):
        out += v.split(",")
    for v in get("forwarded"):
        out += re.findall(r'host="?([^";,\s]+)', v, re.I)
    return [x.strip() for x in out if x.strip()]


class Hosts:
    """The names that were allowed, kept in a file of their own, and those that wait for a decision (only in memory)."""

    def __init__(self, path, fixed="", note=None):
        """fixed: names allowed from outside (a variable of the container), separated by commas or spaces; * = all, the check is off.
        note(name, address): somebody came for a name that is not allowed."""
        self.path, self.note = path, note or (lambda name, ip: None)
        words = [w for w in re.split(r"[\s,;]+", fixed or "") if w]
        self.any = "*" in words
        self.fixed = sorted({n for n in map(typed, words) if n})
        self.allowed, self.waiting, self.noted = [], {}, 0.0
        self.lock = threading.Lock()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                rows = json.load(fh).get("allowed") or []
            self.allowed = sorted({n for n in map(name_of, rows) if n})
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError):
            self.allowed = []                                  # a damaged file allows nothing

    def _save(self):
        with open(self.path + ".new", "w", encoding="utf-8") as fh:
            json.dump({"allowed": self.allowed}, fh, ensure_ascii=False, indent=1)
        os.replace(self.path + ".new", self.path)

    def refused(self, headers, ip=""):
        """The name a browser came for although nobody has allowed it; "" = it may go on."""
        if self.any or not from_browser(headers):
            return ""
        for raw in asked(headers):
            name = name_of(raw)
            if name and (is_inside(name) or name in self.fixed or name in self.allowed):
                continue
            if name:
                self._wait(name, ip)
            return name or raw[:80]
        return ""

    def _wait(self, name, ip):
        now = time.time()
        with self.lock:
            had = self.waiting.pop(name, None)
            self.waiting[name] = {"name": name, "ip": ip, "at": now, "said": had["said"] if had else 0.0}
            while len(self.waiting) > WAITING:
                self.waiting.pop(next(iter(self.waiting)))
            say = now - self.waiting[name]["said"] > 3600 and now - self.noted > 60      # a page can have a thousand names
            if say:
                self.waiting[name]["said"] = self.noted = now
        if say:
            self.note(name, ip)

    def allow(self, value):
        """Returns the name, None = it is not one."""
        name = typed(value)
        if not name:
            return None
        with self.lock:
            self.waiting.pop(name, None)
            if name not in self.allowed and not is_inside(name):
                self.allowed = sorted([*self.allowed, name])
                self._save()
        return name

    def drop(self, name):
        with self.lock:
            if name in self.allowed:
                self.allowed = [x for x in self.allowed if x != name]
                self._save()

    def dismiss(self, name):
        with self.lock:
            self.waiting.pop(name, None)

    def view(self):
        with self.lock:
            return {"allowed": list(self.allowed), "fixed": list(self.fixed), "any": self.any,
                    "waiting": [{k: w[k] for k in ("name", "ip", "at")} for w in reversed(list(self.waiting.values())) if w["name"] not in self.allowed]}
