#!/usr/bin/env python3
"""유튜브 크리에이티브 커먼즈(CC BY) 영상을 주재료별로 수집해 카탈로그를 만든다.

사용 예:
  # 1) 검색 + 분류 → series/doenjang/catalog.csv / catalog.json
  python pipeline/cc_finder.py series/doenjang/variants.json

  # 2) 라이선스 확인 (영상마다 'Creative Commons' 표시를 다시 확인, 본인 PC에서 실행 권장)
  python pipeline/cc_finder.py series/doenjang/variants.json --reuse --verify
  #    유튜브가 봇 확인을 요구하면: --cookies-from-browser chrome

  # 3) 확인된 CC 영상만 내려받기 (CC가 아니면 거부)
  python pipeline/cc_finder.py series/doenjang/variants.json --download tofu --max 3
  python pipeline/cc_finder.py series/doenjang/variants.json --download-ids gNiQZJRKXzA,OywCmElTShw
"""
import argparse
import csv
import json
import re
import subprocess
import sys
import urllib.parse
from datetime import date
from pathlib import Path

CC_FILTER = "EgIwAQ%3D%3D"  # 유튜브 검색 필터: 크리에이티브 커먼즈
# 재업로드·짜깁기 가능성이 높은 제목 (CC 표시가 있어도 원작자가 아닐 수 있음)
SUSPECT = ["먹방", "모음", "영화", "드라마", "예능", "레전드", "명장면", "리뷰", "asmr 먹", "mukbang",
           "抖音", "douyin", "tiktok", "틱톡", "reaction", "반응", "맛집", "후기", "탐방", "브이로그", "vlog"]
CREDIT_FMT = {
    "ja": "「{title}」 by {channel} {url} (CC BY 3.0)",
    "ko": "「{title}」 by {channel} {url} (CC BY 3.0)",
    "en": "\"{title}\" by {channel} {url} (CC BY 3.0)",
}


def ytdlp(args):
    return subprocess.run(["yt-dlp", *args], capture_output=True, text=True)


def search(query, limit, extra):
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote(query) + "&sp=" + CC_FILTER)
    r = ytdlp(["--flat-playlist", "--playlist-end", str(limit), "-J", *extra, url])
    if r.returncode != 0:
        print(f"  ! 검색 실패: {query}: {r.stderr.strip()[-150:]}")
        return []
    return json.loads(r.stdout).get("entries", [])


SEP = re.compile(r"[,，+/|·•#\[\]()（）【】!?！？~]")


def classify(title, variants):
    """'된장' 바로 앞의 단어 묶음으로 주재료 판단 (여러 요리를 나열한 제목에서 오분류 방지)."""
    heads = [SEP.split(title[:m.start()])[-1] for m in re.finditer("된장", title)]
    for v in variants:
        if any(k in h for h in heads for k in v["keywords"]):
            return v["key"]
    return variants[-1]["key"]


def flags_for(e):
    t = (e.get("title") or "").lower()
    f = [w for w in SUSPECT if w.lower() in t]
    d = e.get("duration") or 0
    if d > 900:
        f.append("15분 초과(브이로그/모음 가능성)")
    if d and d < 30:
        f.append("30초 미만")
    if len(re.findall(r"[,，+/·]", t)) >= 2:
        f.append("여러 요리 나열(브이로그 가능성)")
    return f


def build_catalog(cfg, limit, extra):
    seen = {}
    variants = cfg["variants"]
    for v in variants:
        for q in v["queries"]:
            print(f"검색: {q}")
            for e in search(q, limit, extra):
                title = e.get("title") or ""
                if not re.search(cfg["must_have_regex"], title):
                    continue
                if e["id"] in seen:
                    continue
                seen[e["id"]] = {
                    "variant": classify(title, variants),
                    "id": e["id"],
                    "url": f"https://youtu.be/{e['id']}",
                    "title": title,
                    "channel": e.get("channel") or e.get("uploader") or "",
                    "channel_url": e.get("channel_url") or "",
                    "duration": e.get("duration") or 0,
                    "views": e.get("view_count") or 0,
                    "flags": flags_for(e),
                    "license": "CC(검색 필터)",   # --verify 후 'CC 확인됨' / '❌ CC 아님'
                    "upload_date": "",
                    "found_on": date.today().isoformat(),
                    "picked": "",                  # 사람이 검토 후 O 표시
                }
    return list(seen.values())


def verify(items, extra):
    for it in items:
        r = ytdlp(["-j", "--skip-download", *extra, it["url"]])
        if r.returncode != 0:
            it["license"] = "확인 실패(봇 확인? --cookies-from-browser 사용)"
            continue
        m = json.loads(r.stdout)
        lic = m.get("license") or ""
        it["license"] = "CC 확인됨" if "Creative Commons" in lic else f"❌ CC 아님 ({lic or '표준 라이선스'})"
        it["upload_date"] = m.get("upload_date") or ""
        print(f"  {it['id']}  {it['license']}")


def save(items, out_dir, cfg):
    names = {v["key"]: v["ko"] for v in cfg["variants"]}
    order = {v["key"]: i for i, v in enumerate(cfg["variants"])}
    items.sort(key=lambda x: (order.get(x["variant"], 99), -x["views"]))
    for it in items:
        for lang, fmt in CREDIT_FMT.items():
            it[f"credit_{lang}"] = fmt.format(**it)
    (out_dir / "catalog.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    cols = ["picked", "id", "variant", "variant_name", "license", "flags", "views", "duration", "title",
            "channel", "url", "upload_date", "found_on", "credit_ja", "credit_ko", "credit_en"]
    with open(out_dir / "catalog.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for it in items:
            w.writerow({**it, "variant_name": names.get(it["variant"], ""), "flags": " / ".join(it["flags"])})
    print("\n변형별 후보 수 (의심 표시 제외 / 전체)")
    for v in cfg["variants"]:
        allv = [i for i in items if i["variant"] == v["key"]]
        ok = [i for i in allv if not i["flags"] and not i["license"].startswith("❌")]
        mark = "✅" if len(ok) >= 2 else "⚠ 부족"
        print(f"  {v['ko']:<16} {len(ok):>3} / {len(allv):<3} {mark}")
    print(f"\n저장: {out_dir / 'catalog.csv'}  (엑셀에서 열고 쓸 영상의 picked 칸에 O 표시)")


def merge_picked(items, csv_path):
    """엑셀에서 표시한 picked 값을 catalog에 반영."""
    if not csv_path.exists():
        return
    with open(csv_path, encoding="utf-8-sig") as f:
        picked = {r["id"]: r.get("picked", "") for r in csv.DictReader(f) if r.get("id")}
    for it in items:
        it["picked"] = picked.get(it["id"], it.get("picked", ""))


def download(items, ids, out_root, extra):
    for it in items:
        if it["id"] not in ids:
            continue
        r = ytdlp(["-j", "--skip-download", *extra, it["url"]])  # 받기 직전에 라이선스 재확인
        lic = json.loads(r.stdout).get("license", "") if r.returncode == 0 else ""
        if "Creative Commons" not in lic:
            print(f"  ✋ {it['id']} 건너뜀: CC 라이선스를 확인할 수 없음 ({lic or r.stderr.strip()[-80:]})")
            continue
        dest = out_root / it["variant"]
        dest.mkdir(parents=True, exist_ok=True)
        r = ytdlp(["-f", "bv*[height<=1080]+ba/b[height<=1080]", "--merge-output-format", "mp4",
                   "-o", str(dest / "%(id)s.%(ext)s"), "--write-info-json", *extra, it["url"]])
        print(f"  {'✔' if r.returncode == 0 else '✖'} {it['id']} → {dest}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variants", help="variants.json")
    ap.add_argument("--limit", type=int, default=40, help="검색어당 결과 수")
    ap.add_argument("--verify", action="store_true", help="영상별 라이선스 재확인")
    ap.add_argument("--reuse", action="store_true", help="다시 검색하지 않고 기존 catalog.json 사용")
    ap.add_argument("--download", help="이 변형(key)의 검토된 후보를 내려받기 (picked=O 우선)")
    ap.add_argument("--download-ids", help="쉼표로 구분한 영상 ID 내려받기")
    ap.add_argument("--max", type=int, default=3)
    ap.add_argument("--footage", default="footage", help="내려받을 폴더")
    ap.add_argument("--cookies-from-browser", help="예: chrome, firefox (봇 확인 우회용 본인 로그인 쿠키)")
    a = ap.parse_args()

    cfg_path = Path(a.variants)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    out_dir = cfg_path.parent
    extra = ["--cookies-from-browser", a.cookies_from_browser] if a.cookies_from_browser else []
    cat = out_dir / "catalog.json"

    if a.download or a.download_ids:
        items = json.loads(cat.read_text(encoding="utf-8"))
        merge_picked(items, out_dir / "catalog.csv")
        if a.download_ids:
            ids = set(a.download_ids.split(","))
        else:
            pool = [i for i in items if i["variant"] == a.download and not i["flags"]]
            pool.sort(key=lambda i: (i.get("picked", "").upper() != "O", -i["views"]))
            ids = {i["id"] for i in pool[:a.max]}
        download(items, ids, Path(a.footage), extra)
        return

    if a.reuse:
        items = json.loads(cat.read_text(encoding="utf-8"))
        merge_picked(items, out_dir / "catalog.csv")
    else:
        items = build_catalog(cfg, a.limit, extra)
    if a.verify:
        verify(items, extra)
    save(items, out_dir, cfg)


if __name__ == "__main__":
    sys.exit(main())
