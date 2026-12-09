#!/usr/bin/env python3
"""Front Burner list helper.

Claude's scheduled runs and chat sessions use this to read and change the list
(tasks.json in the private front-burner-data repo) by the same rules the app uses.
It lives here, in the public app repo, on purpose: the private repo holds data only,
so nothing that can write the list can change the code that reads it.

Standard library only. Point it at the folder that holds tasks.json:

  python3 fb.py --dir ../front-burner-data list

(without --dir it uses the current folder). Commands:

  python3 fb.py rundown              the morning rundown text, or NOTHING
  python3 fb.py check                Musts that need a ping right now, or NOTHING (records the pings)
  python3 fb.py plan                 times later today worth a one-time reminder, or NOTHING (for chat sessions)
  python3 fb.py list [LEVEL]         open items; LEVEL is must, week, queue or waiting
  python3 fb.py show REF             one item in full, notes included
  python3 fb.py add "TITLE" [--level L] [--due "YYYY-MM-DD HH:MM"] [--project P]
                    [--who W] [--check YYYY-MM-DD] [--repeat weekly|monthly|quarterly|yearly] [--notes N]
  python3 fb.py edit REF [--title T] [--notes N] [--project P] [--repeat weekly|monthly|quarterly|yearly|none]
                    change the words on an item, or how it repeats; dates change only with move or put
  python3 fb.py done REF
  python3 fb.py move REF "YYYY-MM-DD HH:MM" [--why "what is in the way"]
  python3 fb.py handoff REF "WHO" [--check YYYY-MM-DD]
  python3 fb.py nudge REF YYYY-MM-DD
  python3 fb.py put REF LEVEL [--due "YYYY-MM-DD HH:MM"]    LEVEL is must, week or queue
  python3 fb.py drop REF             one level down
  python3 fb.py remove REF

REF is a task id or any unique part of its title. Times are written and read in the
list's home time zone (settings.tz). Commands that change the list print what they did;
commit and push tasks.json (and notices.json after `check` or `plan`) in the data repo afterwards.
Exit codes: 0 fine, 2 the rules said no (the message says why), 1 anything else.
"""
import argparse
import calendar
import json
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TASKS = Path("tasks.json")
NOTICES = Path("notices.json")
UTC = timezone.utc

DEFAULT_SETTINGS = {
    "mustCap": 5,
    "windowDays": 7,
    "staleDays": 30,
    "rollLimit": 2,
    "defaultDueHour": 17,
    "tz": "America/Chicago",
    "updatedAt": "1970-01-01T00:00:00.000Z",
}
TASK_DEFAULTS = {
    "id": "",
    "title": "",
    "level": "queue",
    "status": "open",
    "project": "",
    "due": None,
    "repeat": None,
    "who": "",
    "checkBack": None,
    "from": None,
    "notes": "",
    "moves": 0,
    "blocker": "",
    "nudges": 0,
    "weekStart": None,
    "queuedAt": None,
    "keptAt": None,
    "rank": 0,
    "spawnedId": None,
    "src": "claude",
    "createdAt": None,
    "updatedAt": None,
    "doneAt": None,
}
MOVE_LIMIT = 2
GRACE = timedelta(minutes=5)
HEADS_UP = timedelta(minutes=75)  # ping a Must this long before it is due
DUE_NOW = timedelta(minutes=3)  # this close to the deadline, the ping says "Due now"
REPEAT_GAP = timedelta(minutes=170)  # overdue: three pings, then no more often than every three hours
PLAN_OFFSETS = (-60, 10, 70)  # minutes around a due time when a timed check is worth a run
PLAN_SPACING = timedelta(minutes=20)  # two checks closer than this are one check
QUIET_FROM, QUIET_UNTIL = (20, 30), (7, 0)  # no timed checks after 8:30 pm or before 7:00 am, home time
REPEATS = {
    "weekly": {"n": 1, "unit": "week"},
    "monthly": {"n": 1, "unit": "month"},
    "quarterly": {"n": 3, "unit": "month"},
    "yearly": {"n": 1, "unit": "year"},
}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


class Refused(Exception):
    """The list's rules do not allow this."""


# ---------- time ----------

def now_utc():
    fixed = os.environ.get("FB_NOW")  # for tests
    return parse_iso(fixed) if fixed else datetime.now(UTC)


def iso(dt):
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(UTC)


def parse_local(text, zone):
    text = text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I %p"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=zone).astimezone(UTC)
        except ValueError:
            pass
    raise Refused(f'Cannot read the time "{text}". Write it as YYYY-MM-DD HH:MM.')


def fmt_time(local):
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'pm' if local.hour >= 12 else 'am'}"


def fmt_day(local, now_local):
    days = (local.date() - now_local.date()).days
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if days == -1:
        return "Yesterday"
    if 1 < days < 7:
        return WEEKDAYS[local.weekday()]
    base = f"{WEEKDAYS[local.weekday()]} {MONTHS[local.month - 1]} {local.day}"
    return base if local.year == now_local.year else f"{base}, {local.year}"


def fmt_due(task, state, now):
    zone = zone_of(state)
    local = parse_iso(task["due"]).astimezone(zone)
    return f"{fmt_day(local, now.astimezone(zone))} {fmt_time(local)}"


def fmt_span(delta):
    minutes = abs(delta.total_seconds()) / 60
    if minutes < 60:
        return f"{max(1, round(minutes))} min"
    if minutes < 1440:
        return f"{round(minutes / 60)} h"
    return f"{round(minutes / 1440)} d"


def times(n):
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def monday_of(day):
    return day - timedelta(days=day.weekday())


def week_start_for(now_local):
    monday = monday_of(now_local.date())
    if now_local.weekday() >= 5:  # weekend adds belong to the coming week
        monday += timedelta(days=7)
    return monday.isoformat()


def roll_count(task, now_local):
    if not task.get("weekStart"):
        return 0
    start = datetime.strptime(task["weekStart"], "%Y-%m-%d").date()
    return max(0, round((monday_of(now_local.date()) - start).days / 7))


def age_days(task, now):
    since = task.get("keptAt") or task.get("queuedAt") or task.get("createdAt")
    return int((now - parse_iso(since)).total_seconds() // 86400) if since else 0


def next_due(due_iso, repeat, zone):
    local = parse_iso(due_iso).astimezone(zone)
    n = repeat.get("n") or 1
    unit = repeat.get("unit")
    if unit == "day":
        naive = local.replace(tzinfo=None) + timedelta(days=n)
    elif unit == "week":
        naive = local.replace(tzinfo=None) + timedelta(days=7 * n)
    else:
        months = 12 * n if unit == "year" else n
        index = local.year * 12 + (local.month - 1) + months
        year, month = index // 12, index % 12 + 1
        day = min(repeat.get("day") or local.day, calendar.monthrange(year, month)[1])
        naive = datetime(year, month, day, local.hour, local.minute)
    return iso(naive.replace(tzinfo=zone))


def repeat_label(repeat):
    if not repeat:
        return ""
    n, unit = repeat.get("n") or 1, repeat.get("unit")
    if unit == "week":
        return "weekly" if n == 1 else f"every {n} weeks"
    if unit == "month":
        return "monthly" if n == 1 else "quarterly" if n == 3 else f"every {n} months"
    if unit == "year":
        return "yearly" if n == 1 else f"every {n} years"
    return "daily" if n == 1 else f"every {n} days"


# ---------- the file ----------

def base36(number):
    out = ""
    while number:
        number, rem = divmod(number, 36)
        out = DIGITS[rem] + out
    return out or "0"


def new_id(now):
    return "t" + base36(int(now.timestamp() * 1000)) + "".join(secrets.choice(DIGITS) for _ in range(4))


def load():
    raw = json.loads(TASKS.read_text(encoding="utf-8")) if TASKS.exists() else {}
    state = {"schema": 1, "settings": {**DEFAULT_SETTINGS, **(raw.get("settings") or {})}, "tasks": []}
    seen = set()
    for item in raw.get("tasks") or []:
        if not isinstance(item, dict) or not item.get("id") or item["id"] in seen:
            continue
        seen.add(item["id"])
        task = {**TASK_DEFAULTS, "src": "app", **item}
        task["createdAt"] = task["createdAt"] or task["updatedAt"] or iso(datetime.fromtimestamp(0, UTC))
        task["updatedAt"] = task["updatedAt"] or task["createdAt"]
        state["tasks"].append(task)
    return state


def ordered(obj, keys):
    out = {k: obj[k] for k in keys if k in obj}
    for k in sorted(obj):
        if k not in out:
            out[k] = obj[k]
    return out


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def serialize(state):
    """Same layout the app writes: one task per line, so git diffs stay readable."""
    tasks = sorted(state["tasks"], key=lambda t: (t["createdAt"], t["id"]))
    lines = [compact(ordered(t, list(TASK_DEFAULTS))) for t in tasks]
    return (
        "{\n"
        + '"schema": 1,\n'
        + f'"settings": {compact(ordered(state["settings"], list(DEFAULT_SETTINGS)))},\n'
        + '"tasks": [\n'
        + ",\n".join(lines)
        + ("\n" if lines else "")
        + "]\n}\n"
    )


def save(state):
    TASKS.write_text(serialize(state), encoding="utf-8")


def load_notices():
    try:
        data = json.loads(NOTICES.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_notices(notices):
    NOTICES.write_text(json.dumps(notices, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def zone_of(state):
    try:
        return ZoneInfo(state["settings"].get("tz") or "America/Chicago")
    except Exception:
        return ZoneInfo("America/Chicago")


# ---------- views ----------

def opened(state, level=None):
    return [t for t in state["tasks"] if t["status"] == "open" and (level is None or t["level"] == level)]


def musts(state):
    return sorted((t for t in opened(state, "must") if t.get("due")), key=lambda t: parse_iso(t["due"]))


def on_burners(state, now, exclude=None):
    edge = now + timedelta(days=state["settings"]["windowDays"])
    return [t for t in musts(state) if t["id"] != exclude and parse_iso(t["due"]) <= edge]


def can_place(state, due, now, exclude=None):
    if due - now > timedelta(days=state["settings"]["windowDays"]):
        return True
    return len(on_burners(state, now, exclude)) < state["settings"]["mustCap"]


def label(task):
    text = f'{task["who"]}: {task["title"]}' if task["level"] == "waiting" and task.get("who") else task["title"]
    return f'{text} [{task["project"]}]' if task.get("project") else text


def find(state, ref):
    for task in state["tasks"]:
        if task["id"] == ref:
            return task
    needle = ref.strip().lower()
    hits = [t for t in opened(state) if needle and needle in label(t).lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise Refused(f'No open item matches "{ref}".')
    raise Refused(f'"{ref}" matches {len(hits)} open items: ' + "; ".join(f'{t["title"]} ({t["id"]})' for t in hits[:6]))


def touch(task, now):
    task["updatedAt"] = iso(now)


def queue_ranks(state):
    return [t["rank"] for t in opened(state, "queue")]


# ---------- changes ----------

def check_must_due(state, due, now, exclude=None):
    if due <= now:
        raise Refused("That time has already passed. A Must needs a time that is still ahead.")
    if not can_place(state, due, now, exclude):
        cap = state["settings"]["mustCap"]
        names = "; ".join(f'{t["title"]} ({fmt_due(t, state, now)})' for t in on_burners(state, now, exclude))
        raise Refused(f"All {cap} burners are in use. Drop or move one first: {names}")


def with_anchor(repeat, due, zone):
    if not repeat:
        return None
    repeat = dict(repeat)
    if repeat.get("unit") in ("month", "year") and not repeat.get("day"):
        repeat["day"] = due.astimezone(zone).day
    return repeat


def add(state, now, title, level="queue", due=None, project="", who="", check=None, repeat=None, notes="", src="claude"):
    title = " ".join(title.split())
    if not title:
        raise Refused("Give it a name first.")
    zone = zone_of(state)
    task = {**TASK_DEFAULTS, "id": new_id(now), "title": title, "level": level, "project": project.strip(),
            "notes": notes.strip(), "src": src, "createdAt": iso(now), "updatedAt": iso(now)}
    if level == "must":
        if not due:
            raise Refused("A Must needs a date and a time.")
        check_must_due(state, due, now)
        task["due"] = iso(due)
        task["repeat"] = with_anchor(repeat, due, zone)
    elif level == "week":
        task["weekStart"] = week_start_for(now.astimezone(zone))
    elif level == "waiting":
        if not who.strip():
            raise Refused("Say who has it.")
        task["who"] = who.strip()
        task["checkBack"] = check or (now.astimezone(zone).date() + timedelta(days=3)).isoformat()
        task["from"] = "week"
    elif level == "queue":
        ranks = queue_ranks(state)
        task["queuedAt"] = iso(now)
        task["rank"] = (max(ranks) + 1000) if ranks else 1000
    else:
        raise Refused(f'Unknown level "{level}".')
    state["tasks"].append(task)
    return task


def edit(state, now, task, title=None, notes=None, project=None, repeat=None):
    """What the app's Edit sheet does. `repeat` is a REPEATS key, "none" to stop it, or None to leave it.
    The due date is not touched here, so moves stay counted. Returns the names of the fields changed."""
    if task["status"] != "open":
        raise Refused("That item is no longer open.")
    changed = []
    if title is not None:
        title = " ".join(title.split())
        if not title:
            raise Refused("Give it a name first.")
        task["title"] = title
        changed.append("title")
    if project is not None:
        task["project"] = project.strip()
        changed.append("project")
    if notes is not None:
        task["notes"] = notes.strip()
        changed.append("notes")
    if repeat is not None:
        if repeat != "none" and not task.get("due"):
            raise Refused("Only an item with a due date can repeat. Make it a Must first.")
        rule = REPEATS.get(repeat)
        task["repeat"] = with_anchor(rule, parse_iso(task["due"]), zone_of(state)) if rule else None
        changed.append("repeat")
    if not changed:
        raise Refused("Say what to change: --title, --notes, --project or --repeat.")
    touch(task, now)
    return changed


def complete(state, now, task):
    if task["status"] != "open":
        raise Refused("That item is no longer open.")
    task["status"] = "done"
    task["doneAt"] = iso(now)
    touch(task, now)
    if not (task.get("repeat") and task.get("due")):
        return None
    zone = zone_of(state)
    due = next_due(task["due"], task["repeat"], zone)
    for _ in range(120):
        if parse_iso(due) > now:
            break
        due = next_due(due, task["repeat"], zone)
    nxt = {**TASK_DEFAULTS, "id": new_id(now), "title": task["title"], "level": "must", "project": task["project"],
           "notes": task["notes"], "repeat": dict(task["repeat"]), "due": due, "src": task["src"],
           "createdAt": iso(now), "updatedAt": iso(now)}
    state["tasks"].append(nxt)
    task["spawnedId"] = nxt["id"]
    return nxt


def move(state, now, task, due, why=""):
    if task["status"] != "open" or task["level"] != "must":
        raise Refused("Only an open Must can be moved.")
    if due <= now:
        raise Refused("That time has already passed. Pick one that is still ahead.")
    old = parse_iso(task["due"])
    fresh = (now - parse_iso(task["createdAt"])) <= GRACE
    counts = due > old and not fresh
    if counts and task["moves"] >= MOVE_LIMIT and not why.strip():
        raise Refused(f'This has been moved {times(task["moves"])} already. Ask what is in the way and pass it with --why, '
                      "or hand it off, shrink it, or drop it a level.")
    was_far = old - now > timedelta(days=state["settings"]["windowDays"])
    if was_far:
        check_must_due(state, due, now, task["id"])
    task["due"] = iso(due)
    # Fixing a brand new Must also fixes the day its repeat follows. A later move leaves that day alone,
    # and so does a move of the next one in a series: that one is new, but its day belongs to the series.
    spawned = any(x.get("spawnedId") == task["id"] for x in state["tasks"])
    if fresh and not spawned and task.get("repeat") and task["repeat"].get("day"):
        task["repeat"] = {**task["repeat"], "day": due.astimezone(zone_of(state)).day}
    if counts:
        task["moves"] += 1
        if why.strip():
            task["blocker"] = why.strip()
    touch(task, now)


def hand_off(state, now, task, who, check=None):
    if task["status"] != "open":
        raise Refused("That item is no longer open.")
    if not who.strip():
        raise Refused("Say who has it.")
    if task["level"] != "waiting":
        task["from"] = task["level"]
    task["level"] = "waiting"
    task["who"] = who.strip()
    task["checkBack"] = check or (now.astimezone(zone_of(state)).date() + timedelta(days=3)).isoformat()
    task["nudges"] = 0
    touch(task, now)


def nudge(state, now, task, check):
    if task["status"] != "open" or task["level"] != "waiting":
        raise Refused("Only something you are waiting on can be nudged.")
    if check <= now.astimezone(zone_of(state)).date().isoformat():
        raise Refused("Pick a later day to check back.")
    task["checkBack"] = check
    task["nudges"] += 1
    touch(task, now)


def put(state, now, task, level, due=None, bottom=False):
    if task["status"] != "open":
        raise Refused("That item is no longer open.")
    zone = zone_of(state)
    if level == "must":
        if not due:
            raise Refused("A Must needs a date and a time.")
        check_must_due(state, due, now, task["id"])
        task["due"] = iso(due)
        task["repeat"] = with_anchor(task.get("repeat"), due, zone)
        task["moves"] = 0
        task["blocker"] = ""
    elif level == "week":
        task["weekStart"] = week_start_for(now.astimezone(zone))
    elif level == "queue":
        ranks = [t["rank"] for t in opened(state, "queue") if t["id"] != task["id"]]
        task["queuedAt"] = iso(now)
        task["keptAt"] = None
        task["rank"] = ((max(ranks) + 1000) if bottom else (min(ranks) - 1000)) if ranks else 1000
    else:
        raise Refused('Put it on must, week or queue. Use "handoff" for waiting.')
    task["level"] = level
    task["who"] = ""
    task["checkBack"] = None
    task["from"] = None
    touch(task, now)


def drop(state, now, task):
    if task["status"] != "open":
        raise Refused("That item is no longer open.")
    if task["level"] == "must":
        put(state, now, task, "week")
        return "This week"
    if task["level"] == "week":
        put(state, now, task, "queue")
        return "the queue"
    task["status"] = "dropped"
    touch(task, now)
    return "gone"


# ---------- messages ----------

def must_line(task, state, now, with_day=True):
    zone = zone_of(state)
    local = parse_iso(task["due"]).astimezone(zone)
    when = f"{fmt_day(local, now.astimezone(zone))} {fmt_time(local)}" if with_day else fmt_time(local)
    extra = []
    if task["moves"]:
        extra.append(f'moved {times(task["moves"])}')
    if task.get("blocker"):
        extra.append(f'in the way: {task["blocker"]}')
    return f"- {when}: {label(task)}" + (f' ({", ".join(extra)})' if extra else "")


def rundown(state, now):
    zone = zone_of(state)
    here = now.astimezone(zone)
    s = state["settings"]
    burners = on_burners(state, now)
    missed = [t for t in burners if parse_iso(t["due"]) <= now]
    today = [t for t in burners if parse_iso(t["due"]) > now and parse_iso(t["due"]).astimezone(zone).date() == here.date()]
    ahead = [t for t in burners if t not in missed and t not in today]
    week = sorted(opened(state, "week"), key=lambda t: (-roll_count(t, here), t["createdAt"]))
    rolled = [t for t in week if roll_count(t, here) >= s["rollLimit"]]
    waiting = opened(state, "waiting")
    backs = [t for t in waiting if t.get("checkBack") and t["checkBack"] <= here.date().isoformat()]
    stale = [t for t in opened(state, "queue") if age_days(t, now) >= s["staleDays"]]

    weekend = here.weekday() >= 5
    if not (missed or today or backs) and (weekend or not (ahead or week)):
        return "NOTHING"

    head = []
    if today:
        head.append(f"{len(today)} Must{'s' if len(today) != 1 else ''} today")
    if missed:
        head.append(f"{len(missed)} missed")
    if not head:
        head.append("no Musts today")
    out = [f"Front Burner, {WEEKDAYS[here.weekday()]} {MONTHS[here.month - 1]} {here.day}: {', '.join(head)}."]

    if missed:
        out += ["", "Missed, still open:"]
        for t in missed:
            local = parse_iso(t["due"]).astimezone(zone)
            extra = f', moved {times(t["moves"])}' if t["moves"] else ""
            out.append(f"- {label(t)} (was due {fmt_day(local, here)} {fmt_time(local)}{extra})")
    if today:
        out += ["", "Must today:"] + [must_line(t, state, now, with_day=False) for t in today]
    if ahead:
        out += ["", "Must next:"] + [must_line(t, state, now) for t in ahead[:5]]
        if len(ahead) > 5:
            out.append(f"- and {len(ahead) - 5} more")
    if week and not weekend:
        out += ["", f"This week ({len(week)}):"]
        for t in week[:8]:
            rolls = roll_count(t, here)
            note = f" (rolled over {times(rolls)}, decide)" if rolls >= s["rollLimit"] else " (rolled over once)" if rolls == 1 else ""
            out.append(f"- {label(t)}{note}")
        if len(week) > 8:
            out.append(f"- and {len(week) - 8} more")
    if backs:
        out += ["", "Check back today:"] + [f"- {label(t)}" for t in backs]

    decide = []
    if len(burners) > s["mustCap"]:
        decide.append(f'{len(burners)} Musts in the next {s["windowDays"]} days against a cap of {s["mustCap"]}')
    if rolled:
        decide.append(f"{len(rolled)} This week item{'s' if len(rolled) != 1 else ''} rolled over twice")
    if stale and here.weekday() >= 4:
        decide.append(f'{len(stale)} queue item{"s" if len(stale) != 1 else ""} over {s["staleDays"]} days old')
    if decide:
        out += ["", "Needs a decision in the app: " + "; ".join(decide) + "."]
    if missed or today:
        out += ["", "Reply here: done <item>, move <item> to <day and time>, hand off <item> to <who>, or drop <item>."]
    return "\n".join(out)


def check(state, now):
    zone = zone_of(state)
    notices = load_notices()
    open_ids = {t["id"] for t in musts(state)}
    notices = {k: v for k, v in notices.items() if k in open_ids or k.startswith("_")}
    lines = []
    for task in musts(state):
        due = parse_iso(task["due"])
        entry = notices.get(task["id"])
        if not entry or entry.get("due") != task["due"]:
            entry = {"due": task["due"], "count": 0, "over": 0, "lastAt": None}
        local = due.astimezone(zone)
        if timedelta(0) < due - now <= HEADS_UP:
            lead = "Due now" if due - now <= DUE_NOW else f"Must in {fmt_span(due - now)}"
            lines.append(f"{lead}: {label(task)} ({fmt_time(local)})")
        elif due <= now:
            last = parse_iso(entry["lastAt"]) if entry.get("lastAt") else None
            if entry["over"] >= 3 and last and now - last < REPEAT_GAP:
                continue
            entry["over"] += 1
            day = "" if local.date() == now.astimezone(zone).date() else f"{fmt_day(local, now.astimezone(zone))} "
            lines.append(f"Overdue {fmt_span(now - due)}: {label(task)} (was due {day}{fmt_time(local)}). Ping {entry['over']}.")
        else:
            continue
        entry["count"] += 1
        entry["lastAt"] = iso(now)
        notices[task["id"]] = entry
    if not lines:
        return "NOTHING"
    save_notices(notices)
    if len(lines) == 1:
        lines.append("Reply here: done, move to <day and time>, hand off to <who>, or drop. Or settle it in the app.")
    else:
        lines.append("Reply here: done <item>, move <item> to <day and time>, hand off <item> to <who>, or drop <item>. Or settle them in the app.")
    return "\n".join(lines)


def plan(state, now):
    """Times later today when a Must is worth a timed check: an hour before it is due,
    ten minutes after, and an hour after that. Remembers what it handed out, so calling
    it again the same day only returns times that are new."""
    zone = zone_of(state)
    here = now.astimezone(zone)
    notices = load_notices()
    day = here.date().isoformat()
    planned = notices.get("_planned")
    if not isinstance(planned, dict) or planned.get("day") != day:
        planned = {"day": day, "times": []}
    taken = [parse_iso(x) for x in planned["times"]]
    earliest = now + timedelta(minutes=4)
    quiet_from = here.replace(hour=QUIET_FROM[0], minute=QUIET_FROM[1], second=0, microsecond=0)
    quiet_until = here.replace(hour=QUIET_UNTIL[0], minute=QUIET_UNTIL[1], second=0, microsecond=0)
    wanted = []
    for task in musts(state):
        due = parse_iso(task["due"])
        if due.astimezone(zone).date() != here.date():
            continue  # other days get their own plan; older overdue ones ride the fixed sweeps
        for minutes in PLAN_OFFSETS:
            when = due + timedelta(minutes=minutes)
            if earliest <= when and quiet_until <= when.astimezone(zone) <= quiet_from:
                wanted.append(when)
    fresh = []
    for when in sorted(wanted):
        if all(abs(when - other) >= PLAN_SPACING for other in taken + fresh):
            fresh.append(when)
    if not fresh:
        return "NOTHING"
    planned["times"] += [iso(when) for when in fresh]
    notices["_planned"] = planned
    save_notices(notices)
    name = str(zone)
    return "\n".join(when.astimezone(zone).strftime("%Y-%m-%dT%H:%M:00") + f"[{name}]" for when in fresh)


def show(state, now, task):
    names = {"must": "Must", "week": "This week", "waiting": "Waiting on", "queue": "Queue"}
    facts = [names.get(task["level"], task["level"])]
    if task["status"] != "open":
        facts.insert(0, task["status"].capitalize())
    if task.get("due"):
        facts.append(f"due {fmt_due(task, state, now)}")
    if task.get("repeat"):
        facts.append(f'repeats {repeat_label(task["repeat"])}')
    if task["level"] == "waiting":
        facts.append(f'{task.get("who") or "someone"} has it, check back {task.get("checkBack") or "not set"}')
    if task.get("moves"):
        facts.append(f'moved {times(task["moves"])}')
    if task.get("blocker"):
        facts.append(f'in the way: {task["blocker"]}')
    out = [label(task), f'id {task["id"]}', ", ".join(facts)]
    if task.get("notes"):
        out += ["Notes:", task["notes"]]
    return "\n".join(out)


def listing(state, now, level=None):
    zone = zone_of(state)
    here = now.astimezone(zone)
    out = []
    names = {"must": "Must", "week": "This week", "waiting": "Waiting on", "queue": "Queue"}
    for lv in ([level] if level else ["must", "week", "waiting", "queue"]):
        if lv == "must":
            items = musts(state)
        elif lv == "queue":
            items = sorted(opened(state, "queue"), key=lambda t: (t["rank"], t["createdAt"]))
        else:
            items = opened(state, lv)
        out.append(f"{names[lv]} ({len(items)})")
        for t in items:
            bits = [t["id"]]
            if lv == "must":
                bits.append(fmt_due(t, state, now))
                if t.get("repeat"):
                    bits.append(repeat_label(t["repeat"]))
            if lv == "waiting" and t.get("checkBack"):
                bits.append(f'check back {t["checkBack"]}')
            if lv == "week" and roll_count(t, here):
                bits.append(f"rolled over {times(roll_count(t, here))}")
            out.append(f"- {label(t)} ({', '.join(bits)})")
    return "\n".join(out)


# ---------- command line ----------

def main(argv=None):
    parser = argparse.ArgumentParser(description="Front Burner list helper")
    parser.add_argument("--dir", default=".", help="folder that holds tasks.json and notices.json")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rundown")
    sub.add_parser("check")
    sub.add_parser("plan")
    p = sub.add_parser("list")
    p.add_argument("level", nargs="?", choices=["must", "week", "queue", "waiting"])
    p = sub.add_parser("add")
    p.add_argument("title")
    p.add_argument("--level", default="queue", choices=["must", "week", "queue", "waiting"])
    p.add_argument("--due")
    p.add_argument("--project", default="")
    p.add_argument("--who", default="")
    p.add_argument("--check")
    p.add_argument("--repeat", choices=sorted(REPEATS))
    p.add_argument("--notes", default="")
    p.add_argument("--src", default="claude")
    for name in ("show", "done", "drop", "remove"):
        sub.add_parser(name).add_argument("ref")
    p = sub.add_parser("edit")
    p.add_argument("ref")
    p.add_argument("--title")
    p.add_argument("--notes")
    p.add_argument("--project")
    p.add_argument("--repeat", choices=sorted(REPEATS) + ["none"])
    p = sub.add_parser("move")
    p.add_argument("ref")
    p.add_argument("due")
    p.add_argument("--why", default="")
    p = sub.add_parser("handoff")
    p.add_argument("ref")
    p.add_argument("who")
    p.add_argument("--check")
    p = sub.add_parser("nudge")
    p.add_argument("ref")
    p.add_argument("check")
    p = sub.add_parser("put")
    p.add_argument("ref")
    p.add_argument("level", choices=["must", "week", "queue"])
    p.add_argument("--due")
    args = parser.parse_args(argv)

    global TASKS, NOTICES
    folder = Path(args.dir)
    TASKS, NOTICES = folder / "tasks.json", folder / "notices.json"
    if not TASKS.exists():
        print(f"No tasks.json in {folder.resolve()}. Pass the list folder with --dir.")
        return 1
    state = load()
    now = now_utc()
    zone = zone_of(state)
    try:
        if args.cmd == "rundown":
            print(rundown(state, now))
            return 0
        if args.cmd == "check":
            print(check(state, now))
            return 0
        if args.cmd == "plan":
            print(plan(state, now))
            return 0
        if args.cmd == "list":
            print(listing(state, now, args.level))
            return 0
        if args.cmd == "show":
            print(show(state, now, find(state, args.ref)))
            return 0
        if args.cmd == "add":
            due = parse_local(args.due, zone) if args.due else None
            task = add(state, now, args.title, args.level, due, args.project, args.who, args.check,
                       REPEATS.get(args.repeat), args.notes, args.src)
            where = {"must": f"as a Must, due {fmt_due(task, state, now)}" if task.get("due") else "as a Must",
                     "week": "to This week", "queue": "to the queue",
                     "waiting": f'to Waiting on ({task["who"]}, check back {task["checkBack"]})'}[task["level"]]
            print(f'Added {where}: {task["title"]} ({task["id"]})')
        elif args.cmd == "edit":
            task = find(state, args.ref)
            changed = edit(state, now, task, args.title, args.notes, args.project, args.repeat)
            print(f'Edited {", ".join(changed)}: {task["title"]}')
        elif args.cmd == "done":
            task = find(state, args.ref)
            nxt = complete(state, now, task)
            print(f'Done: {task["title"]}' + (f'. Next one is due {fmt_due(nxt, state, now)}.' if nxt else ""))
        elif args.cmd == "move":
            task = find(state, args.ref)
            move(state, now, task, parse_local(args.due, zone), args.why)
            print(f'Moved to {fmt_due(task, state, now)}: {task["title"]} (moved {times(task["moves"])} so far)' if task["moves"]
                  else f'Moved to {fmt_due(task, state, now)}: {task["title"]}')
        elif args.cmd == "handoff":
            task = find(state, args.ref)
            hand_off(state, now, task, args.who, args.check)
            print(f'Waiting on {task["who"]}, check back {task["checkBack"]}: {task["title"]}')
        elif args.cmd == "nudge":
            task = find(state, args.ref)
            nudge(state, now, task, args.check)
            print(f'Check back {task["checkBack"]}: {task["title"]}')
        elif args.cmd == "put":
            task = find(state, args.ref)
            put(state, now, task, args.level, parse_local(args.due, zone) if args.due else None)
            print(f'Now on {args.level}: {task["title"]}' + (f', due {fmt_due(task, state, now)}' if args.level == "must" else ""))
        elif args.cmd == "drop":
            task = find(state, args.ref)
            print(f'Dropped to {drop(state, now, task)}: {task["title"]}')
        elif args.cmd == "remove":
            task = find(state, args.ref)
            if task["status"] != "open":
                raise Refused("That item is no longer open.")
            task["status"] = "dropped"
            touch(task, now)
            print(f'Removed: {task["title"]}')
    except Refused as no:
        print(f"REFUSED: {no}")
        return 2
    save(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
