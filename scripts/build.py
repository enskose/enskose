#!/usr/bin/env python3
"""Build README.md and every SVG in assets/ from profile.yml.

    python scripts/build.py                 # live GitHub data if GITHUB_TOKEN is set
    python scripts/build.py --offline       # no API calls; reuses data/github.json if present
    python scripts/build.py --fixture f.json  # render with a saved GraphQL response

Content lives in profile.yml, README layout in templates/README.md.j2.
This file only turns that content into pictures.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fontmetrics import SANS, SANS_BOLD  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
DATA_CACHE = ROOT / "data" / "github.json"

# ── Look & feel ──────────────────────────────────────────────────────────────
THEME = {
    "bg": "#0B1121",       # card background
    "panel": "#101A2E",    # nodes, chips
    "border": "#1F2B45",
    "grid": "#18233A",     # dot grid
    "text": "#E6EDF7",
    "muted": "#9AA8C1",
    "dim": "#61708C",
    "accent": "#38BDF8",   # edges, highlights
    "hub": "#A78BFA",      # DataHub node
    "ok": "#34D399",       # status dot
}
LAYER_COLORS = ["#38BDF8", "#60A5FA", "#34D399", "#A78BFA", "#F472B6", "#FBBF24"]
LANG_FALLBACK = {  # GitHub linguist colours, used when there is no API data
    "Python": "#3572A5", "JavaScript": "#f1e05a", "TypeScript": "#3178c6",
    "PLpgSQL": "#336790", "TSQL": "#e38c00", "C#": "#178600",
    "Jupyter Notebook": "#DA5B0B", "HTML": "#e34c26", "CSS": "#663399",
    "PowerShell": "#012456", "Power BI": "#F2C811",
}

SANS_STACK = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
MONO_STACK = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,'Liberation Mono',monospace"
MONO_EM = 0.61       # advance width of the monospace fonts above, generous
SANS_SAFETY = 1.07   # Segoe UI / SF Pro run a bit wider than Arial metrics

W = 840              # width of the full-width images; ≈ GitHub's README column


# ── Text helpers ─────────────────────────────────────────────────────────────
def text_width(s: str, size: float, *, bold: bool = False, mono: bool = False, cap: bool = False) -> float:
    if mono:  # .cap text gets .12em letter-spacing on top
        return len(s) * size * (MONO_EM + (0.12 if cap else 0))
    table = SANS_BOLD if bold else SANS
    return sum(table.get(ch, 0.6) for ch in s) * size * SANS_SAFETY


def fit(s: str, size: float, max_w: float, **kw) -> str:
    """Cut text with an ellipsis so it fits max_w."""
    s = str(s)
    if text_width(s, size, **kw) <= max_w:
        return s
    while s and text_width(s + "…", size, **kw) > max_w:
        s = s[:-1]
    print(f"  ! text shortened to fit: {s.rstrip()}…", file=sys.stderr)
    return s.rstrip() + "…"


def wrap(s: str, size: float, max_w: float, max_lines: int, **kw) -> list[str]:
    words, lines, line = str(s).split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if text_width(trial, size, **kw) <= max_w:
            line = trial
            continue
        lines.append(line)
        line = word
    lines.append(line)
    if len(lines) > max_lines:
        print(f"  ! blurb too long, cut to {max_lines} lines: {s[:40]}…", file=sys.stderr)
        lines = lines[:max_lines]
        lines[-1] = fit(lines[-1] + " …", size, max_w, **kw)
    return lines


def t(x, y, s, *, size=13, fill=None, cls="sans", weight=None, anchor=None, extra="") -> str:
    attrs = [f'x="{x:g}"', f'y="{y:g}"', f'class="{cls}"', f'font-size="{size}"',
             f'fill="{fill or THEME["text"]}"']
    if weight:
        attrs.append(f'font-weight="{weight}"')
    if anchor:
        attrs.append(f'text-anchor="{anchor}"')
    if extra:
        attrs.append(extra)
    return f"<text {' '.join(attrs)}>{escape(str(s))}</text>"


# ── SVG scaffolding ──────────────────────────────────────────────────────────
BASE_CSS = f"""
.sans{{font-family:{SANS_STACK}}}
.mono{{font-family:{MONO_STACK}}}
.cap{{letter-spacing:.12em;text-transform:uppercase}}
.flow{{stroke-dasharray:3 7;animation:flow 1.1s linear infinite}}
@keyframes flow{{to{{stroke-dashoffset:-10}}}}
.pkt{{stroke-dasharray:0 100;stroke-linecap:round;opacity:0;animation:pkt 3.2s ease-in-out infinite}}
@keyframes pkt{{0%{{stroke-dashoffset:0;opacity:0}}8%{{opacity:1}}85%{{opacity:1}}100%{{stroke-dashoffset:-100;opacity:0}}}}
.halo{{transform-box:fill-box;transform-origin:center;animation:halo 2.6s ease-out infinite}}
@keyframes halo{{0%{{opacity:.6;transform:scale(1)}}100%{{opacity:0;transform:scale(1.12,1.4)}}}}
.rise{{animation:rise .8s ease-out both}}
@keyframes rise{{from{{opacity:0;transform:translateY(6px)}}to{{opacity:1;transform:none}}}}
.blink{{animation:blink 2.2s ease-in-out infinite}}
@keyframes blink{{50%{{opacity:.2}}}}
.grow{{transform-box:fill-box;transform-origin:bottom;animation:grow .7s ease-out both}}
@keyframes grow{{from{{transform:scaleY(0)}}}}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}.pkt{{display:none}}}}
"""


def svg(w: float, h: float, body: str, title: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}" height="{h:g}" '
        f'viewBox="0 0 {w:g} {h:g}" role="img" aria-label="{escape(title, {chr(34): "&quot;"})}">'
        f"<title>{escape(title)}</title><style>{BASE_CSS}</style>{body}</svg>\n"
    )


def panel(w: float, h: float, *, grid: bool = True, r: int = 16) -> str:
    out = [f'<rect x=".5" y=".5" width="{w - 1:g}" height="{h - 1:g}" rx="{r}" '
           f'fill="{THEME["bg"]}" stroke="{THEME["border"]}"/>']
    if grid:
        out.append(
            f'<defs><pattern id="dots" width="20" height="20" patternUnits="userSpaceOnUse">'
            f'<circle cx="2" cy="2" r="1" fill="{THEME["grid"]}"/></pattern>'
            f'<clipPath id="clip"><rect width="{w:g}" height="{h:g}" rx="{r}"/></clipPath></defs>'
            f'<rect width="{w:g}" height="{h:g}" fill="url(#dots)" clip-path="url(#clip)"/>'
        )
    return "".join(out)


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if old != content:
        path.write_text(content, encoding="utf-8")
        print(f"  wrote {path.relative_to(ROOT)}")


# ── Header: a small lineage graph ending in a "dataset" card about you ──────
def build_header(p: dict) -> str:
    h, H = p["header"], 270
    th = THEME
    body = [panel(W, H)]

    # top bar
    body.append(t(28, 34, f"urn:li:corpuser:{p['login']}", size=12, fill=th["dim"], cls="mono"))
    status = fit(h.get("status", ""), 12, 260, mono=True)
    sw = text_width(status, 12, mono=True)
    body.append(f'<circle class="blink" cx="{812 - sw - 12:g}" cy="30" r="4" fill="{th["ok"]}"/>')
    body.append(t(812, 34, status, size=12, fill=th["muted"], cls="mono", anchor="end"))

    cy = 156                                   # vertical centre of the graph
    sx, sw_, sh = 28, 150, 44                  # source nodes
    hx, hw, hh = 224, 128, 60                  # hub node
    cx, cw, ctop, ch_ = 392, 420, 58, 196      # dataset card

    sources = h.get("sources", [])[:3]
    ys = {1: [cy], 2: [cy - 28, cy + 28], 3: [cy - 56, cy, cy + 56]}.get(len(sources), [])

    body.append(t(sx, 66, "sources", size=10.5, fill=th["dim"], cls="mono cap"))
    body.append(t(hx, 114, "catalog", size=10.5, fill=th["dim"], cls="mono cap"))

    # edges first, so nodes sit on top of them
    for i, y in enumerate(ys):
        d = f"M{sx + sw_},{y} C{sx + sw_ + 23},{y} {hx - 23},{cy} {hx},{cy}"
        body.append(f'<path d="{d}" fill="none" stroke="{th["border"]}" stroke-width="2"/>')
        body.append(f'<path class="flow" d="{d}" fill="none" stroke="{th["accent"]}" stroke-opacity=".45" stroke-width="2"/>')
        body.append(f'<path class="pkt" pathLength="100" d="{d}" fill="none" stroke="{th["accent"]}" '
                    f'stroke-width="6" style="animation-delay:{i * 0.55:.2f}s"/>')
    d = f"M{hx + hw},{cy} L{cx},{cy}"
    body.append(f'<path d="{d}" fill="none" stroke="{th["border"]}" stroke-width="2"/>')
    body.append(f'<path class="flow" d="{d}" fill="none" stroke="{th["hub"]}" stroke-opacity=".6" stroke-width="2"/>')
    body.append(f'<path class="pkt" pathLength="100" d="{d}" fill="none" stroke="{th["hub"]}" '
                f'stroke-width="6" style="animation-delay:1.6s"/>')

    # source nodes
    for node, y in zip(sources, ys):
        top = y - sh / 2
        body.append(f'<rect x="{sx}" y="{top:g}" width="{sw_}" height="{sh}" rx="10" '
                    f'fill="{th["panel"]}" stroke="{th["border"]}"/>')
        body.append(t(sx + 14, y - 3, fit(node["name"], 13.5, sw_ - 30, bold=True), size=13.5, weight=600))
        body.append(t(sx + 14, y + 13, fit(node.get("meta", ""), 11, sw_ - 28, mono=True),
                      size=11, fill=th["dim"], cls="mono"))
        body.append(f'<circle cx="{sx + sw_}" cy="{y}" r="3.5" fill="{th["accent"]}" '
                    f'stroke="{th["bg"]}" stroke-width="2"/>')

    # hub
    hub, htop = h.get("hub", {}), cy - hh / 2
    body.append(f'<rect class="halo" x="{hx}" y="{htop:g}" width="{hw}" height="{hh}" rx="12" '
                f'fill="none" stroke="{th["hub"]}" stroke-width="1.5"/>')
    body.append(f'<rect x="{hx}" y="{htop:g}" width="{hw}" height="{hh}" rx="12" '
                f'fill="{th["panel"]}" stroke="{th["hub"]}" stroke-opacity=".8" stroke-width="1.2"/>')
    body.append(t(hx + 14, cy - 4, fit(hub.get("name", ""), 15, hw - 28, bold=True), size=15, weight=700))
    body.append(t(hx + 14, cy + 15, fit(hub.get("meta", ""), 11, hw - 24, mono=True),
                  size=11, fill=th["dim"], cls="mono"))
    body.append(f'<circle cx="{hx}" cy="{cy}" r="3.5" fill="{th["accent"]}" stroke="{th["bg"]}" stroke-width="2"/>')
    body.append(f'<circle cx="{hx + hw}" cy="{cy}" r="3.5" fill="{th["hub"]}" stroke="{th["bg"]}" stroke-width="2"/>')

    # dataset card
    pad, inner = 22, cw - 44
    body.append(f'<rect x="{cx}" y="{ctop}" width="{cw}" height="{ch_}" rx="14" '
                f'fill="{th["panel"]}" stroke="{th["accent"]}" stroke-opacity=".35"/>')
    body.append(f'<circle cx="{cx}" cy="{cy}" r="3.5" fill="{th["hub"]}" stroke="{th["bg"]}" stroke-width="2"/>')
    body.append(t(cx + pad, ctop + 26, f"dataset · github.{p['login']}", size=11, fill=th["dim"], cls="mono cap"))
    body.append(t(cx + pad, ctop + 70, fit(p["name"], 38, inner, bold=True), size=38, weight=700,
                  cls="sans rise", extra='letter-spacing="-.5"'))
    body.append(t(cx + pad, ctop + 96, fit(p["role"], 14.5, inner), size=14.5, fill=th["muted"],
                  cls="sans rise", extra='style="animation-delay:.15s"'))
    body.append(f'<line x1="{cx + pad}" y1="{ctop + 114}" x2="{cx + cw - pad}" y2="{ctop + 114}" '
                f'stroke="{th["border"]}"/>')
    for i, field in enumerate(h.get("fields", [])[:3]):
        y = ctop + 138 + i * 22
        delay = f'style="animation-delay:{0.3 + i * 0.15:.2f}s"'
        body.append(f'<g class="rise" {delay}>'
                    + t(cx + pad, y, fit(field["key"], 12.5, 84, mono=True), size=12.5, fill=th["accent"], cls="mono")
                    + t(cx + pad + 92, y, fit(field["value"], 12.5, inner - 92, mono=True), size=12.5, cls="mono")
                    + "</g>")

    return svg(W, H, "".join(body), f"{p['name']} — {p['role']}")


# ── Stack: one row per layer of the data platform ───────────────────────────
def build_stack(p: dict) -> str:
    th, rows = THEME, p.get("stack", [])
    chip_h, gap, x0, x1 = 28, 8, 240, W - 28
    size = 12.5

    # lay chips out first so we know each row's height
    layout, y = [], 26
    for i, row in enumerate(rows):
        color = LAYER_COLORS[i % len(LAYER_COLORS)]
        chips, x, line = [], x0, 0
        for tool in row.get("tools", []):
            label = fit(tool, size, x1 - x0 - 40, mono=True)
            cw = text_width(label, size, mono=True) + 38
            if x + cw > x1 and x > x0:
                x, line = x0, line + 1
            chips.append((x, line, cw, label))
            x += cw + gap
        height = (line + 1) * chip_h + line * gap
        layout.append((y, height, color, row.get("layer", ""), chips))
        y += height + 16
    H = y + 10

    body = [panel(W, H)]
    centers = [ry + chip_h / 2 for ry, *_ in layout]
    if len(centers) > 1:
        d = f"M34,{centers[0]} L34,{centers[-1]}"
        body.append(f'<path d="{d}" stroke="{th["border"]}" stroke-width="2"/>')
        body.append(f'<path class="flow" d="{d}" stroke="{th["accent"]}" stroke-opacity=".35" stroke-width="2"/>')
        body.append(f'<path class="pkt" pathLength="100" d="{d}" stroke="{th["accent"]}" stroke-width="6" '
                    f'style="animation-duration:4.5s"/>')

    for i, (ry, height, color, layer, chips) in enumerate(layout):
        c = ry + chip_h / 2
        body.append(f'<circle cx="34" cy="{c:g}" r="5" fill="{th["bg"]}" stroke="{color}" stroke-width="2"/>')
        body.append(t(52, c + 4, fit(layer, 11, x0 - 68, mono=True, cap=True), size=11, fill=th["muted"], cls="mono cap"))
        for j, (x, line, cw, label) in enumerate(chips):
            top = ry + line * (chip_h + gap)
            delay = f"{i * 0.08 + j * 0.05:.2f}s"
            body.append(
                f'<g class="rise" style="animation-delay:{delay}">'
                f'<rect x="{x:g}" y="{top:g}" width="{cw:g}" height="{chip_h}" rx="8" '
                f'fill="{th["panel"]}" stroke="{th["border"]}"/>'
                f'<circle cx="{x + 14:g}" cy="{top + chip_h / 2:g}" r="3.5" fill="{color}"/>'
                + t(x + 26, top + chip_h / 2 + 4.5, label, size=size, cls="mono")
                + "</g>"
            )

    names = "; ".join(f"{r.get('layer')}: {', '.join(r.get('tools', []))}" for r in rows)
    return svg(W, H, "".join(body), f"Stack — {names}")


# ── Project cards ────────────────────────────────────────────────────────────
def build_project(proj: dict, repo: dict | None) -> str:
    th, cw, H = THEME, 410, 150
    lang = (repo or {}).get("primaryLanguage") or {}
    lang_name = lang.get("name") or proj.get("language")
    lang_color = lang.get("color") or LANG_FALLBACK.get(lang_name or "", th["dim"])
    stars = (repo or {}).get("stargazerCount")

    body = [panel(cw, H, grid=False, r=14)]
    tag = str(proj.get("tag", "")).strip()
    tag_w = text_width(tag, 10.5, mono=True, cap=True) + 18 if tag else 0
    body.append(f'<circle cx="31" cy="35" r="5" fill="none" stroke="{th["accent"]}" stroke-width="2"/>')
    body.append(t(44, 40, fit(proj["repo"], 15, cw - 68 - tag_w, mono=True), size=15, weight=700, cls="mono"))
    if tag:
        body.append(f'<rect x="{cw - 22 - tag_w:g}" y="24" width="{tag_w:g}" height="20" rx="10" '
                    f'fill="none" stroke="{th["border"]}"/>')
        body.append(t(cw - 22 - tag_w / 2, 38, tag, size=10.5, fill=th["muted"], cls="mono cap", anchor="middle"))

    blurb = proj.get("blurb") or (repo or {}).get("description") or ""
    for i, line in enumerate(wrap(blurb, 13, cw - 46, 3)):
        body.append(t(22, 70 + i * 19, line, size=13, fill=th["muted"]))

    x = 22
    if lang_name:
        body.append(f'<circle cx="{x + 5}" cy="{H - 24}" r="5" fill="{lang_color}"/>')
        body.append(t(x + 16, H - 20, lang_name, size=12, fill=th["dim"]))
        x += 16 + text_width(lang_name, 12) + 18
    if stars:  # hidden while 0
        body.append(t(x, H - 20, f"★ {stars}", size=12, fill=th["dim"]))
    return svg(cw, H, "".join(body), f"{proj['repo']} — {blurb}")


# ── Link buttons ─────────────────────────────────────────────────────────────
def build_link(label: str) -> str:
    th, size, H = THEME, 13, 34
    w = text_width(label, size, mono=True) + 52
    body = (
        f'<rect x=".5" y=".5" width="{w - 1:g}" height="{H - 1}" rx="{H / 2 - .5:g}" '
        f'fill="{th["bg"]}" stroke="{th["border"]}"/>'
        + t(18, 21.5, label, size=size, cls="mono")
        + t(w - 18, 21.5, "↗", size=size, fill=th["accent"], cls="mono", anchor="end")
    )
    return svg(w, H, body, label)


# ── Activity card ────────────────────────────────────────────────────────────
def compute_activity(user: dict, cfg: dict) -> dict:
    days = [d for w in user["contributionsCollection"]["contributionCalendar"]["weeks"]
            for d in w["contributionDays"]]
    days.sort(key=lambda d: d["date"])
    counts = [d["contributionCount"] for d in days]

    i = len(counts) - 1
    if i >= 0 and counts[i] == 0:      # today isn't over yet
        i -= 1
    current = 0
    while i >= 0 and counts[i] > 0:
        current, i = current + 1, i - 1
    longest = run = 0
    for c in counts:
        run = run + 1 if c else 0
        longest = max(longest, run)

    weeks = [sum(d["contributionCount"] for d in w["contributionDays"])
             for w in user["contributionsCollection"]["contributionCalendar"]["weeks"]][-52:]

    repos = user["repositories"]["nodes"]
    excluded = set(cfg.get("exclude_languages") or [])
    sizes: dict[str, list] = {}
    for r in repos:
        for e in (r.get("languages") or {}).get("edges", []):
            name = e["node"]["name"]
            if name in excluded:
                continue
            entry = sizes.setdefault(name, [0, e["node"].get("color") or THEME["dim"]])
            entry[0] += e["size"]
    total = sum(v[0] for v in sizes.values()) or 1
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1][0])
    top_n = int(cfg.get("top_languages", 5))
    langs = [(n, v[0] / total, v[1]) for n, v in ranked[:top_n]]
    rest = sum(v[0] for _, v in ranked[top_n:]) / total
    if rest > 0.005:
        langs.append(("Other", rest, THEME["dim"]))

    return {
        "contributions": user["contributionsCollection"]["contributionCalendar"]["totalContributions"],
        "current_streak": current,
        "longest_streak": longest,
        "stars": sum(r.get("stargazerCount", 0) for r in repos),
        "repos": user["repositories"]["totalCount"],
        "weeks": weeks,
        "languages": langs,
    }


def build_activity(stats: dict | None) -> str:
    th, H = THEME, 196
    body = [panel(W, H)]
    if not stats:
        body.append(t(W / 2, H / 2 - 4, "activity appears after the first “Build profile” workflow run",
                      size=13, fill=th["muted"], cls="mono", anchor="middle"))
        body.append(t(W / 2, H / 2 + 18, "Actions → Build profile → Run workflow",
                      size=11.5, fill=th["dim"], cls="mono", anchor="middle"))
        return svg(W, H, "".join(body), "GitHub activity — not generated yet")

    body.append(t(28, 34, "activity · last 12 months", size=11, fill=th["dim"], cls="mono cap"))
    body.append(t(812, 34, f"{stats['repos']} public repos", size=11, fill=th["dim"], cls="mono cap", anchor="end"))

    metrics = [
        (f"{stats['contributions']:,}", "contributions"),
        (f"{stats['current_streak']}d", "current streak"),
        (f"{stats['longest_streak']}d", "longest streak"),
        (f"{stats['stars']}", "stars earned"),
    ]
    for i, (value, label) in enumerate(metrics):
        x = 28 + i * 124
        body.append(f'<g class="rise" style="animation-delay:{i * 0.1:.1f}s">'
                    + t(x, 84, value, size=30, weight=700)
                    + t(x, 106, label, size=10.5, fill=th["muted"], cls="mono cap") + "</g>")

    # weekly bars
    weeks = stats["weeks"] or [0]
    bx, bw_total, base, bh = 556, 256, 104, 54
    step = bw_total / len(weeks)
    peak = max(weeks) or 1
    for i, v in enumerate(weeks):
        h = max(2, v / peak * bh) if v else 2
        color = th["accent"] if v else th["border"]
        opacity = 0.35 + 0.65 * (v / peak) if v else 1
        body.append(f'<rect class="grow" style="animation-delay:{i * 0.012:.3f}s" x="{bx + i * step:.1f}" '
                    f'y="{base - h:.1f}" width="{step * 0.68:.1f}" height="{h:.1f}" rx="1.2" '
                    f'fill="{color}" fill-opacity="{opacity:.2f}"/>')
    body.append(t(bx, 124, "contributions / week", size=10.5, fill=th["dim"], cls="mono cap"))
    body.append(t(bx + bw_total, 124, f"peak {peak}", size=10.5, fill=th["dim"], cls="mono cap", anchor="end"))

    # language bar + legend
    x, y, total_w = 28, 144, W - 56
    body.append(f'<defs><clipPath id="bar"><rect x="{x}" y="{y}" width="{total_w}" height="8" rx="4"/></clipPath></defs>')
    body.append(f'<rect x="{x}" y="{y}" width="{total_w}" height="8" rx="4" fill="{th["border"]}"/>')
    cursor = x
    for name, share, color in stats["languages"]:
        seg = share * total_w
        body.append(f'<rect x="{cursor:.1f}" y="{y}" width="{seg:.1f}" height="8" fill="{color}" clip-path="url(#bar)"/>')
        cursor += seg
    lx = x
    for name, share, color in stats["languages"]:
        label = f"{name} {share * 100:.1f}%"
        if lx + 13 + text_width(label, 11.5, mono=True) > W - 28:
            break  # legend full; the bar above still shows every language
        body.append(f'<circle cx="{lx + 4}" cy="{y + 32}" r="4" fill="{color}"/>')
        body.append(t(lx + 13, y + 36, label, size=11.5, fill=th["muted"], cls="mono"))
        lx += 13 + text_width(label, 11.5, mono=True) + 20
    return svg(W, H, "".join(body), f"GitHub activity: {stats['contributions']} contributions in the last year")


# ── GitHub data ──────────────────────────────────────────────────────────────
QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name description url stargazerCount
        primaryLanguage { name color }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_github(login: str, token: str) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": login}}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": f"{login}-profile-build",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    if payload.get("errors"):
        raise RuntimeError(f"GitHub API error: {payload['errors']}")
    if not (payload.get("data") or {}).get("user"):
        raise RuntimeError(f"GitHub user '{login}' not found")
    return payload["data"]["user"]


def load_user(args, login: str) -> dict | None:
    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        return raw.get("data", {}).get("user", raw)
    token = os.environ.get("GITHUB_TOKEN")
    if token and not args.offline:
        user = fetch_github(login, token)
        DATA_CACHE.parent.mkdir(exist_ok=True)
        DATA_CACHE.write_text(json.dumps(user, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        return user
    if DATA_CACHE.exists():
        print("  offline: using cached data/github.json")
        return json.loads(DATA_CACHE.read_text(encoding="utf-8"))
    print("  offline and no cache: activity card shows a placeholder")
    return None


# ── Main ─────────────────────────────────────────────────────────────────────
def slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="never call the GitHub API")
    ap.add_argument("--fixture", help="render with a saved GraphQL response instead of the API")
    args = ap.parse_args()

    p = yaml.safe_load((ROOT / "profile.yml").read_text(encoding="utf-8"))
    THEME.update(p.get("theme") or {})
    login = os.environ.get("PROFILE_LOGIN") or p["login"]
    p["login"] = login

    user = load_user(args, login)
    repos = {r["name"].lower(): r for r in (user or {}).get("repositories", {}).get("nodes", [])}

    write(ASSETS / "header.svg", build_header(p))
    write(ASSETS / "stack.svg", build_stack(p))
    activity = p.get("activity") or {}
    if activity.get("enabled"):
        write(ASSETS / "activity.svg", build_activity(compute_activity(user, activity) if user else None))

    projects = []
    for proj in p.get("projects", []):
        repo = repos.get(proj["repo"].lower())
        if user and not repo:
            print(f"  ! repo '{proj['repo']}' not found among public repos", file=sys.stderr)
        path = ASSETS / "projects" / f"{slug(proj['repo'])}.svg"
        write(path, build_project(proj, repo))
        url = (repo or {}).get("url") or f"https://github.com/{login}/{proj['repo']}"
        projects.append({**proj, "svg": path.relative_to(ROOT).as_posix(), "url": url})

    links = []
    for link in p.get("links", []):
        path = ASSETS / "links" / f"{slug(link['label'])}.svg"
        write(path, build_link(link["label"]))
        links.append({**link, "svg": path.relative_to(ROOT).as_posix()})

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), undefined=StrictUndefined,
                      keep_trailing_newline=True, trim_blocks=True, lstrip_blocks=True)
    readme = env.get_template("README.md.j2").render(
        p=p, links=links, projects=projects,
        stack_alt="; ".join(f"{r['layer']}: {', '.join(r['tools'])}" for r in p.get("stack", [])),
    )
    write(ROOT / "README.md", readme)
    print("done.")


if __name__ == "__main__":
    main()
