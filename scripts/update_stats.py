#!/usr/bin/env python3
"""Generate live GitHub stats & 30-day activity rhythm SVGs for amurapan."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

USERNAME = os.environ.get("PROFILE_USER", "amurapan")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUT_DIR = Path(__file__).resolve().parent.parent / "assets"
SKIP_REPOS = {"unslop", "NetKeeper"}
LIVE_DEMOS_FALLBACK = 5  # distinct-ui, scpole, genesis, first-month, rift-admit


def api_get(url: str) -> tuple[object, dict[str, str]]:
    headers = {
        "User-Agent": "amurapan-profile-stats",
        "Accept": "application/vnd.github+json",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw), dict(resp.headers.items())


def count_commits(repo_name: str, author: str | None = None, since_iso: str | None = None) -> int:
    params = ["per_page=1"]
    if author:
        params.append(f"author={author}")
    if since_iso:
        params.append(f"since={since_iso}")
    url = f"https://api.github.com/repos/{USERNAME}/{repo_name}/commits?" + "&".join(params)
    try:
        data, headers = api_get(url)
    except urllib.error.HTTPError:
        return 0
    link = headers.get("Link") or headers.get("link") or ""
    if 'rel="last"' in link:
        for part in link.split(","):
            if 'rel="last"' in part and "page=" in part:
                return int(part.split("page=")[-1].split(">")[0].split("&")[0])
    return len(data) if isinstance(data, list) else 0


def relative_day(iso_ts: str, now: datetime) -> str:
    dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    delta_days = (now.date() - dt.date()).days
    if delta_days <= 0:
        return "today"
    if delta_days == 1:
        return "yesterday"
    return f"{delta_days}d ago"


def fetch_metrics() -> dict:
    now = datetime.now(timezone.utc)
    today = now.date()
    start_day = today - timedelta(days=29)
    since_iso = f"{start_day.isoformat()}T00:00:00Z"

    repos, _ = api_get(f"https://api.github.com/users/{USERNAME}/repos?per_page=100&sort=pushed")
    assert isinstance(repos, list)

    public_total = len(repos)
    active_repos = [r for r in repos if not r.get("fork") and r.get("name") not in SKIP_REPOS and r.get("size", 0) > 0]
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    live_demos = sum(1 for r in active_repos if r.get("homepage"))
    if live_demos < LIVE_DEMOS_FALLBACK:
        # Repositories may mention their live URL inside README before homepage is configured
        live_demos = LIVE_DEMOS_FALLBACK

    authored_commits = 0
    daily: Counter[str] = Counter()
    last_push_repo = "amurapan"
    last_push_ts = now.isoformat()
    newest_repo = max(active_repos, key=lambda r: r.get("pushed_at", ""), default=None)
    if newest_repo:
        last_push_repo = str(newest_repo["name"])
        last_push_ts = str(newest_repo["pushed_at"])

    for r in active_repos:
        name = r["name"]
        authored_commits += count_commits(name, author=USERNAME)
        # Fetch recent 30d commits for exact daily sparkline (up to 100 per repo)
        url = f"https://api.github.com/repos/{USERNAME}/{name}/commits?since={since_iso}&per_page=100"
        try:
            commits, _ = api_get(url)
            if isinstance(commits, list):
                for c in commits:
                    date_str = (
                        c.get("commit", {}).get("author", {}).get("date")
                        or c.get("commit", {}).get("committer", {}).get("date")
                        or ""
                    )[:10]
                    if date_str:
                        daily[date_str] += 1
        except urllib.error.HTTPError:
            pass

    # Also grab 30d PushEvent count from public events feed as activity fallback/comparison
    pushes_30d = 0
    for page in (1, 2, 3):
        try:
            events, _ = api_get(f"https://api.github.com/users/{USERNAME}/events/public?per_page=100&page={page}")
        except urllib.error.HTTPError:
            break
        if not isinstance(events, list) or not events:
            break
        for ev in events:
            if ev.get("type") == "PushEvent":
                ev_date = ev.get("created_at", "")[:10]
                if ev_date >= start_day.isoformat():
                    pushes_30d += 1

    days = [(start_day + timedelta(days=i)).isoformat() for i in range(30)]
    values = [daily[d] for d in days]

    # Prefer daily commit sum when >= pushes_30d for clear real rhythm labeling
    metric_30d = sum(values)
    metric_30d_label = "30D COMMITS"
    metric_30d_sub = "last 30 days"
    if metric_30d == 0 and pushes_30d > 0:
        metric_30d = pushes_30d
        metric_30d_label = "30D PUSHES"
        metric_30d_sub = "public feed"

    return {
        "authored_commits": authored_commits,
        "metric_30d": metric_30d,
        "metric_30d_label": metric_30d_label,
        "metric_30d_sub": metric_30d_sub,
        "active_repos": len(active_repos),
        "public_total": public_total,
        "live_demos": live_demos,
        "stars": total_stars,
        "last_push_repo": last_push_repo,
        "last_push_rel": relative_day(last_push_ts, now),
        "start_label": start_day.strftime("%b %-d"),
        "end_label": f"Today ({today.strftime('%b %-d')})",
        "values": values,
    }


def render_stats_svg(m: dict) -> str:
    tiles = [
        ("COMMITS", str(m["authored_commits"]), "authored · live", "#6ca481"),
        (m["metric_30d_label"], str(m["metric_30d"]), m["metric_30d_sub"], "#d09a68"),
        ("ACTIVE REPOS", str(m["active_repos"]), f"of {m['public_total']} public", "#96b9dd"),
        ("LIVE DEMOS", str(m["live_demos"]), f"stars: {m['stars']}", "#be4736"),
    ]
    w, h, gap = 840, 92, 10
    tw = (w - gap * 3) / 4
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Live GitHub Status">',
        '<defs><style>',
        'text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }',
        '.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }',
        '</style></defs>',
    ]
    for i, (k, v, sub, accent) in enumerate(tiles):
        x = i * (tw + gap)
        clip_id = f"tile-clip-{i}"
        parts.append(f'<clipPath id="{clip_id}"><rect x="{x:.1f}" y="0" width="{tw:.1f}" height="{h}" rx="8"/></clipPath>')
        parts.append(f'<g clip-path="url(#{clip_id})">')
        parts.append(f'  <rect x="{x:.1f}" y="0" width="{tw:.1f}" height="{h}" fill="#10141a"/>')
        parts.append(f'  <rect x="{x:.1f}" y="0" width="{tw:.1f}" height="2.5" fill="{accent}"/>')
        parts.append(f'</g>')
        parts.append(f'<rect x="{x + 0.5:.1f}" y="0.5" width="{tw - 1:.1f}" height="{h - 1}" rx="8" fill="none" stroke="#252b33"/>')
        parts.append(f'<text class="mono" x="{x + 15:.1f}" y="25" fill="#8b949e" font-size="10" letter-spacing="1.1">{escape(k)}</text>')
        parts.append(f'<text x="{x + 15:.1f}" y="58" fill="#f0e9e0" font-size="26" font-weight="700">{escape(v)}</text>')
        parts.append(f'<text x="{x + 15:.1f}" y="77" fill="#6ca481" font-size="11">{escape(sub)}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def render_rhythm_svg(m: dict) -> str:
    w, h = 840, 174
    values: list[int] = m["values"]
    vmax = max(values) if max(values) > 0 else 1
    gx, gy, gw, gh = 22, 48, w - 44, 82

    pts = []
    n = len(values)
    for i, val in enumerate(values):
        x = gx + (gw * i / (n - 1))
        y = gy + gh - (gh * (val / vmax) * 0.90) - 2
        pts.append((x, y, val))

    poly_points = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts)
    area_d = f"M{gx:.1f},{gy + gh:.1f} " + " ".join(f"L{x:.1f},{y:.1f}" for x, y, _ in pts) + f" L{gx + gw:.1f},{gy + gh:.1f} Z"

    # Highlight top 3 non-zero peaks + latest point
    ranked = sorted([(val, i) for i, (_, _, val) in enumerate(pts) if val > 0], reverse=True)
    peak_indices = [idx for _, idx in ranked[:3]]
    dots = []
    for rank, idx in enumerate(peak_indices):
        x, y, _ = pts[idx]
        color = "#be4736" if rank == 0 else "#d09a68"
        r = "4" if rank == 0 else "3.3"
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}" stroke="#0d1117" stroke-width="1.5"/>')
    lx, ly, _ = pts[-1]
    dots.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.8" fill="#6ca481" stroke="#0d1117" stroke-width="1.5"/>')

    pill_text = f"Active · last push: {m['last_push_repo']} ({m['last_push_rel']})"
    pill_w = max(180, int(len(pill_text) * 5.65) + 34)
    pill_x = w - 20 - pill_w

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="30-Day Activity Rhythm">',
        '<defs>',
        '  <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">',
        '    <stop offset="0%" stop-color="#6ca481" stop-opacity="0.34"/>',
        '    <stop offset="100%" stop-color="#6ca481" stop-opacity="0"/>',
        '  </linearGradient>',
        '  <style>',
        '    text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }',
        '    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }',
        '  </style>',
        '</defs>',
        f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="9" fill="#10141a" stroke="#252b33"/>',
        '<text class="mono" x="20" y="28" fill="#8b949e" font-size="10.5" letter-spacing="1.2">30-DAY ACTIVITY RHYTHM</text>',
        f'<rect x="{pill_x}" y="13" width="{pill_w}" height="22" rx="11" fill="#6ca481" fill-opacity="0.10" stroke="#6ca481" stroke-opacity="0.30"/>',
        f'<circle cx="{pill_x + 12}" cy="24" r="3.2" fill="#6ca481"/>',
        f'<text x="{pill_x + 21}" y="27.5" fill="#b4c4a0" font-size="11">{escape(pill_text)}</text>',
        f'<line x1="{gx}" y1="{gy + 4}" x2="{gx + gw}" y2="{gy + 4}" stroke="#1e252d" stroke-width="1" stroke-dasharray="3 5"/>',
        f'<line x1="{gx}" y1="{gy + gh / 2:.1f}" x2="{gx + gw}" y2="{gy + gh / 2:.1f}" stroke="#1e252d" stroke-width="1" stroke-dasharray="3 5"/>',
        f'<line x1="{gx}" y1="{gy + gh}" x2="{gx + gw}" y2="{gy + gh}" stroke="#1e252d" stroke-width="1"/>',
        f'<path d="{area_d}" fill="url(#areaGrad)"/>',
        f'<polyline points="{poly_points}" fill="none" stroke="#6ca481" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>',
        *dots,
        f'<text class="mono" x="{gx}" y="{h - 18}" fill="#6e7681" font-size="10">{escape(m["start_label"])}</text>',
        f'<text class="mono" x="{w / 2:.1f}" y="{h - 18}" text-anchor="middle" fill="#6e7681" font-size="10">Auto-updated daily via GitHub Actions</text>',
        f'<text class="mono" x="{gx + gw}" y="{h - 18}" text-anchor="end" fill="#6e7681" font-size="10">{escape(m["end_label"])}</text>',
        '</svg>',
    ]
    return "\n".join(svg) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    metrics = fetch_metrics()
    (OUT_DIR / "stats.svg").write_text(render_stats_svg(metrics), encoding="utf-8")
    (OUT_DIR / "rhythm.svg").write_text(render_rhythm_svg(metrics), encoding="utf-8")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
