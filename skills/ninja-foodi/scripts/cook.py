#!/usr/bin/env python3
"""Helper for the ninja-foodi skill: recipe checks, what is known about a cook, and the cook archive.

The cooking page keeps every cook in its artifact database. Claude reads and writes that database with the
claude-artifacts tools, and every call and its answer also lands in Claude Code's session transcripts on this
Mac (~/.claude/projects/*/<session>.jsonl). This script reads those transcripts, so nothing is retyped by hand:

  said [--last N]        the user's latest message(s) in this session, word for word, as log entries ready for
                         db_write (exact time, photo count), plus keys and times for Claude's note and a change
                         entry after them; --grep TEXT finds messages in other sessions and days
  new COOK_ID --title T  start a cook folder: meta.json and a recipe.json skeleton with the Пульт section
                         copied from the example
  now                    time for a log entry: {"at": ms, "key": sortable base-36 key, "berlin": "HH:MM:SS"}
  check PATH             validate a recipe.json, or a cook folder (recipe.json and meta.json); print the outline
  state COOK_ID          what the transcripts know about a cook: each document's version, the recipe outline with
                         ticks and timers as last read, the log chunks
  archive COOK_ID        write data/ninja-foodi/cooks/<id>/ from the latest database reads in the transcripts
                         (meta, recipe, progress, every log chunk), save the user's photos, write cook.md and
                         history.md, and check that every message of the user in the cook's time span is in the
                         log word for word
  bytes [COOK_ID ...]    the db_usage byte count the local archive predicts, to compare with db_usage

Standard library only, Python 3.9+.
"""
import argparse
import base64
import copy
import difflib
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SLUG = "b72d3e98-3817-42ab-9628-be7bb5e97279"
SHORT = "Pcvp2J5y8nGxgKMXrTsmHS"
HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
REPO = SKILL.parent.parent
DATA = REPO / "data" / "ninja-foodi"
COOKS = DATA / "cooks"
PROJECTS = Path.home() / ".claude" / "projects"
BERLIN = ZoneInfo("Europe/Berlin")
DOC_OVERHEAD = 205  # db_usage counts this many bytes per document on top of its compact JSON
MAX_DOC = 256 * 1024
TOOL = "mcp__claude-artifacts__"
WATCHED = ("db_get", "db_list", "db_query", "db_write", "db_write_files")

MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря"]
STATUS_RU = {"planned": "запланировано", "cooking": "готовится", "done": "приготовлено", "test": "тест"}
KIND_RU = {"check": "Отмечен", "uncheck": "Снят", "timer": "Таймер", "note": "Заметка (ты, на странице)",
           "user": "Ты", "feedback": "Фидбек (ты)", "claude": "Claude", "change": "Рецепт изменён"}
SYS_KINDS = {"check", "uncheck", "timer"}
USER_KINDS = {"user", "feedback"}


# ------------------------------------------------------------------------------------------------ helpers
def b36(n):
    digits, s = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while n:
        n, r = divmod(n, 36)
        s = digits[r] + s
    return s or "0"


def berlin(ms):
    return datetime.fromtimestamp(ms / 1000, BERLIN)


def hm(ms):
    return berlin(ms).strftime("%H:%M") if ms else "?"


def parse_ts(s):
    if not s:
        return None
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def clock(sec):
    sec = int(round(sec))
    h, rest = divmod(abs(sec), 3600)
    m, s = divmod(rest, 60)
    sign = "-" if sec < 0 else ""
    return f"{sign}{h}:{m:02d}:{s:02d}" if h else f"{sign}{m}:{s:02d}"


def minutes(x):
    if x is None:
        return "?"
    return f"{round(x * 60)} с" if x < 1 else f"{x:g}"


def rng(t):
    a = minutes(t.get("min"))
    if a.endswith(" с"):
        return a
    return a + (f"–{minutes(t['max'])}" if t.get("max") else "") + " мин"


def date_ru(d):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(d or ""))
    return f"{int(m.group(3))} {MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m else str(d or "")


def plain(s):
    return re.sub(r"\[\[|\]\]|\{\{|\}\}|\*\*", "", s or "")


def first_line(s, n=80):
    line = plain(s).split("\n")[0].strip()
    return line if len(line) <= n else line[: n - 1] + "…"


def md_tokens(s):
    """The page's tokens as Markdown: [[KEY]] bold, {{SCREEN}} code."""
    s = re.sub(r"\[\[(.+?)\]\]", r"**\1**", s or "")
    return re.sub(r"\{\{(.+?)\}\}", r"`\1`", s)


def doc_size(d):
    return len(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dumps(x):
    return json.dumps(x, ensure_ascii=False, indent=1) + "\n"


def norm(s):
    return (s or "").replace("\r\n", "\n").strip()


# ------------------------------------------------------------------------------------------------ check
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
RECIPE_KEYS = {"rev", "intro", "sections", "stages", "order", "steps"}
SECTION_KEYS = {"id", "title", "text", "open"}
STAGE_KEYS = {"id", "title", "time"}
STEP_KEYS = {"stage", "title", "text", "see", "warn", "timer", "rev"}
TIMER_KEYS = {"kind", "min", "max", "label", "alarm", "replaces"}
META_KEYS = {"title", "date", "status", "summary", "device", "ingredients"}


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def check_text(where, s, errs, required=False):
    if isinstance(s, str) and "TODO" in s:
        errs.append(f"{where}: still holds a TODO placeholder from `cook.py new`")
    if s is None:
        if required:
            errs.append(f"{where}: missing")
        return
    if not isinstance(s, str):
        errs.append(f"{where}: must be a string")
        return
    if required and not s.strip():
        errs.append(f"{where}: empty")
    for a, b in (("[[", "]]"), ("{{", "}}")):
        if s.count(a) != s.count(b):
            errs.append(f"{where}: unpaired {a} {b}")
    if s.count("**") % 2:
        errs.append(f"{where}: unpaired **")


def check_recipe(r):
    errs, warns = [], []
    if not isinstance(r, dict):
        return ["recipe: must be an object"], warns
    for k in r:
        if k not in RECIPE_KEYS:
            warns.append(f"recipe.{k}: unknown field, the page ignores it")
    rev = r.get("rev")
    if not (isinstance(rev, int) and not isinstance(rev, bool) and rev >= 1):
        errs.append("rev: must be an integer >= 1")
        rev = 1
    check_text("intro", r.get("intro"), errs)
    ids = set()
    for i, s in enumerate(r.get("sections") or []):
        w = f"sections[{i}]"
        if not isinstance(s, dict):
            errs.append(f"{w}: must be an object")
            continue
        for k in s:
            if k not in SECTION_KEYS:
                warns.append(f"{w}.{k}: unknown field")
        if not s.get("id"):
            warns.append(f"{w}: no id; its open/closed state then follows the title")
        elif s["id"] in ids:
            errs.append(f"{w}: duplicate id {s['id']}")
        ids.add(s.get("id"))
        check_text(f"{w}.title", s.get("title"), errs, True)
        check_text(f"{w}.text", s.get("text"), errs, True)
    stages = {}
    for i, s in enumerate(r.get("stages") or []):
        w = f"stages[{i}]"
        if not isinstance(s, dict) or not s.get("id"):
            errs.append(f"{w}: needs an id")
            continue
        for k in s:
            if k not in STAGE_KEYS:
                warns.append(f"{w}.{k}: unknown field")
        if s["id"] in stages:
            errs.append(f"{w}: duplicate id {s['id']}")
        stages[s["id"]] = s
        check_text(f"{w}.title", s.get("title"), errs, True)
        if s.get("time") is not None and not isinstance(s["time"], str):
            errs.append(f"{w}.time: must be a string")
    order, steps = r.get("order"), r.get("steps")
    if not isinstance(order, list) or not order:
        errs.append("order: must be a non-empty list of step ids")
        order = []
    if not isinstance(steps, dict) or not steps:
        errs.append("steps: must be an object of steps by id")
        steps = {}
    if len(set(map(str, order))) != len(order):
        errs.append("order: duplicate ids")
    for sid in order:
        if sid not in steps:
            errs.append(f"order: {sid} has no step")
    for sid in steps:
        if sid not in order:
            warns.append(f"steps.{sid}: not in order, so the page does not show it")
    last, seen = None, set()
    for sid in order:
        st = steps.get(sid)
        if not isinstance(st, dict):
            if sid in steps:
                errs.append(f"steps.{sid}: must be an object")
            continue
        w = f"steps.{sid}"
        if not isinstance(sid, str) or not ID_RE.match(sid):
            errs.append(f"{w}: an id is lowercase letters, digits and hyphens (progress is keyed by it)")
        for k in st:
            if k not in STEP_KEYS:
                warns.append(f"{w}.{k}: unknown field, the page ignores it")
        stg = st.get("stage")
        if stages and stg not in stages:
            errs.append(f"{w}.stage: {stg!r} is not a stage id")
        if stg != last:
            if stg in seen:
                warns.append(f"{w}: stage {stg} comes back after another stage; the page repeats its heading")
            seen.add(stg)
            last = stg
        check_text(f"{w}.text", st.get("text"), errs, True)
        for k in ("title", "see", "warn"):
            check_text(f"{w}.{k}", st.get(k), errs)
        if st.get("rev") is not None and not (isinstance(st["rev"], int) and 1 <= st["rev"] <= rev):
            errs.append(f"{w}.rev: an integer from 1 to the recipe's rev ({rev})")
        t = st.get("timer")
        if t is None:
            continue
        if not isinstance(t, dict):
            errs.append(f"{w}.timer: must be an object")
            continue
        for k in t:
            if k not in TIMER_KEYS:
                warns.append(f"{w}.timer.{k}: unknown field")
        if t.get("kind") not in ("program", "action"):
            errs.append(f"{w}.timer.kind: program or action")
        if not (is_num(t.get("min")) and t["min"] > 0):
            errs.append(f"{w}.timer.min: minutes, a number > 0")
        if t.get("max") is not None and not (is_num(t["max"]) and is_num(t.get("min")) and t["max"] > t["min"]):
            errs.append(f"{w}.timer.max: a number > min")
        if not t.get("label"):
            warns.append(f"{w}.timer.label: missing; the timer bar then says 'Шаг N'")
        elif len(t["label"]) > 28:
            warns.append(f"{w}.timer.label: {len(t['label'])} characters; under ~28 fits the phone's timer bar")
        if not t.get("alarm"):
            warns.append(f"{w}.timer.alarm: missing; the voice then says '<label>: время вышло'")
        rp = t.get("replaces")
        if rp is not None:
            if rp not in order or order.index(rp) >= order.index(sid):
                errs.append(f"{w}.timer.replaces: {rp!r} must be an earlier step in order")
            elif not (steps.get(rp) or {}).get("timer"):
                warns.append(f"{w}.timer.replaces: step {rp} has no timer to stop")
    size = doc_size(r)
    if size > MAX_DOC:
        errs.append(f"recipe: {size} bytes, over the 256 KiB document limit")
    return errs, warns


def check_meta(m):
    errs, warns = [], []
    if not isinstance(m, dict):
        return ["meta: must be an object"], warns
    for k in m:
        if k not in META_KEYS:
            warns.append(f"meta.{k}: unknown field")
    check_text("meta.title", m.get("title"), errs, True)
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(m.get("date", ""))):
        errs.append("meta.date: YYYY-MM-DD (History sorts by it)")
    if m.get("status") not in STATUS_RU:
        errs.append(f"meta.status: one of {', '.join(STATUS_RU)}")
    ing = m.get("ingredients")
    if ing is not None and not (isinstance(ing, list) and all(isinstance(x, str) for x in ing)):
        errs.append("meta.ingredients: a list of strings")
    return errs, warns


def timer_state(p, now_ms):
    t = (p or {}).get("timer") or {}
    if not t.get("start"):
        return ""
    if t.get("stop"):
        return f"stopped after {clock((t['stop'] - t['start']) / 1000)}"
    end = t["start"] + ((t.get("sec") or 0) + (t.get("add") or 0)) * 1000
    left = (end - now_ms) / 1000
    return f"running, {clock(left)} left (ends {hm(end)})" if left > 0 else f"running, over by {clock(-left)}"


def outline(r, prog=None, now_ms=None):
    out, stages = [], {s.get("id"): s for s in (r.get("stages") or []) if isinstance(s, dict)}
    cur, n = object(), 0
    for sid in r.get("order") or []:
        st = (r.get("steps") or {}).get(sid)
        if not isinstance(st, dict):
            continue
        n += 1
        if st.get("stage") != cur:
            cur = st.get("stage")
            sg = stages.get(cur)
            if sg:
                out.append(f"{sg.get('title', '')}" + (f" · {sg['time']}" if sg.get("time") else "") + f"  [{cur}]")
        line = f"{n}. {st.get('title') or first_line(st.get('text'))}  [{sid}]"
        t = st.get("timer")
        if t:
            line += f"  timer {t.get('kind')} {rng(t)}"
        if (r.get("rev") or 1) > 1 and st.get("rev") == r.get("rev"):
            line += "  (changed in this rev)"
        if prog is not None:
            p = prog.get(sid) or {}
            line = ("[x] " if p.get("done") else "[ ] ") + line
            ts = timer_state(p, now_ms or int(time.time() * 1000))
            if ts:
                line += f"  -> {ts}"
        out.append("  " + line)
    return out


def report(errs, warns):
    for e in errs:
        print("ERROR  " + e)
    for w in warns:
        print("warn   " + w)
    print("OK" if not errs else f"{len(errs)} error(s)")


def cmd_check(a):
    p = Path(a.path)
    recipe_p = p / "recipe.json" if p.is_dir() else p
    meta_p = (p if p.is_dir() else p.parent) / "meta.json"
    errs, warns = [], []
    r = load(recipe_p)
    e, w = check_recipe(r)
    errs += e
    warns += w
    print(f"recipe rev {r.get('rev')}: {len(r.get('order') or [])} steps, {len(r.get('stages') or [])} stages, "
          f"{len(r.get('sections') or [])} sections, {doc_size(r)} bytes")
    if meta_p.exists():
        m = load(meta_p)
        e, w = check_meta(m)
        errs += e
        warns += w
        print(f"meta: {m.get('title')} · {m.get('date')} · {m.get('status')}")
    print("\n".join(outline(r)))
    report(errs, warns)
    sys.exit(1 if errs else 0)


# ------------------------------------------------------------------------------------------------ transcripts
DOC_RE = re.compile(r"<untrusted-document-([0-9a-f]+)>\n?(.*?)\n?</untrusted-document-\1>", re.S)


class Ev:
    __slots__ = ("ts", "order", "path", "kind", "data", "version")

    def __init__(self, ts, order, path, kind, data, version=None):
        self.ts, self.order, self.path, self.kind, self.data, self.version = ts, order, path, kind, data, version


def slug_ok(s):
    return isinstance(s, str) and (SLUG in s or SHORT in s)


def result_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(b.get("text", "") for b in c if isinstance(b, dict))
    return ""


def parse_read(text):
    """(summary, [objects]) from a db_get / db_list / db_query answer."""
    m = DOC_RE.search(text)
    head = (text[: m.start()] if m else text).rstrip()
    summary = {}
    # The summary is the JSON object right before the documents; notices in other text blocks may precede it.
    starts = [i for i in (head.find('{"notice"'),) if i >= 0] + [i for i, ch in enumerate(head) if ch == "{"]
    for i in starts:
        try:
            obj, end = json.JSONDecoder().raw_decode(head, i)
        except ValueError:
            continue
        if isinstance(obj, dict) and head[end:].strip() == "":
            summary = obj
            break
    objs = []
    if m:
        for line in m.group(2).split("\n"):
            if line.strip():
                objs.append(json.loads(line))
    return summary, objs


def to_events(name, inp, text, ts, order, cid):
    def mine(p):
        return p == "app/state" or p == f"cooks/{cid}" or p.startswith(f"cooks/{cid}/")

    evs = []
    if name in ("db_write", "db_write_files"):
        try:
            res = json.loads(text)
        except ValueError:
            return evs  # refused: nothing was written
        ops = inp.get("ops" if name == "db_write" else "files") or []
        if isinstance(ops, str):
            ops = json.loads(ops)
        results = res.get("results") if isinstance(res, dict) else None
        if not isinstance(results, list) or len(results) != len(ops):
            return evs
        for i, op in enumerate(ops):
            p = str(op.get("path", "")).strip("/")
            if mine(p):
                # db_write_files sends local files: the transcript has their paths and versions, not their content.
                kind = op.get("op") if name == "db_write" else "file"
                evs.append(Ev(ts, order + (i,), p, kind, op.get("data"), (results[i] or {}).get("version")))
    elif name == "db_get":
        p = str(inp.get("path", "")).strip("/")
        if not mine(p):
            return evs
        summary, objs = parse_read(text)
        if summary.get("nextCursor"):
            return evs  # a document in parts: never this large here
        if summary.get("exists") is False:
            evs.append(Ev(ts, order + (0,), p, "read", None))
        elif objs:
            evs.append(Ev(ts, order + (0,), p, "read", objs[0], summary.get("version")))
    elif name in ("db_list", "db_query"):
        col = str(inp.get("collection", "")).strip("/")
        summary, objs = parse_read(text)
        for i, o in enumerate(objs):
            p = f"{col}/{o.get('id')}"
            if mine(p) and not o.get("tooLarge"):
                evs.append(Ev(ts, order + (i,), p, "read", o.get("data"), o.get("version")))
        full = name == "db_list" and not inp.get("cursor") and not summary.get("nextCursor")
        if full and mine(col + "/x") and col.count("/") == 2:  # cooks/<id>/data or cooks/<id>/log
            evs.append(Ev(ts, order + (len(objs),), col, "list", sorted(str(o.get("id")) for o in objs)))
    return evs


def find_transcripts(cid):
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", cid)
    since = (datetime.strptime(m.group(1), "%Y-%m-%d") - timedelta(days=3)).timestamp() if m else 0
    needle, out = cid.encode(), []
    for p in PROJECTS.glob("*/*.jsonl"):
        try:
            if p.stat().st_mtime < since:
                continue
            if needle in p.read_bytes():
                out.append(p)
        except OSError:
            continue
    return sorted(out, key=lambda p: p.stat().st_mtime)


def human(o, ts):
    c = (o.get("message") or {}).get("content")
    texts, imgs = [], []
    if isinstance(c, str):
        texts.append(c)
    elif isinstance(c, list):
        for b in c:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                texts.append(b.get("text", ""))
            elif b.get("type") == "image" and (b.get("source") or {}).get("type") == "base64":
                imgs.append(b["source"])
    t = "\n".join(texts)
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t, flags=re.S)
    t = re.sub(r"</?pasted_content[^>]*>", "", t).strip()
    t = command_text(t)
    if not t and not imgs:
        return None
    return {"at": ts, "text": t, "imgs": imgs}


CMD_TAG = re.compile(r"<command-(message|name|args)>(.*?)</command-\1>", re.S)


def command_text(t):
    """A slash command as the user typed it, '/name args', in place of the tags the transcript stores it in."""
    tags = dict(CMD_TAG.findall(t))
    if "name" not in tags:
        return t
    s = tags["name"].strip()
    if tags.get("args", "").strip():
        s += " " + tags["args"].strip()
    rest = CMD_TAG.sub("", t).strip()
    return s + ("\n" + rest if rest else "")


def image_sources(content):
    return [b["source"] for b in content or [] if isinstance(b, dict) and b.get("type") == "image"
            and (b.get("source") or {}).get("type") == "base64"]


def is_human(o):
    """A message the user typed (Claude Code marks them origin.kind == "human")."""
    if o.get("isMeta") or o.get("isCompactSummary") or o.get("isVisibleInTranscriptOnly"):
        return False
    origin = o.get("origin")
    if origin is not None:
        return isinstance(origin, dict) and origin.get("kind") == "human"
    c = (o.get("message") or {}).get("content")
    text = c if isinstance(c, str) else "".join(b.get("text", "") for b in c or [] if isinstance(b, dict))
    return not text.lstrip().startswith("<")  # no origin (older builds): skip command and notification wrappers


def current_transcript():
    """This session's transcript: Claude Code exports CLAUDE_CODE_SESSION_ID to the commands it runs."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid:
        hits = list(PROJECTS.glob(f"*/{sid}.jsonl"))
        if hits:
            return hits[0]
    pool = list(PROJECTS.glob("*/*.jsonl"))
    if not pool:
        return None
    newest = max(pool, key=lambda p: p.stat().st_mtime)
    print(f"WARNING: no CLAUDE_CODE_SESSION_ID; reading the newest transcript of any project: {newest}. "
          "Check that the messages are this conversation's, or pass --transcript.", file=sys.stderr)
    return newest


def parse_since(v):
    """HH:MM (today, Berlin), YYYY-MM-DD HH:MM (Berlin) or epoch ms."""
    v = v.strip()
    if re.match(r"^\d{1,2}:\d{2}$", v):
        hh, mm = map(int, v.split(":"))
        return int(datetime.now(BERLIN).replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp() * 1000)
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$", v)
    if m:
        d = datetime.strptime(m.group(1), "%Y-%m-%d").replace(hour=int(m.group(2)), minute=int(m.group(3)), tzinfo=BERLIN)
        return int(d.timestamp() * 1000)
    if v.isdigit():
        return int(v)
    sys.exit(f"--since: HH:MM, 'YYYY-MM-DD HH:MM' or epoch ms, not {v!r}")


def scan(cid, files):
    """Database events for the cook (oldest first) and the user's own messages, from the transcripts."""
    events, humans, done = [], {}, set()
    cmds, metas = {}, set()  # slash-command messages by uuid; meta messages already read
    for fi, f in enumerate(files):
        uses = {}
        with f.open(encoding="utf-8", errors="replace") as fh:
            for ln, line in enumerate(fh):
                if not line.strip():
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                ts = parse_ts(o.get("timestamp"))
                content = (o.get("message") or {}).get("content")
                typ = o.get("type")
                if typ == "assistant" and isinstance(content, list) and cid:
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("name", "")).startswith(TOOL):
                            name, inp = b["name"][len(TOOL):], b.get("input") or {}
                            if name in WATCHED and slug_ok(inp.get("slug")):
                                uses[b.get("id")] = (name, inp, ts)
                elif typ == "user" and isinstance(content, list) and any(
                        isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                    for b in content:
                        if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                            continue
                        uid = b.get("tool_use_id")
                        if uid not in uses or uid in done:
                            continue
                        done.add(uid)
                        name, inp, uts = uses[uid]
                        when = ts or uts
                        if b.get("is_error") or when is None:
                            continue
                        events += to_events(name, inp, result_text(b.get("content")), when, (fi, ln), cid)
                elif typ == "user" and ts and is_human(o):
                    h = human(o, ts)
                    if h:
                        kept = humans.setdefault((ts, h["text"]), h)
                        raw = content if isinstance(content, str) else "".join(
                            b.get("text", "") for b in content or [] if isinstance(b, dict))
                        if "<command-name>" in raw and o.get("uuid"):
                            cmds[o["uuid"]] = kept
                elif (typ == "user" and o.get("isMeta") and o.get("parentUuid") in cmds
                      and isinstance(content, list) and o.get("uuid") not in metas):
                    # The photos sent with a slash command come in the meta message right after it (the skill's text).
                    metas.add(o.get("uuid"))
                    cmds[o["parentUuid"]]["imgs"] += image_sources(content)
                elif typ == "attachment" and ts:
                    # A message sent while Claude was working is stored as a queued command, not as a user message.
                    q = o.get("attachment") or {}
                    if q.get("type") == "queued_command" and (q.get("origin") or {}).get("kind") == "human":
                        h = human({"message": {"content": q.get("prompt")}}, parse_ts(q.get("timestamp")) or ts)
                        if h:
                            humans.setdefault((h["at"], h["text"]), h)
    events.sort(key=lambda e: (e.ts, e.order))
    return events, sorted(humans.values(), key=lambda h: h["at"])


def strip_deletes(v):
    if isinstance(v, dict):
        return {k: strip_deletes(x) for k, x in v.items() if not (isinstance(x, dict) and x.get("__delete__") is True)}
    return copy.deepcopy(v)


def deep_merge(base, patch):
    out = dict(base) if isinstance(base, dict) else {}
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and v.get("__delete__") is True:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = strip_deletes(v)
    return out


def replay(events):
    """Each document's last known state. known=False: partly unknown, because it was only merged into or was written
    from a file since the last read."""
    docs = {}
    for e in events:
        if e.kind == "list":
            depth = e.path.count("/") + 1
            for p, d in docs.items():
                if p.startswith(e.path + "/") and p.count("/") == depth and p.rsplit("/", 1)[1] not in e.data \
                        and d["exists"]:
                    d.update(data=None, exists=False, known=True, ts=e.ts, how="gone")
            docs.setdefault("@list:" + e.path, {})["ts"] = e.ts
            continue
        d = docs.setdefault(e.path, {"data": None, "exists": None, "known": False, "version": None, "ts": None,
                                     "how": None, "read": None})
        if e.kind == "read":
            d.update(data=copy.deepcopy(e.data), exists=e.data is not None, known=True, read=e.ts)
        elif e.kind == "set":
            d.update(data=strip_deletes(e.data), exists=True, known=True)
        elif e.kind in ("merge", "update"):
            d.update(data=deep_merge(d["data"], e.data), exists=True)
        elif e.kind == "file":
            d.update(exists=True, known=False)
        elif e.kind == "delete":
            d.update(data=None, exists=False, known=True)
        if e.version is not None:
            d["version"] = e.version
        d["ts"], d["how"] = e.ts, e.kind
    return docs


def gather(a):
    files = [Path(x) for x in a.transcript] if a.transcript else find_transcripts(a.cook_id)
    if not files:
        sys.exit(f"No transcript under {PROJECTS} mentions {a.cook_id}. Pass --transcript PATH.")
    events, humans = scan(a.cook_id, files)
    return files, replay(events), humans


def doc_line(path, d):
    state = "exists" if d["exists"] else ("deleted" if d["exists"] is False else "?")
    s = f"  {path}: v{d['version'] or '?'} {state}, last {d['how']} {hm(d['ts'])}"
    if d.get("read") and d["how"] != "read":
        s += f", read {hm(d['read'])}"
    if not d["known"]:
        s += "  (content partly unknown here: read it again)"
    return s


def cmd_state(a):
    files, docs, _ = gather(a)
    cid, base = a.cook_id, f"cooks/{a.cook_id}"
    print(f"{cid}: {len(files)} transcript(s): " + ", ".join(f.name for f in files))
    for p in sorted(x for x in docs if not x.startswith("@")):
        print(doc_line(p, docs[p]))
    st = docs.get("app/state")
    if st and st["data"] is not None:
        print(f"app/state current = {st['data'].get('current')!r}"
              + ("" if st["known"] else "  (as of the last read; written from a file since)"))
    meta = docs.get(base)
    if meta and meta["data"]:
        m = meta["data"]
        print(f"meta: {m.get('title')} · {m.get('date')} · {m.get('status')}")
    rec = docs.get(base + "/data/recipe")
    if rec and rec["data"]:
        r = rec["data"]
        prog_d = docs.get(base + "/data/progress")
        known = bool(prog_d and prog_d["known"])
        prog = (((prog_d or {}).get("data") or {}).get("steps") or {}) if known else None
        print(f"recipe rev {r.get('rev')}" + (f"; ticks as of {hm(prog_d['ts'])}" if known
                                               else "; progress never read here, so no ticks shown"))
        print("\n".join(outline(r, prog)))
        e, w = check_recipe(r)
        report(e, w)
    for p in sorted(x for x in docs if x.startswith(base + "/log/")):
        d = docs[p]
        ents = ((d["data"] or {}).get("entries") or {})
        last = max((x.get("at") or 0 for x in ents.values() if isinstance(x, dict)), default=0)
        size = doc_size(d["data"] or {})
        print(f"log {p.rsplit('/', 1)[1]}: {len(ents)} entries, {size // 1024} KiB, last {hm(last)}, v{d['version']}"
              + ("  -> start the next claude-N chunk" if p.rsplit("/", 1)[1].startswith("claude-") and size > 150_000
                 else ""))


# ------------------------------------------------------------------------------------------------ archive
def save_photos(h, folder, hashes, plan):
    names = []
    for j, src in enumerate(h["imgs"], 1):
        raw = base64.b64decode(src.get("data", ""))
        sha = hashlib.sha1(raw).hexdigest()
        if sha in hashes:
            names.append(hashes[sha])
            continue
        ext = {"image/webp": "webp", "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif"}.get(
            src.get("media_type"), "bin")
        stem = berlin(h["at"]).strftime("%d%m-%H%M") + (f"-{j}" if len(h["imgs"]) > 1 else "")
        name, i = f"{stem}.{ext}", 2
        while (folder / name).exists() or name in plan:
            name, i = f"{stem}-{i}.{ext}", i + 1
        plan[name] = raw
        hashes[sha] = name
        names.append(name)
    return names


def steps_md(r, prog):
    out, stages = [], {s.get("id"): s for s in (r.get("stages") or []) if isinstance(s, dict)}
    cur, n = object(), 0
    for sid in r.get("order") or []:
        st = (r.get("steps") or {}).get(sid)
        if not isinstance(st, dict):
            continue
        n += 1
        if st.get("stage") != cur:
            cur = st.get("stage")
            sg = stages.get(cur)
            if sg:
                out += ["", f"### {sg.get('title', '')}" + (f" · {sg['time']}" if sg.get("time") else ""), ""]
        title = md_tokens(f"**{st['title']}**" if st.get("title") else (st.get("text") or "").split("\n")[0])
        bits, tm = [], st.get("timer")
        if prog is None:
            if tm:
                bits.append("таймер " + rng(tm))
            out.append(f"{n}. {title}" + (" — " + "; ".join(bits) if bits else ""))
            out += step_body(st)
            continue
        p = prog.get(sid) or {}
        if p.get("done") and p.get("at"):
            bits.append("отмечен " + hm(p["at"]))
        t = p.get("timer") or {}
        if tm:
            plan = "таймер " + rng(tm)
            if t.get("start") and t.get("stop"):
                bits.append(f"{plan}, шёл {clock((t['stop'] - t['start']) / 1000)}")
            elif t.get("start"):
                bits.append(f"{plan}, запущен {hm(t['start'])} и не остановлен")
            else:
                bits.append(f"{plan}, не запускался")
            if t.get("add"):
                bits.append(f"поправка {t['add'] // 60:+d} мин")
        out.append(f"{n}. {'✅' if p.get('done') else '⬜'} {title}" + (" — " + "; ".join(bits) if bits else ""))
        out += step_body(st)
    return out


def step_body(st):
    """The step's full text, indented under its list item (the title line shows only the first line)."""
    lines = (st.get("text") or "").split("\n")
    if not st.get("title"):
        lines = lines[1:]
    body = ["   " + md_tokens(x) for x in lines if x.strip()]
    return [""] + body + [""] if body else []


def cook_md(cid, meta, recipe, progress, entries, photos, folder_files):
    L = [f"# {meta.get('title') or cid}", ""]
    bits = [date_ru(meta.get("date")), "Ninja Foodi MAX " + (meta.get("device") or "OL750EU"),
            STATUS_RU.get(meta.get("status"), meta.get("status") or "")]
    L += [" · ".join(b for b in bits if b), ""]
    if meta.get("summary"):
        L += [md_tokens(meta["summary"]), ""]
    if meta.get("ingredients"):
        L += ["**Продукты:** " + ", ".join(meta["ingredients"]), ""]
    labels = {"recipe.json": "рецепт", "progress.json": "отметки и таймеры", "log.json": "журнал",
              "meta.json": "описание", "original-page.html": "исходная страница"}
    first = list(labels)
    names = sorted((n for n in folder_files if n != "cook.md"), key=lambda n: (first.index(n) if n in first else 99, n))
    links = [f"[{labels.get(n, n)}]({n})" for n in names]
    if links:
        L += ["Файлы: " + " · ".join(links), ""]
    if recipe:
        L += ["## Шаги"] + steps_md(recipe, ((progress or {}).get("steps") or {}) if progress is not None else None)
        L.append("")
    L += ["## Хронология", "", "Время берлинское. Твои сообщения — дословно.", ""]
    nums = {sid: i + 1 for i, sid in enumerate((recipe or {}).get("order") or [])}
    day, in_list = None, False
    for key, e, _chunk in entries:
        at = e.get("at")
        if not at:
            continue
        d = berlin(at)
        if d.date() != day:
            if in_list:
                L.append("")
                in_list = False
            day = d.date()
            L += [f"### {d:%d.%m.%Y}", ""]
        kind, text = e.get("kind"), e.get("text") or ""
        label = KIND_RU.get(kind, kind or "")
        if kind in SYS_KINDS:
            L.append(f"- {d:%H:%M} · {label}: {md_tokens(text.splitlines()[0] if text else '')}")
            in_list = True
            continue
        if in_list:
            L.append("")
            in_list = False
        step = e.get("step")
        where = f" · шаг {nums.get(step, step)}" if step else ""
        L += [f"**{d:%H:%M} · {label}{where}**", ""]
        lines = text.split("\n")
        if kind in USER_KINDS or kind == "note":
            L += [("> " + x) if x else ">" for x in lines]
        else:
            L += [md_tokens(x) for x in lines]
        for name in photos.get(key, []):
            L += ["", f"![фото](photos/{name})"]
        L.append("")
    return "\n".join(L).rstrip() + "\n"


def history_md(extra=None):
    rows = []
    metas = {p.parent.name: load(p) for p in COOKS.glob("*/meta.json")}
    if extra:
        metas.update(extra)
    for cid, m in metas.items():
        rows.append((m.get("date") or "", cid, m))
    rows.sort(reverse=True)
    L = ["# История готовки", "", "Собирается командой `cook.py archive`. Новые сверху.", "",
         "| Дата | Блюдо | Статус | Итог |", "|---|---|---|---|"]
    for date, cid, m in rows:
        summary = plain(m.get("summary") or "").replace("\n", " ").replace("|", "/")
        L.append(f"| {date} | [{m.get('title') or cid}](cooks/{cid}/cook.md) | "
                 f"{STATUS_RU.get(m.get('status'), m.get('status') or '')} | {summary} |")
    return "\n".join(L) + "\n"


def match_messages(entries, humans):
    """Pair the user's messages in the cook's time span with the log's user and feedback entries."""
    users = [x for x in entries if x[1].get("kind") in USER_KINDS]
    ats = [x[1]["at"] for x in entries if x[1].get("at")]
    if not ats:
        return {}, [], [], users, []
    t0, t1 = min(ats) - 120_000, max(ats) + 120_000
    window = [h for h in humans if t0 <= h["at"] <= t1]
    by_text = {}
    for x in users:
        by_text.setdefault(norm(x[1].get("text")), []).append(x)
    matched, differ, missing = {}, [], []
    for h in window:
        cands = [x for x in by_text.get(norm(h["text"]), []) if x[0] not in matched] if norm(h["text"]) else []
        if not norm(h["text"]):  # a photo without words: the entry nearest in time that counts photos
            cands = [x for x in users if x[0] not in matched and x[1].get("photos")
                     and abs(x[1].get("at", 0) - h["at"]) < 300_000]
        if cands:
            x = min(cands, key=lambda x: abs((x[1].get("at") or 0) - h["at"]))
            matched[x[0]] = h
            continue
        best = None
        for x in users:
            if x[0] in matched or abs((x[1].get("at") or 0) - h["at"]) > 20 * 60_000:
                continue
            ratio = difflib.SequenceMatcher(None, norm(x[1].get("text")), norm(h["text"])).ratio()
            if ratio >= 0.6 and (best is None or ratio > best[0]):
                best = (ratio, x)
        if best:
            matched[best[1][0]] = h
            differ.append((h, best[1]))
        else:
            missing.append(h)
    unmatched = [x for x in users if x[0] not in matched]
    return matched, differ, missing, unmatched, window


def said_elsewhere(cid, missing):
    """Of the messages this log lacks, those that another archived cook's log holds, by that cook's id. Feedback given
    days later stretches a cook's time span over the dishes in between."""
    logs = {}
    for f in COOKS.glob("*/log.json"):
        for doc in (load(f) if f.parent.name != cid else {}).values():
            for e in ((doc or {}).get("entries") or {}).values():
                if isinstance(e, dict) and e.get("kind") in USER_KINDS and norm(e.get("text")):
                    logs.setdefault(norm(e["text"]), []).append((e.get("at") or 0, f.parent.name))
    found = {}
    for h in missing:
        for at, other in logs.get(norm(h["text"]), []):
            if abs(at - h["at"]) < 300_000:
                found.setdefault(other, []).append(h)
                break
    return found


def fix_ops(cid, docs, differ, missing, matched):
    chunks = sorted((p for p in docs if p.startswith(f"cooks/{cid}/log/claude-") and docs[p]["exists"]),
                    key=lambda p: int(re.sub(r"\D", "", p.rsplit("-", 1)[1]) or 0))
    target = chunks[-1] if chunks else f"cooks/{cid}/log/claude-1"
    entries = {}
    for h, (key, e, chunk) in differ:
        fixed = dict(e, text=h["text"])
        if h["imgs"]:
            fixed["photos"] = len(h["imgs"])
        entries.setdefault(chunk, {})[key] = fixed
    for h in missing:
        e = {"at": h["at"], "kind": "user", "text": h["text"]}
        if h["imgs"]:
            e["photos"] = len(h["imgs"])
        entries.setdefault(target.rsplit("/", 1)[1], {})[f"{b36(h['at'])}-m1"] = e
    for key, h in matched.items():
        pass
    ops = []
    for chunk, ents in entries.items():
        p = f"cooks/{cid}/log/{chunk}"
        d = docs.get(p)
        op = {"op": "merge", "path": p, "data": {"entries": ents}}
        if d and d["exists"]:
            op["ifVersion"] = d["version"]
        ops.append(op)
    return ops


def cmd_archive(a):
    files, docs, humans = gather(a)
    cid, base = a.cook_id, f"cooks/{a.cook_id}"
    print(f"{cid}: {len(files)} transcript(s): " + ", ".join(f.name for f in files))
    for p in sorted(x for x in docs if not x.startswith("@") and x != "app/state"):
        print(doc_line(p, docs[p]))
    problems = []
    meta_d, rec_d, prog_d = docs.get(base), docs.get(base + "/data/recipe"), docs.get(base + "/data/progress")
    if not (meta_d and meta_d["exists"] and meta_d["known"]):
        problems.append(f"meta unknown: db_get {base}")
    if not (rec_d and rec_d["exists"] and rec_d["known"]):
        problems.append(f"recipe unknown: db_list {base}/data")
    if not ((prog_d and prog_d["known"]) or "@list:" + base + "/data" in docs):
        problems.append(f"progress never read: db_list {base}/data")
    if "@list:" + base + "/log" not in docs:
        problems.append(f"log chunks never listed (the page writes its own): db_list {base}/log")
    chunks = sorted(p for p in docs if p.startswith(base + "/log/") and docs[p]["exists"])
    for p in chunks:
        if not docs[p]["known"]:
            problems.append(f"{p} partly unknown: db_list {base}/log")
    if problems and not a.force:
        print("\nRead these first, then run archive again:")
        for x in problems:
            print("  - " + x)
        sys.exit(2)

    meta = meta_d["data"] if meta_d else {}
    recipe = rec_d["data"] if rec_d else None
    progress = prog_d["data"] if prog_d and prog_d["exists"] else None
    logs = {p.rsplit("/", 1)[1]: docs[p]["data"] for p in chunks}
    entries = sorted(((k, e, ch) for ch, doc in logs.items() for k, e in ((doc or {}).get("entries") or {}).items()
                      if isinstance(e, dict)), key=lambda x: (x[1].get("at") or 0, x[0]))

    matched, differ, missing, unmatched, window = match_messages(entries, humans)
    elsewhere = said_elsewhere(cid, missing)
    others = [h for hs in elsewhere.values() for h in hs]
    missing = [h for h in missing if h not in others]
    folder = COOKS / cid
    target = Path(a.out) if a.out else folder
    hashes = {}
    if (folder / "photos").is_dir():
        for f in sorted((folder / "photos").iterdir()):
            if f.is_file():
                hashes[hashlib.sha1(f.read_bytes()).hexdigest()] = f.name
    plan, photos = {}, {}
    for key, h in sorted(matched.items(), key=lambda kv: kv[1]["at"]):
        if h["imgs"]:
            photos[key] = save_photos(h, folder / "photos", hashes, plan)

    out = {"meta.json": dumps(meta)}
    if recipe is not None:
        out["recipe.json"] = dumps(recipe)
    if progress is not None:
        out["progress.json"] = dumps(progress)
    out["log.json"] = dumps(logs)
    present = sorted(set(out) | {f.name for f in folder.glob("*") if f.is_file()} | {"cook.md"})
    out["cook.md"] = cook_md(cid, meta, recipe, progress, entries, photos, present)

    print(f"\n{len(entries)} log entries in {len(logs)} chunk(s); {sum(len(v) for v in photos.values())} photo(s) "
          f"for {len(photos)} message(s); {len(plan)} new photo file(s)")
    print(f"user messages in the cook's time span: {len(window)}; in the log word for word: "
          f"{len(window) - len(differ) - len(missing) - len(others)}")
    for other, hs in sorted(elsewhere.items()):
        print(f"  {len(hs)} more are about another dish, in the log of {other}")
    for h, (key, e, chunk) in differ:
        print(f"\nDIFFERS  {hm(h['at'])} log {chunk}/{key}")
        for line in difflib.unified_diff(norm(e.get('text')).split("\n"), h["text"].split("\n"), "log", "said",
                                         lineterm="", n=0):
            print("   " + line)
    for h in missing:
        print(f"\nMISSING  {berlin(h['at']):%d.%m %H:%M}: {first_line(h['text'], 120)}"
              + (f" (+{len(h['imgs'])} photo)" if h["imgs"] else ""))
    for key, e, chunk in unmatched:
        print(f"\nnot in transcripts  {chunk}/{key} {hm(e.get('at'))}: {first_line(e.get('text'), 100)}")
    if differ or missing:
        print("\nTo put them in the log word for word (drop any MISSING message that is not about this cook),"
              " send with db_write, read the log again and rerun archive:")
        print(json.dumps(fix_ops(cid, docs, differ, missing, matched), ensure_ascii=False))

    if a.dry_run:
        print("\n--dry-run: nothing written. Compared with the files there now:")
        for name, text in out.items():
            f = folder / name
            if not f.exists():
                state = "new"
            elif name.endswith(".json"):
                state = "same content" if load(f) == json.loads(text) else "different content"
            else:
                state = "same" if f.read_text(encoding="utf-8").rstrip() == text.rstrip() else "different"
            print(f"  {name}: {state}")
        for name in plan:
            print(f"  photos/{name}: new")
        return
    target.mkdir(parents=True, exist_ok=True)
    for name, text in out.items():
        (target / name).write_text(text, encoding="utf-8")
    if plan:
        (target / "photos").mkdir(exist_ok=True)
        for name, raw in plan.items():
            (target / "photos" / name).write_bytes(raw)
    if a.out:
        print(f"\nwritten: {target}")
        return
    (DATA / "history.md").write_text(history_md(), encoding="utf-8")
    print(f"\nwritten: {target}  (+ {DATA / 'history.md'})")


# ------------------------------------------------------------------------------------------------ bytes, now
def cook_docs(folder):
    """The database documents of one archived cook, by path (the page's layout)."""
    cid = folder.name
    docs = {f"cooks/{cid}": load(folder / "meta.json")}
    if (folder / "recipe.json").exists():
        docs[f"cooks/{cid}/data/recipe"] = load(folder / "recipe.json")
    if (folder / "progress.json").exists():
        docs[f"cooks/{cid}/data/progress"] = load(folder / "progress.json")
    if (folder / "log.json").exists():
        for chunk, body in load(folder / "log.json").items():
            docs[f"cooks/{cid}/log/{chunk}"] = body
    return docs


def cmd_bytes(a):
    ids = a.cook_ids or sorted(p.parent.name for p in COOKS.glob("*/meta.json"))
    total = n = 0
    for cid in ids:
        for path, doc in cook_docs(COOKS / cid).items():
            b = doc_size(doc) + DOC_OVERHEAD
            total, n = total + b, n + 1
            print(f"  {b:7d}  {path}")
    if a.current is not None:
        b = doc_size({"current": None if a.current == "none" else a.current}) + DOC_OVERHEAD
        total, n = total + b, n + 1
        print(f"  {b:7d}  app/state")
    print(f"{n} documents, {total} bytes (db_usage reports the whole database)")


def cmd_said(a):
    if a.grep:
        # Messages from any recent session (another day, another folder) that contain the text.
        cutoff = time.time() - a.days * 86400
        files = sorted((p for p in PROJECTS.glob("*/*.jsonl") if p.stat().st_mtime >= cutoff),
                       key=lambda p: p.stat().st_mtime)
        needle = a.grep.lower()
        sel, f = [], None
        for p in files:
            try:
                if needle.encode() not in p.read_bytes().lower():
                    continue
            except OSError:
                continue
            _, hs = scan(None, [p])
            hits = [h for h in hs if needle in h["text"].lower()]
            if hits:
                print(f"# {len(hits)} in {p}", file=sys.stderr)
                sel += hits
                f = p
        sel.sort(key=lambda h: h["at"])
        if not sel:
            sys.exit(f"No message of the user in the last {a.days} days contains {a.grep!r}.")
        if a.since:
            since = parse_since(a.since)
            sel = [h for h in sel if h["at"] >= since]
    else:
        f = Path(a.transcript) if a.transcript else current_transcript()
        if not f or not f.exists():
            sys.exit("No transcript found: pass --transcript PATH")
        _, humans = scan(None, [f])
        if a.since:
            since = parse_since(a.since)
            sel = [h for h in humans if h["at"] >= since]
        else:
            sel = humans[-a.last:] if a.last > 0 else []
    out = {}
    for h in sel:
        e = {"at": h["at"], "kind": a.kind, "text": h["text"]}
        if h["imgs"]:
            e["photos"] = len(h["imgs"])
        out[f"{b36(h['at'])}-u"] = e
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if sel:
        at = sel[-1]["at"] + 1000
        print(f"# After it: your note key {b36(at)}-c, at {at} ({hm(at)}); a change entry key {b36(at + 1000)}-c, "
              f"at {at + 1000}. Transcript {f.name if f else '?'}")


def cmd_new(a):
    cid = a.cook_id
    if not re.match(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*$", cid):
        sys.exit("cook id: YYYY-MM-DD-latin-slug with the cooking day in Berlin, e.g. 2026-12-14-chicken-potatoes")
    folder = (Path(a.out) if a.out else COOKS) / cid
    if (folder / "recipe.json").exists() and not a.force:
        sys.exit(f"{folder / 'recipe.json'} exists. Cook ids are never reused: pick another, or --force to overwrite.")
    ex = load(SKILL / "assets" / "recipe-example.json")
    pult = next(x for x in ex["sections"] if x.get("id") == "pult")
    recipe = {
        "rev": 1,
        "intro": "Ninja Foodi MAX OL750 · ~TODO от первого старта, руками ~TODO",
        "sections": [
            {"id": "plan", "title": "Этапы", "open": True, "text": "- 0:00–TODO · TODO · TODO"},
            {"id": "need", "title": "Что нужно", "open": True, "text": "- TODO"},
            pult,
            {"id": "after", "title": "Что написать после", "open": False, "text": "- TODO"},
        ],
        "stages": [], "order": [], "steps": {},
    }
    meta = {"title": a.title, "date": cid[:10], "status": a.status, "device": "OL750EU", "ingredients": []}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(dumps(meta), encoding="utf-8")
    (folder / "recipe.json").write_text(dumps(recipe), encoding="utf-8")
    print(f"written: {folder}/meta.json and recipe.json (the Пульт section is the example's, word for word).\n"
          "Fill in the TODOs, stages, order and steps (assets/recipe-example.json shows the style) and the meta's\n"
          f"ingredients, then run: cook.py check {folder}")


def cmd_now(_a):
    ms = int(time.time() * 1000)
    print(json.dumps({"at": ms, "key": b36(ms), "berlin": berlin(ms).strftime("%H:%M:%S")}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("now").set_defaults(fn=cmd_now)
    sd = sub.add_parser("said")
    sd.add_argument("--last", type=int, default=1, help="how many of the latest messages (default 1)")
    sd.add_argument("--since", help="every message since HH:MM today, 'YYYY-MM-DD HH:MM' (Berlin) or epoch ms")
    sd.add_argument("--grep", help="messages containing this text, from any session of the last --days days")
    sd.add_argument("--days", type=int, default=14)
    sd.add_argument("--kind", default="user", choices=["user", "feedback"])
    sd.add_argument("--transcript")
    sd.set_defaults(fn=cmd_said)
    n = sub.add_parser("new")
    n.add_argument("cook_id")
    n.add_argument("--title", required=True)
    n.add_argument("--status", default="cooking", choices=["cooking", "planned", "test"])
    n.add_argument("--out", help="make the folder here instead of the archive")
    n.add_argument("--force", action="store_true")
    n.set_defaults(fn=cmd_new)
    c = sub.add_parser("check")
    c.add_argument("path")
    c.set_defaults(fn=cmd_check)
    for name, fn in (("state", cmd_state), ("archive", cmd_archive)):
        s = sub.add_parser(name)
        s.add_argument("cook_id")
        s.add_argument("--transcript", action="append", help="a transcript to read instead of searching")
        if name == "archive":
            s.add_argument("--dry-run", action="store_true", help="write nothing; compare with the files there")
            s.add_argument("--force", action="store_true", help="archive even if some documents were never read")
            s.add_argument("--out", help="write the cook's files into this folder instead (history.md untouched)")
        s.set_defaults(fn=fn)
    b = sub.add_parser("bytes")
    b.add_argument("cook_ids", nargs="*")
    b.add_argument("--current", help="app/state's current cook id, or none, to include app/state")
    b.set_defaults(fn=cmd_bytes)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
