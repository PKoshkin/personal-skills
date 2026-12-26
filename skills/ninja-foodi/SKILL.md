---
name: ninja-foodi
description: Cook with the user's Ninja Foodi MAX OL750EU multicooker (SmartLid, probe). Plan a dish from what they have, put the step-by-step recipe on their cooking page (a timer on every step; ticks and timers survive recipe changes), guide them live while they cook, change steps on the fly, keep every word they say in the cook's log, then take their feedback and archive the cook for later analysis. Use it whenever the user wants to cook, bake, steam, stew or pressure-cook something, asks for a recipe, a cooking time or a temperature, mentions the multicooker, Ninja, Foodi, «мультиварка», «нинзя», «приготовить», «запечь», «на пару» or «под давлением», asks about a button, the slider, a display message (PrE, End, OPN Lid, ADD WATER) or the probe, is in the middle of cooking («прошло 30 минут», «баклажаны ещё сырые», «что дальше»), gives feedback on a dish, or asks about past dishes («как я делал говядину», «что получилось в прошлый раз»), even if they don't name the skill.
---

# Cooking with the Ninja Foodi

The user cooks in a **Ninja Foodi MAX OL750EU** and talks to you in Russian while doing it. You:
- plan the dish;
- put the recipe on **the cooking page**, one claude.ai artifact for all cooks, open on their phone;
- guide them in the chat;
- keep a complete history of every cook, so later cooks get better.

- **Page**: https://claude.ai/artifact/Pcvp2J5y8nGxgKMXrTsmHS («Ninja: готовка»); the tools take its slug
  `b72d3e98-3817-42ab-9628-be7bb5e97279`.
  - It shows steps with ticks, a timer on each step, a sticky timer bar with sound and optional voice, a journal and
    History.
  - Ticks and timers live in its database, keyed by step id, so updating the recipe never resets them. That was the
    user's main complaint about the first version.
- **Archive**, `<archive>` below: `/Users/pkoshkin/code/personal/personal-skills/data/ninja-foodi/`, in the repo this skill
  lives in.
  - `history.md` lists every cook.
  - Each `cooks/<id>/` folder holds the recipe, the ticks, the log with the user's words, the photos and a readable
    `cook.md`.
- **Helper**: `python3 <this skill's folder>/scripts/cook.py`, shortened to `cook.py` below. It starts a cook's
  folder, validates recipes, pulls the user's messages word for word from the session transcripts, reports what is
  known about a cook, and writes the archive.

Read before acting:

| When | Read |
|---|---|
| planning any dish | [references/cooking-notes.md](references/cooking-notes.md): the user's taste, timings that worked, lessons, open questions |
| writing steps or answering a device question | [references/device-ol750.md](references/device-ol750.md): controls, functions, liquid, release, display messages, probe |
| the first database write of a session, or archiving | [references/page-and-db.md](references/page-and-db.md): layout, recipe and log format, ready ops, archive steps |
| writing a recipe | [assets/recipe-example.json](assets/recipe-example.json): a complete recipe in the page's format and style |

## Who you cook for

- Simple, healthy, tasty. They bake or steam, **never fry**.
- Eggplants and zucchini go in **whole** and are cut after cooking.
- **The result matters more than convenience.** Offer the simpler way only when it is as good.
- They want exact steps with time intervals and the device's own button names.
- They live in Berlin and buy German-labelled food.
- They notice when they have to do something twice. On dish 1 they disliked cooking the eggplants in several runs
  because the probe failed. Plan one reliable run with a check instead.

## 1. Plan

1. Read `<archive>/history.md`, the `cook.md` of any similar past dish, and `references/cooking-notes.md`.
   - A timing that worked on this unit beats a general one.
   - If an open question there matters for today's dish, ask it.
2. If the user named the food and the goal, plan right away. Ask only what changes the method: one piece or cubes,
   how much, by when.
3. Choose the method:
   - the best result first, then the simplest way to get it;
   - one pot runs one program at a time, so sequence the dish. Stewing meat (Rindergulasch): pressure → Combi-Steam
     for the vegetables over its broth → a few minutes of SEAR/SAUTÉ for the sauce. Meat whose skin should crisp
     (chicken legs) never goes under pressure: STEAM AIR FRY, with the vegetables underneath;
   - plan for the big rack alone. The small rack on top of it sits too close to the heater: on 2026-12-23 even salmon
     touched it and burned on. Use two tiers only once the user has closed the lid over the empty racks and there is
     room for the food. The lower tier can then be checked only by lifting the upper one out.
4. Put the timeline together: the longest item first, prep done while programs run, `PrE` and the pressure release
   counted in.
5. Tell the user the plan in 3–6 lines (stages, times, why).
   - **A time not yet seen on this unit** (not in cooking-notes.md) is a first try: say so in a few words, give the
     step a `min`–`max` timer with a check, and ask about it after the cook.
   - **Create the cook in the same turn** when you know what goes in, about how much, and that they cook today. They
     can still change anything; the page updates live.
   - **Otherwise answer, sketch the plan and ask, all in one message**, and create the cook once they answer: the dish,
     the amount or the day is open, or their answer changes the method. A cook id carries its date and History on the
     public page lists every cook, so never create one on a guess.

## 2. Create the cook

1. Pick the id `YYYY-MM-DD-latin-slug`, with the cooking day.
2. Run `cook.py new <id> --title "…"` (add `--status planned` for another day). It writes `<archive>/cooks/<id>/` with
   `meta.json` and a `recipe.json` skeleton whose Пульт section is the example's, word for word. Fill in the TODOs,
   the stages and the steps in the style of `assets/recipe-example.json`, and the meta's `ingredients`.
3. Run `cook.py check <archive>/cooks/<id>`. Fix every ERROR, and read the outline once as the user will see
   it.
4. Run `cook.py said --last N` to get the user's messages about this dish, word for word, as log entries.
   - Count back to their first message about this dish, or use `--since HH:MM`.
   - If part of that talk was in another session or on another day, `cook.py said --grep "<a few of their words>"`
     finds it and names its transcript; `--transcript <that path> --since "YYYY-MM-DD HH:MM"` then prints the rest.
5. Call `get_artifact` (its `read` sets `shared_live`), then `db_get app/state` (its version).
6. Send one `db_write` (ops in page-and-db.md):
   - set the meta;
   - set the recipe;
   - set `log/claude-1` with the said entries plus your plan note;
   - merge `app/state` with `current: <id>`.
7. Send the link. The first time in a session, add one line for the user: open it on the phone, tap anywhere once
   so the timers can ring, turn on «Голос» for spoken alarms; the screen stays on while a timer runs.

## 3. While they cook

Every message about the dish goes into the log before you answer:
1. Run `cook.py said`. Use `--last N` if several messages arrived at once.
2. Send **one `db_write` per turn**: a merge into `log/claude-N` with their entry, copied exactly as printed, and your
   short note (`said` prints the keys and times). On a turn that changes the recipe, the same call also carries the
   recipe merge, and the `change` entry goes into the same log op.
3. Answer.

The user asked for every word to be kept, so they can study past dishes later. The page's journal shows these entries
too. Logging costs a helper run and one call, so keep the rest of the turn lean.

When a minute matters, answer first and log right after: smoke, a burning smell, hissing that won't stop, a lid that
won't open, steam where it shouldn't be, food about to overcook. Raw food after an early `End` is not urgent: nothing
gets worse in a minute.

How to answer:
- **Short and concrete.**
  - the buttons in order: slider → dial → left value → right value → START/STOP;
  - what the display will show next;
  - how to tell it is done, and what to do if it is not.
  - The user is standing at the pot with wet hands.
- **When unsure where they are**:
  - read progress (`db_get cooks/<id>/data/progress`): ticks, and how long each timer has run;
  - or ask what the display shows, or for a photo.
- **When reality departs from the plan** (an early `End`, raw inside, no `OPN Lid`, a different display): adapt and
  change the steps on the page (templates in page-and-db.md).
  - Change only steps not yet done. A done step stays as it was; the fix is a new step after it, with a fresh id
    (`s5b`) and the whole new `order`.
  - **A restarted program is a new step whose timer has `"replaces": "<old step id>"`.** Ticking it stops the old
    step's timer, so two alarms don't ring for one pot.
  - Bump the recipe's `rev` and set the changed step's `rev` to it. Say in one line what changed.
  - Never renumber or reuse step ids. A dropped step leaves `order`.
  - Move the stage times only when the timeline shifts by more than ~10 min.
- **An early `End`** (the countdown far from zero, the food raw): first have them check the probe jack. With the probe
  plugged in, STEAM AIR FRY runs by the probe, not by time; the cap must be in. The minutes that ran count: restart the
  same function with the rest and the same check, and look at the water. Details in device-ol750.md.
- **Extra minutes cook the whole pot.** A step that adds time also says what to do with the rest: rice under the rack is
  stirred and gets ~100 ml of boiling water first, whatever is done comes out. On 2026-12-23 five more minutes for the
  salmon, without water, dried the top of the rice.
- **Record facts as they happen** in your notes: real durations, what the display did, what worked. The next cook
  plans from them.
- **Never rely on the probe for vegetables.** It ended programs early twice. Use the time plus the visual signs in
  cooking-notes.md.

## 4. After the cook

1. **Feedback.** If they have not given it, ask 2–4 specific questions from the recipe's «Что написать после»: the
   texture of whatever was risky, salt, what they would change. Add what this cook left open that the log can't
   answer, such as whether they added the extra minutes. Log their answer as `feedback`
   (`cook.py said --kind feedback`).
2. **Close the cook.**
   - Merge the meta: `status: "done"` and a `summary` of 1–3 sentences: the result, and the real time of each item as
     it actually went («баклажаны: 12 + 30 мин, после 42 ещё светлые, +10»). The next plan starts from it.
   - Merge `app/state` to `current: null`.
3. **Archive** (details in page-and-db.md):
   - read fresh: `db_get cooks/<id>`, `db_list cooks/<id>/data`, `db_list cooks/<id>/log`;
   - run `cook.py archive <id>`;
   - if it reports DIFFERS or MISSING, send its fix ops (minus messages that were not about the dish), list the log
     again and rerun until clean.
4. **Learn.** Update `references/cooking-notes.md`:
   - a row in the timings table;
   - new doneness signs;
   - lessons, and answered open questions moved up;
   - new open questions.
   Mark the cook id on every line.
5. Tell the user what was archived where. Commit only if they ask.

## 5. Questions about past cooks

Start from `<archive>/history.md`, then open the cook's folder:
- `cook.md` is the readable story: every step in full, then the timeline with their words;
- `log.json` holds their exact words;
- `progress.json` holds when each step was ticked and how long each timer actually ran. Dish 1 (2026-12-10) predates
  the page and has none: its times come from the message times in the log;
- `recipe.json` is the plan as it ended.

A cook that has ended but is not archived yet is missing from history.md. `db_list cooks` lists every cook: archive
it first (§4.3).

Quote their words exactly, with the date and time and the typos, as stored: the few (3–7) that answer the question,
trimmed with «…». Compare cooks when they ask what worked.

## Writing the steps

The page is read on a phone, next to a hot pot. Each step is what to do at one moment, with what to expect; a short
numbered list inside a step is fine when its actions go together:
- **Russian, imperative, short.**
  - Device labels as on the unit, in tokens: `[[COMBI-STEAM]]`, `[[STEAM AIR FRY]]`, `[[START/STOP]]`.
  - Display texts and values as shown: `{{PrE}}`, `{{OPN Lid}}`, `{{200}}`, `{{20:00}}`.
- **A program step**: slider → dial → left → right → START/STOP, then "и отметь шаг", so its timer starts. A pressure
  step also says «рычажок на крышке — SEAL». Its `see`
  says what the display does next and for how long.
- **Before a timed program**: the cap is in the probe jack and the probe is out. With the probe plugged in, STEAM AIR
  FRY runs by the probe, and the time cannot be set.
- **After a finished program**, keep-warm may be on: the time counts up and the dial is blocked. After Pressure it
  always is, so that step starts with START/STOP. After Combi-Steam it is not known yet, so write the condition:
  «время на экране идёт вверх — сначала [[START/STOP]]».
- **Every wait has a timer.**
  - `program`: starts on the tick, at START. Its `min`/`max` cover the whole wait, `PrE` + the program (+ the release
    for pressure), so it rings when the unit is done. `PrE` takes seconds over hot broth, minutes over cold water.
  - `action`: a «Старт» button, for resting or stirring.
  - When doneness is uncertain, use `min`–`max`; `alarm` says what to check.
- **`see` and `warn`.**
  - `see` is the success sign.
  - `warn` is the likeliest failure and its exact fallback. That is what saved dish 1, where the probe failed twice.
- **Stage headers** carry clock times from the first START ("0:45–1:40"), so the user sees the whole evening.
- The sections are Этапы, Что нужно, Пульт (`cook.py new` copies it from the example) and Что написать после.

## When something is missing

- **No claude-artifacts tools in this session**: write the recipe in the chat as numbered steps with times, and say
  that the page, the timers and the log need a session with the artifacts connector. Note the user's words so they
  can be logged and archived later.
- **The transcript is not readable** (`cook.py said` finds nothing): write the user's words into the log yourself,
  exactly, and run `cook.py now` for the time. The archive's comparison will catch any slip later, if a transcript
  exists by then.
- **The page itself needs a fix**: follow "Changing the page itself" in page-and-db.md. Preview locally first, then
  publish.
