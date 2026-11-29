import ipaddress
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from settings import address, file_path, integer, setting


DATA = file_path("PROXYMON_DATA_DIR", "data")
INTERVAL = integer("PROXYMON_INTERVAL_MINUTES", 30, 1, 1440) * 60
DAY = 24 * 60 * 60
WORKERS = integer("PROXYMON_WORKERS", 32, 1, 128)
CANDIDATES = integer("PROXYMON_CANDIDATES", 600, 1, 5000)
CONNECT_TIMEOUT = integer("PROXYMON_CONNECT_TIMEOUT", 3, 1, 60)
CHECK_TIMEOUT = integer("PROXYMON_CHECK_TIMEOUT", 5, CONNECT_TIMEOUT, 120)
ECHO = {
    "MyIP": address("MYIP_URL", "https://api.myip.com/"),
    "ipify": address("IPIFY_URL", "https://api64.ipify.org/?format=json"),
}
SOURCES = [
    (
        "Proxifly",
        "http",
        address(
            "PROXIFLY_URL",
            "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt",
        ),
    ),
    (
        "ProxyScrape",
        "http",
        address(
            "PROXYSCRAPE_URL",
            "https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/main/proxies/all/data.txt",
        ),
    ),
    *[
        (
            "TheSpeedX " + scheme.upper(),
            scheme,
            address(
                f"THESPEEDX_{scheme.upper()}_URL",
                f"https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/{scheme}.txt",
            ),
        )
        for scheme in ("http", "socks4", "socks5")
    ],
]
LISTS = {
    "blocklist.de": address(
        "BLOCKLIST_URL", "https://lists.blocklist.de/lists/all.txt"
    ),
    "Tor Exit List": address(
        "TOR_EXIT_LIST_URL", "https://check.torproject.org/torbulkexitlist"
    ),
}
TWOIP_URL = address("TWOIP_URL", "https://api.2ip.io")
IPWHOIS_URL = address("IPWHOIS_URL", "https://ipwho.is")
CLEANIP_URL = address("CLEANIP_MCP_URL", "https://cleanip.io/mcp")
SCHEMES = {"http", "https", "socks4", "socks5"}
ENDPOINT = re.compile(
    r"(?<![\w.:/@-])(?:(https?|socks[45])://)?"
    r"(\[[0-9a-f:]+\]|(?:[0-9]{1,3}\.){3}[0-9]{1,3}):([0-9]{1,5})"
    r"(?![\w.:@-])",
    re.IGNORECASE,
)
TABLE_ROW = re.compile(
    r"^(\s*(?:[0-9]{1,3}\.){3}[0-9]{1,3})[ \t]+([0-9]{1,5})(?=\s|$)", re.MULTILINE
)


def public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
    except (TypeError, ValueError):
        return ""
    if ip.is_global and not ip.is_multicast and not getattr(ip, "scope_id", None):
        return str(ip)
    return ""


class SourceHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style") and not self.hidden:
            self.hidden = tag
        if not self.hidden and tag in ("tr", "br", "p", "div", "li"):
            self.parts.append("\n")
        if not self.hidden and tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def parse_proxies(body, default="http", is_html=False):
    if is_html:
        parser = SourceHTML()
        parser.feed(body)
        body = TABLE_ROW.sub(r"\1:\2", "".join(parser.parts))
    proxies = []
    for match in ENDPOINT.finditer(body):
        scheme, host, port_text = match.groups()
        ip = public_ip(host.strip("[]"))
        port = int(port_text)
        if not ip or not 1 <= port <= 65535:
            continue
        host = f"[{ip}]" if ":" in ip else ip
        scheme = (scheme or default).lower()
        proxies.append(f"{scheme}://{host}:{port}")
    return list(dict.fromkeys(proxies))


def custom_sources(lines):
    for line in lines.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        scheme, sep, url = line.partition(" ")
        if not sep or scheme.lower() not in SCHEMES:
            scheme, url = "http", line
        url = url.strip()
        parts = urlsplit(url)
        if (
            parts.scheme not in ("https", "http")
            or not parts.hostname
            or parts.username is not None
        ):
            raise ValueError(
                "Используйте HTTP(S)-ссылку, при необходимости с префиксом http, https, socks4 или socks5."
            )
        yield parts.hostname, scheme.lower(), url


def read_url(url, *, timeout=12, limit=4_000_000, data=None, headers=None):
    request = Request(
        url, data=data, headers={"User-Agent": "ProxyMonitor/1.0", **(headers or {})}
    )
    with urlopen(request, timeout=timeout) as response:
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError("слишком большой ответ")
        return body.decode(
            "utf-8-sig", errors="replace"
        ), response.headers.get_content_type()


def get_json(url, **kwargs):
    payload = json.loads(read_url(url, limit=200_000, **kwargs)[0])
    if not isinstance(payload, dict):
        raise ValueError("неожиданный формат ответа")
    return payload


def fetch_source(source):
    name, scheme, url = source
    body, kind = read_url(url)
    return name, parse_proxies(body, scheme, kind == "text/html")


def curl_ip(curl, url, proxy=None):
    args = [
        curl,
        "--disable",
        "--silent",
        "--show-error",
        "--fail",
        "--proto",
        "=https",
        "--connect-timeout",
        str(CONNECT_TIMEOUT),
        "--max-time",
        str(CHECK_TIMEOUT),
        "--max-filesize",
        "8192",
        "--noproxy",
        "" if proxy else "*",
    ]
    if proxy:
        if proxy.startswith("socks5://"):
            proxy = "socks5h://" + proxy.removeprefix("socks5://")
        args.extend(["--proxy", proxy])
    started = time.monotonic()
    result = subprocess.run(
        [*args, url],
        capture_output=True,
        timeout=CHECK_TIMEOUT + 2,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        return None
    try:
        data = json.loads(result.stdout)
        ip = public_ip(data["ip"])
    except (ValueError, KeyError, TypeError):
        return None
    if not ip:
        return None
    elapsed_ms = round((time.monotonic() - started) * 1000)
    return ip, elapsed_ms, data


def echo_request(curl, name, proxy=None):
    try:
        return curl_ip(curl, ECHO[name], proxy)
    except (OSError, subprocess.TimeoutExpired):
        return None


def probe(curl, uri, endpoints):
    saw_direct = False
    for name, direct_ips in endpoints:
        result = echo_request(curl, name, uri)
        if result:
            ip, ms, data = result
            if ip in direct_ips:
                saw_direct = True
                continue
            geo = {}
            if name == "MyIP" and data.get("cc") not in (None, "", "XX"):
                geo = {"country_code": data["cc"], "country": data.get("country")}
            return "up", ip, ms, geo
    return ("same_ip" if saw_direct else "down"), None, None, {}


def ip_data(name, ip):
    if name == "2IP":
        token = setting("TWOIP_TOKEN")
        query = "?" + urlencode({"token": token}) if token else ""
        result = get_json(TWOIP_URL.rstrip("/") + "/" + quote(ip, safe="") + query)
        if public_ip(result.get("ip")) != ip or not result.get("country"):
            raise ValueError("ответ без геоданных")
        asn = result.get("asn") if isinstance(result.get("asn"), dict) else {}
        return {
            "country_code": result.get("code"),
            "country": result.get("country"),
            "region": result.get("region"),
            "city": result.get("city"),
            "latitude": result.get("lat"),
            "longitude": result.get("lon"),
            "asn": asn.get("id"),
            "org": asn.get("name"),
            "hosting": asn.get("hosting"),
        }
    if name == "IPWhois":
        result = get_json(IPWHOIS_URL.rstrip("/") + "/" + quote(ip, safe=""))
        if result.get("success") is not True or public_ip(result.get("ip")) != ip:
            raise ValueError("ответ без геоданных")
        connection = result.get("connection") or {}
        return {
            field: result.get(field)
            for field in (
                "country_code",
                "country",
                "region",
                "city",
                "latitude",
                "longitude",
            )
        } | {
            "asn": connection.get("asn"),
            "org": connection.get("org"),
            "isp": connection.get("isp"),
        }
    key = setting("CLEANIP_API_KEY")
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "check_ip",
                "arguments": {"ip": ip},
            },
        }
    ).encode()
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body, kind = read_url(CLEANIP_URL, data=payload, headers=headers, limit=200_000)
    if kind == "text/event-stream":
        messages = [
            json.loads(line[5:])
            for line in body.splitlines()
            if line.startswith("data:")
        ]
        envelope = next((message for message in messages if message.get("id") == 1), {})
    else:
        envelope = json.loads(body)
    result = envelope.get("result") or {}
    if result.get("isError") or envelope.get("error"):
        raise ValueError("сервис отклонил запрос")
    details = result.get("structuredContent")
    if not details:
        details = json.loads(result["content"][0]["text"])
    if public_ip(details.get("ip")) != ip:
        raise ValueError("ответ без данных проверяемого IP")
    location = details.get("location") or {}
    network = details.get("network") or {}
    return {
        "country_code": location.get("country_code"),
        **{
            field: location.get(field + "_en") or location.get(field)
            for field in ("country", "region", "city")
        },
        "asn": network.get("asn"),
        "org": network.get("as_name"),
        "isp": network.get("isp"),
        "report": details,
    }


def open_db():
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA / "monitor.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS proxies (
            uri TEXT PRIMARY KEY, sources TEXT NOT NULL, seen REAL NOT NULL,
            checked REAL, status TEXT, exit_ip TEXT, ms INTEGER,
            myip TEXT, last_up REAL
        );
        CREATE TABLE IF NOT EXISTS lookups (
            ip TEXT, provider TEXT, tried REAL, retry REAL, value TEXT, error TEXT,
            PRIMARY KEY (ip, provider)
        );
        CREATE TABLE IF NOT EXISTS feeds (
            name TEXT PRIMARY KEY, retrieved REAL, members TEXT
        );
        CREATE TABLE IF NOT EXISTS attempts (provider TEXT, stamp REAL);
        CREATE INDEX IF NOT EXISTS proxy_exit ON proxies(exit_ip, status);
    """)
    return db


def describe_error(error):
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError):
        return str(error)[:160]
    return type(error).__name__


def discovery(db, sources, tell):
    candidates = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = {pool.submit(fetch_source, source): source[0] for source in sources}
        for job in as_completed(jobs):
            name = jobs[job]
            try:
                _, proxies = job.result()
            except (OSError, ValueError) as error:
                tell(f"{name}: {describe_error(error)}")
                continue
            tell(f"{name}: адресов {len(proxies)}")
            for uri in proxies:
                candidates.setdefault(uri, set()).add(name)
    now = time.time()
    with db:
        db.executemany(
            """
            INSERT INTO proxies (uri, sources, seen) VALUES (?, ?, ?)
            ON CONFLICT(uri) DO UPDATE SET sources=excluded.sources, seen=excluded.seen
        """,
            [(uri, ", ".join(sorted(names)), now) for uri, names in candidates.items()],
        )
        db.execute(
            "DELETE FROM proxies WHERE seen < ? AND COALESCE(last_up, 0) < ?",
            (now - 7 * DAY, now - 7 * DAY),
        )
        db.execute("DELETE FROM lookups WHERE tried < ?", (now - 14 * DAY,))
        db.execute("DELETE FROM attempts WHERE stamp < ?", (now - DAY,))


def pending_proxies(db):
    active = [row[0] for row in db.execute("SELECT uri FROM proxies WHERE status='up'")]
    recent = time.time() - 7 * DAY
    new = [
        row[0]
        for row in db.execute(
            """
        SELECT uri FROM proxies WHERE checked IS NULL AND seen >= ?
        ORDER BY seen DESC, random() LIMIT ?
    """,
            (recent, max(1, CANDIDATES * 2 // 3)),
        )
    ]
    retry = [
        row[0]
        for row in db.execute(
            """
        SELECT uri FROM proxies WHERE checked IS NOT NULL AND status!='up'
        AND (seen >= ? OR last_up >= ?) ORDER BY checked LIMIT ?
    """,
            (recent, recent, CANDIDATES - len(new)),
        )
    ]
    return active + new + retry


def ip_feed(url):
    body, _ = read_url(url)
    members = {public_ip(line.strip()) for line in body.splitlines()} - {""}
    if not members:
        raise ValueError("пустой список IP")
    return members


def refresh_lists(db, tell):
    with ThreadPoolExecutor(max_workers=len(LISTS)) as pool:
        jobs = {pool.submit(ip_feed, url): name for name, url in LISTS.items()}
        for job in as_completed(jobs):
            name = jobs[job]
            try:
                members = job.result()
            except (OSError, ValueError) as error:
                tell(f"{name}: {describe_error(error)}")
                continue
            with db:
                db.execute(
                    "REPLACE INTO feeds VALUES (?, ?, ?)",
                    (name, time.time(), json.dumps(sorted(members))),
                )


def providers():
    return {
        "2IP": "2IP:key" if setting("TWOIP_TOKEN") else "2IP",
        "IPWhois": "IPWhois",
        "CleanIP": "CleanIP:key" if setting("CLEANIP_API_KEY") else "CleanIP",
    }


def enrich(db, tell):
    now = time.time()
    jobs = {}
    active = "SELECT DISTINCT exit_ip FROM proxies WHERE status='up'"
    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, provider in providers().items():
            daily_limit = {"2IP": 100, "IPWhois": 800, "CleanIP": 20}[name]
            used = db.execute(
                "SELECT count(*) FROM attempts WHERE provider=? AND stamp>?",
                (provider, now - DAY),
            ).fetchone()[0]
            budget = min(12, max(0, daily_limit - used))
            if not budget:
                continue
            rows = db.execute(
                f"""
                SELECT a.exit_ip, l.value FROM ({active}) a
                LEFT JOIN lookups l ON l.ip=a.exit_ip AND l.provider=?
                WHERE l.retry IS NULL OR l.retry <= ?
                ORDER BY l.tried IS NOT NULL, l.tried LIMIT ?
            """,
                (provider, now, budget),
            ).fetchall()
            with db:
                db.executemany(
                    "INSERT INTO attempts VALUES (?, ?)",
                    [(provider, now) for _ in rows],
                )
            for row in rows:
                jobs[pool.submit(ip_data, name, row[0])] = (
                    name,
                    provider,
                    row[0],
                    row[1],
                )
        errors = Counter()
        for job in as_completed(jobs):
            name, provider, ip, old_value = jobs[job]
            try:
                value = json.dumps(job.result(), ensure_ascii=False)
                error = None
                retry = now + DAY
            except (
                OSError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
            ) as exc:
                value = old_value
                error = describe_error(exc)
                retry = now + (DAY if error == "HTTP 429" else INTERVAL)
                errors[(name, error)] += 1
            with db:
                db.execute(
                    "REPLACE INTO lookups VALUES (?, ?, ?, ?, ?, ?)",
                    (ip, provider, now, retry, value, error),
                )
    for (name, error), count in errors.items():
        tell(f"{name}: {error} ({count})")


def run_cycle(sources, tell=print, stop=None):
    curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
    if not curl:
        tell("Для проверки требуется curl.")
        return
    DATA.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATA / "cycle.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            tell("Цикл уже выполняется в другом экземпляре программы.")
            return
        with closing(open_db()) as db:
            discovery(db, sources, tell)
            with ThreadPoolExecutor(max_workers=len(ECHO)) as pool:
                baseline = dict(
                    zip(ECHO, pool.map(lambda name: echo_request(curl, name), ECHO))
                )
            direct_ips = {result[0] for result in baseline.values() if result}
            endpoints = [
                (name, direct_ips) for name, result in baseline.items() if result
            ]
            if not endpoints:
                tell(
                    "MyIP и ipify недоступны напрямую. Статусы сохранены до следующей проверки."
                )
                return
            queue = pending_proxies(db)
            tell(
                f"Проверка {len(queue)} прокси через {', '.join(name for name, _ in endpoints)}"
            )
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                for offset in range(0, len(queue), WORKERS * 2):
                    if stop is not None and stop.is_set():
                        return
                    batch = queue[offset : offset + WORKERS * 2]
                    jobs = {
                        pool.submit(probe, curl, uri, endpoints): uri for uri in batch
                    }
                    updates = []
                    for job in as_completed(jobs):
                        status, ip, ms, geo = job.result()
                        now = time.time()
                        updates.append(
                            (
                                now,
                                status,
                                ip,
                                ms,
                                json.dumps(geo),
                                now if status == "up" else None,
                                jobs[job],
                            )
                        )
                    with db:
                        db.executemany(
                            """
                            UPDATE proxies SET checked=?, status=?, exit_ip=?, ms=?, myip=?,
                                last_up=COALESCE(?, last_up) WHERE uri=?
                        """,
                            updates,
                        )
                    tell(f"Проверено {offset + len(batch)} из {len(queue)}")
            if stop is not None and stop.is_set():
                return
            refresh_lists(db, tell)
            if stop is not None and stop.is_set():
                return
            enrich(db, tell)
            active = snapshot()
            save_export("working.txt", "".join(item["uri"] + "\n" for item in active))
            save_export(
                "working.json", json.dumps(active, ensure_ascii=False, indent=2) + "\n"
            )
            tell(f"Подтверждено рабочих прокси: {len(active)}")


def save_export(name, content):
    path = DATA / name
    draft = path.with_suffix(".tmp-" + path.suffix[1:])
    draft.write_text(content, encoding="utf-8")
    draft.replace(path)


def snapshot(active=True):
    with closing(open_db()) as db:
        rows = db.execute(
            """
            SELECT * FROM proxies WHERE checked IS NOT NULL AND (? = 0 OR status='up')
            ORDER BY status='up' DESC, ms, checked DESC
        """,
            (int(active),),
        ).fetchall()
        names = {key: name for name, key in providers().items()}
        lookups = {}
        for row in db.execute("SELECT * FROM lookups"):
            name = names.get(row["provider"])
            if name:
                lookups.setdefault(row["ip"], {})[name] = {
                    "data": json.loads(row["value"] or "{}"),
                    "error": row["error"],
                    "attempt": row["tried"],
                }
        feeds = {
            row["name"]: (set(json.loads(row["members"])), row["retrieved"])
            for row in db.execute("SELECT * FROM feeds")
        }
    result = []
    for row in rows:
        item = dict(row)
        ip = item["exit_ip"]
        reports = dict(lookups.get(ip, {}))
        if item["myip"] and (myip := json.loads(item["myip"])):
            reports["MyIP"] = {"data": myip, "error": None, "attempt": item["checked"]}
        for name in LISTS:
            if ip and name in feeds:
                members, retrieved = feeds[name]
                reports[name] = {
                    "data": {"listed": ip in members, "retrieved": retrieved},
                    "error": "список старше 2 часов"
                    if time.time() - retrieved > 7200
                    else None,
                }
        item["reports"] = reports
        country, country_conflict = compare_geo(reports, "country_code")
        city, city_conflict = compare_geo(reports, "city")
        item["country"] = country
        item["city"] = city
        item["conflict"] = country_conflict or city_conflict
        result.append(item)
    return result


def compare_geo(reports, field):
    values = {}
    for report in reports.values():
        if report["error"]:
            continue
        value = report["data"].get(field)
        if isinstance(value, str) and value.strip():
            values.setdefault(value.strip().casefold(), value.strip())
    return " / ".join(values.values()), len(values) > 1
