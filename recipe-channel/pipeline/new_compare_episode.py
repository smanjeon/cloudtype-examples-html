#!/usr/bin/env python3
"""카탈로그에서 후보를 골라 비교 에피소드 초안(JSON)을 만든다.

사용 예:
  # 두부 편: catalog.csv에서 picked=O 표시한 영상 우선, 없으면 조회수 높은 순 3개
  python pipeline/new_compare_episode.py series/doenjang/variants.json tofu

  # 영상 직접 지정 (2~4개). own = 직접 촬영 영상 슬롯 추가
  python pipeline/new_compare_episode.py series/doenjang/variants.json chadol --ids 5xc2cg2Jvuc,JvjFdG8yomo --own

생성된 파일의 "TODO"(시작 시간, 레시피별 차이 설명, 비교표)를 영상을 보고 채운 뒤
build_compare.py로 렌더링합니다. TODO가 남아 있으면 렌더링이 거부됩니다.
"""
import argparse
import csv
import json
from pathlib import Path

LETTERS = "ABCD"


def T(ko_hint):
    """채워야 할 대사 자리."""
    return {"ja": f"TODO（日本語）: {ko_hint}", "ko": f"TODO: {ko_hint}", "en": f"TODO: {ko_hint}"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variants")
    ap.add_argument("variant", help="variants.json의 key (예: tofu, chadol, pork)")
    ap.add_argument("--ids", help="쉼표로 구분한 유튜브 ID (2~4개)")
    ap.add_argument("--n", type=int, default=3, help="자동 선택할 영상 수")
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
    panels = lambda: [{"src": k, "start": None, "speed": 1.5} for k in keys[:4]]  # noqa: E731
    head = lambda ko, en, ja: {"ko": ko, "en": en, "ja": ja}  # noqa: E731

    ep = {
        "id": f"dj_{a.variant}",
        "variant": a.variant,
        "playlist": " / ".join(s["playlist"][l] for l in ("ja", "ko", "en")),
        "title": {l: s["title"][l].format(**fill) for l in ("ja", "ko", "en")},
        "description": {l: s["description"][l].format(**fill) for l in ("ja", "ko", "en")},
        "hashtags": s["hashtags"],
        "sources": sources,
        "segments": [
            {"type": "split", "heading": head("완성 비교", "Finished dishes", "完成比較"), "panels": panels(),
             "lines": [{"ja": f"同じ{var['short']['ja']}のテンジャンチゲでも、作り方は人それぞれ。{n}つのレシピを比べてみました。",
                        "ko": f"같은 {var['short']['ko']} 된장찌개라도 만드는 법은 제각각. {n}가지 레시피를 비교해 봤어요.",
                        "en": f"Same {var['short']['en'].lower()} doenjang jjigae, different methods. We compared {n} recipes."}]},
            {"type": "split", "heading": head("1. 육수", "1. Broth", "1. だし"), "panels": panels(),
             "lines": [T("레시피별 육수 차이 (예: A는 멸치, B는 쌀뜨물)")]},
            {"type": "split", "heading": head("2. 된장 풀기", "2. Adding the paste", "2. 味噌を溶く"), "panels": panels(),
             "lines": [T("된장 양·넣는 시점·고추장 추가 여부 차이")]},
            {"type": "split", "heading": head(f"3. {var['short']['ko']} 넣기", f"3. Adding the {var['short']['en'].lower()}",
                                              f"3. {var['short']['ja']}を入れる"), "panels": panels(),
             "lines": [T("주재료를 넣는 순서·볶는지 여부·익히는 시간 차이")]},
            {"type": "single", "heading": head("이 레시피만의 포인트", "One clever trick", "ここがポイント"),
             "panels": [{"src": keys[0], "start": None, "speed": 1.0}],
             "lines": [T("한 레시피만의 독특한 비법 하나 (src를 해당 레시피로 바꾸세요)")]},
            {"type": "card", "heading": head("한눈에 비교", "At a glance", "比較まとめ"),
             "table": {"cols": [""] + keys,
                       "rows": [[{"ko": "육수", "en": "Broth"}] + ["TODO"] * n,
                                [{"ko": "된장", "en": "Paste"}] + ["TODO"] * n,
                                [{"ko": "시간", "en": "Time"}] + ["TODO"] * n,
                                [{"ko": "특징", "en": "Point"}] + ["TODO"] * n]},
             "lines": [T("비교 결과 한 줄 정리 + 어떤 상황에 어떤 레시피가 좋은지")]},
            {"type": "split", "heading": head("어떤 걸 만들어 볼까요?", "Which one will you make?", "どれを作る？"),
             "panels": panels(),
             "lines": [{"ja": "あなたならどれを作りますか？コメントで教えてください。",
                        "ko": "여러분은 어떤 레시피로 만들어 볼래요? 댓글로 알려 주세요.",
                        "en": "Which one would you make? Tell us in the comments."}]},
        ],
    }
    out = vpath.parent / "episodes" / f"dj_{a.variant}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise SystemExit(f"이미 있습니다: {out} (지우거나 이름을 바꾼 뒤 다시 실행)")
    out.write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✔ {out}")
    for k in keys:
        print(f"   {k}: {sources[k].get('channel')}  {sources[k].get('youtube_id', '(직접 촬영)')}")


if __name__ == "__main__":
    main()
