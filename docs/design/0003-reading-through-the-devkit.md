# 0003: reading the game through EldenNet's devkit

*Draft of 2026-12-22, read by Engine that day. Slices 1 and 2 are built (0.2.44 and 0.2.45, S101, S102). It
carries out DP35 (a) as amended there, under EldenNet's O73 to O75 and O79.
Roadmap: EldenNet S7.11.e, then f, g and i.*

## 1. What it is for

Today the owner prepares DataPiler's data by hand in Smithbox: text exported, map tiles exported, archives unpacked,
maps loaded a few at a time. After a game update all of it has to be done again. EldenNet's devkit reads the same files
from the install itself: on 2026-12-22 it matched 130,397 of Smithbox's files byte for byte, and read all 258 text
tables in 49 ms.

| What | Now | Through the devkit | Order |
|---|---|---|---|
| Names and other text | Smithbox's text export, imported | the text tables, one press | 1 |
| Where characters stand | maps loaded in Smithbox, through the server link | every map's placement file | 2 |
| Map tiles and masks | tiles exported, masks unpacked | the tiles' pixels and the masks | 3 |
| `unpack_game_file` (DP28) | files that Smithbox unpacked | not needed once 1 to 3 cover its uses | last |
| Param rows | the server link (DP4) | stays: the devkit doesn't read the regulation file | not here |

DataPiler gains a local index of these for quick queries. What may leave the PC doesn't change: numbers, through the
guard.

## 2. The doorway

The devkit is a C++ library and DataPiler is Python, so something has to stand between them. Three ways were weighed:

- **A command that writes game data to a file or a pipe.** Refused. O75 lets the devkit's commands report counts, ids
  and checks, and a command like that would be a bulk export under another name.
- **Commands that answer in numbers only.** Right for research numbers, and `devkit map` and `devkit text` work so
  already. But the text database, the overviews and the tiles need the content on the PC, which such a command never
  gives.
- **A small library with a C interface, loaded by DataPiler** (chosen). O75 allows it in words: the library hands data
  to its caller in memory, and the caller's own rules apply.

The library is `eldennet-devkit.dll`, built in EldenNet's `devkit/` folder. Its rules:

1. **It hands over what a reader made of a file, never a file.** A text by its table and number; a part's numbers; a
   tile's pixels. There is no call that takes a path and gives back bytes, and none that lists paths.
2. **It isn't in the package for players.** It comes in a package of its own, for DataPiler. (O79 has DataPiler use the
   devkit from the EldenNet install. This narrows that: the install's command-line tool stays as it is.)
3. **It holds no key.** The devkit takes the keys from the owner's own executable at each start, in memory, as now.
4. **It never sees the running game.** It opens files only.
5. **It can't crash DataPiler.** DataPiler loads it in a second Python process of its own and talks to that one over a
   pipe in memory. If the helper stops, the job fails with a reason, and the app goes on.

The calls, all plain C, each answering a fault's number and never throwing:

| Call | Gives |
|---|---|
| `en_dk_abi` | the interface's version; DataPiler refuses one it doesn't know |
| `en_dk_open(exe)`, `en_dk_close` | the install: its version, how many archives opened, whether Oodle was found |
| `en_dk_text(language, take)` | each text of the last layer's binders: table, number, text |
| `en_dk_places(map, types, take)` | each part of the types asked for of one map: type, model's number, entity, character row, talk number, position, turn |
| `en_dk_masks(take)`, `en_dk_tile(sheet, level, column, row, pieces, shrink, pixels, room)` | the masks' entries; one tile's pixels, as large as they are or 2, 4 or 8 times smaller (S107) |
| `en_dk_heights(sheet, level, samples, room, tiles)`, `en_dk_cave_floor(map, cells, room)` | how high the ground lies under a sheet of the open world, a sample every 4 m; the cells of a map under the ground that someone gets to on foot (S111) |
| `en_dk_fights(map, take)` | the great fights' numbers of one map's event script: a bar's name, a fall's flags (S118) |
| `en_dk_flags(map, flags, take)` | where one map's event script sets one of the flags named, or takes it back (S119) |

DataPiler finds the package as it finds the devkit's tool today (`devkit_dir`, S98): both files have to match their
lines in `SHA256SUMS` before anything is loaded.

## 3. The local index

- One SQLite file in the workspace, `workspace/index/places.sqlite`, made anew when the game's files change. Text goes
  where it is today, into the text database, by the import that Smithbox's exports use, so every job step on names works
  unchanged.
- An Extract row, Characters on maps, with progress and Cancel. It may run beside the game, since the devkit only reads
  files. After a game update the old index stays until the new one is whole. (A step `build_index` was planned; a job's
  `index_places` makes the index itself when it has to.)
- Queries are a closed set of steps, as every job's are: `index_places` first, narrowed by `filter`. No SQL in a job.
- A table that comes from the index has the same lineage and guard as one from the server link. Names and other text
  stay local, as now.

**Checked on the owner's files** (2026-12-22, game 2.7.2.0). The devkit's placement reader now gives a character's row and
its talk number too. For the 699 named rows, job en-0050 gave 543 placed characters, each with the map, entity, row, talk
number and model that Smithbox's link gave, and none that Smithbox lacks. Smithbox's list has three more, with -1 for the
talk number and the model: they are no character parts. Where a character stands has nothing to be compared with:
DataPiler never read a position through Smithbox's link.

## 4. Recordings, the replay harness and the comparison

- **Recordings (S7.11.f).** EldenNet's recordings are JSON Lines of numbers. DataPiler imports them into the index and
  checks each with EldenNet's own `rec-stats`, whose report the lint already knows.
- **The replay harness (S7.11.g).** DataPiler starts EldenNet's own commands (`replay`, `golden`, `eval`) and shows
  their reports. The first two call no model, and `eval` takes a scripted or a recorded one, so DataPiler needs no
  network for any of them. A run against a live model goes through LLM Jobrunner, as such runs do now. The decision entry
  will recommend that. The other choice is that EldenNet's tool makes the calls with the settings and secrets it already
  has. Either way DataPiler never sees a key or an address.
- **The comparison (S7.11.i, DP36's second half).** Ids and counts that EldenNet read in play against the index and the
  server link, numbers only.

## 5. How it is checked

- **Without a game.** The devkit's tests already invent a whole install. The library is tested on it, through its C
  interface and from Python. DataPiler's own tests use a stand-in for the helper, so they need no Windows.
- **On the owner's PC, one run a slice.** Slice 1: the text database made from the devkit against the one from
  Smithbox's export, table by table: how many numbers and how many texts are the same, and nothing else. Slice 2: the
  places of the maps that Smithbox has loaded, number for number. Slice 3: how well neighbouring tiles meet.
- **Smithbox's way stays** beside each slice until its check has passed. Passed on 2026-12-22 (game 2.7.2.0): slice 1 for
  the item texts, 20,278 of 20,278 the same letter for letter in 78 tables (the menu texts had no import to compare with),
  slice 2 (§3), and slice 3, 3,710 of 3,710 tiles the same in every pixel as the exported ones, at the three levels of the
  three maps.

## 6. Order

1. The library with `en_dk_open` and `en_dk_text`, its package, the helper, and the text import.
2. Character rows and talk numbers in the placement reader, then `en_dk_places`, `build_index` and `index_places`.
3. Masks and tiles, then the overviews from them.
4. Recordings, then the comparison.
5. The replay harness, after its decision.
