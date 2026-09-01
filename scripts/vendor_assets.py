import re, pathlib, urllib.request

ROOT = pathlib.Path(r"C:\Users\24701\Desktop\api-usage-dashboard\app\static\vendor")
FONTS = ROOT / "fonts"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
KEEP = {"latin", "latin-ext"}

def get(url, ua=UA):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()

# --- Chart.js ---
chart = get("https://cdn.jsdelivr.net/npm/chart.js@4.5.1/dist/chart.umd.min.js")
(ROOT / "chart.umd.min.js").write_bytes(chart)
print("chart.umd.min.js", len(chart), "bytes")

# --- Google Fonts ---
CSS_URL = ("https://fonts.googleapis.com/css2?"
           "family=Inter:wght@400;500;600;700"
           "&family=JetBrains+Mono:wght@500;600;700"
           "&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap")
css = get(CSS_URL).decode("utf-8")

# Google emits: /* subset */\n@font-face { ... }
blocks = re.findall(r"/\*\s*([\w-]+)\s*\*/\s*(@font-face\s*\{[^}]*\})", css)
print("total @font-face blocks:", len(blocks))

out, seen = [], {}
for subset, block in blocks:
    if subset not in KEEP:
        continue
    url = re.search(r"url\((https://fonts\.gstatic\.com/[^)]+)\)", block).group(1)
    if url not in seen:
        name = url.rsplit("/", 1)[-1]
        fam = re.search(r"font-family:\s*'([^']+)'", block).group(1).replace(" ", "")
        wgt = re.search(r"font-weight:\s*(\d+)", block).group(1)
        name = f"{fam}-{wgt}-{subset}-{name}"
        (FONTS / name).write_bytes(get(url, ua=UA))
        seen[url] = name
    out.append(block.replace(url, f"./fonts/{seen[url]}"))

(ROOT / "fonts.css").write_text(
    "/* Vendored from Google Fonts (latin + latin-ext subsets).\n"
    "   Regenerate with scripts/vendor_assets.py. CJK falls back to system fonts. */\n\n"
    + "\n\n".join(out) + "\n", encoding="utf-8")
print("kept faces:", len(out), "| woff2 files:", len(seen))
