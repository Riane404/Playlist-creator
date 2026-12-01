#!/usr/bin/env python3
"""General TXT-playlist importer for YouTube Music using ytmusicapi.

Every .txt file in the configured input folder is treated as one playlist.
The source files are read-only; search matches are reviewed in CSV before import.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

try:
    import ytmusicapi
    from ytmusicapi import YTMusic
except ImportError:
    ytmusicapi = None  # type: ignore[assignment]
    YTMusic = None  # type: ignore[assignment,misc]

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.json"
AUTH_FILE = HERE / "browser.json"
CANDIDATE_COUNT = 5
BATCH_SIZE = 50
SEPARATORS = (" - ", " – ", " — ", " · ")
BASE_FIELDS = [
    "track_key", "artist", "title", "original_entry", "appears_in",
    "search_query", "search_status", "suggested_result", "suggested_score",
    "title_similarity", "artist_similarity", "auto_match",
    "selected_result", "selected_video_id", "approved",
]
CANDIDATE_FIELDS: list[str] = []
for index in range(1, CANDIDATE_COUNT + 1):
    CANDIDATE_FIELDS.extend([
        f"candidate_{index}_video_id", f"candidate_{index}_title",
        f"candidate_{index}_artist", f"candidate_{index}_album",
        f"candidate_{index}_duration", f"candidate_{index}_url",
    ])
FIELDNAMES = BASE_FIELDS + CANDIDATE_FIELDS


def require_package() -> None:
    if ytmusicapi is None or YTMusic is None:
        raise SystemExit("ytmusicapi is not installed. Run: py -m pip install -r requirements.txt")


def load_config() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        return {
            "input_dir": "../Playlists", "line_format": "title-artist",
            "recursive": False, "strip_numeric_prefix": True,
            "exclude_files": ["README.txt"], "privacy": "PRIVATE",
            "request_delay_seconds": 0.35, "batch_size": 50,
            "preserve_duplicates": True,
            "must_be_complete_playlists": [],
        }
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"Could not read {CONFIG_FILE}: {exc}")
    if not isinstance(data, dict):
        raise SystemExit("config.json must contain a JSON object")
    return data


def resolve_options(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config()
    configured_input = Path(str(config.get("input_dir", "../Playlists")))
    if not configured_input.is_absolute():
        configured_input = (HERE / configured_input).resolve()
    input_dir = Path(args.input_dir).expanduser().resolve() if args.input_dir else configured_input
    line_format = args.line_format or str(config.get("line_format", "title-artist"))
    if line_format not in {"title-artist", "artist-title", "title-only"}:
        raise SystemExit("line format must be title-artist, artist-title, or title-only")
    if not input_dir.is_dir():
        raise SystemExit(f"Input directory does not exist: {input_dir}")
    recursive = bool(args.recursive or config.get("recursive", False))
    strip_numeric_prefix = bool(config.get("strip_numeric_prefix", True))
    exclude = {str(x).casefold() for x in config.get("exclude_files", ["README.txt"])}
    delay = getattr(args, "delay", None)
    if delay is None:
        delay = float(config.get("request_delay_seconds", 0.35))
    batch_size = int(config.get("batch_size", BATCH_SIZE))
    batch_size = max(1, min(batch_size, 100))
    preserve_duplicates = bool(config.get("preserve_duplicates", True))
    must_complete = {str(x).casefold() for x in config.get("must_be_complete_playlists", [])}
    if args.workspace:
        workspace = Path(args.workspace).expanduser().resolve()
    else:
        digest = hashlib.sha256((str(input_dir) + "|" + line_format).encode("utf-8")).hexdigest()[:10]
        workspace = HERE / "workspaces" / f"{input_dir.name}-{digest}"
    workspace.mkdir(parents=True, exist_ok=True)
    return {
        "input_dir": input_dir, "line_format": line_format, "recursive": recursive,
        "strip_numeric_prefix": strip_numeric_prefix, "exclude_files": exclude,
        "delay": max(0.0, float(delay)), "batch_size": batch_size,
        "preserve_duplicates": preserve_duplicates, "must_complete": must_complete,
        "workspace": workspace,
        "review_file": workspace / "ytmusic_matches.csv",
        "state_file": workspace / "created_playlists.json",
        "privacy": getattr(args, "privacy", None) or str(config.get("privacy", "PRIVATE")),
    }


def normalize(value: str) -> str:
    value = (value or "").casefold()
    value = re.sub(r"\([^)]*\)|\[[^]]*\]", " ", value)
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def track_key(artist: str, title: str) -> str:
    return hashlib.sha1(f"{normalize(artist)}\t{normalize(title)}".encode("utf-8")).hexdigest()


def parse_line(line: str, line_format: str) -> tuple[str, str]:
    """Return (artist, title). Default input convention is 'Title - Artist'."""
    line = line.strip().lstrip("\ufeff")
    line = re.sub(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", "", line)
    if not line:
        return "", ""
    if line_format == "title-only":
        return "", line
    found = None
    for separator in SEPARATORS:
        if separator in line:
            # The final separator is the delimiter; this keeps ordinary hyphens
            # inside many song titles intact.
            left, right = line.rsplit(separator, 1)
            found = (left.strip(), right.strip())
            break
    if found is None:
        # Accommodate source-list entries such as "A time for us -" where
        # the artist field was deliberately left blank after the separator.
        trailing = re.match(r"^(.*?)\s+-\s*$", line)
        if trailing:
            return "", trailing.group(1).strip()
        return "", line
    left, right = found
    if not right:
        return "", left
    if line_format == "title-artist":
        return right, left
    return left, right


def display_playlist_name(path: Path, input_dir: Path, strip_prefix: bool) -> str:
    try:
        relative = path.relative_to(input_dir)
        name = str(relative.with_suffix(""))
    except ValueError:
        name = path.stem
    if strip_prefix:
        name = re.sub(r"^\d{2}\s+", "", name)
    return name.replace("\\", " / ")


def read_playlist_file(path: Path, line_format: str) -> list[tuple[str, str, str]]:
    tracks: list[tuple[str, str, str]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            artist, title = parse_line(line, line_format)
            if title:
                tracks.append((artist, title, line))
    return tracks


def load_playlists(options: dict[str, Any]) -> list[tuple[str, list[tuple[str, str, str]]]]:
    source = options["input_dir"]
    iterator = source.rglob("*.txt") if options["recursive"] else source.glob("*.txt")
    files = [p for p in iterator if not p.name.startswith(".") and p.name.casefold() not in options["exclude_files"]]
    files.sort(key=lambda p: str(p.relative_to(source)).casefold())
    playlists = []
    seen_names: set[str] = set()
    for path in files:
        name = display_playlist_name(path, source, options["strip_numeric_prefix"])
        if name.casefold() in seen_names:
            raise SystemExit(f"Two files produce the same playlist title: {name}")
        seen_names.add(name.casefold())
        tracks = read_playlist_file(path, options["line_format"])
        if tracks:
            playlists.append((name, tracks))
    if not playlists:
        raise SystemExit(f"No non-empty .txt playlist files found in {source}")
    return playlists


def artist_names(result: dict[str, Any]) -> str:
    artists = result.get("artists") or []
    names = [a.get("name", "") for a in artists if isinstance(a, dict) and a.get("name")]
    if not names and result.get("artist"):
        return str(result.get("artist"))
    return ", ".join(names)


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def score_candidate(artist: str, title: str, candidate: dict[str, Any]) -> tuple[float, float, float]:
    title_sim = similarity(title, str(candidate.get("title", "")))
    artist_sim = similarity(artist, artist_names(candidate)) if artist else 0.0
    score = 0.78 * title_sim + 0.22 * artist_sim if artist else title_sim
    return score, title_sim, artist_sim


def candidate_fields(candidate: dict[str, Any], index: int) -> dict[str, str]:
    video_id = str(candidate.get("videoId") or "")
    album = candidate.get("album") or {}
    album_name = album.get("name", "") if isinstance(album, dict) else str(album or "")
    return {
        f"candidate_{index}_video_id": video_id,
        f"candidate_{index}_title": str(candidate.get("title") or ""),
        f"candidate_{index}_artist": artist_names(candidate),
        f"candidate_{index}_album": str(album_name),
        f"candidate_{index}_duration": str(candidate.get("duration") or ""),
        f"candidate_{index}_url": f"https://music.youtube.com/watch?v={video_id}" if video_id else "",
    }


def read_review(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["track_key"]: row for row in csv.DictReader(handle) if row.get("track_key")}


def write_review(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in FIELDNAMES})
    temp.replace(path)


def scan(args: argparse.Namespace) -> None:
    require_package()
    options = resolve_options(args)
    playlists = load_playlists(options)
    unique: dict[str, dict[str, str]] = {}
    appearances: dict[str, list[str]] = defaultdict(list)
    total_playlist_entries = 0
    for playlist_name, tracks in playlists:
        total_playlist_entries += len(tracks)
        for artist, title, original in tracks:
            key = track_key(artist, title)
            unique.setdefault(key, {"artist": artist, "title": title, "original_entry": original})
            if playlist_name not in appearances[key]:
                appearances[key].append(playlist_name)

    review_path: Path = options["review_file"]
    old_rows = read_review(review_path)
    ytmusic = YTMusic()
    results: list[dict[str, str]] = []
    total = len(unique)
    print(f"Source folder: {options['input_dir']}")
    print(f"Found {len(playlists)} playlist files, {total_playlist_entries} entries, {total} unique search queries.")
    print("Searching public YouTube Music catalogue only. No playlists will be created or changed.\n")

    for position, (key, track) in enumerate(unique.items(), start=1):
        previous = old_rows.get(key, {})
        row = {field: "" for field in FIELDNAMES}
        row.update({
            "track_key": key, "artist": track["artist"], "title": track["title"],
            "original_entry": track["original_entry"],
            "appears_in": " | ".join(appearances[key]),
            "search_query": f"{track['title']} {track['artist']}".strip(),
        })
        has_cache = bool(previous.get("candidate_1_video_id") or previous.get("search_status") == "NO_RESULTS")
        if has_cache and not args.refresh:
            row.update(previous)
            row["appears_in"] = " | ".join(appearances[key])
            results.append(row)
            print(f"[{position}/{total}] Cached: {track['title']} — {track['artist']}")
            continue

        query = row["search_query"]
        try:
            candidates = ytmusic.search(query, filter="songs", limit=CANDIDATE_COUNT)
            candidates = [candidate for candidate in candidates if candidate.get("videoId")]
            if not candidates and track["artist"]:
                candidates = ytmusic.search(track["title"], filter="songs", limit=CANDIDATE_COUNT)
                candidates = [candidate for candidate in candidates if candidate.get("videoId")]
                row["search_query"] += " [title-only fallback]"
            status = "OK" if candidates else "NO_RESULTS"
        except Exception as exc:
            candidates = []
            status = f"SEARCH_ERROR: {type(exc).__name__}: {exc}"
        scored = sorted(
            (score_candidate(track["artist"], track["title"], candidate) + (candidate,) for candidate in candidates),
            key=lambda item: item[0], reverse=True,
        )
        row["search_status"] = status
        if scored:
            best_score, best_title, best_artist, best = scored[0]
            row.update({
                "suggested_result": "1", "suggested_score": f"{best_score:.3f}",
                "title_similarity": f"{best_title:.3f}", "artist_similarity": f"{best_artist:.3f}",
            })
            exact_title = normalize(track["title"]) == normalize(str(best.get("title", "")))
            row["auto_match"] = "YES" if track["artist"] and exact_title and best_artist >= 0.82 else "REVIEW"
            for i, item in enumerate(scored[:CANDIDATE_COUNT], start=1):
                row.update(candidate_fields(item[3], i))
        results.append(row)
        if position % 10 == 0 or position == total:
            write_review(review_path, results)
        print(f"[{position}/{total}] {status}: {track['title']} — {track['artist']}")
        if options["delay"]:
            time.sleep(options["delay"])
    write_review(review_path, results)
    auto_count = sum(row.get("auto_match") == "YES" for row in results)
    no_results = sum(row.get("search_status") == "NO_RESULTS" for row in results)
    print("\nScan complete.")
    print(f"Review CSV: {review_path}")
    print(f"Conservative exact suggestions: {auto_count}; no results: {no_results}")
    print("Review candidates, then set approved=YES and selected_result=1..5 for each track you accept.")


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"playlists": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("playlists"), dict):
            raise ValueError("Unexpected state structure")
        return data
    except Exception as exc:
        raise SystemExit(f"Could not read import state {path}: {exc}")


def save_state(path: Path, state: dict[str, Any]) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def load_review_mapping(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        raise SystemExit(f"Match review file not found: {path}. Run scan first.")
    return read_review(path)


def resolve_video_id(row: dict[str, str] | None, auto_exact: bool) -> str:
    if not row:
        return ""
    if (row.get("approved") or "").strip().casefold() in {"yes", "y", "true", "1"}:
        manual_id = (row.get("selected_video_id") or "").strip()
        if manual_id:
            return manual_id
        selected = (row.get("selected_result") or "").strip()
        if selected.isdigit() and 1 <= int(selected) <= CANDIDATE_COUNT:
            return (row.get(f"candidate_{int(selected)}_video_id") or "").strip()
        return ""
    if auto_exact and (row.get("auto_match") or "").strip().upper() == "YES":
        selected = (row.get("suggested_result") or "1").strip()
        if selected.isdigit() and 1 <= int(selected) <= CANDIDATE_COUNT:
            return (row.get(f"candidate_{int(selected)}_video_id") or "").strip()
    return ""


def import_playlists(args: argparse.Namespace) -> None:
    require_package()
    options = resolve_options(args)
    if not AUTH_FILE.exists():
        raise SystemExit(f"Authentication file not found: {AUTH_FILE}. Run the auth command first.")
    playlists = load_playlists(options)
    if args.playlist:
        wanted = args.playlist.casefold().strip()
        selected_playlists = [(name, tracks) for name, tracks in playlists if name.casefold() == wanted]
        if not selected_playlists:
            raise SystemExit("Playlist not found. Available: " + ", ".join(name for name, _ in playlists))
    elif args.all:
        selected_playlists = playlists
    else:
        raise SystemExit("Choose --all or --playlist 'Playlist Name'.")

    if args.partial and any(name.casefold() in options["must_complete"] for name, _ in selected_playlists):
        raise SystemExit("Partial import is disabled for a playlist marked must_be_complete_playlists in config.json.")

    mapping = load_review_mapping(options["review_file"])
    plan: list[tuple[str, list[str], int]] = []
    blocked: list[tuple[str, int, int]] = []
    for name, tracks in selected_playlists:
        ids: list[str] = []
        unresolved = 0
        for artist, title, _original in tracks:
            row = mapping.get(track_key(artist, title))
            video_id = resolve_video_id(row, args.auto_exact)
            if video_id:
                ids.append(video_id)
            else:
                unresolved += 1
        if not options["preserve_duplicates"]:
            ids = list(dict.fromkeys(ids))
        if unresolved and not args.partial:
            blocked.append((name, unresolved, len(tracks)))
        elif ids:
            plan.append((name, ids, unresolved))
        else:
            blocked.append((name, unresolved or len(tracks), len(tracks)))

    print("\nImport plan (nothing has been changed yet):")
    for name, ids, unresolved in plan:
        suffix = f"; {unresolved} unresolved/skipped" if unresolved else ""
        print(f"  CREATE/RESUME {name}: {len(ids)} tracks{suffix}")
    if blocked:
        print("\nSkipped because not all tracks are approved/matched:")
        for name, missing, count in blocked:
            print(f"  {name}: {missing}/{count} unresolved")
    if not plan:
        raise SystemExit("No playlists are ready. Review the CSV; no YouTube Music changes made.")

    privacy = options["privacy"]
    if privacy not in {"PRIVATE", "UNLISTED", "PUBLIC"}:
        raise SystemExit("privacy in config.json must be PRIVATE, UNLISTED, or PUBLIC")
    print(f"\nNew playlists will be {privacy}. Existing source files are not modified.")
    if not args.yes and input("Type CREATE to proceed: ").strip() != "CREATE":
        raise SystemExit("Cancelled; no playlists were changed.")

    ytmusic = YTMusic(str(AUTH_FILE))
    state_path: Path = options["state_file"]
    state = load_state(state_path)
    state_playlists: dict[str, Any] = state["playlists"]
    for name, ids, unresolved in plan:
        entry = state_playlists.get(name)
        if entry and entry.get("playlist_id"):
            playlist_id = entry["playlist_id"]
            print(f"\nResuming: {name}")
            remote = ytmusic.get_playlist(playlist_id, limit=None)
            existing_ids = [track.get("videoId") for track in (remote.get("tracks") or []) if track.get("videoId")]
            if len(existing_ids) > len(ids) or existing_ids != ids[:len(existing_ids)]:
                print(f"  STOPPED: existing playlist '{name}' is not an exact prefix of this plan.")
                print("  Nothing was deleted or overwritten. Inspect it manually before retrying.")
                continue
            offset = len(existing_ids)
        else:
            result = ytmusic.create_playlist(
                name, "Created from local TXT playlist files using the general Python playlist importer.",
                privacy_status=privacy,
            )
            playlist_id = result.get("playlistId") or result.get("id") if isinstance(result, dict) else result
            if not isinstance(playlist_id, str) or not playlist_id:
                raise RuntimeError(f"YouTube Music did not return a playlist ID for '{name}': {result}")
            state_playlists[name] = {"playlist_id": playlist_id, "privacy": privacy}
            save_state(state_path, state)
            offset = 0
            print(f"\nCreated: {name} ({privacy.lower()})")

        while offset < len(ids):
            chunk = ids[offset:offset + options["batch_size"]]
            response = ytmusic.add_playlist_items(playlist_id, videoIds=chunk, duplicates=options["preserve_duplicates"])
            if isinstance(response, dict) and response.get("status") not in (None, "STATUS_SUCCEEDED"):
                raise RuntimeError(f"Could not add items to '{name}': {response}")
            offset += len(chunk)
            print(f"  Added {offset}/{len(ids)}")
            time.sleep(0.4)
        final = ytmusic.get_playlist(playlist_id, limit=None)
        final_ids = [track.get("videoId") for track in (final.get("tracks") or []) if track.get("videoId")]
        if final_ids == ids:
            print(f"  VERIFIED: {name} ({len(final_ids)} tracks)")
        else:
            print(f"  WARNING: verification differs for {name}: expected {len(ids)}, got {len(final_ids)}")
    print(f"\nImport state saved to: {state_path}")


def authenticate(_args: argparse.Namespace) -> None:
    require_package()
    if AUTH_FILE.exists() and input("browser.json exists. Replace it? Type YES: ").strip() != "YES":
        print("Keeping existing authentication file.")
        return
    print("\nThis creates browser.json containing your YouTube Music session headers.")
    print("Treat it like a password. Never share it or upload it.\n")
    ytmusicapi.setup(filepath=str(AUTH_FILE))
    if not AUTH_FILE.exists():
        raise SystemExit("Authentication setup did not create browser.json.")
    print(f"Authentication saved locally: {AUTH_FILE}")


def list_playlists(args: argparse.Namespace) -> None:
    options = resolve_options(args)
    playlists = load_playlists(options)
    total = 0
    print(f"Input folder: {options['input_dir']}\n")
    for name, tracks in playlists:
        total += len(tracks)
        print(f"{name}: {len(tracks)} tracks")
    print(f"\nTotal: {len(playlists)} playlist files, {total} track entries.")


def add_source_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input-dir", help="Folder containing one .txt file per playlist; overrides config.json")
    parser.add_argument("--line-format", choices=["title-artist", "artist-title", "title-only"], help="How each line is written; default comes from config.json")
    parser.add_argument("--recursive", action="store_true", help="Also scan subfolders (use carefully if they contain archives)")
    parser.add_argument("--workspace", help="Override the folder used for match CSV and import state")


def main() -> None:
    parser = argparse.ArgumentParser(description="General YouTube Music playlist importer for TXT files.")
    sub = parser.add_subparsers(dest="command", required=True)
    auth_parser = sub.add_parser("auth", help="Set up local browser authentication")
    auth_parser.set_defaults(func=authenticate)
    list_parser = sub.add_parser("list", help="List the playlists and track counts found in the input folder")
    add_source_options(list_parser)
    list_parser.set_defaults(func=list_playlists)
    scan_parser = sub.add_parser("scan", help="Search YouTube Music and create a match-review CSV")
    add_source_options(scan_parser)
    scan_parser.add_argument("--delay", type=float, help="Delay between searches in seconds")
    scan_parser.add_argument("--refresh", action="store_true", help="Search again instead of using cached matches")
    scan_parser.set_defaults(func=scan)
    import_parser = sub.add_parser("import", help="Create playlists from approved matches")
    group = import_parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="Import all .txt files as separate playlists")
    group.add_argument("--playlist", help="Import one playlist by its filename/title")
    add_source_options(import_parser)
    import_parser.add_argument("--auto-exact", action="store_true", help="Use conservative exact-title/artist suggestions marked YES in the CSV")
    import_parser.add_argument("--partial", action="store_true", help="Allow a playlist to import even if some tracks are unresolved")
    import_parser.add_argument("--privacy", choices=["PRIVATE", "UNLISTED", "PUBLIC"], help="Overrides config.json")
    import_parser.add_argument("--yes", action="store_true", help="Skip the final CREATE prompt")
    import_parser.set_defaults(func=import_playlists)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Rerun the same command; the importer checks for partial progress.")
        sys.exit(130)
    except Exception as exc:
        print(f"\nERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("Source TXT files were not modified. Review the error before retrying.", file=sys.stderr)
        sys.exit(1)
