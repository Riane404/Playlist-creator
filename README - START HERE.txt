PYTHON PLAYLIST IMPORTER — GENERAL TXT MODE
===========================================

This tool is NOT tied to this music collection. It imports .txt playlists from any local folder:
- one .txt file = one YouTube Music playlist
- each non-empty line = one track
- default line format is "Song Title - Artist"
- title-only lines are supported
- the source TXT files are never modified

WHAT IT DOES
------------
1. Reads every .txt file in the configured input folder.
2. Searches YouTube Music and writes candidate matches to a CSV review sheet.
3. You approve the result for each track.
4. It creates private playlists only after you explicitly confirm.
5. It adds tracks in safe chunks, resumes interrupted imports, and verifies the final contents.
6. If the same song appears in multiple TXT files, it can be added to each separate playlist.

WHAT IT DOES NOT DO
-------------------
- It does not download audio.
- It does not edit your source text files.
- It does not delete or overwrite existing YouTube Music playlists.
- It does not silently decide ambiguous matches unless you choose the optional --auto-exact flag.

DEFAULT SETUP FOR THIS COLLECTION
---------------------------------
The collection is arranged as:
  ../Playlists/Sort Later.txt
  ../Playlists/<one TXT file per playlist>.txt
  ../Archive/ (not scanned)

The current config.json selects ../Playlists and title-artist format. This is just a default, not a hard-coded requirement.

SUPPORTED LINE FORMATS
----------------------
- title-artist: Song Title - Artist   (the format used by this collection)
- artist-title: Artist - Song Title
- title-only:    Song Title

It also recognises spaced separators such as " - ", " – ", " — ", and " · ". If a line has no recognised separator, it is treated as a title-only entry.

TO USE IT WITH ANOTHER COLLECTION
---------------------------------
Option A — copy config.example.json over config.json, then edit its settings:
  "input_dir": "D:/Music/My Playlists",
  "line_format": "title-artist"

Option B — pass a folder and format on the command line:
  py ytmusic_playlist_importer.py list --input-dir "D:\Music\My Playlists" --line-format title-artist
  py ytmusic_playlist_importer.py scan --input-dir "D:\Music\My Playlists" --line-format title-artist
  py ytmusic_playlist_importer.py import --all --input-dir "D:\Music\My Playlists" --line-format title-artist

If your text files are written "Artist - Song Title", use --line-format artist-title.
If each line contains only a song title, use --line-format title-only.

The tool reads .txt files directly. It does not require Soundiiz formatting, a CSV conversion, or one fixed playlist name. Every .txt file in the selected folder becomes its own playlist. Keep archived drafts outside that folder, or the tool will treat them as playlists too.

WORKFLOW
--------
1 - INSTALL.bat
  Installs ytmusicapi from requirements.txt.

2 - AUTHENTICATE.bat
  Creates browser.json using your logged-in YouTube Music browser session.

3 - LIST PLAYLISTS.bat
  Shows which .txt files will be used and each file's track count. Always run this before scanning.

4 - SCAN MATCHES.bat
  Searches YouTube Music without creating playlists. The CSV is saved under this importer's workspaces folder. Each source folder/format gets its own workspace.

Review ytmusic_matches.csv:
- candidate_N_title / artist / album / duration show possible matches.
- candidate_N_url can be opened to check the recording.
- Set approved=YES and selected_result=1..5 for each track you accept.
- Or paste an exact YouTube Music video ID into selected_video_id.
- auto_match=YES is a conservative suggestion, not a guarantee.
- The default import command uses only rows you explicitly approved.
- After checking the CSV, you may instead run `py ytmusic_playlist_importer.py import --all --auto-exact` to also use the rows marked auto_match=YES.

5 - IMPORT ALL.bat
  Uses only explicitly approved rows, displays a plan, and asks you to type CREATE. New playlists are PRIVATE by default.

To import one playlist only:
  py ytmusic_playlist_importer.py import --playlist "A Night at an Old Jazz Bar"

To scan another folder without editing config.json:
  py ytmusic_playlist_importer.py scan --input-dir "D:\Music\My Playlists" --line-format title-artist

To import that same folder, pass the same --input-dir and --line-format arguments to import.

IMPORTANT FOR SORT LATER
------------------------
This collection's config.json marks Sort Later as a must-be-complete playlist. The importer skips an incomplete playlist unless all its tracks have approved matches. That is deliberate: Sort Later is your master catalogue. You can change this setting in config.json for another project.

Duplicate entries are preserved by default, including the repeated rows in Sort Later. To deduplicate all imported playlists, set "preserve_duplicates": false in config.json.

AUTHENTICATION AND SECURITY
---------------------------
The browser.json file contains authenticated browser request headers/cookies. Treat it like a password:
- do not share it in chat, email, or screenshots
- do not upload it to cloud storage or a public repository
- keep the importer folder private on your computer

The authentication process follows ytmusicapi's documented browser-header setup. Use an authenticated POST request to music.youtube.com, filter for /browse in the browser Network panel, and copy the Request Headers as described in the official documentation.

LIMITATIONS
-----------
- ytmusicapi is an unofficial client that emulates YouTube Music's web requests. It may need updates if YouTube changes its interface or internal API.
- Matching is not perfect. Covers, remasters, live versions and similarly titled tracks can appear. Review ambiguous matches before import.
- The tool never promises every track is available in YouTube Music.
- Rate limiting may happen. If requests begin failing, stop and retry later with a larger delay.

STATE AND RESUMING
------------------
The importer stores match reviews and created playlist IDs in a workspace for each source directory. Keep that workspace and browser.json private. If an import is interrupted, run the same import command again; it checks the existing playlist's contents and resumes only when the current contents match the beginning of the import plan.

DOCUMENTATION
-------------
https://ytmusicapi.readthedocs.io/en/stable/setup/browser.html
https://ytmusicapi.readthedocs.io/en/stable/reference/api/ytmusicapi.mixins.html
