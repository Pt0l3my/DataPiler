# DataPiler

A local companion for [Smithbox](https://github.com/vawser/Smithbox) on your own PC. It extracts Elden Ring's data
from **your own install**, for the research behind [EldenNet](https://github.com/Pt0l3my/EldenNet), an LLM-driven
NPC framework for Elden Ring. You start it from `DataPiler.exe`; a PowerShell window shows its live log, and its page
opens as a tab in your browser with all its tools: Smithbox's status, data extraction by type or by bundle, a drop
zone for jobs, the outputs, and the log.

**Status: 0.2.0.** Built from [design 0001](docs/design/0001-design.md) and, for the Update… button and the folder
detection, [design 0002](docs/design/0002-design.md). The owner's decisions are in
[docs/DECISIONS.md](docs/DECISIONS.md), what the builds settled in [docs/design/settled.md](docs/design/settled.md),
and what changed in [CHANGELOG.md](CHANGELOG.md).

## What you need

- Windows 10 or 11, with Windows PowerShell 5.1 (part of Windows) or PowerShell 7.
- Python 3.10 or newer from [python.org](https://www.python.org/), found as `py -3` or `python`.
- Smithbox and Elden Ring, both installed by you. DataPiler bundles neither.

## Start and stop

- **Get it:** each release has one zip of the whole app, `DataPiler-<version>.zip` (the source at that version with
  `DataPiler.exe` built into it), and its sha256 beside it. Download the zip, check it against its sha256, and unpack
  it anywhere you like: it holds one folder, `DataPiler`, without the version in its name, so the folder keeps its name
  from one release to the next.
  - **Making a release:** on GitHub, open Actions › release › **Run workflow**, choose the branch, and run it. A few
    minutes later a draft release `v<version>` holds the zip; publish it, or download it from the draft. Pushing a
    `v<version>` tag does the same.
- **Start:** double-click `DataPiler.exe` in the unpacked folder.
  - It opens a PowerShell window titled DataPiler, which checks Python and runs the app; the window shows the log.
  - Once the page is up, the exe opens it in your browser: `http://127.0.0.1:<port>/`.
  - Starting it again while DataPiler runs, or while its window is still starting, just opens the running page once
    it is up; no second window opens.
- **Stop:** press **Quit** on the page. Closing the window, or Ctrl+C in it, stops DataPiler the same way. After a
  normal stop the window closes at once, and the page closes its tab where the browser allows it (it does for the tab
  the exe opened); after a crash the window stays open with the exit code, and `datapiler-start.log` beside the exe
  says why when the page never came up.
- **Windows' warning:** the exe is unsigned, so SmartScreen may warn on its first start: choose More info, then Run
  anyway. Its source is in `launcher-src/`, [BUILD.md](BUILD.md) says how to build it yourself, and each release's
  exe is built by a GitHub workflow from that source, with its sha256 beside it.
- **Without the exe:** in DataPiler's folder, run
  `powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File .\DataPiler.ps1` (the policy applies to that one
  process and changes nothing on your PC). DataPiler then opens the page itself.

## Updating

- **The first update is by hand, once.** 0.1.0 cannot hand over to the updater, so reaching 0.2.0 is an unpack by
  hand: quit DataPiler, download `DataPiler-0.2.0.zip`, check it against its sha256, and copy what its `DataPiler`
  folder holds over your DataPiler folder, replacing the files there. Your `settings.json`, workspace, share folder,
  logs, jobs and `.venv` are not in the zip, so they stay. From 0.2.0 on, the button does it.
- **Update…** in the top bar asks GitHub for the latest release, only when you press it: nothing checks on its own,
  and there is no setting that would. The pop-up shows the release's version, date and notes (as text: its links show
  their address and do not open from there), and **Open the release page ↗** opens the release in a new tab.
- **Download** fetches the zip into DataPiler's own `update\` folder, then checks it before anything is unpacked: its
  size; the release's own `.sha256`; GitHub's own digest of the file (both must agree, and without a digest the
  pop-up says it relies on the `.sha256` alone); the zip's shape (one `DataPiler` folder, nothing outside it, no
  links); and every file in it against the release's manifest, `manifest.sha256`, with the version inside. Closing the
  pop-up stops a download. A download not installed is removed at the next start.
- **Install and restart** stops DataPiler. Its window then backs up every file it will replace or remove into
  `update\backup-<version>\`, writes the new files, checks each where it landed, and starts the new version. It never
  touches your workspace, share, logs, jobs, `settings.json` or `.venv`, nor a file you added yourself. A file the new
  version drops goes into the backup, not the bin. Any failure puts every file back and starts the old version again.
  Ctrl+C does not stop the swap part way; if it is cut off all the same (the window closed, the power cut), the
  window puts the old files back from the backup, at once or at the next start. Install waits while a job or an
  Extract run is going.
- **If the new version does not start** (its page never comes up, or its window script stops first), the window says
  so and offers **R** to go back to the version you had, with its Python environment. It never goes back by itself.
- **If the Python libraries changed**, the window asks Y again after the restart, as at the first start; the new
  `.venv` is built beside the old one, which stays until the new version's page is up.
- **From a file:** the pop-up also takes a DataPiler release zip given by hand: drop it on the pop-up (its box reads
  **Drop a DataPiler update here**), or press **Add file**. It is checked as a download is (its shape, every file
  against the zip's own manifest, the version
  inside, never older than the one running), and the pop-up shows its sha256 in full: compare it with the one given
  with the file before you press **Install and restart**, which then works as above. No release vouches for a file
  given by hand.
- **EldenNet's reader comes with it** (DP45). A DataPiler update made for you holds the reader that DataPiler reads your
  game's files with, in the folder `reader`, so there is nothing else to download or unpack. The pop-up says which version
  of it the update holds and which one you have. **R** takes back the reader too. A release made on GitHub holds none yet,
  and the pop-up says so before you install it.
- **At each start** DataPiler checks its own files against the release's manifest and says in the log which differ.
  It repairs nothing. A copy from the repository has no manifest: it can check for a release, but installs one only by
  hand.
- **Where it connects:** `api.github.com`, `github.com` and GitHub's two file hosts, over https only, every redirect
  checked again, and only from those three presses. Each call is a log line, by host and path. After an update whose
  Python libraries changed, and your Y, pip fetches them from `pypi.org` and `files.pythonhosted.org`, as at the first
  start.
- **SmartScreen:** a zip you download by hand carries Windows' download mark, so the unsigned exe may warn on its
  first start (More info, then Run anyway). The files the button writes carry no such mark; they are proved by their
  checksums instead.
- **For the release account:** the checks prove the files are the ones the release published, not that the release
  itself is good, which rests on the GitHub account. Keep two-factor authentication on it, and let only the release
  workflow put files on a release, never a hand upload.

## The first start's question

The server link, which reads data from Smithbox, needs three libraries beyond Python's own: `grpcio` (Apache-2.0) and
`protobuf` (BSD-3-Clause), and `typing-extensions` (PSF-2.0), which grpcio needs. They are not in the download. At
the first start the window names them with their versions and licences, says about how many MB they are and that they
come from pypi.org over https, and asks:

- **Y:** it makes a `.venv` folder inside DataPiler's folder and has pip install them there, each file checked
  against its sha256 in `requirements.lock`; pip refuses anything else. No later start touches the network.
- **N:** DataPiler starts without the server link. The guided exports and Outputs still work, and a job you drop is
  checked at once, but no job runs without the link, as every job reads from Smithbox first; Extract's server rows
  wait for it too. It asks again at the next start.

The Pythons the server link supports are the ones `requirements.lock` names. With another Python, DataPiler says so
and starts without the link.

## Smithbox's server

The link talks to the local server Smithbox runs at `127.0.0.1:22720`, with read calls only, and only while the game
is closed: it is off at every start, you switch it on for the session on the page, and it stops as soon as the game
starts. Smithbox runs that server while `System_Enable_Soapstone_Server` is `true` in
`%LOCALAPPDATA%\Smithbox\Configuration\Startup.json` (its default). The server has no password, so any program on the
PC can call it while it runs: when you are done, set the switch to `false` in that file and restart Smithbox.
DataPiler reads the file and never writes it.

With **Link to Smithbox's server by itself** on (Settings; off at first), DataPiler switches the link on for you once
Smithbox's server answers, the game is closed and the project folder passes its check, at start or later, and again
if the link has closed. It never does so after you switched the link off yourself in that session. The setting stands
for the question whether Smithbox has your project open, so turn it on only if Smithbox always opens that project;
the link's other rules stay as they are.

The **Server link** chip in the top bar says whether the link is established, not only whether it is on. Off, it
reads **Server link off**. On, it reads **Server link connected** (green) once Smithbox's server answers, **Server
link on: waiting for Smithbox** (amber) while Smithbox is not running, and **Server link on: no answer** (red) while
Smithbox runs but its server does not answer, or did not answer the link's last call. Hold the mouse over the chip to
see when the server last answered, or why it did not (for example, that its switch in `Startup.json` is off); the
Server link card on Status shows the same line. While the game runs the chip reads **Server link on: not used while
the game runs**: the link makes no call and checks nothing then. DataPiler learns all this from the check it makes
every few seconds while its page is open (a connection to the server's port, closed at once, with nothing sent) and
from the link's own calls; it sends Smithbox nothing new.

**Map jobs** need Smithbox's Visual Map Editor enabled in the project (Projects tab › Available Editors, then Update
Project and a restart of Smithbox). While a job loads maps, keep Smithbox's window up, not minimised, with its Map
Editor tab in front: Smithbox takes its load commands only then. The job card shows the maps loaded so far and a guess
of the time left.

**Faster map loading.** Smithbox loads one map at a time, and by its code (2.2.6) most of that time goes into what its
3D view needs: each map's models and textures (on the Vulkan build, while viewport rendering is on) and its Havok
collision (unless its setting to skip Havok loading is on). DataPiler reads only the placed characters, so for map
jobs turn viewport rendering off and skip Havok loading in Smithbox's settings, or start `Smithbox.OpenGL.exe`, which
by the same code never loads map models or textures.

A map that has not loaded after 10 seconds is skipped for now and asked for again at the end of the run; the log names
it. DataPiler cannot see why Smithbox did not load it, as Smithbox keeps its log in its own windows: look in its
**Warning Log** (in its top bar). Before a map job DataPiler reads two of Smithbox's saved preferences, Enable Model
Rendering and the skipping of Havok loading, and nothing else of that file; Smithbox saves them when it closes, so a
change you just made may not show yet.

**Pause** on a running job lets the step it is on finish (a map step stops at its next map), then stops and keeps
everything the job has done in the workspace; **Resume job** goes on from the next step, also after DataPiler was
closed, as long as the job file, the game and Smithbox are the same. **Stop** cuts the step short instead, and asks
first.

Jobs that finished before DataPiler started start folded to their title row; a job that finishes while it runs stays
unfolded, its results in view. Fold or unfold a card yourself and DataPiler remembers that for the job in this browser.

Each card opens with an **About** block: the job's own description, when its file has one, a line DataPiler counts
from the job's steps (what it reads, computes and writes, the game files grouped by map, and whether anything is
shared), and the codes its title and description cite, such as WHY§93, DP28 or en-0036, as small chips. What each
step reads, computes and writes is under **Details**, folded at first; unfolded, steps that say the same of different
files are one item, with their count and the files' names. Once no step is running and none has failed, the steps'
own lines are under Details too, and the **Workspace** line counts the job's folders and files there ("Workspace: 40
folders, local, never shared"), their list under Details; while a job runs, or after a step failed, the steps' lines
stay in view. A card's Details stays open or closed while the page is open, whatever you fold or unfold around it. A job's description is its file's `about`: plain text of up to 600
characters, where a newline starts a new line; a job that has one says `"needs": "0.2.39"`.

A map job keeps each map's characters as soon as it has read them, so if Smithbox, the graphics driver or DataPiler
stops partway, its card shows the saved progress and **Resume job** goes on where it stopped; **Start again** asks
you to type `DELETE`, then moves the saved progress to the Deleted bin (below) and starts from the beginning. A whole map job runs
in one go; Smithbox's Vulkan build, which keeps graphics memory for every map it has loaded, once brought a graphics
driver down with about 700, which is why map jobs run on its OpenGL build (below).

With **Map jobs on Smithbox's OpenGL build only** on (Settings; on at first), a map job waits while Smithbox runs as
its Vulkan build: close Smithbox and start `Smithbox.OpenGL.exe` from Smithbox's folder, with the same project. The
OpenGL build skips the graphics data the Vulkan build prepares for every map. It may show a warning about OpenGL when
it starts; that does not matter for map jobs.

A map that loads with nothing in it, as some tiles of the open world do, counts as loaded. For long map jobs, turn
Smithbox's auto-save off first: every five minutes it saves each loaded map into your Smithbox project folder (your
game folder is never touched), and with hundreds of maps loaded that adds up. Restart Smithbox after a big map job to
free what the loaded maps hold.

## The Deleted bin

Nothing DataPiler collected is erased by a removal (DP22). **Remove** on a job card asks first, in a pop-up; removing
collected data (a share file or a workspace file with **Delete…** on Outputs, an import with **Remove** on Imported, a
job that holds saved map progress, or that progress itself when **Start again** would drop it) asks you to type
`DELETE`. Either way, what you remove moves to the **Deleted** tab,
the bin, in the workspace's `bin` folder, and stays there until you erase it.

- **Restore** puts an item back where it came from, as it was: a job with its state and saved progress, a share file
  with its row counts, an import of the text database with its rows. It refuses, and says what is in the way, when
  something of the same name is there now; it never overwrites.
- **Erase…** (one item) and **Empty bin…** (every item) erase for good, once you type `DELETE`.
- The bin holds game text when it holds an import or a workspace file: like the rest of the workspace, never share it.

## Game updates

DataPiler sees a game update in what it records with every run: the game's version, regulation.bin's sha256 and
Smithbox's build (DP23). Each job run that completes keeps what it read, for that version, in the workspace's
`versions` folder: one folder per version, such as `v1.16.0.0-ab12cd34`, which DataPiler never removes.

- A job whose last run was on another version says so on its card: "Game updated since this ran: v1.16.0.0
  (ab12cd34) → v1.16.1.0 (cd34ef56)". **Update data** runs it again and compares what it reads with what the last run
  read: a param row by row (by row id), a map job map by map. Map jobs read every map again (Smithbox cannot tell which
  maps a patch changed without loading them), and Resume job goes on if one stops partway. The job's outputs are
  rebuilt from the new reads.
- The card then shows a line per table, such as "npc (NpcParam): 10,000 → 10,050 rows: 50 added, 2 changed, 0
  removed, 9,998 unchanged". The change report, with the ids of what changed, is in
  `versions/<new version>/<job>/changes/`.
- When only the game's exe changed (the same regulation and Smithbox build), a param cannot have changed: its rows from
  the last version are used and not read again. A new Smithbox build reads the params again, as it may read the same
  data differently.
- Before the new run writes anything, the job's outputs of the last version (its workspace files and its share file)
  move into that version's folder, `versions/<old version>/<job>/outputs/`, so every version's outputs stay.
- **Compare versions…** on a job card compares any two versions the job kept.
- Jobs run before 0.2.21 kept no reads: run them once before the game updates, so there is something to compare with.
- Like the rest of the workspace, the `versions` folder holds the game's data and stays on your PC; nothing of the
  reads or reports reaches a share file.

## Exported map tiles

For EldenNet's map research, the game's map tiles can be exported from Smithbox and summarised by DataPiler. Use the
normal Smithbox build, as its Texture Viewer is off in the OpenGL build. In the Texture Viewer, set the output folder
in Tools > Data Export first, to a folder inside DataPiler's folder, with PNG as the file type. Then right-click the
map tiles' container on the Map Tiles tab and export all its textures. A job with `read_map_tiles` then finds the
files in any subfolder and records, for each tile, what its name says and its size: numbers only, never the image.
A job with `make_map_overview` lays one sheet's level out as a single PNG in the workspace, on your PC only, with
every map piece revealed (or, with `"variant": "base"`, none). Export every variant of the tiles, not only some:
a tile whose pieces never meet is drawn from several of them. Variants that do not match the next zoom level are
left out as another image's; `"labels": true` writes each tile's position and codes on it, and a job with
`check_map_tiles` measures every tile of a level, numbers only. `"shrink": 4` makes levels 0 and 1 fit in one
image. The container also holds tiles of an older layout. Once a job has unpacked the game's own mask files (an
`unpack_game_file` job of `71_maptile.mtmskbnd.dcx`, see below), an overview draws each level exactly as the game
does, from the masks, and leaves the older layout's tiles out; `check_map_tiles` marks them with `in_mask`.

None of this export is needed any more for an overview. With EldenNet's reader (see "The game's text, read from the game
itself"), `"from": "game"` makes the same image from the game's own files: its masks say which variant
each place has. A job with `check_game_tiles` measures a level's tiles in numbers: whether each was read, how well
neighbours meet, and, where an export of the same tile is found, whether every pixel is the same.

Such an image holds the map alone. The game's tiles also hold the dark ground the map lies on, a strip of it in a corner
of its own, and a black shade round the maps underground; the reader leaves all that out, and the image ends where the
map does. `"area": "whole"` keeps it, on the whole grid.

Two more steps draw how high the ground lies, for EldenNet's map in relief. EldenNet's reader works it out from the
game's own models; nothing is exported, and the images stay on your PC. `draw_heights` makes one image of an open world's
sheet (0 the base map, 10 the expansion's) with three pictures side by side: the game's map in relief, as EldenNet's Map
page would light it; the ground by height, blue low and white high; and the ground by the models it comes from, sand for
the detailed ones, blue for the coarse ones that the game shows from afar, and grey where the game has none and it is
filled in from what lies round it. It can put maps on the sheet that are no part of the open world, such as castles and caves, where the game's own conversion table has them; `rows` names that table, read
from Smithbox in the same job, and `maps` the maps. Their ground is red in the third picture. The map of the underground
(sheet 1) has no ground but theirs. `draw_floor` draws the floor of one map under
the ground, seen from above, as far as someone gets on foot from where the map's characters stand. The job's log has the
counts, and how many of the game's characters stand on the ground that was found.

## Using the PC

What DataPiler does itself uses several of the processor's threads at a time: reading the game's own files through EldenNet's
reader (characters on maps, event scripts, map pictures), and the image steps (map tile checks and overviews), which also keep
decoded tiles in memory. By default that is every thread but one, and a quarter of the free memory. The slider **CPU
threads** and **Memory for image steps** in Settings change that. The Status page's **This PC** card shows what the PC has and
what DataPiler uses. On Windows the PNG tiles are decoded by Windows' own decoder, checked at each start against
DataPiler's own. The graphics card is shown, not used: for many small tiles it would not be faster.

More threads don't help where DataPiler waits for Smithbox: fetching rows, and loading maps in it.

## Game files unpacked by Smithbox

Some of the game's files, such as the map tiles' masks in `menu/71_maptile.mtmskbnd.dcx`, are packed in a way Smithbox
unpacks but does not show. Unpack the game (or the folder you need) with Smithbox into a folder inside DataPiler's
folder, never inside the game's own folder. A job with `unpack_game_file` names one file by its name alone and finds
it there; DataPiler opens it on your PC and writes its inner files to the job's folder in the workspace. Files packed
with Oodle (KRAK) are opened with the game's own `oo2core` library from your Game folder, which DataPiler loads while
it runs and never copies; it never decrypts the game's archives, and refuses to open a key or the regulation. Like
the rest of the workspace, the unpacked files are game files: they stay on your PC, unless you pack them yourself to
share for research (below).

## Packing a finished job's files

A finished job's card has **Pack 7z** on its title row, folded or not. It packs the job's share file (only while it
passes all six checks), every file in the job's workspace folder and the job's own log into a 7z archive in the
workspace's `packed` folder: `<job id>.7z`, or, when the archive is larger than 29.9 MB, parts `<job id>.7z.001`, `.002`
and on, which 7-Zip opens from the first with the others beside it. The files go in under the job's id and nothing else:
no folder above the job's, no times. The log goes in as **Save logs** would give it: a line that holds one of the game's names, a
path or an address is left out. Each archive is read back whole before it is offered, and packing the job again replaces
it. **Open packed folder** opens the folder (Windows). The workspace's files are game files and research material:
share them only for the research they were made for, never publicly.

**Download as 7z**, beside it, does the same, and your browser saves the archive to its downloads as well. With several
parts, the browser may ask once whether this page may download more than one file.

## The game's text, read from the game itself

Extract's **Game text** row reads all the names and texts from your game's own files, through EldenNet's reader (DP39).
It takes a few seconds, the game may be open or closed, and Smithbox isn't needed.

1. The reader, `eldennet-devkit.dll`, comes with DataPiler's update (see "Updating"). Leave its files as they are: DataPiler
   checks the reader against its package's `SHA256SUMS` before it loads it. A copy of DataPiler that came without it takes
   it from the **EldenNet devkit folder** in Settings.
2. The game folder must be set in Settings.
3. In Extract, tick **Game text** and press **Run**. The first time, DataPiler shows EldenNet's words on safe use and
   asks whether to go on.

The texts go into the workspace's text database, where every job finds its names, in the language set in Settings. If you
imported the same texts from Smithbox before, DataPiler compares the two. It replaces that import only when every text
is the same, spaces and line ends aside; otherwise your export stays in use and the row says how many texts differ. To
use the game's texts all the same, for example after a game update, remove the old import in the Imported tab and run the
row again.

`share\extract-game_text.json` holds counts alone: how many texts each of the game's tables has, and how many are the
same as before. The reader opens the game's files to read them and never the running game, changes nothing, and saves no
key. It runs in a process of its own, so if it fails, the row says why and DataPiler goes on.

## Every character on every map, read from the game itself

Extract's **Characters on maps** row reads which characters stand on each of the game's maps, and where, through the same
reader and with the same settings (DP39). Smithbox isn't needed, and no map has to be loaded. The first reading takes a
minute or two, since DataPiler asks for every number a map can have. The list is kept in `workspace\index`, and is made
anew when the game's files or the reader change. Jobs use it through the step `index_places`.

It holds numbers alone: the map, the character's row, its dialogue, its model and its place. The full list stays in the
workspace, and `share\extract-map_characters.json` holds counts. A map whose file the reader doesn't know stays out: the
row says how many, the log says of which version they are, and a share file made of the rest has the note `maps_unread`.

## Saving the logs

**Save logs** on the Terminal tab packs everything a helper needs to find a fault into one 7z file, and your browser saves
it: DataPiler's own log and its older parts, the last update's log, every job's log, and `about.txt`, a page with the
versions, the states and what failed. Lines that hold a name from the game, a path, an address, or the PC's or your name
are left out by the same rules as **Copy for sharing**, and a mark stands in their place. Nothing is sent anywhere.

## EldenNet's derivation round R0 (EldenNet's devkit, with the game closed)

EldenNet needs a few facts about your build of the game before it can run in it: where certain parts of the game's
program are. The first round, R0, finds what it can from the game's executable file alone, with the game closed
(DP36; EldenNet's decision O89). DataPiler runs EldenNet's own devkit tool for it; it never bundles that tool.

1. Unpack `EldenNet-devkit-R0.zip` into a folder of your own, outside the game's folder. It holds
   `eldennet-engine.exe`, `gal\leads.toml` (what to look for: names and shapes, never bytes), `README-R0.txt` and
   `SHA256SUMS`. Leave its files as they are: DataPiler checks the tool and the leads file against `SHA256SUMS`
   before it runs anything.
2. In Settings, set **EldenNet devkit folder** to that folder and press Save. The game folder must be set too.
3. Close the game. Drop the job `en-0044-derive-r0.json` on Jobs and press **Start**. While the game runs, the job
   waits and says so; if the game starts during the run, the tool is stopped and nothing is shared.
4. The job runs the tool's `probe-exe` on `eldenring.exe`, then the tool's own `lint` on its report, then the guard.
   It takes a minute or two. The card ends as done, and the log has the tool's one-line summary.
5. Press **Pack 7z** on the card and send the archive from the packed folder. It holds three files: the job's log, the share file
   `derive-r0.json` (the tool's report as it wrote it: numbers, fixed words, the leads' labels and code patterns of
   at most 64 bytes with their addresses wildcarded) and `probe-exe-run.json` (which tool and leads made it, by
   their sha256s, and the exit codes).

What the tool does: it reads the executable file and the leads file, writes one report into an empty folder of the
workspace, and ends. It never starts the game, never reads the game's memory, never changes a game file and uses no
network. A report that is not complete is normal in R0: what is missing is listed in it for the in-game round, R1.
If the job stops, its card says why in plain words: for example the devkit folder not set, a file that does not match
`SHA256SUMS`, the tool's exit code (2 to 6, each named), or the lint or the guard refusing the report; nothing is
shared then.

## What it will and won't do

- It reads data from your own game through Smithbox. It never bundles, downloads or redistributes Smithbox or any
  game file, and uses none of Smithbox's me3 features.
- Of other projects' programs it runs only EldenNet's devkit: the tool in a job's `probe_exe` step, with the game closed
  (DP36), and the reader in Extract's Game text and Characters on maps rows and in
  a job's `index_places`, `read_fights`, `read_flags`, `read_switches`, `read_asks`, `read_talks`, `list_talks`,
  `count_images`, `count_talks`, `count_voices`, `count_models`, `count_colours`, `count_speakers`, `list_talk_steps`, `list_talk_ways`, `list_movements`, `list_turnings` and `list_plays` steps
  (DP39, DP43, DP44, DP50, DP52 to DP67). The tool comes from the folder you set. The reader comes with DataPiler's update (DP45). Each
  runs only once it matches its package's `SHA256SUMS`.
- The game's text and data stay on your PC, in the **workspace** folder, which Settings refuses to put on a network
  share or a mapped network drive. What DataPiler writes for sharing, in the **share** folder, holds numbers, counts
  and its own labels only, and ids only for rows a job picked for a purpose: the named characters, matched with their
  names on your PC, an explicit list of ids, or at most 1,000 characters who can talk or who stand on up to ten maps the
  job names (DP40). A job is refused when you drop it if it would share a table straight
  from Smithbox, a filter or distinct of one, or a count of one by a column of ids (a row id, a name number, a message
  id, a placement's character, dialogue or model id); a count by other columns is a summary. The guard, which checks
  every share file before it is written, then refuses a file whose tables from one game table cover, together, more
  than half of that table's rows (DP8). Labels of DataPiler's own lift both rules for a few tables, for research
  only and never to be published: a share file marked `map_coords` may hold the map tables' rows whole (DP21),
  one marked `key_layout` the rows of the game's key-assignment tables (`KeyAssignParam`, or its three tables
  `KeyAssignParam_TypeA` to `_TypeC`, and `KeyAssignMenuItemParam`; DP37), one marked `great_fights` the numbers
  that the game's event scripts hold of its great fights: whose name is on a health bar and which flags are set when the
  foe falls (`read_fights`, DP43), one marked `script_flags` where those scripts set a flag that the job names, or
  take it back, with the range of flags that the step takes, for 200 flags at most (`read_flags`, DP44, DP48), one marked
  `script_switches` which flags those scripts check before they switch a character that the job names on or off, up to eight
  for each step and for 500 characters at most (`read_switches`, DP50), one marked `event_asks` which flags they check before they set a flag that
  the job names (`read_asks`, DP53), one marked `talk_flags` where the game's talk scripts set or clear such a flag, or one that
  the event scripts check (`read_talks`, DP52, DP53), each with the job's own flags and up to eight others, one marked
  `talk_lists` every flag that up to ten talk scripts named by the job set, clear or check, 500 at most (`list_talks`, DP54,
  DP56), one marked `image_counts` in which formats and sizes the game's icons and characters' textures are stored
  (`count_images`, DP55): counts alone, no picture and no item's or character's number, one marked `talk_counts` what the game's
  talk scripts are made of (`count_talks`, DP58): counts and small numbers, no text and no line's number, and for each talk that
  the job names whether its rows of the talk sheet are its own, one marked `voice_counts` how the game's voice recordings are
  packed, how long they are and how many are silent (`count_voices`, DP59, DP65): nothing is decoded or played, no sound is written, and of each person that
  the job names it says whether they have none, a few or enough, one marked `model_counts` how large up to 200 of the
  game's character models are (`count_models`, DP57): no model, no picture and no character's number, one marked `colour_counts`
  whether the pieces of those models lead to a picture with their colours, and the formats and sizes of those pictures
  (`count_colours`, DP64): counts alone, nothing of a picture and no name, one marked `speaker_counts`
  whether the numbers of the game's spoken texts lead to its voice recordings, and how many lines of each person that the job names
  begin as their talks do (`count_speakers`, DP62, DP63): counts alone, no text and no line's number, one marked
  `talk_steps` where the talk scripts take a step of up to ten kinds that the job names, such as turning to face somebody
  (`list_talk_steps`, DP60): whose script it is of the people that the job names, the numbers of the step and which kinds of question
  come before it, 500 rows at most. A step that speaks a line or offers an answer is refused, and a line's number is held back,
  and one marked `talk_ways` what the scripts ask last before such a step, or which step comes right after one of up to three kinds of
  question (`list_talk_ways`, DP61): whether the answer is to be the same, above or below, and the number, up to eight flags, and
  whether a line is spoken in between, 500 rows at most and under the same rules, one marked `movements` which of up to 60 animations that
  the job names by their numbers up to 30 kinds of body have, and how long these last (`list_movements`, DP66), one marked
  `turnings` which animations of up to 30 kinds of body turn it on the spot, how far, how far away they end and how long they last
  (`list_turnings`, DP67), 400 rows at most and counts of the others, and one marked
  `script_plays` where the event scripts have a character that the job names play an animation or turn to somebody (`list_plays`, DP66),
  500 rows at most: numbers alone, and nothing of any other animation.
  Nothing else of a script is handed on. Each label lets through only its own tables. Extract's own share files hold counts only.
- **Two steps say something about a name, and only yes or no** (`check_names`, DP38, DP42, and `check_items`, DP47, DP49): a job may ask whether the
  names of characters or places with given numbers hold words that the job itself gives, one to three a question and at most 128 questions. The
  answers, yes, no or no text, go into its share file as numbers. The name stays on your PC and is never shown, in
  the file, on the page or in the log. `check_items` asks the same about items: the job names a flag, or an item's number, and
  its share file gets the numbers of the item lots that carry it, with the item's number and kind. Or it gives the words alone
  and gets those numbers for the items whose names hold them, or for none when more than four do (DP49). Nothing else of the item
  lots is shared.
- **Settings asks you one thing about your game:** whether its expansion is installed. Share files record your answer,
  and wait until you have given it. Detect reads Steam's app manifest and shows the DLC app ids it lists; as a DLC app
  may be an artbook or a soundtrack, it offers Yes and No and you choose. It is saved only when you press Use.
- **Finding your folders:** each folder on Settings has **Detect** and **Set folder…**, with a check line under it.
  Detect reads only what this PC already records: Smithbox's folder from the running Smithbox (DataPiler sees it start
  and stop, whichever of its exes you run), your project and the game's folder from Smithbox's own record of its
  projects (read as Smithbox's source describes it, not yet checked against a real install), and Steam's install path, its library list, the game's app manifest and Windows' uninstall entry, with the
  running game, for the game's folder and as a cross-check. Each find is listed with where it came from; nothing is
  saved until you press **Use**. Finds are kept in memory for the session only and never logged. **Set folder…** opens
  a folder picker in the page: it lists folder names only, never a file, and does not browse network shares or
  Windows' own folder. The project folder must be outside the game's folder, must not hold it, and must be outside
  DataPiler's own folder.
- **Mask paths on this page** (Settings, off by default) shows your folders on the page as the placeholders the logs
  use, for screenshots, the folder names the picker lists included.
- The names' text ids (which part of Smithbox's text exports holds the character, place, weapon and armour names)
  come from EldenNet's research and are checked against your own data each time a job joins names: if fewer than
  half of the names it looks up are found there, the job stops and says so.
- Its page answers only on `127.0.0.1`, to itself, with a token made at each start, and loads nothing from
  elsewhere. Its logs show your folders as placeholders (`<GAME>`, `<SMITHBOX>`, `<PROJECT>`, `<DEVKIT>`,
  `<WORKSPACE>`).
- Jobs are data, never code: a closed set of operations, checked when they are dropped, run only on Start.
- It writes only inside its own folder, and into the workspace and share folders if you move them in Settings. Its
  one use of the internet after the first start is the Update… button, when you press it, and pip after your Y when
  an update changes the Python libraries.
- It is not a Smithbox plugin and is not affiliated with Smithbox, FromSoftware or Bandai Namco.

## Where its code comes from

- The launcher (`launcher-src/`, `BUILD.md`) and the page's safety parts (the local-only guard, the per-start token,
  the content-security policy, the port file, the drop zone and the Terminal tab) are copied and adapted from the
  owner's **LLM Jobrunner 1.2**, under DataPiler's licence (DP7).
- `soapstone/` is generated from SoapstoneLib's message definitions (MIT), as Smithbox's repository carries them;
  [soapstone/SOURCE.md](soapstone/SOURCE.md) names the commit.
- [NOTICE](NOTICE) lists everything taken from others and its terms.

## For developers

- Tests: `python3 -I -m unittest discover -s tests` from the repository's root, standard library only; the link tests
  skip without grpcio.
- The repository's own check: `python3 -I tools/repocheck.py`. It fails a run-time file (`workspace/`, `share/`,
  `logs/`, `jobs/`, `update/`, a release's `manifest.sha256`), a game file, a share file, an IP address, a user's
  folder or an e-mail address in the tree, and CI runs it on every push.
- A release's manifest: `python3 tools/manifest.py <folder>` writes `<folder>/manifest.sha256`, and
  `python3 update-helper.py --check-zip <zip> --version <X.Y.Z>` makes the button's checks of a release zip, read only.
  The release workflow runs both.

## Licence

[MIT](LICENSE). The exe is linked with parts of the MinGW-w64 runtime, whose licences ask that their notices go with
it: they are in `THIRD-PARTY-NOTICES.txt`, inside each release's zip and attached to the release beside it
([NOTICE](NOTICE), section 4). ELDEN RING is a trademark of FromSoftware and Bandai Namco.
