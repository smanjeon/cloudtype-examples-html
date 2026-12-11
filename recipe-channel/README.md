# 일본어 더빙 레시피 쇼츠 채널 준비 패키지

참고 채널 [@capuchino7899](https://youtube.com/@capuchino7899)를 분석하고, **일본어 더빙 + 한국어/영어 자막** 레시피 쇼츠 채널을 바로 운영할 수 있도록 준비한 자료와 도구입니다.

## 구성

| 경로 | 내용 |
|---|---|
| `docs/01_channel_analysis.md` | 참고 채널 분석: 지표, 성장 흐름, 제작 방식, 주제별 성과, 위험 요소 |
| `docs/02_channel_plan.md` | 새 채널 기획: 이름 후보, 3개 언어 채널 설명, 포맷, TTS 선택, 소스 확보, 운영, 30일 로드맵 |
| `docs/03_licensing_kit.md` | 원작자 찾는 법, 중국어 검색어, 사용 허락 요청 메시지(중국어), 확인 목록 |
| `episodes/*.json` | 에피소드 대본 10편 (일본어 더빙 + 한/영 자막 + 3개 언어 제목·설명·해시태그) |
| `pipeline/build_episode.py` | 대본과 영상으로 더빙, 자막, 최종 쇼츠를 만드는 스크립트 |
| `docs/04_doenjang_series.md` | **된장찌개 비교 시리즈** 운영 가이드: 구조, CC 영상 확보 현황, 제작 순서, 체크리스트 |
| `series/doenjang/variants.json` | 주재료 14종(검색어·분류 키워드·일/한/영 이름) + 재생목록·제목 템플릿 |
| `series/doenjang/catalog.csv` | CC 라이선스 된장찌개 영상 후보 (주재료별 분류, 의심 표시, 출처 표기 문구) |
| `series/doenjang/episodes/dj_*.json` | 주재료별 비교 에피소드 초안 9편 (TODO를 채운 뒤 렌더링) |
| `pipeline/cc_finder.py` | CC 필터 검색 → 주재료 분류 → 카탈로그. 라이선스 재확인, CC 영상만 받기 |
| `pipeline/new_compare_episode.py` | 카탈로그에서 후보를 골라 비교 에피소드 초안 생성 |
| `pipeline/build_compare.py` | 분할 화면 비교 영상 렌더링 (제목 바, 출처 라벨, 비교표, 일본어 더빙, 한/영 자막) |

## 빠른 시작

```bash
# 준비물: Python 3.10+, ffmpeg, 한글 폰트 (Noto Sans CJK KR 또는 Windows의 Malgun Gothic)
pip install -r pipeline/requirements.txt

# 1) 영상 없이 미리보기 (단색 배경에 더빙과 자막만)
python pipeline/build_episode.py episodes/ep01_tea_eggs.json

# 2) 실제 영상으로 렌더링 (직접 촬영했거나 사용 허락을 받은 영상)
python pipeline/build_episode.py episodes/ep01_tea_eggs.json --video footage/ep01.mp4

# 3) VOICEVOX 목소리 사용 (VOICEVOX 엔진 실행 상태, 화자 ID 3)
python pipeline/build_episode.py episodes/ep01_tea_eggs.json --video footage/ep01.mp4 --tts voicevox --voice 3

# 4) 전체 일괄 미리보기
for f in episodes/*.json; do python pipeline/build_episode.py "$f"; done
```

결과물은 `out/<에피소드id>/`에 생깁니다.
- `final.mp4`: 1080x1920 완성본. 일본어 더빙에 한/영 자막이 들어가고, 음량은 -14 LUFS로 맞춰집니다.
- `ja.srt`, `ko.srt`, `en.srt`: 유튜브 자막 트랙 업로드용
- `upload.txt`: 3개 언어 제목, 설명, 해시태그. 허락받은 영상이면 원작자 표기가 자동으로 들어갑니다.
- `timeline.json`: 대사별 시작과 끝 시간

## 주요 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--tts` | `edge` | `edge`(테스트용), `voicevox`(추천), `gtts` |
| `--voice` | `ja-JP-NanamiNeural` | edge는 `ja-JP-KeitaNeural`(남성)도 가능. voicevox는 화자 ID |
| `--speed` | `1.1` | 말하기 속도 |
| `--burn` | `ko+en` | 영상에 직접 넣을 자막: `ko+en`, `ko`, `en`, `none` |
| `--title-bar` | `none` | 상단 제목 바 언어: `ja`, `ko`, `en` |
| `--orig-volume` | `0.25` | 원본 조리 소리 볼륨. 원본에 중국어 말소리가 있으면 `0` |
| `--sub-margin` | `520` | 자막 하단 여백(px) |
| `--font` | `Noto Sans CJK KR` | Windows에서는 `"Malgun Gothic"` |

## 비교 시리즈 (된장찌개)

```bash
python pipeline/cc_finder.py series/doenjang/variants.json              # 후보 검색 → catalog.csv
python pipeline/new_compare_episode.py series/doenjang/variants.json tofu  # 초안 생성
python pipeline/build_compare.py series/doenjang/episodes/dj_tofu.json --tts voicevox --voice 3
python pipeline/build_compare.py <에피소드.json> --allow-missing         # 영상 없이 레이아웃만 확인
```
- 한 화면 2개(상하·좌우)씩, 레시피가 많으면 A|B → C|D → … 순서로 넘어갑니다.
- 설명 중인 레시피만 컬러와 노란 테두리, 나머지는 흑백입니다(대사의 `focus`). 두 레시피를 함께 컬러로 보는 비교 장면(`focus: "all"`)이 없으면 렌더링이 거부됩니다.

자세한 순서와 체크리스트는 `docs/04_doenjang_series.md`를 보세요.

## 대본 타이밍 맞추기

각 대사의 `"at"` 값이 `null`이면 앞 대사가 끝난 직후에 이어서 나옵니다.
영상의 특정 장면(예: 달걀을 깨는 순간, 12.5초)에 맞추려면 `"at": 12.5`처럼 초 단위로 적으면 됩니다.
렌더링 후 `timeline.json`을 보면서 조정하세요. 더빙이 영상보다 길면 마지막 장면을 멈춘 화면으로 늘립니다.

## 영상 소스 원칙

다른 사람의 영상은 **원작자의 사용 허락을 받은 경우에만** 넣으세요(`docs/03_licensing_kit.md`).
허락 없이 쓴 영상은 편집을 바꿔도 저작권 신고와 수익화 거절(재사용 콘텐츠) 대상이 됩니다.
레시피 자체는 자유롭게 쓸 수 있으니, 직접 촬영한 영상과 이 대본을 조합하는 것이 가장 안전합니다.
