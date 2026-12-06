# YouTube DJMAX 재생목록 자동 정렬기

English: [README.md](README.md)

재생목록 전체를 읽고 다음 기준으로 자동 정렬합니다.

1. 곡명 가나다/알파벳순
2. 버튼 수: `4B → 5B → 6B → 8B`
3. 난이도: `NM → HD → MX → SC`
4. 레벨 숫자

제목 형식은 `4B`, `5B`, `6B`, `8B` 바로 뒤에 `NM`, `HD`, `MX`, `SC`가 있으면 인식합니다.

예시:
`End of the Moonlight 5B MX`

---

## 주의

- 반드시 본인이 수정 권한을 가진 재생목록이어야 합니다.
- YouTube에서 해당 재생목록 정렬 방식을 **수동**으로 설정해야 합니다.
- 프로그램은 처음에 `dry_run: true`로 실행되어 실제로 수정하지 않습니다.
- `playlistItems.update` 한 번당 quota 50을 사용합니다.
- 기본 설정은 한 번 실행할 때 최대 190회 이동합니다.
- 프로그램이 중간에 중단돼도 다시 실행하면 현재 재생목록을 다시 읽고 남은 정렬만 계산합니다.

---

## 1. Python 설치

Python 3.10 이상을 설치합니다.

설치할 때 Windows에서는 `Add python.exe to PATH`를 체크합니다.

확인:

```bat
python --version
```

---

## 2. Google Cloud 최초 설정

1. Google Cloud Console에서 프로젝트를 하나 만듭니다.
2. `YouTube Data API v3`를 검색해 활성화합니다.
3. OAuth 동의 화면을 설정합니다.
4. 앱 게시 상태가 테스트라면 본인의 Google 계정을 테스트 사용자로 추가합니다.
5. 사용자 인증 정보에서 `OAuth 클라이언트 ID`를 만듭니다.
6. 애플리케이션 유형은 **데스크톱 앱**으로 선택합니다.
7. JSON을 다운로드합니다.
8. 다운로드한 파일 이름을 정확히 `client_secret.json`으로 바꿉니다.
9. 이 프로그램의 `main.py`와 같은 폴더에 넣습니다.

`client_secret.json`과 자동 생성되는 `token.json`은 타인에게 공유하면 안 됩니다.

---

## 3. 설치

`setup.bat`을 더블클릭하거나 터미널에서 실행합니다.

```bat
setup.bat
```

직접 설치하려면:

```bat
python -m pip install -r requirements.txt
```

---

## 4. 첫 미리보기 실행

`run.bat`을 더블클릭합니다.

처음 실행하면 브라우저가 열리고 Google 로그인을 요청합니다.

재생목록 URL을 입력하면 다음 파일이 만들어집니다.

```text
backups/날짜_current.csv
backups/날짜_target.csv
```

- `current.csv`: 현재 재생목록 순서
- `target.csv`: 프로그램이 만들 목표 순서

기본값은 미리보기 모드이므로 YouTube 재생목록은 변경되지 않습니다.

---

## 5. 실제 정렬 실행

`config.json`을 메모장으로 열고:

```json
"dry_run": true
```

를 다음처럼 바꿉니다.

```json
"dry_run": false
```

그 후 `run.bat`을 다시 실행합니다.

실제 변경 직전에 `YES`를 정확히 입력해야 진행됩니다.

---

## config.json

첫 실행 시 자동 생성됩니다.

```json
{
  "playlist_url_or_id": "",
  "max_moves_per_run": 190,
  "dry_run": true,
  "unmatched_position": "normal",
  "sort_order": [
    "song",
    "button",
    "difficulty",
    "level"
  ]
}
```

### playlist_url_or_id

매번 URL을 입력하기 싫으면 여기에 재생목록 URL 또는 ID를 적습니다.

### max_moves_per_run

한 번 실행할 때 수행할 최대 이동 횟수입니다.

기본값 `190`이면 위치 변경에 최대 약 9,500 quota를 사용합니다.

### unmatched_position

제목 형식을 인식하지 못한 영상의 배치 방식입니다.

- `normal`: 제목 전체를 사용해 일반 정렬
- `first`: 미인식 영상을 맨 앞쪽 그룹에 배치
- `last`: 미인식 영상을 맨 뒤쪽 그룹에 배치

### sort_order

기본값:

```json
["song", "button", "difficulty", "level"]
```

난이도를 버튼 수보다 먼저 정렬하려면:

```json
["song", "difficulty", "button", "level"]
```

---

## 계속 영상이 추가되는 경우

그대로 `run.bat`을 다시 실행하면 됩니다.

프로그램은 매번:

1. 현재 재생목록 전체를 읽습니다.
2. 목표 순서를 계산합니다.
3. 이미 올바른 항목은 건드리지 않습니다.
4. 아래에 새로 추가된 영상 등 필요한 항목만 목표 위치로 올립니다.

재생목록 전체를 매번 다시 쓰는 방식이 아닙니다.

---

## 문제 해결

### `manualSortRequired`

YouTube 재생목록의 정렬 옵션을 `수동`으로 바꿔야 합니다.

### `quotaExceeded`

당일 API quota를 다 사용한 상태입니다. 다음 quota 초기화 후 다시 실행하면 현재 상태부터 이어집니다.

### `playlistItemsNotAccessible`

다른 Google 계정으로 로그인했거나 재생목록 수정 권한이 없습니다.

계정을 바꾸려면 프로그램 폴더의 `token.json`을 삭제하고 다시 실행합니다.

### 형식 미인식 영상

실행 로그와 CSV의 `matched` 열에서 확인할 수 있습니다. 제목에 다음 패턴이 있어야 합니다.

```text
4B NM
5B HD
6B MX
8B SC
```



---

## 삭제된 영상 제거와 중복 검사

기본 설정:

```json
{
  "remove_deleted": true,
  "remove_private": false,
  "check_duplicates": true
}
```

### remove_deleted

`true`면 `Deleted video`, `삭제된 동영상` 등으로 표시되는 재생목록 항목을 제거 대상으로 잡습니다.

미리보기 모드에서는 실제로 삭제하지 않습니다.

실행 모드에서는 삭제 직전에 `DELETE`를 정확히 입력해야 합니다.

### remove_private

`true`면 `Private video`, `비공개 동영상`도 제거합니다.

비공개 영상은 나중에 다시 공개될 수 있으므로 기본값은 `false`입니다.

### check_duplicates

같은 `video_id`가 재생목록에 두 번 이상 들어간 경우를 보고합니다.

중복 영상은 자동 삭제하지 않습니다. 제목만 같은 서로 다른 영상도 삭제하지 않습니다.
