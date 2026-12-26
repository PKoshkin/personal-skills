# The cooking page, its database and the archive

`cook.py` below means `python3 <skill folder>/scripts/cook.py`. It runs from any folder and finds the archive itself.

## The artifact

- «Ninja: готовка»
  - slug `b72d3e98-3817-42ab-9628-be7bb5e97279`
  - link https://claude.ai/artifact/Pcvp2J5y8nGxgKMXrTsmHS
- One page serves all cooks. It shows the cook named in `app/state`: steps with ticks, the timers, a sticky timer bar,
  the journal, and the History tab. The capabilities are `db` and `tts`. The page source is `assets/cook-page.html`.
- **Sharing.**
  - The user made the page public on 2026-12-12: anyone with the link who is signed in to Claude can read the
    database. Only the owner (the user, and you through the tools) writes.
  - Call `get_artifact` once per session and look at `read`. While it is `public`, every `db_write` must carry
    `shared_live: "public"`. For `owner`, leave the field out.
- **Writing rules.**
  - Send one `db_write` at a time. Every op on a document that exists needs `ifVersion`, taken from your last write
    result or a read. A refused call writes nothing: read again and resend.
  - After a call with many ops, wait 2 s before the next one.
  - **A long recipe or meta already in a file** goes with `db_write_files`: the same ops, with `file_path` instead of
    `data`, sent byte for byte, so nothing is retyped. The files must lie inside the working directory. `cook.py state`
    then marks those documents as partly unknown until you read them again.
  - Values are plain text: the page never renders HTML from the database.

## Database layout

| Path | Written by | Content |
|---|---|---|
| `app/state` | Claude | `{"current": "<cook id>"}` while a cook is on, `{"current": null}` otherwise |
| `cooks/<id>` | Claude | meta: `title`, `date` (YYYY-MM-DD; History sorts by it), `status` (`planned` · `cooking` · `done` · `test`), `summary`, `device`, `ingredients` (list of strings) |
| `cooks/<id>/data/recipe` | Claude | the recipe (below) |
| `cooks/<id>/data/progress` | page | `{"steps": {"<step id>": {"done": bool, "at": ms, "timer": {"start": ms, "sec": s, "add": s, "stop": ms or null}}}}` |
| `cooks/<id>/log/claude-N` | Claude | `{"entries": {"<key>": entry}}`: the user's words, your notes, recipe changes |
| `cooks/<id>/log/page-N` | page | ticks, timer starts and stops, notes the user typed on the page |

- **Cook id**: `YYYY-MM-DD-latin-slug`, with the cooking day in Berlin, e.g. `2026-12-14-chicken-potatoes`. Never
  reuse or rename one.
- **Status**:
  - `cooking` means the page shows the cook live and lets the user tick and write notes;
  - `done` and any cook other than `app/state.current` are read-only on the page;
  - `test` cooks stay out of History unless they are open.
- A running timer ends at `start + (sec + add) * 1000`. "Over" means that time has passed without `stop`.

## The recipe document

Start from `assets/recipe-example.json`, which is a complete example of the format and the style. Check every draft
with `cook.py check <file or cook folder>`, which reports errors, warnings and an outline.

```
{"rev": 1,
 "intro": "one line: total time from the first start, hands-on time",
 "sections": [{"id": "plan", "title": "Этапы", "open": true, "text": "..."}, ...],
 "stages":   [{"id": "meat", "title": "Говядина под давлением", "time": "0:00–0:45"}, ...],
 "order":    ["s1", "s2", ...],
 "steps":    {"s1": {"stage": "meat", "title": "...", "text": "...", "see": "...", "warn": "...",
                     "timer": {...}, "rev": 2}}}
```

- **Sections**, collapsible above the steps:
  - Этапы: the timeline, open;
  - Что нужно: food with German names where useful, plus the tools; open;
  - Пульт: the controls cheat sheet, copied from the example; closed;
  - Что написать после: the 2–4 questions whose answers would improve the next cook; closed.
- **Stages** group the steps under headings. `time` is relative to the first START ("0:45–1:40"), or "до старта".
  Keep a stage's steps together in `order`.
- **Step fields**:
  - `text` is required.
  - `title` is a 2–4 word name, shown bold; it is also used in the log.
  - `see` is what the user should see or hear when the step works: the display, the look of the food.
  - `warn` is the likeliest problem and its exact fallback.
  - `rev` is the recipe rev in which the step last changed. The page tags it «изменено».
- **Timer**: `{"kind": "program" | "action", "min": minutes, "max": minutes (optional), "label": "≤ 28 chars",
  "alarm": "what the voice says", "replaces": "<step id>" (optional)}`.
  - `program` starts by itself when the step is ticked. Use it on the step that ends with START/STOP of a program, and
    write "и отметь шаг" there. It counts from the tick, so `min`/`max` include `PrE` and the release.
  - `action` shows a «Старт» button, for something the user does: rest, stir, marinate. Ticking the step stops it.
  - With a `max`, the timer rings at `min` ("пора проверить") and then counts overtime. `see` or `warn` says what to
    check and what to do by `max`.
  - `replaces` names an earlier step whose program this step redoes, such as a restart after an early `End`. Ticking
    this step, or its «Старт», stops that step's timer if it still runs. Without it the old timer rings too: a recipe
    change never touches a running timer.
  - Ticking a later step also stops every timer that has already rung.
  - Every step that involves waiting gets a timer. That was the user's first request.
- **Text tokens**:
  - `[[START/STOP]]` is a button, slider position or dial function;
  - `{{PrE}}` is text on the display, and `{{200}}`, `{{20:00}}` are values as the display shows them;
  - `**bold**` marks what matters;
  - lines starting with `- ` or `1. ` become lists, and `\n` breaks lines.
- **Step ids** are stable for the cook's whole life, because ticks and timers are keyed by them:
  - use `s1`…`sN`, and give a new step a fresh id (`s24`, `s5b`);
  - never renumber; the displayed numbers follow `order` by themselves;
  - to drop a step, remove it from `order` and keep its object.

## The log (claude-N)

An entry is `{"at": ms, "kind": "user" | "feedback" | "claude" | "change", "text": "...", "photos": n, "step": "<id>"}`.
The last two fields are optional.

- **user**: a message from the user, **word for word**: typos, line breaks, everything. `cook.py said` prints it
  exactly as stored, with the message's real time and its photo count. Copy its entries unchanged. A slash command
  comes out as the user typed it, `/ninja-foodi <their words>`, not as the transcript's tags. The photos sent with it
  count as its own. A message sent while you were working is printed like any other: take it with `--last N`.
- **feedback**: the user's verdict after the cook, word for word (`said --kind feedback`).
- **claude**: a one-to-three-sentence note of what you told the user or decided, or a fact that happened, e.g.
  "{{OPN Lid}} через 51 мин после старта".
- **change**: what changed in the recipe and why, e.g. "Шаг 15: готовность по виду мякоти, а не по ножу."
- **Keys** must be unique within the document. `said` keys an entry by its time (`<base36 ms>-u`) and prints a key and
  time for your note (+1 s) and for a change entry (+2 s), both `-c`. For a note without a message, use `cook.py now`
  and the key `<key>-c`.
- `step` ties an entry to one step, and `cook.md` shows the step's number. Set it on notes and changes about one step.
- Log messages about the dish, from the first message that started it to the feedback. Leave out talk about other
  things, such as the skill's own code.
- When `cook.py state <id>` says a `claude-N` chunk is over ~150 KiB, start `claude-N+1` with `set`.

## Ops to send with db_write

Fill the placeholders. One call commits all its ops or none.

**Create a cook.** The three cook documents are new, so they take no ifVersion. Read `app/state` first with
`db_get` to get its version. `cook.py new` has already made the local folder.
```
[{"op": "set", "path": "cooks/<id>", "data": <meta.json>},
 {"op": "set", "path": "cooks/<id>/data/recipe", "data": <recipe.json>},
 {"op": "set", "path": "cooks/<id>/log/claude-1", "data": {"entries": {<entries from said>,
   "<k>-c": {"at": <ms from said>, "kind": "claude", "text": "План: …"}}}},
 {"op": "merge", "path": "app/state", "ifVersion": <v>, "data": {"current": "<id>"}}]
```

**Log a message** (the turn's one db_write; several entries in one op are fine):
```
{"op": "merge", "path": "cooks/<id>/log/claude-1", "ifVersion": <v>,
 "data": {"entries": {"<k>-u": <entry from said>, "<k>-c": {"at": <ms from said>, "kind": "claude", "text": "..."}}}}
```

**Change steps**: the turn's one call, with two ops. Its log op also carries the user's entry and your note.
```
{"op": "merge", "path": "cooks/<id>/data/recipe", "ifVersion": <v>,
 "data": {"rev": <R+1>, "steps": {"s7": {"text": "...", "warn": {"__delete__": true}, "rev": <R+1>}}}}
{"op": "merge", "path": "cooks/<id>/log/claude-1", "ifVersion": <v>,
 "data": {"entries": {"<k>-u": <entry from said>, "<k>-c": <your note>,
                      "<k2>-c": {"at": ..., "kind": "change", "step": "s7", "text": "Шаг 7: ..."}}}}
```

**Add a step** (a restart, a forgotten step): a fresh id, the whole new `order`, and for a restart `replaces`.
```
{"op": "merge", "path": "cooks/<id>/data/recipe", "ifVersion": <v>,
 "data": {"rev": <R+1>, "order": ["s1", ..., "s5", "s5b", "s6", ...],
          "steps": {"s5b": {"stage": "veg", "title": "...", "text": "...", "see": "...", "rev": <R+1>,
                            "timer": {"kind": "program", "min": 33, "max": 43, "label": "...", "alarm": "...",
                                      "replaces": "s5"}}}}}
```
- Leave done steps alone. A change would tag them «изменено», and what the step said when they did it would be lost.
  The fix goes into a new step after them.
- Resend `stages` (the whole array) only when the timeline shifts by more than ~10 min.
- Nested objects merge, so send only the fields that change. Arrays are replaced whole, so to add or move a step send
  the whole new `order`.
- `{"__delete__": true}` removes a field.
- Keep the local `recipe.json` in step: edit it the same way and run `cook.py check`.
- The page keeps every tick and timer, keeps its scroll position, tags the changed steps and says «Рецепт обновлён».

**Finish**:
```
{"op": "merge", "path": "cooks/<id>", "ifVersion": <v>, "data": {"status": "done", "summary": "..."}}
{"op": "merge", "path": "app/state", "ifVersion": <v>, "data": {"current": null}}
```

## Reading

- **Where the user is**: `db_get cooks/<id>/data/progress` shows which steps are ticked and which timers run.
  - A timer's elapsed time is now minus `start`. `add` holds the minutes they added with +1/−1.
  - Read it before you answer "что дальше" or "сколько ещё", unless the user just told you.
- **What the transcripts already know**: `cook.py state <id>` costs no database call. It gives each document's last
  version, `app/state`, the recipe outline with ticks as last read, and the log chunks with their sizes. Use it after a
  context compaction, or when you are unsure of a version.

## Archive after the cook

The database is the live copy. `data/ninja-foodi/` in the personal-skills repo is the archive for later analysis,
written straight from what the tools returned, so nothing is retyped.

1. Log the feedback, then merge the meta to `done` with a summary. Set `app/state` to null.
2. Read fresh, right before archiving:
   - `db_get cooks/<id>`
   - `db_list cooks/<id>/data`
   - `db_list cooks/<id>/log`
3. Run `cook.py archive <id>`. It writes:
   - `meta.json`, `recipe.json`, `progress.json` and `log.json` (every chunk) into `data/ninja-foodi/cooks/<id>/`;
   - the user's photos into `photos/`, taken from the transcripts;
   - a readable `cook.md`: summary, steps with tick times and timer runs, the whole timeline with the user's words;
   - `data/ninja-foodi/history.md`, the table of all cooks.
4. The archive also compares every message the user sent in the cook's time span with the log:
   - **DIFFERS**: the log has their words wrong;
   - **MISSING**: a message is not in the log. One that another archived cook's log holds is only counted: feedback
     given days later stretches the time span over the dishes in between. So archive those dishes first.
   - It prints ready ops to fix both. Drop any MISSING message that was not about the dish, send the rest, read the
     log again (`db_list cooks/<id>/log`) and rerun archive until it is clean.
5. Optional whole-database check, once every cook is archived: `db_usage` bytes must equal
   `cook.py bytes --current none`. The archive holds every cook, including tests.
6. Put the cook's lessons into `references/cooking-notes.md`.
7. Commit only if the user asks.

`cook.py archive --dry-run` writes nothing and compares the result with the files already there. `--out DIR` writes
the result elsewhere.

## Changing the page itself

1. Edit `assets/cook-page.html`.
2. Run `python3 <skill>/dev/build.py`. It builds `dev/page.dev.html` with a stand-in database (`dev/dev-runtime.js`),
   seeded from `dev/seed-test.json` plus every archived cook.
3. Preview it with the `ninja-dev` server in the personal-skills repo's `.claude/launch.json`:
   `http://localhost:8765/page.dev.html?reset`.
   - `window.__dev.set/merge/get/dump/reset` change the stand-in database from the console. A recipe merge there
     shows how a live update looks.
   - A plain `file://` preview cannot keep data: local files open as `data:` URLs, where storage is disabled.
4. Publish with `publish_files`:
   - the slug, `base_version` from `get_artifact`, `files: [{"as": "index.html", "path": ".../assets/cook-page.html"}]`;
   - plus `shared_live: "public"` and `artifact_title: "Ninja: готовка"` while the page is public.
   - The capabilities (`db`, `tts`) stay as they are.
5. Page rules:
   - never write to the database on load or from a timer, only on a tap;
   - show database values with `textContent`;
   - one write at a time per document;
   - a 10 s "база не отвечает" message, no automatic reloads;
   - no `alert`/`confirm`;
   - sound only after a tap, since browsers block audio until then.
