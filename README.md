# YouTube DJMAX Playlist Sorter

한국어: [README.ko.md](README.ko.md)

Reads an entire playlist and sorts it by:

1. Song title (alphabetical / natural order)
2. Button count: `4B → 5B → 6B → 8B`
3. Difficulty: `NM → HD → MX → SC`
4. Level number

A title is recognized when `4B`, `5B`, `6B`, or `8B` is immediately followed by `NM`, `HD`, `MX`, or `SC`. An optional `/level` may follow the difficulty.

Examples:

- `End of the Moonlight 5B MX`
- `Megingjord 4B NM/7 PERFECT PLAY【DJMAX RESPECT V】`

If a title contains more than one match, the last one is treated as the chart info. Text before that match is the song name.

---

## Warnings

- You must own the playlist, or otherwise have permission to edit it.
- The playlist sort mode in YouTube must be set to **Manual**.
- The program starts with `dry_run: true` and does not modify the playlist.
- Each `playlistItems.update` call costs 50 quota units.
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

## 4. First preview run

Double-click `run.bat`.

The first run opens a browser and asks you to sign in with Google.

Enter a playlist URL. The program writes:

```text
backups/date_current.csv
backups/date_target.csv
```

- `current.csv`: the playlist order as it is now
- `target.csv`: the order the program would produce

The default is preview mode, so the YouTube playlist is not changed.

---

## 5. Apply the sort

Open `config.json` in a text editor and change:

```json
"dry_run": true
```

to:

```json
"dry_run": false
```

Then run `run.bat` again.

You must type `YES` exactly before any real move is applied.

---

## config.json

Created automatically on the first run. See also `config.example.json`.

```json
{
  "playlist_url_or_id": "",
  "max_moves_per_run": 190,
  "dry_run": true,
  "remove_deleted": true,
  "remove_private": false,
  "check_duplicates": true,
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

Set a playlist URL or ID here if you do not want to type it every run.

### max_moves_per_run

Maximum number of moves in one run.

The default `190` uses up to about 9,500 quota units on position updates.

### unmatched_position

Where to place videos whose titles do not match the chart pattern.

- `normal`: sort them by the full title
- `first`: group unrecognized videos at the front
- `last`: group unrecognized videos at the end

### sort_order

Default:

```json
["song", "button", "difficulty", "level"]
```

To sort by difficulty before button count:

```json
["song", "difficulty", "button", "level"]
```

Allowed keys are `song`, `button`, `difficulty`, and `level`.

Song titles are compared case-insensitively, with numbers in natural order (`Song 2` before `Song 10`). When two items share the same sort key, their existing order is kept.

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

Check the run log and the `matched` column in the CSV files. The title needs a pattern like:

```text
4B NM
5B HD
6B MX
8B SC
```

An optional level may be attached, for example `4B NM/7`. Unrecognized videos are sorted by the full title.
