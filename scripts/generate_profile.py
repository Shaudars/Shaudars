#!/usr/bin/env python3
"""Generate pixel-terminal GitHub profile SVGs from live GitHub & weather data."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import os
import textwrap
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG = {
    "username": os.environ.get("GH_USERNAME", "Shaudars"),
    # Fallback coordinates/timezone only used if GitHub profile location is blank or cannot be geocoded
    "fallback_lat": 56.9496,
    "fallback_lon": 24.1052,
    "fallback_timezone": "Europe/Riga",
    "max_projects": 4,
    "heatmap_weeks": 26,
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


def plural(n: int, singular: str, plural_form: str) -> str:
    return f"{n} {singular if n == 1 else plural_form}"


def format_stat(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1_000:.1f}K".replace(".0K", "K")
    return str(n)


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


def graphql(query: str, variables: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
    res = http_json("https://api.github.com/graphql", {"query": query, "variables": variables or {}}, headers)
    if "errors" in res:
        raise RuntimeError(f"GitHub GraphQL errors: {res['errors']}")
    return res["data"]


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


def resolve_location_geo(location: str) -> tuple[float, float, str]:
    """Resolve a GitHub profile location string to (lat, lon, timezone) via Open-Meteo Geocoding."""
    fallback = (CONFIG["fallback_lat"], CONFIG["fallback_lon"], CONFIG["fallback_timezone"])
    query_loc = (location or "").strip()
    if not query_loc:
        return fallback
    try:
        qs = urllib.parse.urlencode({"name": query_loc, "count": 1, "language": "en", "format": "json"})
        res = http_json(f"https://geocoding-api.open-meteo.com/v1/search?{qs}")
        results = res.get("results") or []
        if results:
            top = results[0]
            lat = float(top["latitude"])
            lon = float(top["longitude"])
            tz = str(top.get("timezone") or fallback[2])
            return lat, lon, tz
    except Exception:
        pass
    return fallback


def fetch_weather(lat: float, lon: float, tz_name: str) -> tuple[str, bool]:
    """Return (condition, is_day) using Open-Meteo live WMO weather codes."""
    try:
        qs = urllib.parse.urlencode({
            "latitude": lat,
            "longitude": lon,
            "current": "weather_code,is_day",
            "timezone": tz_name,
        })
        res = http_json(f"https://api.open-meteo.com/v1/forecast?{qs}")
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


def local_now(tz_name: str) -> datetime:
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now(timezone(timedelta(hours=2)))


def fetch_github_profile(username: str) -> dict:
    query = """
    query($login: String!) {
      user(login: $login) {
        id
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
            pushedAt
            primaryLanguage { name color }
            languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
              edges {
                size
                node { name color }
              }
            }
          }
        }
        pinnedItems(first: 6, types: REPOSITORY) {
          nodes {
            ... on Repository {
              name
              description
              url
              stargazerCount
              isArchived
              pushedAt
              primaryLanguage { name color }
            }
          }
        }
        contributionsCollection {
          contributionYears
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                weekday
                contributionCount
                contributionLevel
              }
            }
          }
        }
      }
    }
    """
    return graphql(query, {"login": username})["user"]


def fetch_all_time_contributions(username: str, years: list[int], current_year: int) -> tuple[int, list[dict], int]:
    """Fetch contributions across every active year for true all-time commits, streaks, and current-year total."""
    unique_years = sorted(set(years) | {current_year})
    blocks = []
    for y in unique_years:
        blocks.append(
            f'y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", to: "{y}-12-31T23:59:59Z") {{\n'
            "  totalCommitContributions\n"
            "  restrictedContributionsCount\n"
            "  contributionCalendar {\n"
            "    totalContributions\n"
            "    weeks {\n"
            "      contributionDays {\n"
            "        date\n"
            "        contributionCount\n"
            "      }\n"
            "    }\n"
            "  }\n"
            "}"
        )
    query = f"query($login: String!) {{\n  user(login: $login) {{\n" + "\n".join(blocks) + "\n  }\n}"
    user_years = graphql(query, {"login": username})["user"]

    all_time_commits = 0
    days_by_date: dict[str, dict] = {}
    this_year_total = 0

    for y in unique_years:
        coll = user_years.get(f"y{y}") or {}
        all_time_commits += int(coll.get("totalCommitContributions", 0))
        all_time_commits += int(coll.get("restrictedContributionsCount", 0))
        cal = coll.get("contributionCalendar") or {}
        if y == current_year:
            this_year_total = int(cal.get("totalContributions", 0))
        for w in cal.get("weeks") or []:
            for d in w.get("contributionDays") or []:
                date_str = d["date"]
                # Keep the higher count if year boundaries overlap on the same date
                prev = days_by_date.get(date_str)
                if prev is None or d["contributionCount"] > prev["contributionCount"]:
                    days_by_date[date_str] = d

    all_days = [days_by_date[k] for k in sorted(days_by_date)]
    return all_time_commits, all_days, this_year_total


def fetch_recent_commits(username: str, user_id: str, limit: int = 7) -> list[str]:
    """Fetch the user's real latest commits across owned public repos, excluding automated bot commits."""
    query = """
    query($login: String!, $uid: ID!) {
      user(login: $login) {
        repositories(
          first: 15
          ownerAffiliations: OWNER
          isFork: false
          privacy: PUBLIC
          orderBy: { field: PUSHED_AT, direction: DESC }
        ) {
          nodes {
            name
            defaultBranchRef {
              target {
                ... on Commit {
                  history(first: 10, author: { id: $uid }) {
                    nodes {
                      messageHeadline
                      committedDate
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
    """
    entries: list[tuple[str, str, str]] = []
    try:
        data = graphql(query, {"login": username, "uid": user_id})
        repos = data["user"]["repositories"]["nodes"] or []
        for repo in repos:
            repo_name = repo["name"]
            ref = repo.get("defaultBranchRef") or {}
            target = ref.get("target") or {}
            history = (target.get("history") or {}).get("nodes") or []
            for commit in history:
                msg = (commit.get("messageHeadline") or "").strip()
                dt = commit.get("committedDate") or ""
                if not msg or msg == "chore: update profile SVGs":
                    continue
                entries.append((dt, repo_name, msg))
    except Exception:
        pass

    entries.sort(key=lambda item: item[0], reverse=True)
    return [f"{repo}: {msg}" for _, repo, msg in entries[:limit]]


def aggregate_languages(repos: list[dict]) -> list[tuple[str, str]]:
    """Aggregate all languages across public non-fork repos, sorted by total code size descending."""
    totals: dict[str, int] = {}
    colors: dict[str, str] = {}
    for repo in repos:
        edges = ((repo.get("languages") or {}).get("edges") or [])
        for edge in edges:
            node = edge.get("node") or {}
            name = node.get("name")
            if not name:
                continue
            totals[name] = totals.get(name, 0) + int(edge.get("size", 0))
            if node.get("color"):
                colors[name] = node["color"]
        if not edges:
            pl = repo.get("primaryLanguage")
            if pl and pl.get("name"):
                totals.setdefault(pl["name"], 1)
                if pl.get("color"):
                    colors.setdefault(pl["name"], pl["color"])
    ordered = sorted(totals.keys(), key=lambda k: totals[k], reverse=True)
    return [(lang, colors.get(lang, "#8b949e")) for lang in ordered]


def compute_streaks(all_days: list[dict], today_str: str) -> tuple[int, int]:
    """Compute (current_streak, best_streak) across all historical contribution days up to today."""
    valid_days = [d for d in all_days if d["date"] <= today_str]
    best = 0
    running = 0
    for d in valid_days:
        if d.get("contributionCount", 0) > 0:
            running += 1
            if running > best:
                best = running
        else:
            running = 0

    current = 0
    idx = len(valid_days) - 1
    # If today has 0 contributions so far, count the ongoing streak ending yesterday
    if idx >= 0 and valid_days[idx]["date"] == today_str and valid_days[idx].get("contributionCount", 0) == 0:
        idx -= 1
    while idx >= 0 and valid_days[idx].get("contributionCount", 0) > 0:
        current += 1
        idx -= 1
    return current, best


def build_bio(user: dict, repos: list[dict], languages: list[tuple[str, str]], username: str) -> str:
    """Use the live GitHub profile bio; if blank, derive a factual summary from real repo activity."""
    gh_bio = (user.get("bio") or "").strip()
    if gh_bio:
        return gh_bio

    project_repos = [
        r for r in repos
        if not r.get("isArchived") and r["name"].lower() != username.lower()
    ]
    top_lang = languages[0][0] if languages else ""
    latest_project = project_repos[0]["name"] if project_repos else ""

    if top_lang and latest_project:
        return f"{top_lang} developer · Working on {latest_project}."
    if latest_project:
        return f"Working on {latest_project}."
    if top_lang:
        return f"{top_lang} developer."
    return ""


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
        for col in range(4):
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


def render_room_svg(
    wall_sign: str,
    commits: list[str],
    languages: list[tuple[str, str]],
    weather: str,
    is_day: bool,
    now: datetime,
) -> str:
    # Wallpaper vertical stripes
    stripes = "".join(
        f'<rect x="{sx}" y="0" width="20" height="275" fill="#1e2438"/>'
        for sx in range(0, 860, 40)
    )

    # Window sky based on live weather + day/night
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

    # Clock hands (live local time)
    hr = (now.hour % 12) + now.minute / 60.0
    hr_ang = math.radians(hr * 30 - 90)
    mn_ang = math.radians(now.minute * 6 - 90)
    cx, cy = 720, 72
    hx, hy = cx + 11 * math.cos(hr_ang), cy + 11 * math.sin(hr_ang)
    mx, my = cx + 16 * math.cos(mn_ang), cy + 16 * math.sin(mn_ang)

    # Wall sign text scaling for arbitrary display names
    sign_text = wall_sign.strip().upper()[:12]
    sign_font_size = 25 if len(sign_text) <= 6 else (20 if len(sign_text) <= 9 else 16)
    sign_spacing = 5 if len(sign_text) <= 6 else (3 if len(sign_text) <= 9 else 2)

    # Monitor scrolling commits (real human commits, seamless doubled cycle)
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

    # Bookshelf: up to 7 books on top shelf, 5 on bottom shelf (all real repo languages)
    fallback_colors = ["#e05a47", "#ebd25f", "#7a51b8", "#d29972", "#4aa3df", "#56d364", "#f0883e"]
    books_svg = []
    for i, (lang, col) in enumerate(languages[:12]):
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
        font-size="{sign_font_size}" font-weight="800" letter-spacing="{sign_spacing}" fill="#151926">{esc(sign_text)}</text>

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


def render_about_svg(user: dict, bio: str, total_stars: int, avatar_uri: str | None) -> str:
    name = (user.get("name") or user["login"]).strip()
    loc = (user.get("location") or "").strip()
    followers = user["followers"]["totalCount"]
    repos = user["repositories"]["totalCount"]
    meta_parts = [
        p for p in [
            loc,
            plural(followers, "follower", "followers"),
            plural(repos, "repository", "repositories"),
            f"★ {plural(total_stars, 'star', 'stars')}",
        ] if p
    ]
    meta = "  ·  ".join(meta_parts)

    bio_lines = textwrap.wrap(bio, width=68)[:2] if bio else []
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
        (format_stat(commits), "COMMITS"),
        (format_stat(prs), "PULL REQS"),
        (format_stat(stars), "STARS"),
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
    single = len(projects) == 1
    card_w = 858 if single else 422
    card_h = 148
    gap = 16
    top_pad = 50
    rows = max(1, 1 if single else (len(projects) + 1) // 2)
    height = top_pad + rows * card_h + (rows - 1) * gap + 4

    cards = []
    for idx, repo in enumerate(projects):
        col = 0 if single else (idx % 2)
        row = 0 if single else (idx // 2)
        x = 1 + col * (card_w + gap)
        y = top_pad + row * (card_h + gap)
        lang = repo.get("primaryLanguage") or {}
        lang_name = lang.get("name") or ""
        lang_color = lang.get("color")

        desc_raw = (repo.get("description") or "").strip()
        wrap_w = 88 if single else 34
        wrapped = textwrap.wrap(desc_raw, width=wrap_w) if desc_raw else []
        lines = wrapped[:3]
        if len(wrapped) > 3:
            lines[-1] = lines[-1][: wrap_w - 3].rstrip() + "..."
        desc_svg = "".join(
            f'<text x="{x + 112}" y="{y + 62 + li * 16}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
            f'font-size="12.5" fill="{TEXT_DIM}">{esc(line)}</text>'
            for li, line in enumerate(lines)
        )

        lang_svg = ""
        if lang_name:
            text_right = x + card_w - 22
            est_w = max(24, int(len(lang_name) * 6.8))
            dot_x = text_right - est_w - 16
            lang_svg = (
                f'<rect x="{dot_x}" y="{y + 117}" width="10" height="10" rx="2" fill="{esc(lang_color or TEXT_DIM)}"/>'
                f'<text x="{text_right}" y="{y + 126}" text-anchor="end" '
                f'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
                f'font-size="11.5" fill="{TEXT_DIM}">{esc(lang_name)}</text>'
            )

        cards.append(
            f'<rect x="{x}" y="{y}" width="{card_w}" height="{card_h}" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>'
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


def render_activity_svg(
    weeks: list[dict],
    current_streak: int,
    best_streak: int,
    this_year_total: int,
    year_num: int,
) -> str:
    weeks_count = CONFIG["heatmap_weeks"]
    recent_weeks = weeks[-weeks_count:]
    cell = 14
    gap = 4
    start_x, start_y = 36, 56
    rects = []
    for col, week in enumerate(recent_weeks):
        for d in week.get("contributionDays") or []:
            row = int(d.get("weekday", 0))
            fill = HEAT_COLORS.get(d.get("contributionLevel", "NONE"), HEAT_COLORS["NONE"])
            rects.append(
                f'<rect x="{start_x + col * (cell + gap)}" y="{start_y + row * (cell + gap)}" '
                f'width="{cell}" height="{cell}" rx="2" fill="{fill}">'
                f'<title>{esc(d.get("date", ""))}: {d.get("contributionCount", 0)}</title></rect>'
            )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="205" viewBox="0 0 860 205">
  <rect x="1" y="1" width="858" height="203" rx="12" fill="{BG_CARD}" stroke="{BORDER}" stroke-width="1.5"/>
  <text x="36" y="38" font-family="ui-monospace,SFMono-Regular,Menlo,monospace"
        font-size="13" font-weight="700" letter-spacing="2" fill="{GREEN}">&gt; ACTIVITY</text>
  {''.join(rects)}
  <g transform="translate(540, 68)">
    <text x="0" y="0" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">CURRENT STREAK</text>
    <text x="0" y="21" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{esc(plural(current_streak, "day", "days"))}</text>

    <text x="0" y="52" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">BEST STREAK</text>
    <text x="0" y="73" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{esc(plural(best_streak, "day", "days"))}</text>

    <text x="0" y="104" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="10.5" letter-spacing="1" fill="{TEXT_DIM}">THIS YEAR ({year_num})</text>
    <text x="0" y="125" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="19" font-weight="700" fill="{TEXT}">{this_year_total}</text>
  </g>
</svg>'''


def select_projects(pinned: list[dict], repos: list[dict], username: str) -> list[dict]:
    """Select pinned repos first, then active non-profile public repos sorted by stars and recency."""
    seen: set[str] = set()
    projects: list[dict] = []

    for r in pinned:
        if r.get("isArchived") or r["name"] in seen:
            continue
        seen.add(r["name"])
        projects.append(r)
        if len(projects) >= CONFIG["max_projects"]:
            return projects

    candidates = [
        r for r in repos
        if not r.get("isArchived")
        and r["name"] not in seen
        and r["name"].lower() != username.lower()
    ]
    candidates.sort(key=lambda r: (r.get("stargazerCount", 0), r.get("pushedAt") or ""), reverse=True)

    for r in candidates:
        seen.add(r["name"])
        projects.append(r)
        if len(projects) >= CONFIG["max_projects"]:
            break

    # Only fall back to the profile repo itself if the user has zero other public repos
    if not projects and repos:
        projects.append(repos[0])
    return projects


def main() -> None:
    username = CONFIG["username"]
    out_dir = Path(CONFIG["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    user = fetch_github_profile(username)
    repos = user["repositories"]["nodes"] or []
    pinned = [n for n in (user.get("pinnedItems", {}).get("nodes") or []) if n]

    lat, lon, tz_name = resolve_location_geo(user.get("location") or "")
    now = local_now(tz_name)
    weather, is_day = fetch_weather(lat, lon, tz_name)

    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    years = contrib.get("contributionYears") or [now.year]
    all_time_commits, all_days, this_year_total = fetch_all_time_contributions(username, years, now.year)
    current_streak, best_streak = compute_streaks(all_days, now.strftime("%Y-%m-%d"))

    total_stars = sum(r.get("stargazerCount", 0) for r in repos)
    total_prs = user["pullRequests"]["totalCount"]
    languages = aggregate_languages(repos)
    projects = select_projects(pinned, repos, username)
    recent_commits = fetch_recent_commits(username, user["id"])
    bio = build_bio(user, repos, languages, username)
    wall_sign = (user.get("name") or user["login"]).strip()
    avatar_uri = fetch_avatar_data_uri(user.get("avatarUrl", ""))

    (out_dir / "room.svg").write_text(
        render_room_svg(wall_sign, recent_commits, languages, weather, is_day, now),
        encoding="utf-8",
    )
    (out_dir / "about.svg").write_text(
        render_about_svg(user, bio, total_stars, avatar_uri),
        encoding="utf-8",
    )
    (out_dir / "stats.svg").write_text(
        render_stats_svg(all_time_commits, total_prs, total_stars, best_streak),
        encoding="utf-8",
    )
    (out_dir / "projects.svg").write_text(
        render_projects_svg(projects),
        encoding="utf-8",
    )
    (out_dir / "activity.svg").write_text(
        render_activity_svg(cal["weeks"], current_streak, best_streak, this_year_total, now.year),
        encoding="utf-8",
    )
    print(
        f"Generated 5 SVGs in {out_dir}/ for @{username} "
        f"({weather}, {'day' if is_day else 'night'}, {tz_name}, "
        f"{len(languages)} langs, {len(projects)} project(s), {all_time_commits} commits)."
    )


if __name__ == "__main__":
    main()
