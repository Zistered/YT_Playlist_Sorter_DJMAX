from __future__ import annotations

import csv
import json
import os
import sys
import traceback
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from rules import (
    SortContext,
    TemplateError,
    chart_label,
    extract_playlist_id,
    item_sort_key,
    normalize_config,
    normalize_text,
    parse_title,
    resolve_rule,
)


APP_DIR = Path(__file__).resolve().parent
CLIENT_SECRET_FILE = APP_DIR / "client_secret.json"
TOKEN_FILE = APP_DIR / "token.json"
CONFIG_FILE = APP_DIR / "config.json"
BACKUP_DIR = APP_DIR / "backups"

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

Log = Callable[[str], None]
Confirm = Callable[[int], bool]
InteractiveLogin = Callable[[], Credentials]


class QuotaMeter:
    """이번 실행 동안의 YouTube Data API 비용을 더한다.

    playlistItems.list 는 1, delete 와 update 는 각각 50이다.
    """

    def __init__(self) -> None:
        self.lists = 0
        self.deletes = 0
        self.updates = 0
        self.on_change: Callable[[], None] | None = None

    def add_list(self) -> None:
        self.lists += 1
        self._changed()

    def add_delete(self) -> None:
        self.deletes += 1
        self._changed()

    def add_update(self) -> None:
        self.updates += 1
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def lookup_units(self) -> int:
        return self.lists

    def delete_units(self) -> int:
        return self.deletes * 50

    def move_units(self) -> int:
        return self.updates * 50

    def total(self) -> int:
        return self.lookup_units() + self.delete_units() + self.move_units()

    def text(self) -> str:
        return (
            f"이번 세션 예상 quota  조회 {self.lookup_units()}"
            f" · 삭제 {self.delete_units()}"
            f" · 이동 {self.move_units()}"
            f" · 합계 {self.total()}"
        )


@dataclass
class PlaylistItem:
    playlist_item_id: str
    video_id: str
    title: str
    position: int
    channel_id: str
    playlist_id: str


def save_config(config: dict[str, Any], path: Path | None = None) -> None:
    target = path or CONFIG_FILE
    target.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_config(path: Path | None = None, *, create: bool = True) -> dict[str, Any]:
    target = path or CONFIG_FILE
    if not target.exists():
        config = normalize_config({})
        if create:
            save_config(config, target)
            print(f"config.json을 생성함: {target}")
        return config

    with target.open("r", encoding="utf-8") as file:
        return normalize_config(json.load(file))


def _is_auth_failure(error: BaseException) -> bool:
    status = getattr(getattr(error, "resp", None), "status", None)
    if status == 401:
        return True
    text = str(error).lower()
    return any(
        phrase in text
        for phrase in (
            "invalid_grant",
            "invalid credentials",
            "invalid_token",
            "autherror",
        )
    )


class _AuthBrowser:
    def __init__(self) -> None:
        self._log: Log = print

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:
        self._log("Google 로그인 창을 엽니다.")
        self._log(url)
        try:
            if sys.platform == "win32":
                os.startfile(url)
            else:
                webbrowser.open(url, new=new, autoraise=autoraise)
        except OSError as error:
            self._log(f"브라우저를 자동으로 열지 못함. 위 주소로 직접 들어가세요. ({error})")
        return True


_AUTH_BROWSER = _AuthBrowser()
_AUTH_BROWSER_REGISTERED = False


def _auth_browser_name(log: Log) -> str:
    global _AUTH_BROWSER_REGISTERED
    _AUTH_BROWSER._log = log
    name = "playlist-sorter-auth"
    if not _AUTH_BROWSER_REGISTERED:
        webbrowser.register(name, None, _AUTH_BROWSER)
        _AUTH_BROWSER_REGISTERED = True
    return name


def interactive_login(log: Log = print) -> Credentials:
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), SCOPES)
    return flow.run_local_server(
        port=0,
        open_browser=True,
        browser=_auth_browser_name(log),
        authorization_prompt_message="브라우저에서 로그인하세요: {url}",
    )


def get_youtube_client(
    log: Log = print,
    *,
    force_login: bool = False,
    interactive: InteractiveLogin | None = None,
):
    if not CLIENT_SECRET_FILE.exists():
        raise FileNotFoundError(
            "client_secret.json이 이 폴더에 없음.\n"
            "Google Cloud Console에서 OAuth 클라이언트(데스크톱 앱) JSON을 받아 "
            "이름을 client_secret.json으로 바꾸고 main.py와 같은 폴더에 넣어야 함. "
            "그 파일이 있으면 token.json이 없어도 브라우저 로그인 창이 열리고, "
            "로그인이 끝나면 token.json이 생김."
        )

    credentials = None

    if TOKEN_FILE.exists() and not force_login:
        try:
            credentials = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        except Exception as error:
            log(f"저장된 로그인을 읽지 못함. 다시 로그인합니다: {error}")
            credentials = None

    if credentials and credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except Exception as error:
            log(f"로그인 갱신에 실패함. 다시 로그인합니다: {error}")
            credentials = None

    if not credentials or not credentials.valid:
        credentials = interactive() if interactive else interactive_login(log)

    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def fetch_playlist_items(
    youtube,
    playlist_id: str,
    log: Log = print,
    quota: QuotaMeter | None = None,
) -> list[PlaylistItem]:
    result: list[PlaylistItem] = []
    page_token = None

    while True:
        response = (
            youtube.playlistItems()
            .list(
                part="snippet,contentDetails",
                playlistId=playlist_id,
                maxResults=50,
                pageToken=page_token,
            )
            .execute()
        )
        if quota is not None:
            quota.add_list()

        for resource in response.get("items", []):
            snippet = resource["snippet"]
            result.append(
                PlaylistItem(
                    playlist_item_id=resource["id"],
                    video_id=resource.get("contentDetails", {}).get("videoId", ""),
                    title=snippet.get("title", ""),
                    position=int(snippet.get("position", len(result))),
                    channel_id=snippet.get("channelId", ""),
                    playlist_id=snippet.get("playlistId", playlist_id),
                )
            )

        page_token = response.get("nextPageToken")
        log(f"재생목록 읽는 중: {len(result)}개")

        if not page_token:
            break

    result.sort(key=lambda item: item.position)
    return result


def write_backup(
    items: list[PlaylistItem],
    sorted_items: list[PlaylistItem],
    context: SortContext,
) -> tuple[Path, Path]:
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    current_path = BACKUP_DIR / f"{stamp}_current.csv"
    target_path = BACKUP_DIR / f"{stamp}_target.csv"
    field_names = [item.name for item in context.compiled.fields]

    def column_name(name: str) -> str:
        return "parsed_title" if name == "title" else name

    def write(path: Path, rows: list[PlaylistItem]) -> None:
        with path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(
                [
                    "position_1based",
                    "title",
                    "video_id",
                    "playlist_item_id",
                    "matched",
                    *[column_name(name) for name in field_names],
                ]
            )
            for index, item in enumerate(rows, start=1):
                parsed = parse_title(item.title, context.compiled)
                writer.writerow(
                    [
                        index,
                        item.title,
                        item.video_id,
                        item.playlist_item_id,
                        parsed.matched,
                        *[parsed.displays.get(name, "") for name in field_names],
                    ]
                )

    write(current_path, items)
    write(target_path, sorted_items)
    return current_path, target_path


def calculate_moves(
    current_items: list[PlaylistItem],
    target_items: list[PlaylistItem],
) -> list[tuple[PlaylistItem, int, int]]:
    """
    위에서부터 목표 항목을 찾고, 아래에 있으면 그 위치로 끌어올리는 이동 계획을 만든다.
    중간의 기존 항목은 한 칸씩 밀리므로 각각 수정하지 않는다.
    """
    working = list(current_items)
    moves: list[tuple[PlaylistItem, int, int]] = []

    for target_position, desired in enumerate(target_items):
        if working[target_position].playlist_item_id == desired.playlist_item_id:
            continue

        source_position = next(
            index
            for index in range(target_position + 1, len(working))
            if working[index].playlist_item_id == desired.playlist_item_id
        )

        moving = working.pop(source_position)
        working.insert(target_position, moving)
        moves.append((moving, source_position, target_position))

    return moves


def update_position(
    youtube,
    item: PlaylistItem,
    new_position: int,
    quota: QuotaMeter | None = None,
) -> None:
    body = {
        "id": item.playlist_item_id,
        "snippet": {
            "playlistId": item.playlist_id,
            "position": new_position,
            "resourceId": {
                "kind": "youtube#video",
                "videoId": item.video_id,
            },
        },
    }
    youtube.playlistItems().update(part="snippet", body=body).execute()
    if quota is not None:
        quota.add_update()


def classify_unavailable(item: PlaylistItem) -> str | None:
    """
    YouTube API가 반환하는 삭제/비공개 재생목록 항목을 분류한다.
    계정과 언어에 따라 title 또는 video_id가 비어 있을 수 있다.
    """
    title = normalize_text(item.title).casefold()
    deleted_titles = {
        "deleted video",
        "[deleted video]",
        "삭제된 동영상",
        "삭제된 영상",
    }
    private_titles = {
        "private video",
        "[private video]",
        "비공개 동영상",
        "비공개 영상",
    }

    if title in deleted_titles:
        return "deleted"
    if title in private_titles:
        return "private"
    if not item.video_id and not item.title:
        return "deleted"
    return None


def find_duplicate_groups(items: list[PlaylistItem]) -> list[list[PlaylistItem]]:
    by_video_id: dict[str, list[PlaylistItem]] = {}
    for item in items:
        if not item.video_id:
            continue
        by_video_id.setdefault(item.video_id, []).append(item)
    return [group for group in by_video_id.values() if len(group) > 1]


def log_duplicate_report(items: list[PlaylistItem], log: Log) -> None:
    groups = find_duplicate_groups(items)
    if not groups:
        log("중복 영상 없음.")
        return

    duplicate_count = sum(len(group) - 1 for group in groups)
    log(f"중복 영상 그룹: {len(groups)}개 / 추가 중복 항목: {duplicate_count}개")
    for group_number, group in enumerate(groups[:20], start=1):
        log(f"[{group_number}] video_id={group[0].video_id}")
        for item in group:
            log(f"  - {item.position + 1:>4}번: {item.title}")
    if len(groups) > 20:
        log(f"... 외 {len(groups) - 20}개 그룹")
    log("중복은 자동 삭제하지 않고 보고만 함.")


def delete_playlist_item(youtube, item: PlaylistItem, quota: QuotaMeter | None = None) -> None:
    youtube.playlistItems().delete(id=item.playlist_item_id).execute()
    if quota is not None:
        quota.add_delete()


def unavailable_targets(
    items: list[PlaylistItem],
    config: dict[str, Any],
) -> list[tuple[PlaylistItem, str]]:
    remove_deleted = bool(config.get("remove_deleted", True))
    remove_private = bool(config.get("remove_private", False))
    targets: list[tuple[PlaylistItem, str]] = []
    for item in items:
        kind = classify_unavailable(item)
        if kind == "deleted" and remove_deleted:
            targets.append((item, kind))
        elif kind == "private" and remove_private:
            targets.append((item, kind))
    return targets


def log_unmatched(items: list[PlaylistItem], context: SortContext, log: Log) -> None:
    unmatched = [
        item
        for item in items
        if not parse_title(item.title, context.compiled).matched
    ]
    if not unmatched:
        return
    log(f"형식 미인식 영상: {len(unmatched)}개")
    for item in unmatched[:10]:
        log(f"  - {item.title}")
    if len(unmatched) > 10:
        log(f"  ... 외 {len(unmatched) - 10}개")
    log("미인식 영상은 제목 전체를 기준으로 정렬함.")


def log_move_preview(
    moves: list[tuple[PlaylistItem, int, int]],
    context: SortContext,
    log: Log,
    limit: int = 30,
) -> None:
    if not moves:
        log("이미 목표 순서와 일치함. 변경할 항목 없음.")
        return

    log(f"필요한 이동: {len(moves)}회 (예상 update quota: {len(moves) * 50})")
    for number, (item, old, new) in enumerate(moves[:limit], start=1):
        parsed = parse_title(item.title, context.compiled)
        label = chart_label(parsed, context.compiled)
        log(f"{number:>3}. {old + 1:>4} → {new + 1:<4} [{label}] {item.title}")
    if len(moves) > limit:
        log(f"... 외 {len(moves) - limit}회")


def playlist_reference(playlist: dict[str, Any]) -> str:
    return str(playlist.get("url") or playlist.get("id") or "").strip()


def run_sort_session(
    config: dict[str, Any],
    playlist: dict[str, Any],
    *,
    apply: bool,
    log: Log = print,
    confirm_delete: Confirm | None = None,
    confirm_moves: Confirm | None = None,
    interactive: InteractiveLogin | None = None,
    quota: QuotaMeter | None = None,
    _auth_attempt: int = 0,
) -> int:
    try:
        reference = playlist_reference(playlist)
        playlist_id = extract_playlist_id(reference)
        context = resolve_rule(config, playlist)
        log(f"규칙: {context.rule_name}")
        log("정렬: " + " → ".join(context.sort_order))

        youtube = get_youtube_client(
            log,
            force_login=_auth_attempt > 0,
            interactive=interactive,
        )
        current_items = fetch_playlist_items(youtube, playlist_id, log, quota)
        if not current_items:
            log("재생목록이 비어 있거나 접근할 수 없음.")
            return 1

        targets = unavailable_targets(current_items, config)
        if not targets:
            log("제거 대상인 삭제/비공개 영상 없음.")
        else:
            log(f"제거 대상: {len(targets)}개")
            for item, kind in targets:
                label = "삭제됨" if kind == "deleted" else "비공개"
                log(f"  - {item.position + 1:>4}번 [{label}] {item.title or '(제목 없음)'}")

            if not apply:
                log("미리보기 모드라 실제 삭제하지 않음.")
                skip_ids = {item.playlist_item_id for item, _kind in targets}
                current_items = [
                    item for item in current_items if item.playlist_item_id not in skip_ids
                ]
            elif confirm_delete and confirm_delete(len(targets)):
                for number, (item, kind) in enumerate(targets, start=1):
                    label = "삭제됨" if kind == "deleted" else "비공개"
                    log(f"[삭제 {number}/{len(targets)}] [{label}] {item.title or '(제목 없음)'}")
                    delete_playlist_item(youtube, item, quota)
                log("삭제 완료. 변경된 재생목록을 다시 읽음.")
                current_items = fetch_playlist_items(youtube, playlist_id, log, quota)
            else:
                log("삭제를 건너뜀.")

        if not current_items:
            log("제거 후 재생목록이 비어 있음.")
            return 0

        if bool(config.get("check_duplicates", True)):
            log_duplicate_report(current_items, log)

        target_items = sorted(
            current_items,
            key=lambda item: item_sort_key(
                item.title,
                item.position,
                context.compiled,
                context.sort_order,
                context.unmatched_position,
            ),
        )
        current_backup, target_backup = write_backup(current_items, target_items, context)
        moves = calculate_moves(current_items, target_items)
        log(f"총 영상 수: {len(current_items)}개")
        log(f"현재 순서 백업: {current_backup}")
        log(f"목표 순서 미리보기: {target_backup}")
        log_unmatched(current_items, context, log)
        log_move_preview(moves, context, log)

        if not moves:
            return 0

        max_moves = max(0, int(config.get("max_moves_per_run", 190)))
        scheduled_moves = moves[:max_moves]
        if len(moves) > max_moves:
            log(
                f"이번 실행에서는 최대 {max_moves}회만 이동함. "
                "나머지는 다음 실행 때 현재 상태를 다시 읽고 이어서 처리함."
            )

        if not apply:
            log("미리보기라 실제 순서는 바꾸지 않았음.")
            return 0

        if not scheduled_moves:
            log("이번 실행에서 이동할 항목이 없음.")
            return 0

        if not confirm_moves or not confirm_moves(len(scheduled_moves)):
            log("이동을 취소함.")
            return 0

        for number, (item, old, new) in enumerate(scheduled_moves, start=1):
            log(f"[{number}/{len(scheduled_moves)}] {old + 1} → {new + 1}: {item.title}")
            update_position(youtube, item, new, quota)

        log("이번 실행의 이동을 마쳤음. 유튜브 재생목록을 새로고침해서 확인하면 됨.")
        log("남은 이동이 있으면 다시 실행하면 현재 순서를 재조회해 이어서 정렬함.")
        return 0

    except HttpError as error:
        if _auth_attempt == 0 and _is_auth_failure(error):
            log("저장된 인증이 거절됨. 로그인 창을 엽니다.")
            return run_sort_session(
                config,
                playlist,
                apply=apply,
                log=log,
                confirm_delete=confirm_delete,
                confirm_moves=confirm_moves,
                interactive=interactive,
                quota=quota,
                _auth_attempt=1,
            )
        log("YouTube API 오류:")
        log(str(error))
        error_text = str(error)
        if "manualSortRequired" in error_text:
            log("재생목록 정렬 설정을 먼저 '수동'으로 변경해야 함.")
        elif "quotaExceeded" in error_text:
            log("오늘 API quota를 다 사용함. 다음 quota 초기화 후 다시 실행하면 됨.")
            return 2
        elif "playlistItemsNotAccessible" in error_text:
            log("로그인한 계정이 이 재생목록을 수정할 권한이 없음.")
        return 1
    except (TemplateError, ValueError, FileNotFoundError) as error:
        log(f"오류: {error}")
        return 1
    except Exception as error:
        log(f"오류: {error}")
        log(traceback.format_exc())
        return 1


def resolve_cli_playlist(config: dict[str, Any], args: list[str]) -> dict[str, Any]:
    playlists = list(config.get("playlists") or [])

    def ephemeral(reference: str) -> dict[str, Any]:
        playlist_id = extract_playlist_id(reference)
        saved = next((item for item in playlists if item.get("id") == playlist_id), None)
        if saved:
            chosen = dict(saved)
            chosen["url"] = chosen.get("url") or reference
            print(f"저장된 재생목록을 사용함: {chosen.get('name') or playlist_id}")
            return chosen
        rule = config["rules"]["DMRV"]
        return {
            "id": playlist_id,
            "name": playlist_id,
            "url": reference,
            "rule": "DMRV",
            "sort_order": list(rule["sort_order"]),
            "unmatched_position": config.get("unmatched_position", "normal"),
        }

    if args:
        return ephemeral(args[0])

    active = str(config.get("active_playlist_id", "")).strip()
    if active:
        found = next((item for item in playlists if item.get("id") == active), None)
        if found:
            print(f"저장된 재생목록을 사용함: {found.get('name') or found.get('id')}")
            return found

    if len(playlists) == 1:
        only = playlists[0]
        print(f"저장된 재생목록을 사용함: {only.get('name') or only.get('id')}")
        return only

    if len(playlists) > 1:
        print("저장된 재생목록:")
        for index, item in enumerate(playlists, start=1):
            print(f"  {index}. {item.get('name') or item.get('id')}")
        raw = input("번호 또는 URL: ").strip()
        if raw.isdigit():
            choice = int(raw)
            if 1 <= choice <= len(playlists):
                return playlists[choice - 1]
        return ephemeral(raw)

    reference = input("재생목록 URL 또는 ID: ").strip()
    return ephemeral(reference)


def run_cli(args: list[str]) -> int:
    print("YouTube 재생목록 정렬")
    try:
        config = load_config()
        playlist = resolve_cli_playlist(config, args)
        apply = not bool(config.get("dry_run", True))

        def confirm_delete(count: int) -> bool:
            answer = input(
                f"위 {count}개 항목을 재생목록에서 제거할까요? 정확히 DELETE 입력: "
            ).strip()
            return answer == "DELETE"

        def confirm_moves(count: int) -> bool:
            answer = input(f"실제로 {count}개 항목을 이동할까요? 정확히 YES 입력: ").strip()
            return answer == "YES"

        meter = QuotaMeter()
        code = run_sort_session(
            config,
            playlist,
            apply=apply,
            log=print,
            confirm_delete=confirm_delete,
            confirm_moves=confirm_moves,
            quota=meter,
        )
        print(meter.text())
        return code
    except KeyboardInterrupt:
        print("사용자가 중단함. 다시 실행하면 현재 상태부터 재계산함.")
        return 130
    except Exception as error:
        print(f"오류: {error}")
        return 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args == ["--gui"]:
        print("창을 엽니다. 이 콘솔은 로그인과 오류 확인용으로 남겨 둡니다.")
        from gui import launch

        launch()
        return 0
    if args[0] == "--cli":
        args = args[1:]
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
