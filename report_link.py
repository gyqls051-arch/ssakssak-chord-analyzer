"""'문제 보내기' 주소 만들기. 앱은 아무것도 보내지 않고, 이 주소를 브라우저로 열 뿐이다.

규칙 원본: 홈페이지 저장소 docs/report-link.md. 값은 반드시 '#' 뒤에만 넣는다.
오류 문구에는 앱이 정해 둔 글과 알려진 오류 이름만 넣는다. 원문(파일 이름·경로가 섞임)은 넣지 않는다.
"""

import builtins
import re
import sys
import urllib.parse

BASE = "https://www.ssakkimchi.com/report.html"
APP_ID = "chord-analyzer"
MAX_FRAGMENT = 1600
MAX_ERROR = 600

_ERROR_NAMES = frozenset(
    name for name, obj in vars(builtins).items()
    if isinstance(obj, type) and issubclass(obj, Exception)
) | {"LibsndfileError", "NoBackendError", "ParameterError"}


def windows_version() -> str:
    if sys.platform != "win32":
        return "모름"
    build = sys.getwindowsversion().build
    return f"Windows {11 if build >= 22000 else 10} build {build}"


def failure_summary(raw: str, cause: str) -> str:
    """cause 는 explain_failure 의 정해진 글이다. raw 에서는 알려진 오류 이름만 뽑는다."""
    names = [w for w in dict.fromkeys(re.findall(r"\b[A-Za-z]+\b", raw)) if w in _ERROR_NAMES]
    return f"{cause} [{', '.join(names[:3])}]" if names else cause


def build_url(version: str, os_version: str, kind: str = "other", error: str = "") -> str:
    params = {"v": "1", "app": APP_ID, "av": version, "os": os_version[:80], "kind": kind}
    for size in range(min(len(error), MAX_ERROR), -1, -1):
        fragment = urllib.parse.urlencode({**params, "err": error[:size]})
        if len(fragment) <= MAX_FRAGMENT:
            break
    return f"{BASE}#{fragment}"


def clipboard_text(url: str) -> str:
    """브라우저를 못 열었을 때 나중에 붙여 넣을 내용."""
    values = dict(urllib.parse.parse_qsl(url.partition("#")[2]))
    return ("싹싹김치 문제 신고\n"
            f"앱: 싹싹곡분석\n버전: {values.get('av', '')}\nWindows: {values.get('os', '')}\n"
            f"오류 내용: {values.get('err') or '(비어 있음)'}\n\n나중에 열 주소:\n{url}")
