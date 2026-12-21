#!/usr/bin/env python3
"""Generate pixel-terminal GitHub profile SVGs with zero external dependencies."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import textwrap
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG = {
    "username": os.environ.get("GH_USERNAME", "Shaudars"),
    "display_name": "Shauda",
    "wall_sign": "SHAUDA",
    "location": "Latvia",
    "lat": 56.9496,   # Riga
    "lon": 24.1052,
    "timezone": "Europe/Riga",
    "bio_override": "Swift developer. Working on retehic right now.",
    "max_projects": 2,  # change to 4 for two rows
    "heatmap_weeks": 26,
    "extra_languages": [],  # e.g. [("Python", "#3572a5"), ("SQL", "#e38c00")]
    "out_dir": "assets",
}

TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""

# Theme palette (GitHub dark + terminal green accent)
BG_CARD = "#121721"
BORDER = "#283140"
GREEN = "#3fb950"
TEXT = "#f0f6fc"
TEXT_BODY = "#c9d1d9"
TEXT_DIM = "#8b949e"

HEAT_COLORS = {
    "NONE": "#1c2330",
    "FIRST_QUARTILE": "#0e4429",
    "SECOND_QUARTILE": "#006d32",
    "THIRD_QUARTILE": "#26a641",
    "FOURTH_QUARTILE": "#39d353",
}

# 4x5 pixel bitmap font for stat strip counters
PIXEL_FONT = {
    "0": ["1111", "1001", "1001", "1001", "1111"],
    "1": ["0110", "0010", "0010", "0010", "0111"],
    "2": ["1111", "0001", "1111", "1000", "1111"],
    "3": ["1111", "0001", "0111", "0001", "1111"],
    "4": ["1001", "1001", "1111", "0001", "0001"],
    "5": ["1111", "1000", "1111", "0001", "1111"],
    "6": ["1111", "1000", "1111", "1001", "1111"],
    "7": ["1111", "0001", "0010", "0100", "0100"],
    "8": ["1111", "1001", "1111", "1001", "1111"],
    "9": ["1111", "1001", "1111", "0001", "1111"],
    "D": ["1110", "1001", "1001", "1001", "1110"],
    "K": ["1001", "1010", "1100", "1010", "1001"],
    "M": ["1001", "1111", "1001", "1001", "1001"],
    ".": ["0000", "0000", "0000", "0000", "0100"],
}


def esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def http_json(url: str, data: dict | None = None, headers: dict | None = None) -> dict | list:
    req_headers = {"User-Agent": "profile-readme-svg-generator"}
    if headers:
        req_headers.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_avatar_data_uri(url: str) -> str | None:
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "profile-readme-svg-generator"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ctype = resp.headers.get("Content-Type", "image/png").split(";")[0].strip()
            raw = resp.read()
        return f"data:{ctype};base64,{base64.b64encode(raw).decode('ascii')}"
    except Exception:
        return None


def fetch_weather() -> tuple[str, bool]:
    """Return (condition, is_day) using Open-Meteo WMO codes."""
    try:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={CONFIG['lat']}&longitude={CONFIG['lon']}"
            f"&current=weather_code,is_day&timezone={CONFIG['timezone']}"
        )
        res = http_json(url)
        cur = res.get("current", {})
        code = int(cur.get("weather_code", 2))
        is_day = bool(cur.get("is_day", 1))
        if code == 0:
            return "clear", is_day
        if code in (1, 2, 3, 45, 48):
            return "cloudy", is_day
        if code in (71, 73, 75, 77, 85, 86):
            return "snow", is_day
        if code in (95, 96, 99):
            return "storm", is_day
        return "rain", is_day
    except Exception:
        return "cloudy", True


def local_now() -> datetime:
    try:
        return datetime.now(ZoneInfo(CONFIG["timezone"]))
    except Exception:
        return datetime.now(timezone(timedelta(hours=2)))


def fetch_github_data(username: str) -> dict:
    headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
    query = """
    query($login: String!) {
      user(login: $login) {
        name
        login
        bio
        location
        avatarUrl(size: 160)
        followers { totalCount }
        pullRequests { totalCount }
        repositories(
          first: 100
          ownerAffiliations: OWNER
          isFork: false
          privacy: PUBLIC
          orderBy: { field: PUSHED_AT, direction: DESC }
        ) {
          totalCount
          nodes {
            name
            description
            url
            stargazerCount
            isArchived
            primaryLanguage { name color }
          }
        }
        pinnedItems(first: 6, types: REPOSITORY) {
          nodes {
            ... on Repository {
              name
              description
              url
              stargazerCount
              primaryLanguage { name color }
            }
          }
        }
        contributionsCollection {
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
                contributionLevel
              }
            }
          }
        }
      }
    }
    """
    res = http_json("https://api.github.com/graphql", {"query": query, "variables": {"login": username}}, headers)
    if "errors" in res:
        raise RuntimeError(f"GitHub GraphQL errors: {res['errors']}")
    return res["data"]["user"]


def fetch_recent_commits(username: str, repo_names: list[str], limit: int = 8) -> list[str]:
    headers = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"} if TOKEN else {}
    commits: list[str] = []

    try:
        events = http_json(f"https://api.github.com/users/{username}/events/public?per_page=30", headers=headers)
        for ev in events:
            if ev.get("type") != "PushEvent":
                continue
            repo_short = ev.get("repo", {}).get("name", "").split("/")[-1]
            for c in ev.get("payload", {}).get("commits", []):
                msg = (c.get("message") or "").splitlines()[0].strip()
                if msg:
                    commits.append(f"{repo_short}: {msg}")
                if len(commits) >= limit:
                    return commits
    except Exception:
        pass

    # Fallback: query latest commits directly from most recently pushed repos
    for repo in repo_names[:3]:
        if len(commits) >= limit:
            break
        try:
            items = http_json(f"https://api.github.com/repos/{username}/{repo}/commits?per_page=4", headers=headers)
            for item in items:
                msg = (item.get("commit", {}).get("message") or "").splitlines()[0].strip()
                if msg:
                    commits.append(f"{repo}: {msg}")
                if len(commits) >= limit:
                    return commits
        except Exception:
            continue

    return commits or [f"{username}: building cool stuff"]


def compute_streaks(days: list[dict]) -> tuple[int, int]:
    best = 0
    running = 0
    for d in days:
        if d.get("contributionCount", 0) > 0:
            running += 1
            best = max(best, running)
        else:
            running = 0

    current = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx].get("contributionCount", 0) == 0:
        idx -= 1
    while idx >= 0 and days[idx].get("contributionCount", 0) > 0:
        current += 1
        idx -= 1
    return current, best


def render_pixel_text(text: str, x: int, y: int, px: int = 5, fill: str = TEXT) -> str:
    parts = []
    cx = x
    for ch in text.upper():
        glyph = PIXEL_FONT.get(ch)
        if not glyph:
            cx += px * 3
            continue
        for r, row in enumerate(glyph):
            for c, bit in enumerate(row):
                if bit == "1":
                    parts.append(
                        f'<rect x="{cx + c * px}" y="{y + r * px}" width="{px}" height="{px}" fill="{fill}"/>'
                    )
        cx += px * 5
    return "".join(parts)


def make_identicon(seed: str, x: int, y: int, size: int, color_hex: str | None) -> str:
    """Deterministic symmetric 7x7 pixel identicon inside a rounded square."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    accent = color_hex or "#9da7b3"
    bg = "#2b1c1b" if color_hex else "#2a303a"
    pad = 9
    cell = (size - pad * 2) / 7
    rects = [f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="10" fill="{bg}"/>']
    idx = 0
    for row in range(7):
        for col in range(4):  # mirror horizontally across center column
            bit = (digest[idx // 8] >> (idx % 8)) & 1
            idx += 1
            if bit:
                rx = x + pad + col * cell
                ry = y + pad + row * cell
                rects.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{cell:.1f}" height="{cell:.1f}" fill="{accent}"/>')
                mirror_col = 6 - col
                if mirror_col != col:
                    mx = x + pad + mirror_col * cell
                    rects.append(
                        f'<rect x="{mx:.1f}" y="{ry:.1f}" width="{cell:.1f}" height="{cell:.1f}" fill="{accent}"/>'
                    )
    return "".join(rects)


def render_room_svg(commits: list[str], languages: list[tuple[str, str]], weather: str, is_day: bool, now: datetime) -> str:
    # Wallpaper vertical stripes
    stripes = "".join(
        f'<rect x="{sx}" y="0" width="20" height="275" fill="#1e2438"/>'
        for sx in range(0, 860, 40)
    )

    # Window sky based on weather + day/night
    if not is_day:
        sky_top, sky_bot = "#10172b", "#1e2948"
    elif weather == "clear":
        sky_top, sky_bot = "#4a7db8", "#89b4de"
    elif weather == "storm":
        sky_top, sky_bot = "#1c2233", "#313a4f"
    else:
        sky_top, sky_bot = "#49576e", "#7c8ea8"

    weather_fx = ""
    if not is_day and weather == "clear":
        weather_fx = (
            '<circle cx="122" cy="80" r="11" fill="#f3e9c6"/>'
            '<circle cx="127" cy="76" r="10" fill="#10172b"/>'
            '<rect x="195" y="72" width="3" height="3" fill="#f3e9c6"/>'
            '<rect x="220" y="96" width="3" height="3" fill="#f3e9c6"/>'
            '<rect x="155" y="128" width="2" height="2" fill="#f3e9c6"/>'
        )
    elif weather == "clear":
        weather_fx = '<rect x="108" y="66" width="22" height="22" fill="#f6d365"/>'
    else:
        cloud_col = "#eef2f7" if is_day else "#5b677e"
        weather_fx = (
            f'<rect x="96" y="74" width="38" height="10" fill="{cloud_col}"/>'
            f'<rect x="104" y="67" width="20" height="8" fill="{cloud_col}"/>'
            f'<rect x="136" y="96" width="46" height="12" fill="{cloud_col}"/>'
            f'<rect x="148" y="88" width="22" height="9" fill="{cloud_col}"/>'
            f'<rect x="166" y="126" width="40" height="10" fill="{cloud_col}"/>'
            f'<rect x="176" y="119" width="20" height="8" fill="{cloud_col}"/>'
        )
        if weather in ("rain", "storm"):
            drops = "".join(
                f'<rect x="{dx}" y="{dy}" width="2" height="9" fill="#89c4f4" opacity="0.85"/>'
                for dx, dy in [(105, 100), (120, 128), (146, 146), (174, 152), (206, 140), (226, 118), (190, 92)]
            )
            weather_fx += drops
            if weather == "storm":
                weather_fx += '<polygon points="154,108 144,132 156,132 148,158 170,126 156,126" fill="#ffd966"/>'
        elif weather == "snow":
            flakes = "".join(
                f'<rect x="{fx}" y="{fy}" width="4" height="4" fill="#ffffff" opacity="0.9"/>'
                for fx, fy in [(104, 110), (132, 134), (156, 154), (186, 148), (214, 124), (228, 96), (192, 74)]
            )
            weather_fx += flakes

    # Clock hands
    import math
    hr = (now.hour % 12) + now.minute / 60.0
    hr_ang = math.radians(hr * 30 - 90)
    mn_ang = math.radians(now.minute * 6 - 90)
    cx, cy = 720, 72
    hx, hy = cx + 11 * math.cos(hr_ang), cy + 11 * math.sin(hr_ang)
    mx, my = cx + 16 * math.cos(mn_ang), cy + 16 * math.sin(mn_ang)

    # Monitor scrolling commits (seamless doubled cycle)
    cycle_lines = ["$ git log --oneline"] + [c[:27] for c in commits[:7]]
    line_h = 13
    cycle_h = len(cycle_lines) * line_h
    dur = max(10.0, len(cycle_lines) * 1.9)
    rendered_lines = []
    for i, text_line in enumerate(cycle_lines + cycle_lines):
        color = "#d2a8ff" if text_line.startswith("$") else "#7ee787"
        rendered_lines.append(
            f'<text x="355" y="{118 + i * line_h}" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
            f'font-size="9.2" fill="{color}">{esc(text_line)}</text>'
        )

    # Bookshelf (up to 7 on top shelf, 5 on bottom shelf)
    fallback_colors = ["#e05a47", "#ebd25f", "#7a51b8", "#d29972", "#4aa3df", "#56d364", "#f0883e"]
    books_svg = []
    book_list = (languages or [("Swift", "#f05138")])[:12]
    for i, (lang, col) in enumerate(book_list):
        shelf_y = 136 if i < 7 else 186
        slot = i if i < 7 else i - 7
        bw = 14 if i % 3 == 0 else (18 if i % 3 == 1 else 10)
        bh = 34 if i % 3 == 0 else (38 if i % 3 == 1 else 28)
        bx = 646 + slot * 20
        bcol = col or fallback_colors[i % len(fallback_colors)]
        books_svg.append(
            f'<g><title>{esc(lang)}</title>'
            f'<rect x="{bx}" y="{shelf_y - bh}" width="{bw}" height="{bh}" fill="{bcol}"/>'
            f'<rect x="{bx + 2}" y="{shelf_y - bh + 5}" width="{bw - 4}" height="4" fill="#ffffff" opacity="0.28"/>'
            f'</g>'
        )

    # Floor plank lines
    planks = "".join(
        f'<line x1="0" y1="{py}" x2="860" y2="{py}" stroke="#2d1f14" stroke-width="2"/>'
        for py in (292, 310, 326)
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="340" viewBox="0 0 860 340">
  <defs>
    <clipPath id="win-clip">
      <rect x="86" y="54" width="164" height="118"/>
    </clipPath>
    <clipPath id="mon-clip">
      <rect x="348" y="102" width="174" height="84"/>
    </clipPath>
    <linearGradient id="sky-grad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{sky_top}"/>
      <stop offset="100%" stop-color="{sky_bot}"/>
    </linearGradient>
  </defs>

  <!-- Wall & floor -->
  <rect width="860" height="275" fill="#181d2f"/>
  {stripes}
  <rect x="0" y="270" width="860" height="6" fill="#4b3423"/>
  <rect x="0" y="275" width="860" height="65" fill="#3b281a"/>
  {planks}

  <!-- Window -->
  <rect x="80" y="48" width="176" height="130" fill="#121621"/>
  <g clip-path="url(#win-clip)">
    <rect x="86" y="54" width="164" height="118" fill="url(#sky-grad)"/>
    {weather_fx}
  </g>
  <rect x="165" y="54" width="6" height="118" fill="#121621"/>
  <rect x="86" y="110" width="164" height="6" fill="#121621"/>
  <rect x="70" y="178" width="196" height="10" fill="#6b482e"/>

  <!-- Wall sign -->
  <rect x="348" y="34" width="164" height="44" fill="#121621"/>
  <rect x="352" y="38" width="156" height="36" fill="#efe6cf"/>
  <text x="430" y="64" text-anchor="middle" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="25" font-weight="800" letter-spacing="5" fill="#151926">{esc(CONFIG['wall_sign'])}</text>

  <!-- Clock -->
  <circle cx="{cx}" cy="{cy}" r="25" fill="#121621"/>
  <circle cx="{cx}" cy="{cy}" r="21" fill="#efe6cf"/>
  <line x1="{cx}" y1="{cy}" x2="{hx:.1f}" y2="{hy:.1f}" stroke="#151926" stroke-width="3.2" stroke-linecap="round"/>
  <line x1="{cx}" y1="{cy}" x2="{mx:.1f}" y2="{my:.1f}" stroke="#151926" stroke-width="2" stroke-linecap="round"/>
  <circle cx="{cx}" cy="{cy}" r="2.5" fill="#151926"/>

  <!-- Potted plant -->
  <rect x="163" y="190" width="8" height="48" fill="#2f9e44"/>
  <rect x="142" y="196" width="22" height="10" fill="#40c057"/>
  <rect x="171" y="204" width="22" height="10" fill="#40c057"/>
  <rect x="146" y="218" width="18" height="9" fill="#2f9e44"/>
  <rect x="171" y="220" width="16" height="9" fill="#2f9e44"/>
  <rect x="142" y="236" width="50" height="8" fill="#8b5a34"/>
  <rect x="146" y="244" width="42" height="31" fill="#9c6137"/>

  <!-- Desk -->
  <rect x="282" y="214" width="10" height="61" fill="#593b25"/>
  <rect x="576" y="214" width="10" height="61" fill="#593b25"/>
  <rect x="268" y="200" width="332" height="14" fill="#704c31"/>

  <!-- Desk lamp -->
  <polygon points="282,126 328,126 340,200 268,200" fill="#3a3f4f"/>
  <rect x="286" y="114" width="38" height="12" fill="#e6c85c"/>

  <!-- Monitor -->
  <rect x="338" y="94" width="194" height="100" fill="#2b3140"/>
  <rect x="348" y="102" width="174" height="84" fill="#161b26"/>
  <rect x="424" y="194" width="22" height="6" fill="#3d4455"/>
  <g clip-path="url(#mon-clip)">
    <g>
      {''.join(rendered_lines)}
      <animateTransform attributeName="transform" type="translate" from="0 0" to="0 -{cycle_h}" dur="{dur:.1f}s" repeatCount="indefinite"/>
    </g>
  </g>

  <!-- Chair silhouette -->
  <rect x="456" y="216" width="58" height="10" fill="#414859"/>
  <rect x="480" y="170" width="10" height="46" fill="#414859"/>
  <rect x="482" y="226" width="6" height="49" fill="#353b4a"/>
  <rect x="464" y="268" width="42" height="7" fill="#353b4a"/>

  <!-- Steaming mug -->
  <rect x="540" y="178" width="22" height="22" fill="#e8dfd1"/>
  <rect x="562" y="183" width="6" height="12" fill="#e8dfd1"/>
  <rect x="546" y="166" width="2" height="8" fill="#cbd5e1" opacity="0.5"/>
  <rect x="553" y="162" width="2" height="11" fill="#cbd5e1" opacity="0.45"/>

  <!-- Shelves & books -->
  <rect x="638" y="136" width="164" height="8" fill="#704c31"/>
  <rect x="638" y="186" width="164" height="8" fill="#704c31"/>
  {''.join(books_svg)}

  <!-- Sleeping cat -->
  <rect x="652" y="266" width="28" height="6" fill="#d99450"/>
  <rect x="676" y="256" width="62" height="19" fill="#e39a55"/>
  <rect x="722" y="246" width="22" height="14" fill="#e39a55"/>
  <polygon points="722,246 728,238 732,246" fill="#e39a55"/>
  <polygon points="734,246 740,238 744,246" fill="#e39a55"/>
  <rect x="688" y="268" width="12" height="7" fill="#b87233"/>
  <rect x="716" y="268" width="12" height="7" fill="#b87233"/>
  <rect x="742" y="268" width="18" height="7" fill="#f0b678"/>
</svg>'''


def render_about_svg(user: dict, total_stars: int, avatar_uri: str | None) -> str:
    name = CONFIG["display_name"] or user.get("name") or user["login"]
    bio = CONFIG["bio_override"] or user.get("bio") or ""
    loc = CONFIG["location"] or user.get("location") or ""
    followers = user["followers"]["totalCount"]
    repos = user["repositories"]["totalCount"]
    meta_parts = [p for p in [loc, f"{followers} followers", f"{repos} repositories", f"★ {total_stars} stars"] if p]
    meta = "  ·  ".join(meta_parts)

    bio_lines = textwrap.wrap(bio, width=68)[:2]
    bio_svg = "".join(
        f'<text x="40" y="{118 + i * 20}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
        f'font-size="14.5" fill="{TEXT_BODY}">{esc(line)}</text>'
        for i, line in enumerate(bio_lines)
    )

    if avatar_uri:
        avatar_svg = (
            '<rect x="716" y="42" width="106" height="106" fill="#ffffff"/>'
            f'<image href="{avatar_uri}" x="720" y="46" width="98" height="98" preserveAspectRatio="xMidYMid slice"/>'
        )
    else:
        avatar_svg = make_identicon(user["login"], 718, 44, 102, GREEN)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="190" viewBox="0 0 860 190">
  <rect x="1" y="1" width="858" height="188" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>
  <text x="40" y="48" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="13" font-weight="700" letter-spacing="2" fill="{GREEN}">&gt; ABOUT</text>
  <text x="40" y="88" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif"
        font-size="28" font-weight="800" fill="{TEXT}">{esc(name)}</text>
  {bio_svg}
  <text x="40" y="160" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="12" fill="{TEXT_DIM}">{esc(meta)}</text>
  {avatar_svg}
</svg>'''


def render_stats_svg(commits: int, prs: int, stars: int, best_streak: int) -> str:
    items = [
        (str(commits), "COMMITS"),
        (str(prs), "PULL REQS"),
        (str(stars), "STARS"),
        (f"{best_streak}D", "BEST STREAK"),
    ]
    blocks = []
    col_x = [36, 246, 456, 666]
    for (val, label), x in zip(items, col_x):
        blocks.append(render_pixel_text(val, x, 22, px=5, fill=TEXT))
        blocks.append(
            f'<text x="{x}" y="68" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
            f'font-size="12" letter-spacing="1.5" fill="{TEXT_DIM}">{esc(label)}</text>'
        )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="92" viewBox="0 0 860 92">
  <rect x="1" y="1" width="858" height="90" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>
  {''.join(blocks)}
</svg>'''


def render_projects_svg(projects: list[dict]) -> str:
    if not projects:
        projects = [{"name": CONFIG["username"], "description": "A project in progress.", "stargazerCount": 0, "primaryLanguage": None}]

    rows = (len(projects) + 1) // 2
    card_h = 148
    gap = 16
    top_pad = 50
    height = top_pad + rows * card_h + (rows - 1) * gap + 4

    cards = []
    for idx, repo in enumerate(projects):
        col = idx % 2
        row = idx // 2
        x = 1 + col * (422 + gap)
        y = top_pad + row * (card_h + gap)
        lang = repo.get("primaryLanguage") or {}
        lang_name = lang.get("name") or ""
        lang_color = lang.get("color")

        desc_raw = repo.get("description") or "A project in progress."
        lines = textwrap.wrap(desc_raw, width=32)[:3]
        if len(textwrap.wrap(desc_raw, width=32)) > 3:
            lines[-1] = lines[-1][:29].rstrip() + "..."
        desc_svg = "".join(
            f'<text x="{x + 112}" y="{y + 62 + li * 16}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
            f'font-size="12.2" fill="{TEXT_DIM}">{esc(line)}</text>'
            for li, line in enumerate(lines)
        )

        lang_svg = ""
        if lang_name:
            lang_svg = (
                f'<rect x="{x + 338}" y="{y + 117}" width="10" height="10" rx="2" fill="{esc(lang_color or TEXT_DIM)}"/>'
                f'<text x="{x + 354}" y="{y + 126}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
                f'font-size="11.5" fill="{TEXT_DIM}">{esc(lang_name)}</text>'
            )

        cards.append(
            f'<rect x="{x}" y="{y}" width="422" height="{card_h}" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>'
            f'{make_identicon(repo["name"], x + 18, y + 36, 76, lang_color)}'
            f'<text x="{x + 112}" y="{y + 40}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
            f'font-size="15.5" font-weight="700" fill="{TEXT}">{esc(repo["name"])}</text>'
            f'{desc_svg}'
            f'<text x="{x + 112}" y="{y + 126}" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
            f'font-size="12" fill="{GREEN}">★</text>'
            f'<text x="{x + 128}" y="{y + 126}" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
            f'font-size="12" fill="{TEXT_BODY}">{repo.get("stargazerCount", 0)}</text>'
            f'{lang_svg}'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="{height}" viewBox="0 0 860 {height}">
  <text x="2" y="26" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="16" font-weight="700" letter-spacing="2" fill="{GREEN}">&gt; PROJECTS</text>
  <line x1="158" y1="21" x2="858" y2="21" stroke="#22442c" stroke-width="1.5" stroke-dasharray="5 6"/>
  {''.join(cards)}
</svg>'''


def render_activity_svg(days: list[dict], current_streak: int, best_streak: int, total_year: int) -> str:
    weeks_count = CONFIG["heatmap_weeks"]
    tail = days[-(weeks_count * 7):]
    # Pad start so columns align cleanly to 7 rows
    cell = 14
    gap = 4
    start_x, start_y = 36, 56
    rects = []
    for i, d in enumerate(tail):
        col = i // 7
        row = i % 7
        fill = HEAT_COLORS.get(d.get("contributionLevel", "NONE"), HEAT_COLORS["NONE"])
        rects.append(
            f'<rect x="{start_x + col * (cell + gap)}" y="{start_y + row * (cell + gap)}" '
            f'width="{cell}" height="{cell}" rx="2" fill="{fill}">'
            f'<title>{esc(d.get("date", ""))}: {d.get("contributionCount", 0)}</title></rect>'
        )

    def day_label(n: int) -> str:
        return f"{n} day" if n == 1 else f"{n} days"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="205" viewBox="0 0 860 205">
  <rect x="1" y="1" width="858" height="203" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>
  <text x="36" y="38" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="13" font-weight="700" letter-spacing="2" fill="{GREEN}">&gt; ACTIVITY</text>
  {''.join(rects)}
  <g transform="translate(540, 68)">
    <text x="0" y="0" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">CURRENT STREAK</text>
    <text x="0" y="21" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{esc(day_label(current_streak))}</text>

    <text x="0" y="52" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">BEST STREAK</text>
    <text x="0" y="73" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{esc(day_label(best_streak))}</text>

    <text x="0" y="104" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">THIS YEAR</text>
    <text x="0" y="125" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{total_year}</text>
  </g>
</svg>'''


def main() -> None:
    username = CONFIG["username"]
    out_dir = Path(CONFIG["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    user = fetch_github_data(username)
    repos = user["repositories"]["nodes"] or []
    pinned = [n for n in (user.get("pinnedItems", {}).get("nodes") or []) if n]

    # Pick pinned first, then top up from most recently pushed repos
    seen = set()
    projects = []
    for r in pinned + repos:
        if r["name"] in seen:
            continue
        seen.add(r["name"])
        projects.append(r)
        if len(projects) >= CONFIG["max_projects"]:
            break

    total_stars = sum(r.get("stargazerCount", 0) for r in repos)
    lang_map: dict[str, str] = {}
    for r in repos:
        pl = r.get("primaryLanguage")
        if pl and pl.get("name"):
            lang_map.setdefault(pl["name"], pl.get("color") or "#8b949e")
    for name, color in CONFIG["extra_languages"]:
        lang_map.setdefault(name, color)
    languages = list(lang_map.items())

    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    days = [d for w in cal["weeks"] for d in w["contributionDays"]]
    current_streak, best_streak = compute_streaks(days)
    total_commits = contrib["totalCommitContributions"] + contrib.get("restrictedContributionsCount", 0)
    total_prs = user["pullRequests"]["totalCount"]

    recent_commits = fetch_recent_commits(username, [r["name"] for r in repos])
    weather, is_day = fetch_weather()
    now = local_now()
    avatar_uri = fetch_avatar_data_uri(user.get("avatarUrl", ""))

    (out_dir / "room.svg").write_text(render_room_svg(recent_commits, languages, weather, is_day, now), encoding="utf-8")
    (out_dir / "about.svg").write_text(render_about_svg(user, total_stars, avatar_uri), encoding="utf-8")
    (out_dir / "stats.svg").write_text(render_stats_svg(total_commits, total_prs, total_stars, best_streak), encoding="utf-8")
    (out_dir / "projects.svg").write_text(render_projects_svg(projects), encoding="utf-8")
    (out_dir / "activity.svg").write_text(
        render_activity_svg(days, current_streak, best_streak, cal["totalContributions"]),
        encoding="utf-8",
    )
    print(f"Generated 5 SVGs in {out_dir}/ for @{username} ({weather}, {'day' if is_day else 'night'}).")


if __name__ == "__main__":
    main()
