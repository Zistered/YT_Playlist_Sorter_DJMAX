from __future__ import annotations

import csv
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


APP_DIR = Path(__file__).resolve().parent
CLIENT_SECRET_FILE = APP_DIR / "client_secret.json"
TOKEN_FILE = APP_DIR / "token.json"
CONFIG_FILE = APP_DIR / "config.json"
BACKUP_DIR = APP_DIR / "backups"

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

DEFAULT_CONFIG = {
    "playlist_url_or_id": "",
    "max_moves_per_run": 190,
    "dry_run": True,
    "unmatched_position": "normal",
    "sort_order": ["song", "button", "difficulty", "level"],
}

BUTTON_ORDER = {"4B": 0, "5B": 1, "6B": 2, "8B": 3}
DIFFICULTY_ORDER = {"NM": 0, "HD": 1, "MX": 2, "SC": 3}

# 제목 안에서 버튼 표기 바로 뒤에 붙은 난이도를 찾음
CHART_PATTERN = re.compile(
    r"(?P<button>[4568]B)\s*(?P<difficulty>NM|HD|MX|SC)"
    r"(?:\s*/\s*(?P<level>\d+))?",
    re.IGNORECASE,
)


@dataclass
class PlaylistItem:
    playlist_item_id: str
    video_id: str
    title: str
    position: int
    channel_id: str
    playlist_id: str


@dataclass
class ParsedTitle:
    song: str
    button: str | None
    difficulty: str | None
    level: int | None
    matched: bool


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def natural_key(value: str) -> tuple:
    """대소문자를 무시하고 숫자는 자연 정렬함 ( Song 2 < Song 10 )"""
    value = normalize_text(value).casefold()
    parts = re.split(r"(\d+)", value)
    return tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts if part)


def parse_title(title: str) -> ParsedTitle:
    normalized = normalize_text(title)
    matches = list(CHART_PATTERN.finditer(normalized))

    if not matches:
        return ParsedTitle(
            song=normalized,
            button=None,
            difficulty=None,
            level=None,
            matched=False,
        )

    # 곡명에 우연히 "4B" 같은 문자열이 들어가도 마지막 유효 패턴을 사용함
    match = matches[-1]
    song = normalized[: match.start()].strip()
    song = re.sub(r"[\s\-_|/·•:：]+$", "", song).strip()

    return ParsedTitle(
        song=song or normalized,
        button=match.group("button").upper(),
        difficulty=match.group("difficulty").upper(),
        level=int(match.group("level")) if match.group("level") else None,
        matched=True,
    )


def make_sort_key(item: PlaylistItem, config: dict[str, Any]) -> tuple:
    parsed = parse_title(item.title)

    fields = {
        "song": natural_key(parsed.song),
        "button": BUTTON_ORDER.get(parsed.button, 99),
        "difficulty": DIFFICULTY_ORDER.get(parsed.difficulty, 99),
        "level": parsed.level if parsed.level is not None else 999,
    }

    key: list[Any] = []
    for field in config.get("sort_order", DEFAULT_CONFIG["sort_order"]):
        if field not in fields:
            raise ValueError(f"config.json의 sort_order에 알 수 없는 값이 있음: {field}")
        key.append(fields[field])

    unmatched_position = config.get("unmatched_position", "normal")
    if unmatched_position == "first":
        key.insert(0, 0 if not parsed.matched else 1)
    elif unmatched_position == "last":
        key.insert(0, 1 if not parsed.matched else 0)
    elif unmatched_position != "normal":
        raise ValueError("unmatched_position은 normal, first, last 중 하나여야 함")

    # 완전히 같은 정렬 키에서는 기존 순서 유지
    key.extend((natural_key(item.title), item.position))
    return tuple(key)


def extract_playlist_id(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("재생목록 URL 또는 ID가 비어 있음")

    if "://" not in value:
        return value

    parsed = urlparse(value)
    playlist_id = parse_qs(parsed.query).get("list", [None])[0]
    if not playlist_id:
        raise ValueError("URL에서 list= 재생목록 ID를 찾지 못함")
    return playlist_id


def load_config() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        CONFIG_FILE.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"config.json을 생성함: {CONFIG_FILE}")

    with CONFIG_FILE.open("r", encoding="utf-8") as file:
        config = json.load(file)

    merged = DEFAULT_CONFIG.copy()
    merged.update(config)
    return merged


def get_youtube_client():
    if not CLIENT_SECRET_FILE.exists():
        raise FileNotFoundError(
            "client_secret.json이 없음.\n"
            "README의 '최초 설정'을 따라 OAuth 데스크톱 앱 JSON을 이 폴더에 넣어야 함."
        )

    credentials = None

    if TOKEN_FILE.exists():
        credentials = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())

    if not credentials or not credentials.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), SCOPES)
        credentials = flow.run_local_server(port=0, open_browser=True)

    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def fetch_playlist_items(youtube, playlist_id: str) -> list[PlaylistItem]:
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
        print(f"\r재생목록 읽는 중: {len(result)}개", end="", flush=True)

        if not page_token:
            break

    print()
    result.sort(key=lambda item: item.position)
    return result


def write_backup(items: list[PlaylistItem], sorted_items: list[PlaylistItem]) -> tuple[Path, Path]:
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    current_path = BACKUP_DIR / f"{stamp}_current.csv"
    target_path = BACKUP_DIR / f"{stamp}_target.csv"

    def write(path: Path, rows: list[PlaylistItem]) -> None:
        with path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(
                ["position_1based", "title", "video_id", "playlist_item_id", "matched"]
            )
            for index, item in enumerate(rows, start=1):
                writer.writerow(
                    [
                        index,
                        item.title,
                        item.video_id,
                        item.playlist_item_id,
                        parse_title(item.title).matched,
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
    위에서부터 목표 항목을 찾고, 아래에 있으면 그 위치로 끌어올리는 것과 같은 이동 계획을 만든다.
    기존의 중간 항목은 자동으로 한 칸씩 밀리므로 따로 수정하지 않는다.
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


def update_position(youtube, item: PlaylistItem, new_position: int) -> None:
    # snippet 파트를 업데이트할 때 필요한 식별 필드를 함께 전달한다.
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


def explain_unmatched(items: list[PlaylistItem]) -> None:
    unmatched = [item for item in items if not parse_title(item.title).matched]
    if not unmatched:
        return

    print(f"\n형식 미인식 영상: {len(unmatched)}개")
    for item in unmatched[:10]:
        print(f"  - {item.title}")
    if len(unmatched) > 10:
        print(f"  ... 외 {len(unmatched) - 10}개")
    print("미인식 영상은 제목 전체를 기준으로 정렬됨.")


def print_move_preview(moves: list[tuple[PlaylistItem, int, int]], limit: int = 30) -> None:
    if not moves:
        print("\n이미 목표 순서와 일치함. 변경할 항목 없음.")
        return

    print(f"\n필요한 이동: {len(moves)}회 (예상 update quota: {len(moves) * 50})")
    for number, (item, old, new) in enumerate(moves[:limit], start=1):
        parsed = parse_title(item.title)
        chart = (
            f"{parsed.button} {parsed.difficulty}"
            if parsed.button and parsed.difficulty
            else "형식 미인식"
        )
        print(f"{number:>3}. {old + 1:>4} → {new + 1:<4} [{chart}] {item.title}")

    if len(moves) > limit:
        print(f"... 외 {len(moves) - limit}회")


def main() -> int:
    print("YouTube DJMAX 재생목록 자동 정렬기")
    print("정렬: 곡명 → 4B/5B/6B/8B → NM/HD/MX/SC → 레벨\n")

    try:
        config = load_config()

        configured_value = str(config.get("playlist_url_or_id", "")).strip()
        if configured_value:
            playlist_value = configured_value
            print("config.json의 재생목록을 사용함.")
        else:
            playlist_value = input("재생목록 URL 또는 ID: ").strip()

        playlist_id = extract_playlist_id(playlist_value)
        youtube = get_youtube_client()

        current_items = fetch_playlist_items(youtube, playlist_id)
        if not current_items:
            print("재생목록이 비어 있거나 접근할 수 없음.")
            return 1

        target_items = sorted(
            current_items,
            key=lambda item: make_sort_key(item, config),
        )

        current_backup, target_backup = write_backup(current_items, target_items)
        moves = calculate_moves(current_items, target_items)

        print(f"총 영상 수: {len(current_items)}개")
        print(f"현재 순서 백업: {current_backup}")
        print(f"목표 순서 미리보기: {target_backup}")
        explain_unmatched(current_items)
        print_move_preview(moves)

        if not moves:
            return 0

        max_moves = int(config.get("max_moves_per_run", 190))
        max_moves = max(0, max_moves)
        scheduled_moves = moves[:max_moves]

        if len(moves) > max_moves:
            print(
                f"\n이번 실행에서는 최대 {max_moves}회만 이동함. "
                f"나머지는 다음 실행 때 현재 상태를 다시 읽고 이어서 처리함."
            )

        dry_run = bool(config.get("dry_run", True))
        if dry_run:
            print(
                "\n현재 config.json의 dry_run이 true라 실제 변경은 하지 않았음.\n"
                "목표 CSV를 확인한 뒤 dry_run을 false로 바꾸고 다시 실행하면 됨."
            )
            return 0

        answer = input(
            f"\n실제로 {len(scheduled_moves)}개 항목을 이동할까요? "
            "정확히 YES 입력: "
        ).strip()
        if answer != "YES":
            print("취소함.")
            return 0

        print()
        for number, (item, old, new) in enumerate(scheduled_moves, start=1):
            print(
                f"[{number}/{len(scheduled_moves)}] "
                f"{old + 1} → {new + 1}: {item.title}"
            )
            update_position(youtube, item, new)

        print(
            "\n이번 실행의 이동 완료. 유튜브 재생목록을 새로고침해서 확인하면 됨.\n"
            "남은 이동이 있으면 프로그램을 다시 실행하면 현재 순서를 재조회해 이어서 정렬함."
        )
        return 0

    except HttpError as error:
        print("\nYouTube API 오류:")
        print(error)

        error_text = str(error)
        if "manualSortRequired" in error_text:
            print("재생목록 정렬 설정을 먼저 '수동'으로 변경해야 함.")
        elif "quotaExceeded" in error_text:
            print("오늘 API quota를 다 사용함. 다음 quota 초기화 후 다시 실행하면 됨.")
        elif "playlistItemsNotAccessible" in error_text:
            print("로그인한 계정이 이 재생목록을 수정할 권한이 없음.")
        return 1

    except KeyboardInterrupt:
        print("\n사용자가 중단함. 다시 실행하면 현재 상태부터 재계산함.")
        return 130

    except Exception as error:
        print(f"\n오류: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
