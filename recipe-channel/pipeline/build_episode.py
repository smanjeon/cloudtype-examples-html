#!/usr/bin/env python3
"""에피소드 대본(JSON) + 영상 → 일본어 더빙 + 한국어/영어 자막 쇼츠 생성.

사용 예:
  # 영상 없이 미리보기(단색 배경)
  python pipeline/build_episode.py episodes/ep01_tea_eggs.json

  # 직접 촬영했거나 사용 허락을 받은 영상으로 렌더링
  python pipeline/build_episode.py episodes/ep01_tea_eggs.json --video footage/ep01.mp4

출력 폴더(out/<id>/):
  final.mp4      : 9:16 1080x1920, 일본어 더빙 + 한/영 자막 번인
  ja.srt ko.srt en.srt : 유튜브 자막 트랙 업로드용
  narration.wav  : 더빙 음성만
  timeline.json  : 줄별 시작/끝 시간 (대본의 "at" 값을 조정할 때 참고)
  upload.txt     : 제목/설명/해시태그 (ja/ko/en) + 원작자 표기
"""
import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

W, H, FPS = 1080, 1920, 30


# ---------------------------------------------------------------- ffmpeg 헬퍼
def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit(f"명령 실패: {' '.join(map(str, cmd[:6]))} ...")
    return r.stdout


def duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "csv=p=0", str(path)])
    return float(out.strip())


def has_audio(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "a",
               "-show_entries", "stream=index", "-of", "csv=p=0", str(path)])
    return bool(out.strip())


# ---------------------------------------------------------------- TTS 엔진
def tts_edge(text, out, voice, speed):
    import edge_tts  # pip install edge-tts
    rate = f"{round((speed - 1) * 100):+d}%"

    async def go():
        await edge_tts.Communicate(text, voice, rate=rate).save(str(out))
    asyncio.run(go())
    return 1.0  # 속도는 엔진에서 처리


def tts_gtts(text, out, voice, speed):
    from gtts import gTTS  # pip install gTTS
    gTTS(text, lang="ja").save(str(out))
    return speed  # gTTS는 속도 조절이 없어서 ffmpeg atempo로 처리


def tts_voicevox(text, out, voice, speed, host="http://127.0.0.1:50021"):
    # VOICEVOX 엔진을 로컬에서 실행해 두어야 함. voice = 화자 ID (예: "3")
    q = urllib.parse.urlencode({"text": text, "speaker": voice})
    req = urllib.request.Request(f"{host}/audio_query?{q}", method="POST")
    query = json.load(urllib.request.urlopen(req))
    query["speedScale"] = speed
    req = urllib.request.Request(
        f"{host}/synthesis?speaker={voice}", data=json.dumps(query).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    Path(out).write_bytes(urllib.request.urlopen(req).read())
    return 1.0


ENGINES = {"edge": tts_edge, "gtts": tts_gtts, "voicevox": tts_voicevox}
DEFAULT_VOICE = {"edge": "ja-JP-NanamiNeural", "gtts": "ja", "voicevox": "3"}


def synth_line(text, engine, voice, speed, cache_dir):
    key = hashlib.sha1(f"{engine}|{voice}|{speed}|{text}".encode()).hexdigest()[:16]
    wav = cache_dir / f"{key}.wav"
    if wav.exists():
        return wav
    raw = cache_dir / f"{key}.raw"
    tempo = ENGINES[engine](text, raw, voice, speed)
    af = ["-af", f"atempo={tempo}"] if abs(tempo - 1.0) > 1e-3 else []
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), *af,
         "-ar", "48000", "-ac", "1", str(wav)])
    raw.unlink(missing_ok=True)
    return wav


# ---------------------------------------------------------------- 자막
def ts_srt(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def ts_ass(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_srt(path, timeline, lang):
    blocks = [f"{i}\n{ts_srt(s['start'])} --> {ts_srt(s['end'])}\n{s[lang]}\n"
              for i, s in enumerate(timeline, 1)]
    Path(path).write_text("\n".join(blocks), encoding="utf-8")


EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u2604\u2607-\u27BF\uFE0F\u200D]")  # ★☆는 유지


def ass_escape(s):
    # libass는 컬러 이모지를 못 그리므로 번인 자막에서는 제거
    s = EMOJI.sub("", s).strip()
    return s.replace("{", "(").replace("}", ")").replace("\n", "\\N")


def write_ass(path, timeline, burn, font, margin_v, title=None, total=None):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,70,70,{margin_v},1
Style: Title,{font},76,&H00FFFFFF,&H00FFFFFF,&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,3,18,0,8,60,60,170,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if title and total:
        ev.append(f"Dialogue: 1,{ts_ass(0)},{ts_ass(total)},Title,,0,0,0,,{ass_escape(title)}")
    for s in timeline:
        ko, en = ass_escape(s["ko"]), ass_escape(s["en"])
        en_tag = r"{\fs42\c&H0080E6FF&\bord4}"  # 영어: 작게, 연노랑
        if burn == "ko+en":
            text = f"{ko}\\N{en_tag}{en}"
        elif burn == "ko":
            text = ko
        else:
            text = f"{en_tag}{en}"
        ev.append(f"Dialogue: 0,{ts_ass(s['start'])},{ts_ass(s['end'])},Sub,,0,0,0,,{text}")
    Path(path).write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 업로드 정보
CREDIT = {
    "ja": "元動画: {creator}（{platform}）許諾を得て使用しています",
    "ko": "원본 영상: {creator} ({platform}) · 허락을 받아 사용했습니다",
    "en": "Original footage: {creator} ({platform}), used with permission",
}


def write_upload(path, ep):
    src = ep.get("source", {})
    out = []
    for lang in ("ja", "ko", "en"):
        out.append(f"===== {lang} =====")
        out.append(f"[TITLE]\n{ep['title'][lang]}")
        desc = ep.get("description", {}).get(lang, "")
        if src.get("type") == "licensed" and src.get("creator"):
            desc += "\n\n" + CREDIT[lang].format(**{"platform": "", **src})
        out.append(f"[DESCRIPTION]\n{desc}")
        out.append("")
    out.append("[HASHTAGS]\n" + " ".join(ep.get("hashtags", [])))
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 메인
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("script", help="에피소드 JSON")
    ap.add_argument("--video", help="원본 영상(직접 촬영/사용 허락 받은 영상). 없으면 미리보기 배경")
    ap.add_argument("--out", default="out", help="출력 상위 폴더 (기본 out/)")
    ap.add_argument("--tts", choices=ENGINES, default="edge")
    ap.add_argument("--voice", help="edge: ja-JP-NanamiNeural/ja-JP-KeitaNeural, voicevox: 화자 ID")
    ap.add_argument("--speed", type=float, default=1.1, help="말하기 속도 배율 (기본 1.1)")
    ap.add_argument("--gap", type=float, default=0.25, help="줄 사이 최소 간격(초)")
    ap.add_argument("--lead", type=float, default=0.3, help="첫 줄 시작 전 여백(초)")
    ap.add_argument("--burn", choices=["ko+en", "ko", "en", "none"], default="ko+en",
                    help="영상에 직접 넣을 자막 (기본: 한국어+영어 2줄)")
    ap.add_argument("--title-bar", choices=["none", "ja", "ko", "en"], default="none",
                    help="상단 제목 바 언어")
    ap.add_argument("--font", default="Noto Sans CJK KR", help="자막 폰트 (Windows: Malgun Gothic)")
    ap.add_argument("--sub-margin", type=int, default=520,
                    help="자막 하단 여백(px). 쇼츠 UI에 가리지 않게 400~600 권장")
    ap.add_argument("--orig-volume", type=float, default=0.25,
                    help="원본 영상 소리 볼륨 (요리 ASMR 유지용, 0이면 음소거)")
    a = ap.parse_args()

    ep = json.loads(Path(a.script).read_text(encoding="utf-8"))
    src = ep.get("source", {})
    if a.video and src.get("type") == "licensed" and not src.get("license_ref"):
        print("⚠ source.license_ref가 비어 있습니다. 사용 허락 기록(메시지 캡처/계약서)을 남겨 두세요.")

    out = Path(a.out) / ep["id"]
    cache = Path(a.out) / ".tts_cache"
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    voice = a.voice or DEFAULT_VOICE[a.tts]

    # 1) 줄별 TTS + 타이밍
    timeline, t = [], a.lead
    for i, line in enumerate(ep["lines"], 1):
        wav = synth_line(line["ja"], a.tts, voice, a.speed, cache)
        d = duration(wav)
        start = max(float(line.get("at") or 0), t)
        timeline.append({"n": i, "start": round(start, 3), "end": round(start + d, 3),
                         "wav": str(wav), "ja": line["ja"], "ko": line["ko"], "en": line["en"]})
        t = start + d + a.gap
        print(f"  [{i:02d}] {start:6.2f}s +{d:4.2f}s  {line['ja']}")
    narr_end = timeline[-1]["end"]

    # 2) 더빙 트랙 합치기
    narr = out / "narration.wav"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for s in timeline:
        cmd += ["-i", s["wav"]]
    fc = ";".join(f"[{i}]adelay={int(s['start'] * 1000)}:all=1[d{i}]" for i, s in enumerate(timeline))
    fc += ";" + "".join(f"[d{i}]" for i in range(len(timeline)))
    fc += f"amix=inputs={len(timeline)}:normalize=0:dropout_transition=0[o]"
    run(cmd + ["-filter_complex", fc, "-map", "[o]", "-ar", "48000", str(narr)])

    # 3) 자막 파일
    for lang in ("ja", "ko", "en"):
        write_srt(out / f"{lang}.srt", timeline, lang)
    vid_dur = duration(a.video) if a.video else 0.0
    total = round(max(vid_dur, narr_end + 0.8), 3)
    title = ep["title"].get(a.title_bar) if a.title_bar != "none" else None
    if not a.video and not title:  # 미리보기에는 일본어 제목 표시
        title = ep["title"]["ja"]
    (out / "subs.ass").unlink(missing_ok=True)
    if a.burn != "none" or title:
        burned = timeline if a.burn != "none" else []  # none이면 제목 바만
        write_ass(out / "subs.ass", burned, a.burn, a.font, a.sub_margin, title, total)
    json.dump({"total": total, "lines": [{k: v for k, v in s.items() if k != "wav"} for s in timeline]},
              open(out / "timeline.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    write_upload(out / "upload.txt", ep)

    # 4) 영상 합성
    burn_filter = ",ass=subs.ass" if (out / "subs.ass").exists() else ""
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    if a.video:
        cmd += ["-i", str(Path(a.video).resolve())]
        pad = max(0.0, total - vid_dur)
        vf = (f"[0:v]split[bg][fg];"
              f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20[bgb];"
              f"[fg]scale={W}:{H}:force_original_aspect_ratio=decrease[fgs];"
              f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},"
              f"tpad=stop_mode=clone:stop_duration={pad:.3f}{burn_filter}[v]")
        orig_audio = has_audio(a.video) and a.orig_volume > 0
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=0x2e2a26:s={W}x{H}:r={FPS}:d={total}"]
        vf = f"[0:v]setsar=1{burn_filter}[v]"
        orig_audio = False
    cmd += ["-i", str(narr.resolve())]
    if orig_audio:
        af = (f"[0:a]volume={a.orig_volume},apad[a0];[1:a]apad[a1];"
              f"[a0][a1]amix=inputs=2:normalize=0:duration=longest,"
              f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        af = "[1:a]apad,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]", "-t", f"{total}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "final.mp4"]
    # ass 필터 경로 이스케이프를 피하려고 출력 폴더에서 실행
    r = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit("렌더링 실패")
    print(f"✔ {out / 'final.mp4'}  ({total:.1f}s)")
    if total > 60:
        print("ℹ 60초를 넘습니다. 쇼츠는 최대 3분까지 가능하지만 60초 이내가 유리합니다.")


if __name__ == "__main__":
    main()
