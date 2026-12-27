#!/usr/bin/env python3
"""
CGV 대전 IMAX 상영 일정 알리미 (Discord)

대전 CGV의 IMAX관에 새 상영 회차가 올라오면 디스코드로 알려 줍니다.

    🎉 새로운 CGV대전터미널 IMAX 상영 일정 🎉

    📅 2027-01-01 (금)
    • 🎟️ 06:40 ~ 09:20 — 듄: 파트 3
    • 🎟️ 09:45 ~ 12:25 — 어벤져스: 둠스데이

실행:
    python cgv_alert.py          # 내 PC에서 계속 돌리기
    python cgv_alert.py --once   # 한 번만 확인하고 끝 (GitHub Actions가 이걸 5분마다 실행)
    python cgv_alert.py --test   # 디스코드 테스트 메시지
"""

# ============================================================================
#  ⚙️ 설정 — 여기만 바꾸면 됩니다
# ============================================================================

# 디스코드 웹훅 주소 (채널 편집 → 연동 → 웹후크 → URL 복사)
#   GitHub Actions에서는 여기 말고 저장소 Secrets의 DISCORD_WEBHOOK_URL에 넣으세요.
WEBHOOK_URL = "여기에_웹훅_주소를_붙여넣으세요"

# 알림 때 부를 사람 (안 부르려면 "" 로 두기)
#   모두 부르기: "@everyone"
#   나만 부르기: "<@내_디스코드_ID>"  (디스코드 설정 → 고급 → 개발자 모드 켜기 → 내 프로필 우클릭 → ID 복사)
MENTION = "@everyone"

# 몇 분마다 확인할지 (너무 짧으면 CGV에서 차단될 수 있어요)
CHECK_EVERY_MINUTES = 5

# 극장 이름에 들어갈 단어 / 상영관에 들어갈 단어
THEATER_WORD = "대전"
HALL_WORD = "IMAX"

# ============================================================================
#  아래는 건드리지 않아도 됩니다
# ============================================================================

import json
import os
import random
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # 크롬 브라우저처럼 접속해서 차단을 덜 당함
    from curl_cffi import requests as http

    def new_session():
        return http.Session(impersonate="chrome")

except ImportError:
    import requests as http

    def new_session():
        return http.Session()


KST = timezone(timedelta(hours=9))
BASE = "https://cgv.co.kr"
WEEKDAYS = "월화수목금토일"
STATE_FILE = Path(__file__).resolve().parent / "state.json"

session = new_session()
session.headers.update(
    {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Referer": "https://cgv.co.kr/cnm/movieBook/cinema",
    }
)


def log(msg: str) -> None:
    print(f"[{datetime.now(KST):%m-%d %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# CGV 조회
# ---------------------------------------------------------------------------
_warmed_up = False


def warm_up() -> None:
    """사람이 사이트에 들어온 것처럼 예매 페이지를 먼저 열어 쿠키를 받아 둠"""
    global _warmed_up
    if _warmed_up:
        return
    _warmed_up = True
    for url in (BASE + "/", "https://cgv.co.kr/cnm/movieBook/cinema"):
        try:
            session.get(url, timeout=15, headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
            time.sleep(1)
        except Exception:
            pass


def cgv_get(path: str, **params):
    warm_up()
    params = {"coCd": "A420", **params}
    for attempt in range(3):
        try:
            r = session.get(BASE + path, params=params, timeout=15)
            r.raise_for_status()
            body = r.json()
            return body.get("data", body) if isinstance(body, dict) else body
        except Exception as e:
            err = e
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"CGV 조회 실패 ({path}): {err}")


def walk(obj):
    """JSON 안의 모든 dict를 꺼냄 (응답 구조가 조금 바뀌어도 동작하도록)"""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v)


def find_theaters() -> dict:
    """{극장코드: 극장이름} 중 이름에 THEATER_WORD가 들어간 극장"""
    found = {}
    for path in ("/api/v1/content/site/searchAllRegionAndSite", "/api/v1/booking/searchRegnList"):
        try:
            data = cgv_get(path)
        except Exception as e:
            log(f"극장 목록 조회 실패: {e}")
            continue
        for o in walk(data):
            no, name = o.get("siteNo"), o.get("siteNm") or o.get("siteName")
            if no and name and THEATER_WORD in str(name):
                name = str(name).strip()
                found[str(no).zfill(4)] = name if name.upper().startswith("CGV") else f"CGV{name}"
        if found:
            break
    return found


def get_dates(site: str) -> list:
    data = cgv_get("/api/v1/booking/searchSiteScnscYmdListBySite", siteNo=site)
    return sorted({str(o["scnYmd"]) for o in walk(data) if o.get("scnYmd")})


def get_imax_shows(site: str, ymd: str) -> list:
    data = cgv_get("/api/v1/booking/searchMovScnInfo", siteNo=site, scnYmd=ymd, rtctlScopCd="08")
    shows = []
    for o in walk(data):
        if not (o.get("movNm") and o.get("scnsrtTm")):
            continue
        hall_info = " ".join(
            str(o.get(k, "")) for k in ("expoScnsNm", "scnsNm", "tcscnsGradNm", "movkndDsplNm")
        )
        if HALL_WORD.upper() in hall_info.upper():
            shows.append(
                {
                    "date": ymd,
                    "start": hhmm(o["scnsrtTm"]),
                    "end": hhmm(o.get("scnendTm", "")),
                    "movie": str(o["movNm"]).strip(),
                }
            )
    return shows


def hhmm(t) -> str:
    t = str(t).replace(":", "").strip()
    return f"{t.zfill(4)[:2]}:{t.zfill(4)[2:]}" if t else "?"


# ---------------------------------------------------------------------------
# 디스코드 메시지
# ---------------------------------------------------------------------------
def make_message(theater: str, shows: list) -> str:
    by_date = defaultdict(list)
    for s in shows:
        by_date[s["date"]].append(s)

    lines = []
    if MENTION:
        lines.append(MENTION)
    lines.append(f"🎉 새로운 {theater} {HALL_WORD} 상영 일정 🎉")
    for ymd in sorted(by_date):
        d = datetime.strptime(ymd, "%Y%m%d")
        lines.append("")
        lines.append(f"📅 **{d:%Y-%m-%d} ({WEEKDAYS[d.weekday()]})**")
        for s in sorted(by_date[ymd], key=lambda x: x["start"]):
            lines.append(f"• 🎟️ {s['start']} ~ {s['end']}  —  **{s['movie']}**")
    return "\n".join(lines)


def send_discord(text: str) -> None:
    # 디스코드 메시지는 2000자 제한 → 길면 나눠서 보냄
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 1900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)

    for chunk in chunks:
        payload = {
            "content": chunk,
            "username": f"{THEATER_WORD} {HALL_WORD} 알리미",
            "allowed_mentions": {"parse": ["everyone", "users", "roles"]},
        }
        for _ in range(5):
            r = session.post(WEBHOOK_URL, json=payload, timeout=15)
            if r.status_code == 429:  # 너무 빨리 보냄 → 잠깐 기다렸다 다시
                time.sleep(float(r.json().get("retry_after", 2)) + 0.5)
                continue
            if r.status_code >= 400:
                log(f"디스코드 전송 실패 {r.status_code}: {r.text[:200]}")
            break


# ---------------------------------------------------------------------------
# 기록 (이미 알린 회차는 다시 안 알림)
# ---------------------------------------------------------------------------
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"ready": [], "seen": {}}


def save_state(state: dict) -> None:
    today = datetime.now(KST).strftime("%Y%m%d")
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= today}  # 지난 날짜 정리
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def check(theaters: dict, state: dict) -> int:
    """확인에 성공한 극장 수를 돌려줌"""
    ok = 0
    for site, name in theaters.items():
        first_time = site not in state["ready"]
        new_shows = []
        try:
            dates = get_dates(site)
        except Exception as e:
            log(f"{name}: {e}")
            continue
        ok += 1

        for ymd in dates:
            time.sleep(random.uniform(0.7, 1.5))
            try:
                shows = get_imax_shows(site, ymd)
            except Exception as e:
                log(f"{name} {ymd}: {e}")
                continue
            for s in shows:
                key = f"{site}|{s['date']}|{s['start']}|{s['movie']}"
                if key not in state["seen"]:
                    state["seen"][key] = s["date"]
                    new_shows.append(s)

        if first_time:
            state["ready"].append(site)
            log(f"{name}: 처음 확인 — 지금 있는 일정 {len(new_shows)}개를 기준으로 저장 (알림 안 보냄)")
        elif new_shows:
            log(f"{name}: 새 {HALL_WORD} 회차 {len(new_shows)}개 → 디스코드 전송")
            send_discord(make_message(name, new_shows))
    return ok


def get_theaters(state: dict) -> dict:
    """극장 목록은 하루 한 번만 새로 받아서 state에 저장해 둠"""
    today = datetime.now(KST).strftime("%Y%m%d")
    if state.get("theaters") and state.get("theaters_day") == today:
        return state["theaters"]
    theaters = find_theaters() or state.get("theaters") or {}
    if theaters:
        state["theaters"], state["theaters_day"] = theaters, today
    return theaters


def main() -> None:
    global WEBHOOK_URL, MENTION
    # GitHub Actions에서는 Secrets 값을 환경변수로 받음
    WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip() or WEBHOOK_URL
    if os.environ.get("DISCORD_MENTION") is not None:
        MENTION = os.environ["DISCORD_MENTION"].strip()

    if "webhooks" not in WEBHOOK_URL:
        sys.exit("❌ 디스코드 웹훅 주소가 없어요. (파일 맨 위 WEBHOOK_URL 또는 GitHub Secrets의 DISCORD_WEBHOOK_URL)")

    if "--test" in sys.argv:
        send_discord(
            make_message(
                f"CGV{THEATER_WORD}(테스트)",
                [{"date": datetime.now(KST).strftime("%Y%m%d"), "start": "10:00", "end": "12:40", "movie": "테스트 영화"}],
            )
        )
        log("테스트 메시지를 보냈어요. 디스코드를 확인하세요.")
        return

    state = load_state()
    theaters = get_theaters(state)
    if not theaters:
        sys.exit(f"❌ 이름에 '{THEATER_WORD}'가 들어간 CGV 극장을 찾지 못했어요. (CGV 접속이 막혔을 수 있어요)")
    log("감시할 극장: " + ", ".join(theaters.values()))

    if "--once" in sys.argv:
        ok = check(theaters, state)
        save_state(state)
        if ok == 0:
            sys.exit("❌ 모든 극장 조회에 실패했어요. (CGV 접속 차단 또는 사이트 변경)")
        log("확인 완료")
        return

    log(f"{CHECK_EVERY_MINUTES}분마다 {HALL_WORD}관 새 일정을 확인합니다. (끄려면 Ctrl+C)")
    while True:
        try:
            check(theaters, state)
            save_state(state)
        except Exception as e:
            log(f"오류: {e}")
        time.sleep(CHECK_EVERY_MINUTES * 60 + random.uniform(0, 20))


if __name__ == "__main__":
    main()
