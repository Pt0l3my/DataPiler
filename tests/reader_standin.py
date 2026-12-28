"""A stand-in for EldenNet's reader in DataPiler's tests (S101). It runs DataPiler's own helper, devkit_helper.py, with
an invented library in place of `eldennet-devkit.dll`: the calls of eldennet_devkit.h, answered from a plan. So the
helper, its callback and its frames are the ones that run on the owner's PC, and so is what it declares of each call: an
argument that ctypes would refuse for the real library is refused here (`Call`). Run as `python -I reader_standin.py
<helper> <plan>`. Every text it holds is invented.

The plan: {"abi", "open", "oodle": numbers; "games": how many of the open game it gives; "tables": {"<binder>/<layer>": {"<table>": {"<number>": text or null}}};
"answers": {"<binder>/<layer>": number}; "refused": {"<binder>/<layer>": number}; "die_at": a number at which the
process ends; "sleep": seconds before the first text; "raw": bytes, in hexadecimal, sent in place of everything}.
A binder and layer that is not in "tables" is not there.
"maps": {"<map's number>": {"answer", "odd", "version", "through", "characters": numbers; "amiss": three numbers;
"places": [[type, model, entity, row, talk, x, y, z], ...]}}, with null for a row and a talk that the part doesn't have; a
map that is not in it is not there. "bodies": {"<map's number>": {"answer", "characters", "grouped", "cramped": numbers;
"bodies": [[entity, row, type, eight groups], ...]}}, likewise; those of the rows asked about are handed over.
"scripts": {"<map's number>": {"answer", "amiss", "shared": numbers; "header": numbers; "fights": [[what, kind, event,
entity, number, after], ...], "flags": [[flag, event, sets, how, kind, first, last], ...], "ranges", "odd_ranges": numbers, "switches":
[[body, event, on, after, asks, ways, eight flags, eight set, eight clear], ...]}}, likewise; of its flags and switches those are handed
over that were asked for; "sets": [[step, flag, event, on, how, after, ways, asks, ask, set, clear], ...], the same.
"plays": [[body, event, bank, kind, movement, target], ...] in there, the same; and "movements": {"<a body's number>": {"answer": a number, "count":
the numbers of en_dk_movement_count, "has": {"<movement>": [file, entry, lasts, by]}}}, a body that is not in it having no such file; and "turnings", likewise, with the numbers of en_dk_turning_count and "does": {"<movement>":
[says, turns, moves, lasts]}, of which the ones not asked for are told when they turn on the spot.
"talks": {"<map's number>": {"answer", "unread", "amiss", "odd": numbers; "head", "takers", "odd_at", "differs", "came_to":
numbers; "steps": [[talk, step, flag, on, ways, asks, ask, set, clear], ...], "flags": [[talk, turn, flag, does], ...]}},
likewise; a step or turn 0 says that a talk is there.
"masks": [[sheet, level, column, row, exists, pieces], ...], with "masks_answer" and "masks_refused"; "tiles":
{"<sheet>/<level>/<column>/<row>/<pieces>": [red, green, blue, alpha]}, whose pixel at (x, y) from the top left is that
colour with x more red and y more green, or a number for a tile that is refused; "side": a tile's pixels a side;
"outside": {"<sheet>/<level>/<column>/<row>": [left, top, right, bottom]}, what of a tile is map, the rest of which only
the whole tile shows; "seam": a column that is a little see-through in every whole tile.
"images": {"<kind>": {"counts": the numbers of en_dk_form_count in its order, without the last two, "places": three numbers,
"forms": [[format, code, width, height, levels, images], ...]}}, or a number for a kind that is refused.
"counts": {"<talks, voices or models>": {"asked": the lists that the call must come with (maps, lines, texts, people), or how
many models; "tallies": [[what, four, six numbers], ...], "answer": a number}}, likewise; and "steps": {"asked": those lists and
the kinds of step, "count": the numbers of en_dk_named_count, "steps": [en_dk_named_step in its order, ...]} in there; and "ways":
{"asked": those lists, the kinds, those behind and the questions, "count": the numbers of en_dk_way_count without the last, "ways":
[[en_dk_talk_way in its order without the number of its asks, [en_dk_way_ask in its order, ...]], ...]}.
"land": {"<sheet>": {"boxes": [[column, row, width, height, decimetres], ...], laid one over the other on a sheet with no
ground, "slope": decimetres more for each sample eastward, "tiles": {"<column>/<row>": [squares, afar, none]}, "tile": the
same for all the others, "cut": 1 when there was too much, "pieces": two lists of eight numbers}}, or a number for a sheet
that is refused; "floors": {"<map's number>": {"cells": [[row, column, metres], ...], "counts": ten numbers, "pieces":
eight}}, likewise, whose cells are copied "times" times, each on rows of their own."""

import array
import ctypes
import importlib.util
import json
import os
import sys
import time


def _fill(struct_, values):
    for (name, _), value in zip(struct_._fields_, values):
        setattr(struct_, name, value)


class Call:
    """One of the library's calls, as strict as ctypes: it takes what the helper declared, and no more or less."""

    def __init__(self, call):
        self.call, self.argtypes, self.restype = call, None, None

    def __call__(self, *args):
        wants = self.call.__code__.co_argcount - 1               # less the library itself
        if self.argtypes is None or not len(self.argtypes) == len(args) == wants:
            raise TypeError("%s takes %d arguments" % (self.call.__name__, wants))
        for type_, arg in zip(self.argtypes, args):
            type_.from_param(arg)                                # ctypes' own check
        return self.call(*args)


class Library:
    def __init__(self, plan: dict):
        self.plan = plan
        for name in dir(self):
            if name.startswith("en_dk_"):
                setattr(self, name, Call(getattr(self, name)))

    def en_dk_abi(self):
        return self.plan.get("abi", 28)

    def en_dk_open(self, executable, game, about):
        with open(executable.decode("utf-8"), "rb") as f:      # its path arrived whole
            assert f.read(2) == b"MZ"
        about._obj.has_version = 1
        about._obj.version[:] = [9, 8, 7, 6]
        about._obj.archives, about._obj.usable = 3, 2
        about._obj.oodle = self.plan.get("oodle", 0)
        game._obj.value = 1
        return self.plan.get("open", 0)

    def en_dk_keep(self, room, record):
        r = self.room.from_address(room)
        if r.bytes >= r.used + r.record:
            ctypes.memmove(r.at + r.used, record, r.record)
        r.used += r.record
        return 0

    def en_dk_there(self, game, what, maps, map_count, there):
        assert game.value == 1 and 0 < map_count <= 65536
        kinds = (("maps", "bodies"), ("scripts",), ("talks",))[what]
        for k in range(map_count):
            there[k] = any(str(maps[k]) in self.plan.get(kind, {}) for kind in kinds)
        return 0

    def en_dk_open_again(self, game, again):
        assert game.value == 1 and not self.plan.get("open")
        self.opened = getattr(self, "opened", 1) + 1
        if self.opened > self.plan.get("games", 256):
            return 101
        again._obj.value = 1
        return 0

    def en_dk_close(self, game):
        assert game.value == 1

    def en_dk_text(self, game, language, binder, layer, take, context, count):
        assert game.value == 1 and language == b"engus"
        time.sleep(self.plan.get("sleep", 0))
        key = "%d/%d" % (binder, layer)
        tables = self.plan["tables"].get(key)
        if tables is None:
            return self.plan.get("answers", {}).get(key, 1)
        c = count._obj
        c.refused = self.plan.get("refused", {}).get(key, 0)
        c.why = 4 if c.refused else 0
        for table, numbers in tables.items():
            c.tables += 1
            for number, text in sorted(numbers.items(), key=lambda x: int(x[0])):
                if int(number) == self.plan.get("die_at"):
                    os._exit(3)
                data = None if text is None else text.encode("utf-8")
                held = None if data is None else ctypes.create_string_buffer(data, max(len(data), 1))
                if take(None, int(table), int(number), None if held is None else ctypes.addressof(held),
                        0 if data is None else len(data)):
                    return 10
                c.numbers += 1
                c.texts += text is not None
        return self.plan.get("answers", {}).get(key, 0)

    def en_dk_places(self, game, number, types, take, context, count):
        assert game.value == 1
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("maps", {}).get(str(number))
        if there is None:
            return 1
        c = count._obj
        c.version, c.parts, c.odd = there.get("version", 73), len(there["places"]) + 5, there.get("odd", 0)
        c.through, c.models, c.characters = there.get("through", 1), 7, there.get("characters", 3)
        c.models_amiss, c.parts_amiss, c.strange = there.get("amiss", (0, 0, 0))
        for type_, model, entity, row, talk, *at in there["places"]:
            if not types >> type_ & 1:
                continue
            place = self.place()
            place.type, place.model, place.entity, place.character = type_, model, entity, row is not None
            place.row, place.talk = row or 0, talk or 0
            place.position[:] = at
            if take(context, ctypes.addressof(place)):
                return 10
            c.given += 1
        return there.get("answer", 0)

    def en_dk_fights(self, game, number, take, context, count):
        return self._script(game, number, context, self.fight, lambda there: there["fights"], take, count._obj, (
            ("nameless", 4), ("hidden", 5), ("falls", 6)))

    def en_dk_flags(self, game, number, wanted, wanted_count, take, context, count):
        asked = [wanted[k] for k in range(wanted_count)]
        there = self.plan.get("scripts", {}).get(str(number), {})
        return self._script(game, number, context, self.flag, lambda t: [f for f in t.get("flags", []) if f[0] in asked], take,
                            count._obj, (("alone", 7), ("ranges", there.get("ranges", 2)),
                                         ("odd_ranges", there.get("odd_ranges", 0)), ("own", 1)))

    def en_dk_bodies(self, game, number, rows, row_count, take, context, count):
        assert game.value == 1
        asked = [rows[k] for k in range(row_count)]
        there = self.plan.get("bodies", {}).get(str(number))
        if there is None:
            return 1
        c = count._obj
        c.version = 73
        if there.get("answer", 0):
            return there["answer"]
        c.characters, c.grouped, c.cramped = there.get("characters", 9), there.get("grouped", 4), there.get("cramped", 0)
        for entity, row, type_, groups in there["bodies"]:
            if row in asked or there.get("stray"):
                body = self.body(entity, row, type_)
                body.groups[:] = groups
                if take(context, ctypes.addressof(body)):
                    return 10
                c.given += 1
        return 0

    def en_dk_switches(self, game, number, wanted, wanted_count, take, context, count):
        assert 0 < wanted_count <= 8192
        asked = [wanted[k] for k in range(wanted_count)]
        assert asked == sorted(set(asked)) and asked[0] > 0
        there = self.plan.get("scripts", {}).get(str(number), {})

        def records(t):
            for *head, flags, set_, clear in t.get("switches", []):
                if head[0] in asked or t.get("stray"):
                    yield *head, *((ctypes.c_uint32 * 8)(*x) for x in (flags, set_, clear))

        return self._script(game, number, context, self.switch, records, take, count._obj, (
            ("switches", 50), ("unreached", 1), ("jumps", 70), ("lost_jumps", there.get("lost_jumps", 2)), ("passed_over", 3)))

    def en_dk_plays(self, game, number, wanted, wanted_count, movements, movement_count, take, context, count):
        assert 0 < wanted_count <= 8192 and 0 < movement_count <= 64
        asked, moves = [wanted[k] for k in range(wanted_count)], [movements[k] for k in range(movement_count)]
        assert asked == sorted(set(asked)) and asked[0] > 0
        return self._script(game, number, context, self.play, lambda t: [
            p for p in t.get("plays", []) if t.get("stray") or (p[0] in asked and (p[2:4] in ([2003, 18], [2004, 14]) or p[4] in moves))],
            take, count._obj, (("played", 90), ("turned", 40), ("named", 6)))

    def en_dk_turnings(self, game, character, wanted, wanted_count, take, context, count):
        assert game.value == 1 and character < 10_000 and 0 <= wanted_count <= 64
        there = self.plan.get("turnings", {}).get(str(character))
        if there is None:
            return 1
        c, does, asked = count._obj, there["does"], [wanted[k] for k in range(wanted_count)]
        for (name, _), value in zip(c._fields_, there["count"]):
            if isinstance(value, list):
                getattr(c, name)[:] = value
            else:
                setattr(c, name, value)
        if there.get("answer", 0):
            return there["answer"]
        others = [n for n in sorted(map(int, does)) if n not in asked and abs(does[str(n)][1]) >= 200 and does[str(n)][2] < 1000]
        for number in [*asked, *others]:
            turning = self.turning(number, number in asked, *does.get(str(number), [0, 0, 0, 0]))
            if take(context, ctypes.addressof(turning)):
                return 10
        return 0

    def en_dk_movements(self, game, character, wanted, wanted_count, take, context, count):
        assert game.value == 1 and character < 10_000 and 0 < wanted_count <= 64
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("movements", {}).get(str(character))
        if there is None:
            return 1
        c = count._obj
        for (name, _), value in zip(c._fields_, there["count"]):
            setattr(c, name, value)
        if there.get("answer", 0):
            return there["answer"]
        for k in range(wanted_count):
            its = there["has"].get(str(wanted[k]), [0, 0, 0, 0])
            movement = self.movement(wanted[k], *its)
            if take(context, ctypes.addressof(movement)):
                return 10
        return 0

    def en_dk_sets(self, game, number, wanted, wanted_count, take, context, count):
        assert 0 < wanted_count <= 1024
        asked = [wanted[k] for k in range(wanted_count)]
        return self._script(game, number, context, self.set, lambda t: [
            s for s in t.get("sets", []) if s[1] in asked or t.get("stray")], take, count._obj, (
            ("switches", 60), ("unreached", 1), ("jumps", 70), ("lost_jumps", 2), ("passed_over", 3)))

    def en_dk_talk_flags(self, game, number, wanted, wanted_count, take, context, count):
        assert 0 < wanted_count <= 10
        asked = [wanted[k] for k in range(wanted_count)]
        return self._talks(game, number, "flags", self.talk_flag, lambda f, there: f[1] == 0 or f[0] in asked or
                           there.get("stray"), take, context, count)

    def en_dk_talks(self, game, number, wanted, wanted_count, besides, take, context, count):
        assert 0 < wanted_count <= 1024 and besides == 1
        asked = [wanted[k] for k in range(wanted_count)]
        return self._talks(game, number, "steps", self.talk, lambda s, there: s[1] == 0 or s[2] in asked or
                           there.get("stray"), take, context, count)

    def _talks(self, game, number, what, record, wanted, take, context, count):
        assert game.value == 1
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("talks", {}).get(str(number))
        if there is None:
            return 1
        if there.get("answer", 0):
            return there["answer"]
        c = count._obj
        c.files, c.unread, c.why = 9, there.get("unread", 0), 7 if there.get("unread") else 0
        for name, many in (("head", 27), ("takers", 24), ("odd_at", 16), ("differs", 10), ("came_to", 6)):
            given = there.get(name, [])
            getattr(c, name)[:] = [*given, *[0] * (many - len(given))]
        for name, value in (("begun", 11), ("states", 500), ("unreached", 2), ("calls", 90), ("lost", 1), ("words", 800),
                            ("odd", there.get("odd", 3)), ("sets", 70), ("unsettled", 4), ("elsewhere", 5)):
            setattr(c, name, value)
        c.amiss = there.get("amiss", 0)
        for values in there.get(what, []):
            if wanted(values, there):
                step = record()
                _fill(step, values)
                if take(context, ctypes.addressof(step)):
                    return 10
                c.given += 1
                c.talks += values[1] == 0
        return 0

    def _script(self, game, number, context, record, records, take, c, more):
        assert game.value == 1
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("scripts", {}).get(str(number))
        if there is None:
            return 1
        c.header[:] = there.get("header", [0] * 16)
        if there.get("answer", 0):
            return there["answer"]
        c.version, c.events, c.steps, c.amiss = 205, 30, 400, there.get("amiss", 0)
        c.shared, c.shared_amiss, c.runs, c.lost, c.short_of, c.odd = there.get("shared", 0), 0, 40, 1, 2, 3
        c.cut_short = 0
        for name, value in more:
            setattr(c, name, value)
        for values in records(there):
            given = record()
            _fill(given, values)
            if take(context, ctypes.addressof(given)):
                return 10
            c.given += 1
        return 0

    def en_dk_masks(self, game, take, context, count):
        assert game.value == 1
        c = count._obj
        for m in self.plan.get("masks", []):
            mask = self.mask(*m)
            c.given += 1
            if take(None, ctypes.addressof(mask)):
                return 10
        c.sheets, c.refused = 1, self.plan.get("masks_refused", 0)
        return self.plan.get("masks_answer", 0)

    def en_dk_forms(self, game, kind, most, take, context, count):
        assert game.value == 1 and most == 200
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("images", {}).get(str(kind), 1)
        if isinstance(there, int):
            return there
        c = count._obj
        c.places[:] = there["places"]
        c.largest, *rest = there["counts"]
        for (name, _), value in zip(c._fields_[2:], rest):
            setattr(c, name, value)
        for values in there["forms"]:
            form = self.form(*values)
            c.forms += 1
            if take(None, ctypes.addressof(form)):
                return 10
        return 0

    def counted(self, name, asked, take):
        time.sleep(self.plan.get("sleep", 0))
        there = self.plan.get("counts", {}).get(name, 1)
        if isinstance(there, int):
            return there
        assert asked == there["asked"], asked
        for what, of, n in there["tallies"]:
            tally = self.tally(what, tuple(of), tuple(n))
            if take(None, ctypes.addressof(tally)):
                return 10
        return there.get("answer", 0)

    def lists(self, ask):
        a = ask._obj
        return [[a.maps[k] for k in range(a.map_count)],
                [[a.lines[k].row, *a.lines[k].voices] for k in range(a.line_count)],
                [a.texts[k] for k in range(a.text_count)],
                [[a.people[k].person, a.people[k].talk] for k in range(a.people_count)]]

    def en_dk_count_talks(self, game, ask, take, context):
        assert game.value == 1
        return self.counted("talks", self.lists(ask), take)

    def en_dk_count_voices(self, game, ask, take, context):
        assert game.value == 1
        return self.counted("voices", self.lists(ask), take)

    def en_dk_count_speakers(self, game, ask, take, context):
        assert game.value == 1
        return self.counted("speakers", self.lists(ask), take)

    def en_dk_named_steps(self, game, ask, kinds, kind_count, take, context, count):
        assert game.value == 1
        there = self.plan.get("counts", {}).get("steps", 1)
        if isinstance(there, int):
            return there
        asked = [*self.lists(ask), [[kinds[k].bank, kinds[k].kind] for k in range(kind_count)]]
        assert asked == there["asked"], asked
        c = count._obj
        c.scripts, c.having, c.unread, c.cut_short = there["count"]
        for values in there["steps"]:
            step = self.named_step(*values[:7], tuple(values[7]), *values[8:10], tuple(values[10]), *values[11:])
            if take(None, ctypes.addressof(step)):
                return 10
        return 0

    def en_dk_talk_ways(self, game, ask, wanted, take, context, count):
        assert game.value == 1
        there = self.plan.get("counts", {}).get("ways", 1)
        if isinstance(there, int):
            return there
        w = wanted._obj
        asked = [*self.lists(ask), *([[k.bank, k.kind] for k in kinds[:n]] for kinds, n in (
            (w.kinds, w.kind_count), (w.behind, w.behind_count))), list(w.questions[:w.question_count])]
        assert asked == there["asked"], asked
        c = count._obj
        c.scripts, c.having, c.unread, c.cut_short, c.others = there["count"]
        c.ways = len(there["ways"])
        for values, asks in there["ways"]:
            way = self.talk_way(*values[:7], tuple(values[7]), values[8], len(asks), *values[9:], tuple(tuple(a) for a in asks))
            if take(None, ctypes.addressof(way)):
                return 10
        return 0

    def en_dk_count_models(self, game, most, take, context):
        assert game.value == 1
        return self.counted("models", most, take)

    def en_dk_count_colours(self, game, most, take, context):
        assert game.value == 1
        return self.counted("colours", most, take)

    def en_dk_tile(self, game, sheet, level, column, row, pieces, what, shrink, pixels, room, picture):
        assert game.value == 1 and shrink in (1, 2, 4, 8) and what in (0, 1)
        time.sleep(self.plan.get("sleep", 0))
        p = picture._obj
        p.width = p.height = p.bytes = p.seen = 0
        colour = self.plan["tiles"].get("%d/%d/%d/%d/%d" % (sheet, level, column, row, pieces), 1)
        if isinstance(colour, int):
            return colour
        side = self.plan["side"] // shrink
        data = b"".join(bytes([(colour[0] + x * shrink) % 256, (colour[1] + y * shrink) % 256, *colour[2:]]) for y in range(side)
                        for x in range(side))
        box = self.plan.get("outside", {}).get("%d/%d/%d/%d" % (sheet, level, column, row), [0, 0, side, side])
        if what == 0:
            data = b"".join(data[i * 4:i * 4 + 4] if box[0] <= i % side < box[2] and box[1] <= i // side < box[3]
                            else bytes(4) for i in range(side * side))
        elif "seam" in self.plan:
            data = b"".join(data[i * 4:i * 4 + 3] + bytes([210 if i % side == self.plan["seam"] else data[i * 4 + 3]])
                            for i in range(side * side))
        p.width, p.height, p.bytes = side, side, len(data)
        if p.bytes > room:
            return 6
        ctypes.memmove(pixels, data, len(data))
        return 0

    def en_dk_heights(self, game, sheet, level, puts, put_count, samples, room, whose, tiles, floors, land):
        assert game.value == 1 and level == 0
        there = self.plan.get("land", {}).get(str(sheet), 7)
        out, side = land._obj, 2625
        out.side, out.bytes, out.area, out.west, out.north = side, side * side * 2, 61 if sheet == 10 else 60, 7040, 16512
        if samples is None or room < out.bytes:
            assert samples is None and room == 0 and whose is None and tiles is None and floors is None
            return 6
        if isinstance(there, int):
            return there
        # A box may say whose ground it is; the library fills in the rest, so here it gets a height of its own.
        data, owners = array.array("h", [there.get("fill", 60)]) * (side * side), bytearray(side * side)
        for column, row, width, height, value, *owner in there["boxes"]:
            line = array.array("h", [value + there.get("slope", 0) * k for k in range(width)])
            for r in range(row, row + height):
                data[r * side + column:r * side + column + width] = line
                owners[r * side + column:r * side + column + width] = bytes(owner or [1]) * width
        ctypes.memmove(samples, data.tobytes(), out.bytes)
        ctypes.memmove(whose, bytes(owners), len(owners))
        for k in range(41 * 41):
            tile = there.get("tiles", {}).get("%d/%d" % (k % 41, k // 41), there["tile"])
            tiles[k].squares, tiles[k].afar, tiles[k].maps, tiles[k].none = tile
        out.from_squares, out.from_afar, out.cut_short = 4321, 1234, there.get("cut", 0)
        out.from_maps, out.slabs, out.slab_samples = there.get("maps", 0), 3, 12675
        out.specks, out.marks, out.filled, out.sloped = 21, 9, 6543, 210
        self.put = [(p.map, p.x, p.y, p.z) for p in puts[:put_count]]
        assert self.plan.get("any_puts") or self.put == [tuple(p) for p in there.get("puts", [])], self.put
        for k, (number, *_) in enumerate(self.put):
            one = self.plan.get("floors", {}).get(str(number), 1)
            if isinstance(one, int):
                floors[k].pieces.why = one
            else:
                _fill(floors[k], [len(one["cells"]), *one["counts"]])
                _fill(floors[k].pieces, one["pieces"])
        for to, numbers in zip((out.squares, out.afar), there["pieces"]):
            for (name, _), number in zip(to._fields_, numbers):
                setattr(to, name, number)
        return 0

    def en_dk_cave_floor(self, game, number, cells, room, cave):
        assert game.value == 1
        there = self.plan.get("floors", {}).get(str(number), 1)
        if isinstance(there, int):
            return there
        given = [(r + 100 * k, c, h) for k in range(there.get("times", 1)) for r, c, h in there["cells"]]
        _fill(cave._obj, [len(given), *there["counts"]])
        _fill(cave._obj.pieces, there["pieces"])
        if len(given) > room:
            return 6
        for k, (r, c, h) in enumerate(given):
            cells[k].row, cells[k].column, cells[k].height = r, c, h
        return 0


def main() -> int:
    with open(sys.argv[2], encoding="utf-8") as f:
        plan = json.load(f)
    if "raw" in plan:
        sys.stdin.buffer.readline()
        sys.stdout.buffer.write(bytes.fromhex(plan["raw"]))
        return 0
    spec = importlib.util.spec_from_file_location("devkit_helper", sys.argv[1])
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    play(helper, plan)
    return helper.main()


def play(helper, plan: dict) -> None:
    """The library in the helper's hands: this one."""
    helper._load = lambda path: Library(plan)
    helper._keeper = lambda lib, taker: taker(lib.en_dk_keep.call)
    Library.room = helper._Room
    Library.place, Library.mask, Library.fight, Library.flag = helper._Place, helper._Mask, helper._Fight, helper._Flag
    Library.form, Library.tally, Library.named_step = helper._Form, helper._Tally, helper._NamedStep
    Library.talk_way = helper._TalkWay
    Library.body, Library.switch, Library.talk = helper._Body, helper._Switch, helper._Talk
    Library.play, Library.movement, Library.turning = helper._Play, helper._Movement, helper._Turning
    Library.set, Library.talk_flag = helper._Set, helper._TalkFlag


if __name__ == "__main__":
    sys.exit(main())
