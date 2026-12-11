#!/usr/bin/env python3
"""여러 레시피 영상을 분할 화면으로 비교하는 쇼츠 생성 (일본어 더빙 + 한/영 자막).

사용 예:
  python pipeline/build_compare.py series/doenjang/episodes/dj01_tofu.json --tts voicevox --voice 3
  python pipeline/build_compare.py ep.json --bgm music/bgm.mp3     # 배경음악(직접 확보한 음원)
  python pipeline/build_compare.py ep.json --allow-missing         # 영상 파일 없이 레이아웃 미리보기

에피소드 JSON 구조는 series/doenjang/episodes/_TEMPLATE.json 참고.
segments[].type:
  split  : panels 2~4개를 분할 화면으로 동시에 재생 (같은 단계 비교)
  single : panel 1개 (특정 레시피만의 특징 설명)
  card   : 비교표 화면 (table.cols / table.rows)
lines[].focus (분할 화면 집중 표시):
  "A" 또는 ["A","B"] : 그 대사 동안 지정한 패널만 컬러 + 노란 테두리, 나머지 패널은 흑백
  생략 또는 "all"   : 모든 패널 컬러 (함께 비교하는 장면)
  한 편에 최소 1번은 2개 이상을 컬러로 함께 보여 주는 장면(2초 이상)이 있어야 렌더링됩니다.
원본 영상의 소리는 넣지 않습니다(원본 속 배경음악 권리 문제). 필요하면 --bgm으로 직접 확보한 음악을 넣으세요.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_episode import (DEFAULT_VOICE, ENGINES, FPS, H, W, ass_escape, duration,  # noqa: E402
                           run, synth_line, ts_ass, write_srt)

REGION = (250, 1400)  # 분할 화면 영역 (위쪽 제목 바와 아래쪽 자막 사이)
GAP = 14
PANEL_COLORS = ["0x7a4b2a", "0x2a5a7a", "0x4a7a2a", "0x6a2a7a", "0x7a2a3a", "0x2a7a6a"]
LICENSE_TEXT = {
    "cc": {"ja": "出典（CC BY 3.0）", "ko": "출처 (CC BY 3.0)", "en": "Sources (CC BY 3.0)"},
    "changes": {
        "ja": "各動画の一部を切り抜き、速度調整・画面分割し、日本語ナレーションと字幕を追加しています。\nhttps://creativecommons.org/licenses/by/3.0/",
        "ko": "각 영상의 일부를 잘라 속도 조절·화면 분할하고, 일본어 내레이션과 자막을 추가했습니다.\nhttps://creativecommons.org/licenses/by/3.0/deed.ko",
        "en": "Clips were trimmed, sped up and arranged in split screen, with Japanese narration and subtitles added.\nhttps://creativecommons.org/licenses/by/3.0/",
    },
    "permission": {"ja": "許諾を得て使用", "ko": "허락을 받아 사용", "en": "used with permission"},
    "own": {"ja": "自作映像", "ko": "직접 촬영", "en": "our own footage"},
}


def even(x):
    return int(x) // 2 * 2


def pick(v, lang):
    """문자열 또는 {ja,ko,en} → 표시 텍스트. lang='ko+en'이면 두 줄."""
    if isinstance(v, str):
        return ass_escape(v)
    if lang == "ko+en":
        ko, en = ass_escape(v.get("ko", "")), ass_escape(v.get("en", ""))
        return f"{ko}\\N{{\\fs32\\c&H0080E6FF&}}{en}" if en else ko
    return ass_escape(v.get(lang, ""))


def is_landscape(path):
    if not path or not Path(path).exists():
        return True
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height", "-of", "csv=p=0", str(path)]).strip().split(",")
    return int(out[0]) >= int(out[1])


def cells_for(n, layout):
    y0, y1 = REGION
    rh = y1 - y0
    if layout == "grid":
        cw, ch = even((W - GAP) / 2), even((rh - GAP) / 2)
        return [(c * (cw + GAP), y0 + r * (ch + GAP), cw, ch) for r in range(2) for c in range(2)][:n]
    if layout == "cols":
        cw = even((W - (n - 1) * GAP) / n)
        return [(i * (cw + GAP), y0, cw, even(rh)) for i in range(n)]
    ch = even((rh - (n - 1) * GAP) / n)  # rows
    return [(0, y0 + i * (ch + GAP), W, ch) for i in range(n)]


def todo_check(ep):
    bad = []
    for i, seg in enumerate(ep["segments"]):
        for ln in seg.get("lines", []):
            if any("TODO" in str(ln.get(k, "")) for k in ("ja", "ko", "en")):
                bad.append(f"segments[{i}] 대사")
        if "TODO" in json.dumps(seg.get("table", {}), ensure_ascii=False):
            bad.append(f"segments[{i}] 비교표")
        for p in seg.get("panels", []):
            if p.get("start") is None:
                bad.append(f"segments[{i}] {p.get('src')} 시작 시간")
    for k, s in ep["sources"].items():
        if "TODO" in json.dumps(s, ensure_ascii=False):
            bad.append(f"sources.{k}")
    return bad


def focus_of(ln):
    """대사의 focus → 컬러로 둘 패널 키 집합. None이면 전체 컬러."""
    f = ln.get("focus")
    if f in (None, "", "all"):
        return None
    return {f} if isinstance(f, str) else set(f)


def focus_intervals(items, dur):
    """대사별 집중 구간: 각 대사 시작부터 다음 대사 시작까지 (첫 대사는 0초부터, 마지막은 구간 끝까지)."""
    out = []
    for k, (r0, _d, _w, ln) in enumerate(items):
        s0 = 0.0 if k == 0 else r0
        s1 = items[k + 1][0] if k + 1 < len(items) else dur
        out.append((s0, s1, focus_of(ln)))
    return out or [(0.0, dur, None)]


def check_focus(seg_plan):
    """패널 키 검증 + '2개 이상 함께 컬러' 장면이 2초 이상 있는지 확인."""
    ok_scene = False
    for i, (seg, _t, _dur, iv) in enumerate(seg_plan):
        keys = {p["src"] for p in seg.get("panels", [])}
        for s0, s1, f in iv:
            if f and not f <= keys:
                raise SystemExit(f"segments[{i}]: focus {sorted(f - keys)}가 이 구간의 패널에 없습니다 (패널: {sorted(keys)})")
            colored = keys if f is None else f & keys
            if seg["type"] == "split" and len(keys) >= 2 and len(colored) >= 2 and s1 - s0 >= 2.0:
                ok_scene = True
    if not ok_scene:
        raise SystemExit("두 레시피 이상을 함께 컬러로 비교하는 장면이 없습니다.\n"
                         "  split 구간에 focus를 생략(또는 \"all\")한 대사를 넣어 2초 이상 함께 보여 주세요.")


def render_segment(seg, idx, dur, ep, a, work, intervals):
    out = work / f"seg_{idx:02d}.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
           "-i", f"color=c=0x1c1a18:s={W}x{H}:r={FPS}:d={dur:.3f}"]
    panels = seg.get("panels", []) if seg["type"] in ("split", "single") else []
    layout = seg.get("layout", "auto")
    if layout == "auto":
        first = ep["sources"][panels[0]["src"]].get("file") if panels else None
        layout = "grid" if len(panels) == 4 else ("rows" if is_landscape(first) else "cols")
    cells = cells_for(len(panels), layout) if panels else []
    fc, last = [], "0:v"
    for j, (p, (x, y, cw, ch)) in enumerate(zip(panels, cells), start=1):
        src = ep["sources"][p["src"]]
        speed = float(p.get("speed", 1.0))
        f = src.get("file")
        if f and Path(f).exists():
            cmd += ["-ss", f"{float(p['start']):.3f}", "-t", f"{dur * speed + 1:.3f}", "-i", str(Path(f).resolve())]
        elif a.allow_missing:
            color = PANEL_COLORS[(j - 1) % len(PANEL_COLORS)]
            cmd += ["-f", "lavfi", "-i", f"color=c={color}:s=1280x720:r={FPS}:d={dur * speed + 1:.3f}"]
        else:
            raise SystemExit(f"영상 파일이 없습니다: sources.{p['src']}.file = {f}")
        fc.append(f"[{j}:v]setpts=(PTS-STARTPTS)/{speed},fps={FPS},split[b{j}][f{j}];"
                  f"[b{j}]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},"
                  f"boxblur=15,eq=brightness=-0.12[bb{j}];"
                  f"[f{j}]scale={cw}:{ch}:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2[ff{j}];"
                  f"[bb{j}][ff{j}]overlay=(W-w)/2:(H-h)/2,setsar=1,"
                  f"tpad=stop_mode=clone:stop_duration={dur:.3f}[c{j}]")
        gray = [(s0, s1) for s0, s1, f in intervals if f is not None and p["src"] not in f] if len(panels) > 1 else []
        if gray:  # 내레이션 대상이 아닌 동안 흑백으로 덮기
            expr = "+".join(f"gte(t,{s0:.3f})*lt(t,{s1:.3f})" for s0, s1 in gray)
            fc.append(f"[c{j}]split[cc{j}][cg{j}];[cg{j}]hue=s=0,eq=brightness=-0.06[g{j}];"
                      f"[{last}][cc{j}]overlay={x}:{y}:eof_action=repeat[oc{j}];"
                      f"[oc{j}][g{j}]overlay={x}:{y}:eof_action=repeat:enable='{expr}'[o{j}]")
        else:
            fc.append(f"[{last}][c{j}]overlay={x}:{y}:eof_action=repeat[o{j}]")
        last = f"o{j}"
    fc.append(f"[{last}]setsar=1,format=yuv420p[v]")
    cmd += ["-filter_complex", ";".join(fc), "-map", "[v]", "-t", f"{dur:.3f}", "-r", str(FPS),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-an", str(out)]
    run(cmd)
    return out, cells, panels


def ass_header(font):
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},60,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,60,60,330,1
Style: Head,{font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,8,40,40,90,1
Style: Label,{font},34,&H00FFFFFF,&H00FFFFFF,&HB0000000,&HB0000000,-1,0,0,0,100,100,0,0,3,8,0,7,0,0,0,1
Style: Cell,{font},40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: Box,{font},10,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def box(t0, t1, x, y, w, h, color, alpha="00", layer=0):
    return (f"Dialogue: {layer},{ts_ass(t0)},{ts_ass(t1)},Box,,0,0,0,,"
            f"{{\\an7\\pos({x},{y})\\p1\\c&H{color}&\\1a&H{alpha}&}}m 0 0 l {w} 0 {w} {h} 0 {h}{{\\p0}}")


def card_events(seg, t0, t1, lang):
    tb = seg["table"]
    cols, rows = tb["cols"], tb["rows"]
    x0, y = 40, 300
    first_w = 250
    cw = (W - 2 * x0 - first_w) // max(1, len(cols) - 1)
    hh, rh = 110, 150
    ev = [box(t0, t1, x0, y, W - 2 * x0, hh, "3A7BD5", "00")]
    xs = [x0 + first_w // 2] + [x0 + first_w + cw * i + cw // 2 for i in range(len(cols) - 1)]
    for c, x in zip(cols, xs):
        ev.append(f"Dialogue: 2,{ts_ass(t0)},{ts_ass(t1)},Cell,,0,0,0,,{{\\pos({x},{y + hh // 2})\\b1\\fs44}}{pick(c, lang)}")
    y += hh
    for r, row in enumerate(rows):
        ev.append(box(t0, t1, x0, y, W - 2 * x0, rh, "2E2A26" if r % 2 else "3B3631", "00"))
        for k, (c, x) in enumerate(zip(row, xs)):
            style = "\\b1\\c&H80E6FF&" if k == 0 else ""
            ev.append(f"Dialogue: 2,{ts_ass(t0)},{ts_ass(t1)},Cell,,0,0,0,,{{\\pos({x},{y + rh // 2}){style}}}{pick(c, lang)}")
        y += rh
    return ev


def write_upload(path, ep):
    srcs = ep["sources"]
    out = []
    for lang in ("ja", "ko", "en"):
        desc = ep.get("description", {}).get(lang, "")
        cc = [s for s in srcs.values() if s.get("license", "").startswith("CC")]
        lines = []
        for k, s in srcs.items():
            lic = s.get("license", "")
            url = f"https://youtu.be/{s['youtube_id']}" if s.get("youtube_id") else s.get("url", "")
            if lic.startswith("CC"):
                lines.append(f"{k}: 「{s.get('title', '')}」 by {s.get('channel', '')} {url}")
            elif lic == "permission":
                lines.append(f"{k}: {s.get('channel', '')} {url} ({LICENSE_TEXT['permission'][lang]})")
            elif lic == "own":
                lines.append(f"{k}: {LICENSE_TEXT['own'][lang]}")
        credit = (LICENSE_TEXT["cc"][lang] if cc else "") + "\n" + "\n".join(lines)
        if cc:
            credit += "\n" + LICENSE_TEXT["changes"][lang]
        out += [f"===== {lang} =====", f"[TITLE]\n{ep['title'][lang]}", f"[DESCRIPTION]\n{desc}\n\n{credit.strip()}", ""]
    out.append("[HASHTAGS]\n" + " ".join(ep.get("hashtags", [])))
    if ep.get("playlist"):
        out.append(f"\n[PLAYLIST]\n{ep['playlist']}")
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("episode")
    ap.add_argument("--out", default="out")
    ap.add_argument("--tts", choices=ENGINES, default="edge")
    ap.add_argument("--voice")
    ap.add_argument("--speed", type=float, default=1.1)
    ap.add_argument("--text-lang", choices=["ko+en", "ko", "en", "ja"], default="ko+en",
                    help="화면 제목·라벨·비교표 언어 (기본: 한국어+영어)")
    ap.add_argument("--font", default="Noto Sans CJK KR")
    ap.add_argument("--bgm", help="배경음악 파일 (직접 확보한 음원)")
    ap.add_argument("--bgm-volume", type=float, default=0.12)
    ap.add_argument("--allow-missing", action="store_true", help="영상 파일이 없으면 색 패널로 대체(레이아웃 확인용)")
    a = ap.parse_args()

    ep = json.loads(Path(a.episode).read_text(encoding="utf-8"))
    bad = todo_check(ep)
    if bad:
        raise SystemExit("대본에 아직 채우지 않은 곳이 있습니다:\n  - " + "\n  - ".join(bad))
    ep_dir = Path(a.episode).resolve().parent
    for k, s in ep["sources"].items():
        f = s.get("file")
        if f and not Path(f).exists() and (ep_dir / f).exists():  # 대본 파일 기준 상대 경로도 허용
            s["file"] = str(ep_dir / f)
        lic = s.get("license", "")
        if not (lic.startswith("CC") or lic in ("permission", "own")):
            raise SystemExit(f"sources.{k}.license는 'CC BY 3.0' / 'permission' / 'own' 중 하나여야 합니다.")
        if lic == "permission" and not s.get("license_ref"):
            print(f"⚠ sources.{k}: 허락 증빙(license_ref)이 비어 있습니다.")

    out = Path(a.out) / ep["id"]
    work = out / "work"
    cache = Path(a.out) / ".tts_cache"
    for d in (work, cache):
        d.mkdir(parents=True, exist_ok=True)
    voice = a.voice or DEFAULT_VOICE[a.tts]

    # 1) 구간별 더빙 길이 → 구간 길이
    timeline, seg_plan, t = [], [], 0.0
    for i, seg in enumerate(ep["segments"]):
        rel, items = 0.35, []
        for ln in seg.get("lines", []):
            wav = synth_line(ln["ja"], a.tts, voice, a.speed, cache)
            d = duration(wav)
            items.append((rel, d, wav, ln))
            rel += d + 0.25
        dur = max(float(seg.get("dur") or 0), rel + 0.35, 2.0)
        for r0, d, wav, ln in items:
            timeline.append({"seg": i, "start": round(t + r0, 3), "end": round(t + r0 + d, 3), "wav": str(wav),
                             "ja": ln["ja"], "ko": ln["ko"], "en": ln["en"], "focus": ln.get("focus") or "all"})
        seg_plan.append((seg, t, dur, focus_intervals(items, dur)))
        print(f"  구간 {i:02d} {seg['type']:<6} {t:6.2f}s ~ {t + dur:6.2f}s")
        t += dur
    total = round(t, 3)
    check_focus(seg_plan)

    # 2) 구간 영상 → 이어 붙이기
    ev, listing = [], []
    for i, (seg, t0, dur, intervals) in enumerate(seg_plan):
        path, cells, panels = render_segment(seg, i, dur, ep, a, work, intervals)
        listing.append(f"file '{path.resolve()}'")
        t1 = t0 + dur
        if seg.get("heading"):
            ev.append(f"Dialogue: 3,{ts_ass(t0)},{ts_ass(t1)},Head,,0,0,0,,{pick(seg['heading'], a.text_lang)}")
        for p, (x, y, cw, ch) in zip(panels, cells):
            s = ep["sources"][p["src"]]
            name = s.get("label") or f"{p['src']} · {s.get('channel', '')}"
            tag = "" if s.get("license") == "own" else "  CC BY" if s.get("license", "").startswith("CC") else ""
            ev.append(f"Dialogue: 4,{ts_ass(t0)},{ts_ass(t1)},Label,,0,0,0,,{{\\pos({x + 14},{y + 12})}}{ass_escape(name)}{tag}")
            if len(panels) > 1:  # 내레이션 대상 패널에 노란 테두리
                for s0, s1, f in intervals:
                    if f is not None and p["src"] in f:
                        ev.append(f"Dialogue: 3,{ts_ass(t0 + s0)},{ts_ass(t0 + s1)},Box,,0,0,0,,"
                                  f"{{\\an7\\pos({x + 5},{y + 5})\\p1\\1a&HFF&\\3c&H00D7FF&\\bord5}}"
                                  f"m 0 0 l {cw - 10} 0 {cw - 10} {ch - 10} 0 {ch - 10}{{\\p0}}")
        if seg["type"] == "card":
            ev += card_events(seg, t0, t1, a.text_lang)
    (work / "list.txt").write_text("\n".join(listing) + "\n", encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
         "-c", "copy", str(work / "video.mp4")])

    # 3) 자막 (한+영 번인) + SRT
    for s in timeline:
        en = r"{\fs40\c&H0080E6FF&\bord4}" + ass_escape(s["en"])
        ev.append(f"Dialogue: 5,{ts_ass(s['start'])},{ts_ass(s['end'])},Sub,,0,0,0,,{ass_escape(s['ko'])}\\N{en}")
    (out / "subs.ass").write_text(ass_header(a.font) + "\n".join(ev) + "\n", encoding="utf-8")
    for lang in ("ja", "ko", "en"):
        write_srt(out / f"{lang}.srt", timeline, lang)

    # 4) 더빙 트랙
    narr = work / "narration.wav"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for s in timeline:
        cmd += ["-i", s["wav"]]
    fc = ";".join(f"[{i}]adelay={int(s['start'] * 1000)}:all=1[d{i}]" for i, s in enumerate(timeline))
    fc += ";" + "".join(f"[d{i}]" for i in range(len(timeline)))
    fc += f"amix=inputs={len(timeline)}:normalize=0:dropout_transition=0[o]"
    run(cmd + ["-filter_complex", fc, "-map", "[o]", "-ar", "48000", str(narr)])

    # 5) 최종 합성
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", "work/video.mp4", "-i", "work/narration.wav"]
    if a.bgm:
        cmd += ["-stream_loop", "-1", "-i", str(Path(a.bgm).resolve())]
        af = (f"[1:a]apad[n];[2:a]volume={a.bgm_volume}[m];[n][m]amix=inputs=2:normalize=0:duration=first,"
              f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        af = "[1:a]apad,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    cmd += ["-filter_complex", f"[0:v]ass=subs.ass[v];{af}", "-map", "[v]", "-map", "[a]",
            "-t", f"{total}", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "final.mp4"]
    r = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit("렌더링 실패")
    json.dump({"total": total, "lines": [{k: v for k, v in s.items() if k != "wav"} for s in timeline]},
              open(out / "timeline.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    write_upload(out / "upload.txt", ep)
    print(f"✔ {out / 'final.mp4'}  ({total:.1f}s)")
    if total > 180:
        print("ℹ 3분을 넘어 쇼츠로 올라가지 않습니다. 일반 영상으로 올리거나 구간을 줄이세요.")


if __name__ == "__main__":
    main()
