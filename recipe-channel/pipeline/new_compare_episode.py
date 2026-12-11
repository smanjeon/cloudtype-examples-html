#!/usr/bin/env python3
"""카탈로그에서 후보를 골라 비교 에피소드 초안(JSON)을 만든다.

사용 예:
  # 두부 편: catalog.csv에서 picked=O 표시한 영상 우선, 없으면 조회수 높은 순 3개
  python pipeline/new_compare_episode.py series/doenjang/variants.json tofu

  # 영상 직접 지정 (2~4개). own = 직접 촬영 영상 슬롯 추가
  python pipeline/new_compare_episode.py series/doenjang/variants.json chadol --ids 5xc2cg2Jvuc,JvjFdG8yomo --own

  # 레시피 5개를 2개씩 순서대로 비교 (A|B → C|D → E|A)
  python pipeline/new_compare_episode.py series/doenjang/variants.json tofu --n 5

화면 구성 규칙:
  - 한 화면에는 --per-screen개(기본 2개: 상하 또는 좌우)만 보여 주고, 레시피가 더 많으면
    다음 짝으로 넘어가며 순서대로 보여 줍니다. 홀수면 마지막 레시피는 A와 짝을 이룹니다.
  - 각 화면에서 레시피별 설명 대사(focus=해당 레시피 → 나머지는 흑백) 뒤에
    두 레시피를 함께 컬러로 보는 비교 대사(focus=all)가 반드시 들어갑니다.

생성된 파일의 "TODO"(시작 시간, 레시피별 차이 설명, 비교표)를 영상을 보고 채운 뒤
build_compare.py로 렌더링합니다. TODO가 남아 있으면 렌더링이 거부됩니다.
"""
import argparse
import csv
import json
from pathlib import Path

LETTERS = "ABCDEF"


def T(ko_hint):
    """채워야 할 대사 자리."""
    return {"ja": f"TODO（日本語）: {ko_hint}", "ko": f"TODO: {ko_hint}", "en": f"TODO: {ko_hint}"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variants")
    ap.add_argument("variant", help="variants.json의 key (예: tofu, chadol, pork)")
    ap.add_argument("--ids", help="쉼표로 구분한 유튜브 ID (2~4개)")
    ap.add_argument("--n", type=int, default=3, help="자동 선택할 영상 수 (최대 6)")
    ap.add_argument("--per-screen", type=int, choices=[2, 3], default=2, help="한 화면에 보여 줄 레시피 수")
    ap.add_argument("--own", action="store_true", help="직접 촬영 영상 슬롯 추가 (독창성 강화)")
    ap.add_argument("--footage", default="footage")
    a = ap.parse_args()

    vpath = Path(a.variants)
    cfg = json.loads(vpath.read_text(encoding="utf-8"))
    var = next(v for v in cfg["variants"] if v["key"] == a.variant)
    items = json.loads((vpath.parent / "catalog.json").read_text(encoding="utf-8"))
    csv_path = vpath.parent / "catalog.csv"
    picked = {}
    if csv_path.exists():
        with open(csv_path, encoding="utf-8-sig") as f:
            picked = {r["id"]: r.get("picked", "") for r in csv.DictReader(f) if r.get("id")}

    if a.ids:
        ids = a.ids.split(",")
        chosen = [next(i for i in items if i["id"] == x) for x in ids]
    else:
        pool = [i for i in items if i["variant"] == a.variant and not i["flags"]
                and not i["license"].startswith("❌")]
        pool.sort(key=lambda i: (picked.get(i["id"], "").upper() != "O", -i["views"]))
        # 같은 채널이 겹치지 않게 먼저 고르고, 모자라면 나머지로 채움
        chosen, seen = [], set()
        for i in pool:
            if i["channel"] not in seen and len(chosen) < a.n:
                chosen.append(i)
                seen.add(i["channel"])
        chosen += [i for i in pool if i not in chosen][:a.n - len(chosen)]
    if len(chosen) + (1 if a.own else 0) < 2:
        raise SystemExit(f"'{var['ko']}' 후보가 부족합니다 ({len(chosen)}개). --own으로 직접 촬영 영상을 더하거나 "
                         "허락받은 영상을 sources에 직접 추가하세요.")

    sources = {}
    for k, it in zip(LETTERS, chosen):
        sources[k] = {"youtube_id": it["id"], "title": it["title"], "channel": it["channel"],
                      "license": "CC BY 3.0", "license_checked": it["license"],
                      "file": f"{a.footage}/{a.variant}/{it['id']}.mp4"}
    if a.own:
        k = LETTERS[len(sources)]
        sources[k] = {"channel": "TODO: 채널명(라벨에 표시)", "license": "own",
                      "file": f"{a.footage}/{a.variant}/own.mp4"}
    keys = list(sources)
    n = len(keys)
    fill = {"n": n, **{f"short_{l}": var["short"][l] for l in ("ja", "ko", "en")}}
    s = cfg["series"]
    head = lambda ko, en, ja: {"ko": ko, "en": en, "ja": ja}  # noqa: E731

    # 한 화면 per-screen개씩 순서대로 (홀수로 1개가 남으면 A와 짝)
    pages = [keys[i:i + a.per_screen] for i in range(0, n, a.per_screen)]
    if len(pages) > 1 and len(pages[-1]) == 1:
        pages[-1] = pages[-1] + [keys[0]]

    def paged(h, make_lines, empty_dur=2.5):
        segs = []
        for pi, page in enumerate(pages):
            hh = dict(h)
            if len(pages) > 1:
                hh = {l: f"{v} ({pi + 1}/{len(pages)})" for l, v in h.items()}
            lines = make_lines(pi, page)
            seg = {"type": "split", "heading": hh,
                   "panels": [{"src": k, "start": None, "speed": 1.5} for k in page], "lines": lines}
            if not lines:
                seg["dur"] = empty_dur
            segs.append(seg)
        return segs

    def step_lines(topic):
        done = set()

        def make(pi, page):
            ls = []
            for k in page:  # 레시피별 설명: 해당 레시피만 컬러
                if k not in done:
                    ls.append({"focus": k, **T(f"{k} 레시피의 {topic}")})
                    done.add(k)
            ls.append({"focus": "all", **T(f"{'·'.join(page)} 나란히 비교 ({topic}의 차이 한 줄)")})
            return ls
        return make

    intro = {"focus": "all",
             "ja": f"同じ{var['short']['ja']}のテンジャンチゲでも、作り方は人それぞれ。{n}つのレシピを比べてみました。",
             "ko": f"같은 {var['short']['ko']} 된장찌개라도 만드는 법은 제각각. {n}가지 레시피를 비교해 봤어요.",
             "en": f"Same {var['short']['en'].lower()} doenjang jjigae, different methods. We compared {n} recipes."}
    outro = {"focus": "all",
             "ja": "あなたならどれを作りますか？コメントで教えてください。",
             "ko": "여러분은 어떤 레시피로 만들어 볼래요? 댓글로 알려 주세요.",
             "en": "Which one would you make? Tell us in the comments."}

    segments = []
    segments += paged(head("완성 비교", "Finished dishes", "完成比較"), lambda pi, pg: [intro] if pi == 0 else [])
    segments += paged(head("1. 육수", "1. Broth", "1. だし"), step_lines("육수"))
    segments += paged(head("2. 된장 풀기", "2. Adding the paste", "2. 味噌を溶く"), step_lines("된장 양·넣는 시점"))
    segments += paged(head(f"3. {var['short']['ko']} 넣기", f"3. Adding the {var['short']['en'].lower()}",
                           f"3. {var['short']['ja']}を入れる"), step_lines(f"{var['short']['ko']} 넣는 순서·익히는 시간"))
    segments.append({"type": "single", "heading": head("이 레시피만의 포인트", "One clever trick", "ここがポイント"),
                     "panels": [{"src": keys[0], "start": None, "speed": 1.0}],
                     "lines": [T("한 레시피만의 독특한 비법 하나 (src를 해당 레시피로 바꾸세요)")]})
    cards = [keys[i:i + 3] for i in range(0, n, 3)]  # 비교표는 한 장에 3개까지
    for ci, ck in enumerate(cards):
        suffix = f" ({ci + 1}/{len(cards)})" if len(cards) > 1 else ""
        segments.append({"type": "card", "heading": head("한눈에 비교" + suffix, "At a glance" + suffix, "比較まとめ" + suffix),
                         "table": {"cols": [""] + ck,
                                   "rows": [[{"ko": "육수", "en": "Broth"}] + ["TODO"] * len(ck),
                                            [{"ko": "된장", "en": "Paste"}] + ["TODO"] * len(ck),
                                            [{"ko": "시간", "en": "Time"}] + ["TODO"] * len(ck),
                                            [{"ko": "특징", "en": "Point"}] + ["TODO"] * len(ck)]},
                         "lines": [T("이 표에서 짚을 차이 + 어떤 상황에 어떤 레시피가 좋은지")]})
    segments += paged(head("어떤 걸 만들어 볼까요?", "Which one will you make?", "どれを作る？"),
                      lambda pi, pg: [outro] if pi == 0 else [])

    ep = {
        "id": f"dj_{a.variant}",
        "variant": a.variant,
        "playlist": " / ".join(s["playlist"][l] for l in ("ja", "ko", "en")),
        "title": {l: s["title"][l].format(**fill) for l in ("ja", "ko", "en")},
        "description": {l: s["description"][l].format(**fill) for l in ("ja", "ko", "en")},
        "hashtags": s["hashtags"],
        "sources": sources,
        "segments": segments,
    }
    out = vpath.parent / "episodes" / f"dj_{a.variant}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise SystemExit(f"이미 있습니다: {out} (지우거나 이름을 바꾼 뒤 다시 실행)")
    out.write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✔ {out}  (화면 순서: {' → '.join('|'.join(p) for p in pages)})")
    for k in keys:
        print(f"   {k}: {sources[k].get('channel')}  {sources[k].get('youtube_id', '(직접 촬영)')}")


if __name__ == "__main__":
    main()
