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
        prefs=prefs,                                        # 선택: 자동 확인 ON/OFF 반영
        manual=False,                                       # 수동 확인 버튼은 True
    )

``on_result`` 는 워커 스레드에서 호출된다 — Qt 위젯을 직접 만지지 말 것.
``manual=False`` 이고 ``prefs.auto_check_enabled`` 가 False이면 네트워크 요청 없이
``None`` 을 즉시 반환하며 ``on_result`` 를 호출하지 않는다.
반환 dict:
    kind:    "killswitch" | "force_update" | "new_version" | "uptodate" | "error" | "manual_update"
    message: 사용자에게 보여줄 한국어 문장
    latest:  최신 버전 문자열 (없으면 "")
    download_url / release_notes / release_tag / sha256
    reason / manual_url / required (수동 안내에서도 지원 종료 여부 유지)
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit

__version__ = "1.2.0"
CHECK_TIMEOUT = 4.0          # 초 — 시작 지연 방지
MAX_BYTES = 10_000           # 응답 크기 제한 (메모리 보호)
SNOOZE_DAYS = 7              # "일주일 안 보기" 기본 보류 일수
MAX_SNOOZE_DAYS = 30         # 알림 보류 최대 일수 (영구 억제 방지)
_MAX_SNOOZE_HORIZON_SECONDS = (MAX_SNOOZE_DAYS + 1) * 86400.0  # 31일 상한 (시계 오차 여유 1일)
_MAX_PREFS_BYTES = 65_536    # 알림 설정 JSON 읽기 상한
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

    @property
    def latest_version(self) -> str:
        return self.latest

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


def _clean_version(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 64 or any(ord(c) < 32 or not c.isprintable() for c in text):
        return None
    text = re.sub(r"^[vV](?=\d)", "", text)
    return text or None


def _clean_snooze_until(value: object, *, now: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        ts = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(ts) or ts < 0:
        return None
    try:
        current_time = time.time() if now is None else float(now)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(current_time):
        return None
    if ts > current_time + _MAX_SNOOZE_HORIZON_SECONDS:
        return None
    return ts


def _is_link_or_reparse(path: Path) -> bool:
    """Return True if ``path`` itself is a symlink, Windows junction, or reparse point."""
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            return True
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _check_plain_prefs_path(path: Path) -> None:
    """Reject symlinks, Windows junctions, and reparse points on ``path`` or any ancestor."""
    candidate = path.absolute()
    for component in (candidate, *candidate.parents):
        if _is_link_or_reparse(component):
            raise OSError(f"Refusing to access symlink or reparse point: {component}")


def _result_field(result: object, key: str, default: object = "") -> object:
    if isinstance(result, Mapping):
        return result.get(key, default)
    return getattr(result, key, default)


@dataclass
class UpdateAlertPrefs:
    """사용자 업데이트 알림 환경설정.

    - ``auto_check_enabled``: False면 시작 시 자동 네트워크 확인을 실행하지 않는다.
    - ``snooze_until``: 일주일(7일) 알림 보류 만료 시각 (Unix epoch 초, ``float | None``).
    - ``skipped_version``: 알림을 건너뛴 버전 문자열 (예: ``"1.0.2"``, ``str | None``).
    """

    auto_check_enabled: bool = True
    snooze_until: float | None = None
    skipped_version: str | None = None

    def as_dict(self, *, now: float | None = None) -> dict[str, object]:
        return {
            "auto_check_enabled": bool(self.auto_check_enabled),
            "snooze_until": _clean_snooze_until(self.snooze_until, now=now),
            "skipped_version": _clean_version(self.skipped_version),
        }

    @classmethod
    def from_dict(cls, data: object, *, now: float | None = None) -> UpdateAlertPrefs:
        if not isinstance(data, Mapping):
            return cls()
        raw_auto = data.get("auto_check_enabled", True)
        auto = raw_auto if isinstance(raw_auto, bool) else True
        return cls(
            auto_check_enabled=auto,
            snooze_until=_clean_snooze_until(data.get("snooze_until"), now=now),
            skipped_version=_clean_version(data.get("skipped_version")),
        )

    def is_snoozed(self, now: float | None = None) -> bool:
        try:
            current_time = time.time() if now is None else float(now)
        except (OverflowError, ValueError, TypeError):
            return False
        if not math.isfinite(current_time):
            return False
        snooze = _clean_snooze_until(self.snooze_until, now=current_time)
        if snooze is None:
            return False
        return current_time < snooze


def _coerce_prefs(
    prefs: UpdateAlertPrefs | Mapping[str, object] | None,
    *,
    now: float | None = None,
) -> UpdateAlertPrefs:
    if prefs is None:
        return UpdateAlertPrefs()
    if isinstance(prefs, UpdateAlertPrefs):
        auto = prefs.auto_check_enabled if isinstance(prefs.auto_check_enabled, bool) else True
        return UpdateAlertPrefs(
            auto_check_enabled=auto,
            snooze_until=_clean_snooze_until(prefs.snooze_until, now=now),
            skipped_version=_clean_version(prefs.skipped_version),
        )
    if isinstance(prefs, Mapping):
        return UpdateAlertPrefs.from_dict(prefs, now=now)
    return UpdateAlertPrefs()


def load_alert_prefs(path: str | os.PathLike[str]) -> UpdateAlertPrefs:
    """JSON 파일에서 업데이트 알림 설정을 읽는다. 파일이 없거나 손상되면 안전 기본값을 반환한다."""
    target = Path(path)
    try:
        _check_plain_prefs_path(target)
        st = os.lstat(target)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_PREFS_BYTES:
            return UpdateAlertPrefs()
        with target.open("rb") as f:
            fst = os.fstat(f.fileno())
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_PREFS_BYTES:
                return UpdateAlertPrefs()
            raw = f.read(_MAX_PREFS_BYTES + 1)
        if len(raw) > _MAX_PREFS_BYTES:
            return UpdateAlertPrefs()
        data = json.loads(raw.decode("utf-8-sig"))
        return UpdateAlertPrefs.from_dict(data)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, UnicodeDecodeError):
        return UpdateAlertPrefs()


def save_alert_prefs(
    path: str | os.PathLike[str],
    prefs: UpdateAlertPrefs | Mapping[str, object],
) -> UpdateAlertPrefs:
    """업데이트 알림 설정을 임시 파일 + ``os.replace`` 로 원자적 저장한다."""
    normalized = _coerce_prefs(prefs)
    target = Path(path)
    _check_plain_prefs_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_plain_prefs_path(target)
    payload = json.dumps(normalized.as_dict(), ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    f = None
    try:
        f = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        with f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        _check_plain_prefs_path(target)
        os.replace(tmp_name, target)
    except BaseException:
        if f is None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return normalized


def set_auto_check_enabled(
    path: str | os.PathLike[str],
    enabled: bool,
) -> UpdateAlertPrefs:
    """시작 시 자동 업데이트 확인 ON/OFF 설정을 저장한다."""
    prefs = load_alert_prefs(path)
    prefs.auto_check_enabled = bool(enabled)
    return save_alert_prefs(path, prefs)


def snooze_update_alerts(
    path: str | os.PathLike[str],
    days: float = SNOOZE_DAYS,
    now: float | None = None,
) -> UpdateAlertPrefs:
    """현재 시각부터 ``days`` 일(기본 7일, 허용 범위 1..30일) 동안 일반 업데이트 알림을 보류한다."""
    if (
        isinstance(days, bool)
        or not isinstance(days, (int, float))
        or not (1 <= days <= MAX_SNOOZE_DAYS)
        or not math.isfinite(days)
    ):
        raise ValueError(f"days must be a finite number between 1 and {MAX_SNOOZE_DAYS}")
    if now is None:
        base = time.time()
    else:
        if isinstance(now, bool) or not isinstance(now, (int, float)):
            raise ValueError("now must be a non-negative finite number")
        try:
            base = float(now)
        except (OverflowError, ValueError, TypeError) as exc:
            raise ValueError("now must be a non-negative finite number") from exc
        if not math.isfinite(base) or base < 0:
            raise ValueError("now must be a non-negative finite number")
    prefs = load_alert_prefs(path)
    prefs.snooze_until = base + float(days) * 86400.0
    return save_alert_prefs(path, prefs)


def skip_update_version(
    path: str | os.PathLike[str],
    version: str | None,
) -> UpdateAlertPrefs:
    """특정 버전의 일반 업데이트 알림을 건너뛰도록 저장한다."""
    prefs = load_alert_prefs(path)
    prefs.skipped_version = _clean_version(version)
    return save_alert_prefs(path, prefs)


def clear_alert_suppression(path: str | os.PathLike[str]) -> UpdateAlertPrefs:
    """7일 보류(``snooze_until``)와 버전 건너뛰기(``skipped_version``)를 해제한다."""
    prefs = load_alert_prefs(path)
    prefs.snooze_until = None
    prefs.skipped_version = None
    return save_alert_prefs(path, prefs)


def should_auto_check(
    prefs: UpdateAlertPrefs | Mapping[str, object] | None,
    now: float | None = None,
) -> bool:
    """시작 시 자동 네트워크 업데이트 확인을 수행해야 하는지 판정한다.

    ``auto_check_enabled`` 가 False일 때만 자동 네트워크 요청을 건너뛴다.
    7일 보류(``snooze_until``) 중에도 ``killswitch`` / ``force_update`` 긴급 차단은
    감지되어야 하므로 자동 확인 자체는 실행하고, 일반 알림 표시만
    ``should_show_update_alert()`` 에서 억제한다.
    """
    _ = now
    return _coerce_prefs(prefs).auto_check_enabled


def should_show_update_alert(
    result: UpdateDecision | Mapping[str, object] | None,
    prefs: UpdateAlertPrefs | Mapping[str, object] | None,
    *,
    manual: bool = False,
    now: float | None = None,
) -> bool:
    """업데이트 확인 결과를 사용자에게 알림으로 표시할지 판정한다.

    - ``manual=True``: 수동 확인은 설정과 무관하게 항상 표시한다.
    - ``killswitch`` / ``force_update`` (및 ``required=True`` 인 ``manual_update``):
      긴급 차단·지원 종료 안내는 보류/건너뛰기 설정을 무시하고 항상 표시한다.
    - ``new_version`` / ``manual_update``:
      ``skipped_version`` 이 결과의 최신 버전과 같으면 억제(더 새 버전이 나오면 재표시),
      ``now < snooze_until`` 이면 7일 보류 기간 동안 억제, 그 외에는 표시한다.
    - ``uptodate`` / ``error`` 등 기타 결과: 자동 확인(``manual=False``)에서는 표시하지 않는다.
    """
    if result is None:
        return False
    if manual:
        return True
    kind = str(_result_field(result, "kind", "") or "")
    required = bool(_result_field(result, "required", False))
    if kind in ("killswitch", "force_update") or (kind == "manual_update" and required):
        return True
    if kind not in ("new_version", "manual_update"):
        return False

    p = _coerce_prefs(prefs, now=now)
    latest = _clean_version(
        _result_field(result, "latest", "") or _result_field(result, "latest_version", "")
    )
    if p.skipped_version and latest and p.skipped_version == latest:
        return False
    if p.is_snoozed(now=now):
        return False
    return True


def format_update_notice(
    current: str,
    result: UpdateDecision | Mapping[str, object],
    *,
    prefs: UpdateAlertPrefs | Mapping[str, object] | None = None,
    now: float | None = None,
) -> str:
    """업데이트 확인 결과를 버전·릴리스 태그·릴리스 노트 요약이 담긴 한글 안내 문구로 정리한다."""
    kind = str(_result_field(result, "kind", "") or "")
    cur = _clean_version(current) or _plain_text(current)
    raw_latest = _result_field(result, "latest", "") or _result_field(result, "latest_version", "")
    lat = _clean_version(raw_latest) or _plain_text(raw_latest)
    tag = _plain_text(_result_field(result, "release_tag", ""))
    notes = _plain_text(_result_field(result, "release_notes", ""))
    message = _plain_text(_result_field(result, "message", ""))
    required = bool(_result_field(result, "required", False))

    lines: list[str] = []
    if kind == "killswitch":
        lines.append(message or "중요한 문제가 발견되어 이 버전은 사용이 중지되었습니다.")
    elif kind == "force_update":
        lines.append(message or "이 버전은 지원이 종료되었습니다. 새 버전을 설치해 주세요.")
    elif kind == "new_version":
        lines.append(message or (f"새 버전 v{lat}이 있습니다." if lat else "새 버전이 있습니다."))
    elif kind == "manual_update":
        if required and "지원" not in message:
            lines.append("이 버전은 지원이 종료되었습니다. 새 버전을 설치해 주세요.")
        lines.append(message or "공식 릴리스 페이지에서 최신 버전을 직접 받아 주세요.")
    elif kind == "uptodate":
        lines.append(
            message or (f"현재 최신 버전({cur})을 사용 중입니다." if cur else "현재 최신 버전을 사용 중입니다.")
        )
    else:
        lines.append(message or "업데이트 정보를 확인할 수 없습니다.")

    if cur and lat and kind != "uptodate":
        lines.append(f"버전: {cur} → {lat}")
    elif lat and kind != "uptodate":
        lines.append(f"새 버전: {lat}")
    elif cur:
        lines.append(f"현재 버전: {cur}")

    if tag:
        lines.append(f"릴리스 태그: {tag}")

    if notes:
        summary = notes if len(notes) <= 500 else notes[:499].rstrip() + "…"
        lines.append("")
        lines.append("릴리스 노트:")
        lines.append(summary)

    if prefs is not None and kind in ("new_version", "manual_update") and not required:
        p = _coerce_prefs(prefs, now=now)
        try:
            now_ts = time.time() if now is None else float(now)
        except (OverflowError, ValueError, TypeError):
            now_ts = float("nan")
        hints: list[str] = []
        if p.snooze_until is not None and math.isfinite(now_ts) and now_ts < p.snooze_until:
            rem_days = max(1, math.ceil((p.snooze_until - now_ts) / 86400.0))
            hints.append(f"현재 7일 알림 보류 중입니다 (약 {rem_days}일 남음).")
        if p.skipped_version and lat and p.skipped_version == lat:
            hints.append(f"이 버전({lat})은 건너뛰기로 설정되어 있습니다.")
        if not p.auto_check_enabled:
            hints.append("시작 시 자동 업데이트 확인이 꺼져 있습니다.")
        if hints:
            lines.append("")
            for hint in hints:
                lines.append(f"※ {hint}")

    return "\n".join(lines)


def check_for_update(
    current: str,
    info_url: str,
    on_result,
    timeout: float = CHECK_TIMEOUT,
    *,
    client=None,
    prefs: UpdateAlertPrefs | Mapping[str, object] | None = None,
    manual: bool = False,
) -> threading.Thread | None:
    """백그라운드에서 version.json을 확인하고 ``on_result(dict)`` 를 호출한다.

    ``on_result`` 는 워커 스레드에서 실행된다 — Qt 위젯 접근 금지,
    시그널/큐로 GUI 스레드에 전달할 것. client를 넘기면 새 버전에 한해
    같은 스레드에서 현재 서명을 검사하고, 실패 시 manual_update로 안내한다.

    ``prefs`` 를 전달하고 ``manual=False`` 인 자동 확인에서 ``auto_check_enabled`` 가
    False이면 네트워크 요청과 스레드 생성 없이 ``None`` 을 즉시 반환한다(``on_result`` 도
    호출하지 않아 기존 ``dict`` 콜백 계약을 보존한다). ``manual=True`` 인 수동 확인은
    ``prefs`` 설정과 무관하게 항상 실행한다.
    """
    if not manual and prefs is not None and not should_auto_check(prefs):
        return None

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
        except HTTPError as exc:
            missing = exc.code in (404, 410)
            result = UpdateDecision(
                kind="error", reason="metadata_unpublished" if missing else "server_error",
                message="업데이트 안내가 아직 게시되지 않았습니다. 잠시 후 다시 확인해 주세요."
                        if missing else "업데이트 서버가 확인 요청을 처리하지 못했습니다. 잠시 후 다시 확인해 주세요.",
            ).as_dict()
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
