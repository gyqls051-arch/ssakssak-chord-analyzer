"""싹싹김치 공통 업데이트 체크 — PyInstaller 단일파일 앱용 경량 버전.

각 앱 리포 루트의 ``version.json`` 을 raw.githubusercontent.com 에서 읽어
새 버전 / 최소 지원 버전 / 킬스위치를 판정한다. 같은 버전의 파일을
교체해도 새 버전 알림은 오지 않는다. 수정 배포마다 패치 번호를 올린다.

version.json 형식 (싹싹김치 비디오 다운로더와 동일):
    {
      "latest_version": "1.2.3",
      "min_supported_version": "1.0.0",       # 이 미만이면 강제 업데이트
      "killswitch": false,                     # true면 치명적 문제로 사용 중지 안내
      "killswitch_message": "...",
      "download_url": "https://github.com/gyqls051-arch/<repo>/releases/latest",
      "release_tag": "v1.2.3",                # 생략해도 v<latest_version>만 허용
      "sha256": "...",                        # 선택, 64자리 16진수
      "release_notes": "무엇이 달라졌는지 한 줄 요약"  # notes도 지원
    }

사용:
    from ssak_update import check_for_update

    # GUI 스레드를 건드리지 않고 백그라운드에서 확인 → 결과는 콜백으로
    check_for_update(
        current="1.0.0",
        info_url="https://raw.githubusercontent.com/gyqls051-arch/<repo>/main/version.json",
        on_result=lambda d: bridge.update_signal.emit(d),   # Qt 쪽은 시그널로 marshal
    )

``on_result`` 는 워커 스레드에서 호출된다 — Qt 위젯을 직접 만지지 말 것.
반환 dict:
    kind:    "killswitch" | "force_update" | "new_version" | "uptodate" | "error" | "manual_update"
    message: 사용자에게 보여줄 한국어 문장
    latest:  최신 버전 문자열 (없으면 "")
    download_url / release_notes / release_tag / sha256
    reason / manual_url / required (수동 안내에서도 지원 종료 여부 유지)
"""
from __future__ import annotations

import json
import re
import threading
import urllib.request
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.parse import urlsplit

__version__ = "1.1.0"
CHECK_TIMEOUT = 4.0          # 초 — 시작 지연 방지
MAX_BYTES = 10_000           # 응답 크기 제한 (메모리 보호)
_REPO = r"[A-Za-z0-9_-]+"
_RELEASE_PATH = re.compile(rf"/gyqls051-arch/({_REPO})/releases/[A-Za-z0-9._+/-]+")
_INFO_PATH = re.compile(rf"/gyqls051-arch/({_REPO})/[A-Za-z0-9._/-]+/version\.json")
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")


def parse_version(v: str) -> tuple[int, ...]:
    parts: list[int] = []
    for tok in str(v).strip().lstrip("vV").split("."):
        num = ""
        for ch in tok:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def compare_versions(a: str, b: str) -> int:
    """a > b → 1, a == b → 0, a < b → -1."""
    ta, tb = parse_version(a), parse_version(b)
    n = max(len(ta), len(tb))
    ta += (0,) * (n - len(ta))
    tb += (0,) * (n - len(tb))
    return (ta > tb) - (ta < tb)


def _repo_from_url(url: object, host: str, path: re.Pattern) -> str:
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return ""
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or p.hostname != host or p.netloc.lower() not in (host, host + ":443")
                or "?" in url or "#" in url or ".." in p.path or "//" in p.path or "/./" in p.path):
            return ""
        match = path.fullmatch(p.path)
        return match[1] if match else ""
    except ValueError:
        return ""


def _is_safe_http_url(url: object) -> bool:
    return bool(_repo_from_url(url, "github.com", _RELEASE_PATH))


def manual_release_url(repo: str) -> str:
    """저장소 이름만 받아 검증된 공식 릴리스 페이지를 만든다."""
    if not isinstance(repo, str) or not re.fullmatch(_REPO, repo):
        raise ValueError("Invalid built-in repository name")
    url = f"https://github.com/gyqls051-arch/{repo}/releases/latest"
    if not _is_safe_http_url(url):
        raise ValueError("Untrusted release URL")
    return url


def _plain_text(value: object) -> str:
    """Bound remote UI text and remove controls, bidi overrides and rich-text delimiters."""
    if not isinstance(value, str):
        return ""
    text = "".join(c for c in value if c.isprintable() or c == "\n").strip()
    return text[:1000].replace("<", "‹").replace(">", "›")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Update metadata redirect refused")


@dataclass
class UpdateDecision:
    kind: str
    message: str = ""
    latest: str = ""
    download_url: str = ""
    release_notes: str = ""
    extra: dict = field(default_factory=dict)
    release_tag: str = ""
    sha256: str = ""
    reason: str = ""
    manual_url: str = ""
    required: bool = False

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "message": self.message,
            "latest": self.latest,
            "download_url": self.download_url,
            "release_notes": self.release_notes,
            "release_tag": self.release_tag,
            "sha256": self.sha256,
            "reason": self.reason,
            "manual_url": self.manual_url,
            "required": self.required,
        }


def fetch_version_json(url: str, timeout: float = CHECK_TIMEOUT) -> dict:
    """원격 version.json을 읽는다. 실패 시 예외를 던진다 — 호출자가 잡을 것."""
    if not _repo_from_url(url, "raw.githubusercontent.com", _INFO_PATH):
        raise ValueError("Untrusted version metadata URL")
    req = urllib.request.Request(url, headers={"User-Agent": "ssakssak-update-check"})
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("version.json oversized")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("version.json is not an object")
    return data


def decide(current: str, data: dict, *, repo: str = "") -> UpdateDecision:
    """Preserve version ordering. Noncanonical metadata must never reach legacy begin(latest)."""
    dl = data.get("download_url")
    dl_repo = _repo_from_url(dl, "github.com", _RELEASE_PATH)
    repo = repo or dl_repo
    manual_url = manual_release_url(repo) if repo else ""
    download_url = dl if dl_repo and dl_repo == repo else ""
    notes = _plain_text(data.get("release_notes")) or _plain_text(data.get("notes"))

    if data.get("killswitch"):
        return UpdateDecision(
            kind="killswitch",
            message=_plain_text(data.get("killswitch_message"))
                    or "중요한 문제가 발견되어 이 버전은 사용이 중지되었습니다.",
            download_url=download_url, release_notes=notes, manual_url=manual_url,
        )

    latest = data.get("latest_version") or ""
    valid_version = isinstance(latest, str) and bool(_VERSION.fullmatch(latest))
    required = compare_versions(current, str(data.get("min_supported_version", "0"))) < 0
    tag = "v" + latest if valid_version else ""
    sha = data.get("sha256")
    valid_hash = isinstance(sha, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", sha))
    valid_tag = valid_version and data.get("release_tag", tag) == tag
    if not required and (not latest or (valid_version and compare_versions(latest, current) <= 0)):
        # Neither a different SHA-256 nor new notes turn a reused version into an upgrade.
        return UpdateDecision(
            kind="uptodate", latest=latest, manual_url=manual_url, release_notes=notes,
            release_tag=tag if valid_tag else "", sha256=sha.lower() if valid_hash else "",
        )

    decision = UpdateDecision(
        kind="force_update" if required else "new_version",
        message="이 버전은 지원이 종료되었습니다. 새 버전을 설치해 주세요." if required
                else f"새 버전 {tag}이 있습니다.",
        latest=latest if valid_version else "", download_url=download_url,
        release_notes=notes, manual_url=manual_url, required=required,
    )
    if not valid_tag:
        decision.kind = "manual_update"
        decision.reason = "tag_mismatch"
        decision.message = "배포 정보와 버전 번호가 맞지 않아 자동 설치할 수 없습니다. 공식 릴리스 페이지에서 최신 버전을 직접 받아 주세요."
    elif "sha256" in data and not valid_hash:
        decision.kind = "manual_update"
        decision.reason = "hash_mismatch"
        decision.message = "배포 파일의 확인 값이 올바르지 않아 자동 설치할 수 없습니다. 공식 릴리스 페이지에서 배포 정보를 확인해 주세요."
    else:
        decision.release_tag = tag
        decision.sha256 = sha.lower() if sha else ""
    return decision


def check_for_update(
    current: str,
    info_url: str,
    on_result,
    timeout: float = CHECK_TIMEOUT,
    *,
    client=None,
) -> threading.Thread:
    """백그라운드에서 version.json을 확인하고 ``on_result(dict)`` 를 호출한다.

    ``on_result`` 는 워커 스레드에서 실행된다 — Qt 위젯 접근 금지,
    시그널/큐로 GUI 스레드에 전달할 것. client를 넘기면 새 버전에 한해
    같은 스레드에서 현재 서명을 검사하고, 실패 시 manual_update로 안내한다.
    """
    def _run() -> None:
        repo = _repo_from_url(info_url, "raw.githubusercontent.com", _INFO_PATH)
        manual_url = ""
        try:
            if not repo or (client is not None and client.config.repo != repo):
                raise ValueError("Untrusted version metadata URL")
            manual_url = manual_release_url(repo)
            data = fetch_version_json(info_url, timeout=timeout)
            result = decide(current, data, repo=repo).as_dict()
            if client is not None and result["kind"] in ("new_version", "force_update"):
                manual = client.preflight()
                if manual:
                    result.update(manual)
        except Exception as exc:  # 네트워크 실패는 조용히 — 오프라인도 정상 사용
            network = isinstance(exc, (OSError, HTTPException))
            result = UpdateDecision(
                kind="error", reason="network_error" if network else "unknown",
                message="업데이트 서버에 연결하지 못했습니다. 인터넷 연결을 확인한 뒤 다시 시도해 주세요."
                        if network else "업데이트 정보를 확인할 수 없습니다. 잠시 후 다시 시도해 주세요.",
                manual_url=manual_url,
            ).as_dict()
        try:
            on_result(result)
        except Exception:
            pass

    t = threading.Thread(target=_run, name="ssak-update-check", daemon=True)
    t.start()
    return t
