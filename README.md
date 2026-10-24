# m3u-rehome

Repair local playlists after a music folder moves, without silently choosing among duplicate filenames.

Moving `C:\OldMusic` to a new disk breaks absolute M3U references. Replacing paths by basename alone can point to the wrong recording, and deleting missing tracks loses the original playlist. `m3u-rehome` creates a reviewable plan using exact path suffixes, records selected-file hashes, then writes a **new** UTF8 playlist after rechecking the plan. It never moves media or changes the source playlist.

[简体中文](README.zh-CN.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Install and run a real demonstration

Python 3.11+; no runtime dependencies. In a virtual environment:

```sh
git clone https://github.com/KanadeK/m3u-rehome.git
cd m3u-rehome
python -m pip install .
python examples/demo.py
```

The demo generates a real, tiny silent WAV with Python's `wave` module, creates an old Windows-path playlist, plans the relocation, exports a new playlist, reopens the WAV, and verifies duplicate counts plus unchanged source/media hashes. All data is original synthetic material in a temporary directory, removed on exit. No music download or account is needed.

## Rehome your playlist

```sh
m3u-rehome plan old.m3u8 --library NewMusic -o repair.rehome.json
# Review the JSON before applying it.
m3u-rehome apply repair.rehome.json -o mix.repaired.m3u8
```

Replace the paths with your UTF8 playlist and the root of the relocated library. You can use an absolute `--library` path on any drive. Run `python -m m3u_rehome` if the console command is not on PATH. Existing output files, including plans, are refused. There is no force-overwrite option.

The new paths are relative to the **new playlist's parent**, so keeping the playlist beside the relocated music tree makes future moves easier. If the output and media are on different Windows drives, absolute `file:` URIs are emitted. Original comments, `#EXTINF` metadata, line order, duplicate entries, UTF8 BOM, line endings and the final-newline choice are preserved. HTTP(S) and other non-file `scheme://` references are retained verbatim and never fetched.

## Matching and ambiguity

Matching compares path components from right to left, after recognizing `/`, Windows `\`, drive prefixes and percent-encoded `file:` URIs. It picks only the candidate with the longest shared suffix. Two or more equally good candidates are **ambiguous**, even if their bytes happen to be identical.

For example, `Old/Artist/Album/song.wav` prefers `NewMusic/Artist/Album/song.wav` over `NewMusic/Other/Album/song.wav`. `Old/Album/song.wav` ties between them and blocks export. A minimum of two shared components is required by default. A basename-only playlist needs an explicit `--min-suffix 1`, which weakens the matching evidence.

Inspect `entries` in the plan for physical line numbers and candidate paths. Resolve a tie by generating a **new** plan with a specific best candidate:

```sh
m3u-rehome plan old.m3u8 --library NewMusic --map '3=Artist/Album/song.wav' -o reviewed.rehome.json
```

Repeat `--map` for every ambiguous occurrence you want to resolve; duplicate references are independent playlist entries. Mappings outside the best candidate set or to non-entry lines are rejected. A completely renamed/unmatched file requires correcting the source copy or reorganizing the new tree; the tool does not invent a match. Optional `--fold-case` uses Unicode case folding; `--normalize-unicode` compares NFC forms. Both are off by default and may introduce ties.

**A unique suffix is a path heuristic, not proof of recording identity.** A uniquely named wrong recording can still match. Review the selected paths before export. Hashes bind the selected bytes between plan and apply; they do not prove that those bytes equal the unavailable old recording.

## Plans, stale data and output

A plan contains absolute source/library paths, original entry strings (including remote URLs), candidate paths, selected sizes/hashes and matching settings. Treat it as private local data. Default `*.rehome.json` and `*.repaired.m3u8` outputs are gitignored here; use appropriate exclusions in your own repository too. A plan is machine-bound and is not a signed or tamper-proof artifact. Regenerate it after moving the plan, source or library to another machine.

Apply verifies the original playlist hash, accounts for every original entry exactly once, checks local/remote classification, confines selected targets to the library, rejects reparse points, and recomputes each unique selected file's size and SHA256. Missing or ambiguous entries block the entire export. A same-length media edit, changed source or missing selected file also blocks it. No best-effort truncated playlist is produced.

Exit `0`: ready plan or completed export. Exit `1`: written plan needs review, or unresolved plan cannot be exported. Exit `2`: invalid/stale input, unsupported format, I/O or resource limit. `--json` emits one summary object without entry values; full private details remain in the plan file.

## Version 0.1.0 limits

- UTF8 local-file M3U/M3U8 only. Legacy encodings and HLS `#EXT-X-` playlists are rejected. No PLS/XSPF, music-player databases, streaming-service APIs, tag editing or audio fingerprint matching.
- The library is enumerated locally. Any symlink/junction/reparse point, unreadable subtree, non-regular file, or unsupported relative path makes the plan fail rather than hide a possible duplicate. Files with backslashes or line breaks in their names cannot be represented by this portable workflow.
- At most 8 MiB source, 100,000 playlist entries, 100,000 library files, 2,000,000 distinct matching comparisons, and 32 MiB plan/output. Hashing streams media in 1 MiB chunks but must read every selected file fully; runtime scales with selected media bytes. Matching memory scales with file/entry count.
- Use a stable, completed source/library tree and a trusted output directory. Concurrent hostile filesystem mutation is outside the safety model. Output uses exclusive creation; an I/O failure attempts to remove its own incomplete new file. This is not a crash-atomic multi-file transaction.
- Paths and remote references are retained as supplied; the tool does not validate that a media player supports a particular URI scheme. It checks file references, not decoder/playback behavior.

## Alternatives and demand

The [MusicBee community](https://getmusicbee.com/forum/index.php?topic=39002.0) documents the burden of locating missing playlist entries individually. [listFix](https://sourceforge.net/projects/listfix/) is a mature GUI repair option. [beets' playlist plugin](https://github.com/beetbox/beets/blob/master/docs/plugins/playlist.rst) can follow moves made inside its managed library. [rekordbox-playlist-sync](https://github.com/YasiSaps/rekordbox-playlist-sync) handles that application's library. [PlaylistProof](https://github.com/KanadeK/playlistproof) compares cross-catalog export fidelity.

This project focuses on conservative batch **path relocation for an already moved local tree**, without a database or GUI, with explicit ambiguity, preserved duplicate references and stale-plan checks. It does not copy source from those projects or replace their broader features.

## Development and cleanup

```sh
python -m pip install -e . -r requirements-dev.txt
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python -m build
python -m pip uninstall m3u-rehome
```

Delete the plans/new playlists you no longer need. The tool writes no user cache or configuration and never modifies media. Tests use synthetic files and temporary directories. CI checks Python 3.11/3.14 on Windows, Linux and macOS. [MIT license](LICENSE), [third-party notes](THIRD_PARTY.md).
