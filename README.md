# YouTube DJMAX Playlist Sorter

한국어: [README.ko.md](README.ko.md)

The built-in rule is named `DMRV`. It reads an entire playlist and sorts it by:

1. Title (alphabetical / natural order)
2. Button count: `4B → 5B → 6B → 8B`
3. Difficulty: `NM → HD → MX → SC`
4. Level number

A title is recognized when `4B`, `5B`, `6B`, or `8B` is immediately followed by `NM`, `HD`, `MX`, or `SC`. An optional `/level` may follow the difficulty.

Examples:

- `End of the Moonlight 5B MX`
- `Megingjord 4B NM/7 PERFECT PLAY【DJMAX RESPECT V】`

If a title contains more than one chart token, the last one is used. The text on the `{title}` side of the rule is the title. Levels such as `13`, `13.5`, and `13+` stay distinct: `13 < 13.5 < 13+ < 14`.

Other playlists can use a different rule and a different sort priority. See [Rules](#rules).

---

## Warnings

- You must own the playlist, or otherwise have permission to edit it.
- The playlist sort mode in YouTube must be set to **Manual**.
- **미리보기** does not modify the playlist. **정렬 실행** and **전체 정렬** do. `--cli` follows `dry_run`.
- `playlistItems.list` costs 1 quota unit. `playlistItems.delete` and `playlistItems.update` cost 50 each.
- The default limit is 190 moves per run.
- If a run stops partway through, run it again. It re-reads the playlist and only plans the remaining moves.

---

## 1. Install Python

Install Python 3.10 or newer.

On Windows, check **Add python.exe to PATH** during setup.

Verify:

```bat
python --version
```

---

## 2. First-time Google Cloud setup

1. Create a project in Google Cloud Console.
2. Enable **YouTube Data API v3**.
3. Configure the OAuth consent screen.
4. If the app is in Testing, add your own Google account as a test user.
5. Create an **OAuth client ID**.
6. Choose **Desktop app** as the application type.
7. Download the JSON file.
8. Rename it exactly to `client_secret.json`.
9. Place it in the same folder as `main.py`.

Do not share `client_secret.json` or the generated `token.json`.

---

## 3. Install dependencies

Double-click `setup.bat`, or run it from a terminal:

```bat
setup.bat
```

To install manually:

```bat
python -m pip install -r requirements.txt
```

---

## 4. Open the window

Double-click `run.bat`.

The window has two tabs:

- **재생목록**: save playlists, assign a rule, set sort priority, preview, and run
- **규칙**: edit a rule as blocks instead of editing the template text

Select a playlist and press **미리보기**. Ctrl or Shift selects several, and preview runs only those. The first run opens a browser and asks you to sign in with Google.

The program writes:

```text
backups/date_current.csv
backups/date_target.csv
```

- `current.csv`: the playlist order as it is now
- `target.csv`: the order the program would produce

**미리보기** does not change the YouTube playlist. The estimated quota used since the window opened is shown under the buttons. The CSV includes the parsed fields (`parsed_title`, `button`, `difficulty`, `level`).

The terminal flow is still available:

```bat
python main.py --cli
```

---

## 5. Apply the sort

**정렬 실행** changes the selected playlists. **전체 정렬** sorts every saved playlist that has a URL, from the top of the list.

You must type `YES` exactly before any real move is applied. Removing deleted videos requires `DELETE`.

`--cli` still reads `dry_run` in `config.json`. `"dry_run": false` applies the sort from the terminal.

---

## config.json

Created when you save from the window, or on the first `--cli` run. See also `config.example.json`.

An older file that only has `playlist_url_or_id` and `sort_order` still loads. `song` in a sort list is treated as `title`.

```json
{
  "max_moves_per_run": 190,
  "dry_run": true,
  "remove_deleted": true,
  "remove_private": false,
  "check_duplicates": true,
  "unmatched_position": "normal",
  "active_playlist_id": "",
  "rules": {
    "DMRV": {
      "template": "{title} {button:4B|5B|6B|8B} {difficulty:NM|HD|MX|SC}[/{level}] [PERFECT PLAY【DJMAX RESPECT V】]",
      "sort_order": ["title", "button", "difficulty", "level"]
    }
  },
  "playlists": []
}
```

### playlists

Each saved playlist has:

- `url`: playlist URL or ID
- `rule`: name of a rule in `rules`
- `sort_order`: comparison order for that playlist. This can differ from the rule's default.
- `unmatched_position`: where to place videos that do not match the rule

`active_playlist_id` is the playlist selected in the window.

### max_moves_per_run

Maximum number of moves in one run.

The default `190` uses up to about 9,500 quota units on position updates.

### unmatched_position

Where to place videos whose titles do not match the rule.

- `normal`: sort them by the full title
- `first`: group unrecognized videos at the front
- `last`: group unrecognized videos at the end

A playlist value overrides this global fallback.

### sort_order

Default:

```json
["title", "button", "difficulty", "level"]
```

To sort by difficulty before button count:

```json
["title", "difficulty", "button", "level"]
```

The names are the fields in that playlist's rule. Titles are compared case-insensitively, with numbers in natural order (`Song 2` before `Song 10`). When two items share the same sort key, their existing order is kept.

### remove_deleted

When `true`, playlist items shown as `Deleted video` or `삭제된 동영상` are marked for removal.

Preview mode does not delete them. In a real run, you must type `DELETE` exactly before anything is removed.

### remove_private

When `true`, items shown as `Private video` or `비공개 동영상` are also removed.

Private videos can become public again later, so the default is `false`.

### check_duplicates

Reports cases where the same `video_id` appears more than once.

Duplicates are not deleted automatically. Different videos that only share a title are not treated as duplicates.

---

## Rules

A rule is a picture of the title. Blocks become a template string, which is what `config.json` stores.

| Block | Meaning |
| --- | --- |
| `{title}` | Free text. The chart token is not part of the title. Only one title block is allowed. |
| `{button:4B\|5B\|6B\|8B}` | One of these values, sorted in the written order. |
| `{level}` | Numeric level: `13 < 13.5 < 13+ < 14`. |
| `{level:1~30\|♪1~♪10}` | One scale in two tiers. `30` comes before `♪1`, and `♪2` comes before `♪10`. |
| `{level:♪\|♪♪\|♪♪♪}` | Symbol list, in the written order. |
| `{level:count(♪)}` | More copies of the symbol sort later. |
| `[...]` | Optional text or field. |

Spaces in the template match any amount of whitespace. A chart token inside the title does not steal the match: with `{title}` first, the last valid token is used.

Chart-first titles put the title block at the end:

```text
{button:4B|5B|6B|8B} {difficulty:NM|HD|MX|SC}[/{level}] {title}
```

`4B NM / End of the Moonlight` then keeps `End of the Moonlight` as the title. Sort priority is separate, so this can still sort by `title` first.

The **규칙** tab edits these blocks directly. **문자열로 편집** is there for a template the block editor does not show. **제목 시험** shows how one title is split. Unknown JSON keys on a rule or playlist are kept.

---

## When videos keep being added

Run `run.bat` again.

Each run:

1. Reads the whole playlist.
2. Computes the target order.
3. Leaves items that are already in place untouched.
4. Moves only the items that need to move, such as videos newly added at the bottom.

It does not rewrite the entire playlist on every run.

---

## Troubleshooting

### `manualSortRequired`

Set the YouTube playlist sort option to **Manual**.

### `quotaExceeded`

The daily API quota is used up. After the quota resets, run the program again. It continues from the current playlist state.

### `playlistItemsNotAccessible`

You signed in with a different Google account, or that account cannot edit the playlist.

To switch accounts, delete `token.json` in the program folder and run again.

### Unrecognized titles

Check the run log and the `matched` column in the CSV files. For the default DMRV rule, the title needs a pattern like:

```text
4B NM
5B HD
6B MX
8B SC
```

An optional level may be attached, for example `4B NM/7`. Unrecognized videos are sorted by the full title.
