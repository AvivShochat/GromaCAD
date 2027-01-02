# GromaCAD project files (`.groma`)

A `.groma` file holds one GromaCAD document and everything it needs, so it can be saved anywhere on disk,
sent to someone else and opened on another computer (Windows, Linux or macOS).

Code: `engine/projectfile.py` (read/write), `engine/filedialog.py` (native dialogs), the "project files" block in
`engine/server.py` (linking, recent files, endpoints), `ui/js/main.js` (document menu).

## Layout

A plain zip (deflate). Media type: `application/vnd.gromacad.project+zip`.

| Entry | What |
|-------|------|
| `manifest.json` | format name and version, app version, document id and name, created / modified (UTC ISO 8601), list of entries with size + SHA-1, anything that was missing when it was saved |
| `document.json` | the document exactly as the app keeps it: tabs (Part Designs, assemblies, Library, simulations, generative parts), features incl. configurations, variables and custom (script) features, folders (`parent`: the folder it lies in; versions up to 0.38 ignore it and show all folders side by side), versions, comments |
| `assets/<file>` | model files that Import features use and the pictures of Photo features, under the content-named file name the feature already stores (`<sha1-10>_<name>.<ext>`), and the pictures kept with comments (`<sha1-10>_comment.jpg`) |
| `assets/<file>` (pictures) | the pictures placed behind sketches to trace (PNG or JPEG), listed in a sketch's `sketch.pictures` |
| `refs/<name>.json` | other documents that Derived features take parts from (one level), with their imported files in `assets/` and without their comments |
| `results/<tab>.json` | stored simulation / generative results of this document's tabs (only when "Include simulation results" is ticked; off by default) |
| `results/fields/<file>` | generative density fields those results point at |
| `thumbnail.png` | a 320 px picture of the model (optional) |

```json
{
 "format": "groma-project",
 "format_version": 1,
 "min_reader_version": 1,
 "mime": "application/vnd.gromacad.project+zip",
 "app": "GromaCAD", "app_version": "v0.26.1",
 "doc_id": "9bec5cc70b664d4fb58b2de4fa0cd97a", "name": "Bracket",
 "created": "2026-12-12T14:10:59+00:00", "modified": "2026-12-12T14:12:43+00:00",
 "document": "document.json",
 "entries": [{"path": "assets/0f0f467e6a_Part_1.stl", "kind": "asset", "size": 12484, "sha1": "…"}],
 "missing": []
}
```

Rules:
- No absolute paths inside. Entry names are checked against a fixed pattern on open (no `..`, no folders other than
  the ones above); sizes are capped (600 MB an entry, 2 GB in all).
- Geometry is not stored: the engine rebuilds from the feature lists on open.
- The document gets a stable `id` the first time it is packed; `created` is kept when a file is saved over
  with the same document.

## Versions

- `format_version`: what this file was written as. Readers run `projectfile.MIGRATIONS[n]` for every n below the
  current version (add one each time the version goes up).
- `min_reader_version`: the oldest reader that can still use the file. A reader older than that refuses with
  "saved by a newer GromaCAD … update"; a reader older than `format_version` but not older than
  `min_reader_version` opens it with a warning, and **only as an unlinked copy**: saving it back would write it in
  the older format and drop what the newer version added. A linked file that another computer re-saves in a newer
  format stops being linked (the window says so; pending changes go to a conflict copy).
- Entries a reader doesn't know are refused (keep new data inside known entries, or raise `min_reader_version`).

## Linked documents ("save anywhere")

The app keeps working on its copy in `documents/<name>.json` (agents, simulations and Derived parts all find
documents by name). A document saved with **Save as project file…** or opened with **Open project file…** is
*linked*: `documents/_links.json` maps its name to the file, and every save is written to the file about 1.5 s
later (atomic replace), plus on engine stop and before an update.

- File changed elsewhere (sync folder, another computer) and the document has no unsaved write-back: opening the
  document takes the file's version.
- File changed elsewhere *and* there are local changes: the local version goes to
  `<name> (conflict <date time>).groma` beside it and the document links to that file; the other file is untouched.
  The top bar then reads "Saved to conflict copy <file>" (hover it, or Where is it saved?, for the full path and why).
- Linked files keep the results choice made when saving (a file opened with results in it keeps writing them).
- **Send a copy (export .groma)…** and **Import a copy of a project file…** do the same without linking.
- Opening a file whose document name is taken gives the copy a new name (`Name 2`). A referenced document that
  differs from the local one of the same name is added under a new name and the Derived features are pointed at it.
- Recently opened / saved project files: `recent-projects.json` in the settings folder (`hostos.config_dir()`).

## Simulation results

Not in project files by default. Save as / Send a copy ask "Include simulation results" (off) when the document has
stored results. They can also travel on their own: **Export simulation results…** writes a `.gromaresults` zip,
**Import simulation results…** reads one into the open document.

| Entry | What |
|-------|------|
| `manifest.json` | `"format": "groma-results"`, `format_version` 1, `min_reader_version`, app version, `doc_id` and `name` of the document, entries with `tab`, `tab_name`, `tab_type`, size, SHA-1 |
| `results/<tab>.json`, `results/fields/<file>` | as in a project file |

Import matches the document by `doc_id` (copies opened from the same project file share it; the user confirms
otherwise) and each result by tab id; results for tabs the document doesn't have are skipped with a warning.

## Opening files from the desktop

Double-clicking a `.groma` file runs the launcher with its path: `Groma.vbs "<path>"` (Windows, registered per user
under `HKCU\Software\Classes\.groma` -> `GromaCAD.Project` at every launch) or `scripts/gromacad <path>` (Linux:
`engine/fileassoc.py` installs a shared-mime-info package, `MimeType=` + `%f` in `gromacad.desktop` and the default
app under `$XDG_DATA_HOME` / `$XDG_CONFIG_HOME`; done by install.sh and once by an installed engine, never by a
development checkout). macOS: see docs/MAC_FILE_ASSOCIATION.md.

The launcher starts the engine if needed and posts `POST /api/project/launch {path}` -> `{window_open}`. The open
window gets `open_project` from `/api/ui/poll` and opens the file linked; with no window open the launcher opens
one, which picks the file up on its first poll (requests older than 2 minutes are dropped).

## Document names

New and renamed documents can't start with `_`: the documents folder keeps the app's own files under such names
(`_links.json`, `_files/`, `_thumbs/`, `_built/`) and the document list hides them. Opening a project whose document name
starts with `_` drops the leading `_`.

## AI agents

`project_file_status`, `save_project_file` (link, include_results, overwrite), `open_project_file` (link),
`export_simulation_results`, `import_simulation_results` (force). Paths: only a full path the user gave, or none,
and then the user picks the file in the system dialog. Relative paths, paths inside GromaCAD's own folders and
replacing a file that isn't a GromaCAD file of that kind are refused; replacing one needs `overwrite: true`.

## File dialogs

The window is a Chrome app window, so the engine shows the system's own dialog: PowerShell + Windows Forms on
Windows, `osascript` on macOS, zenity / kdialog / tkinter on Linux. When none works the window asks for a path as text.

## Endpoints

- `POST /api/project/save {name, path?, link?=true, results?=false, thumbnail?: data URL}` → `{path, linked, size, missing}`
- `POST /api/project/open {path?, link?=true}` → `{name, path, linked, newer, warnings}` (`newer`: opened as a copy)
- `GET /api/project/results?name=X` → `[{tab, name, type, size}]`; `POST /api/project/results/export {name, path?, tabs?}`,
  `POST /api/project/results/import {name, path?, force?}` (→ `{mismatch, message}` when the document id differs)
- `POST /api/project/launch {path}` → `{window_open}` (the launcher's hand-over)
- `POST /api/project/unlink?name=X`, `GET /api/project/recent`, `GET /api/project/thumbnail?path=X`
- Without `path` the engine shows a dialog; `{cancelled: true}` when the user cancels, `400 {error: "no_dialog"}` when it can't.
- `GET /api/doc`, `POST /api/doc` and `/api/ui/poll` carry `link: {path, exists, pending, error, notice}` for linked
  documents (`notice`: `{kind: "conflict", original, path, message}`), or once `{path: null, unlinked: message}`.
