# Front Burner

A to-do list where the level decides how loud the app is allowed to be.

Live at https://creekdawg12.github.io/front-burner/ (add it to the iPhone home screen).

## The three levels

| Level | What goes in | How loud it gets |
|---|---|---|
| Must | A real deadline or promise, with a date and a time. At most 5 in the next 7 days. | Scheduled reminders that repeat until it is answered |
| This week | Committed, timing flexible | Morning rundown only |
| Queue | Everything else, ranked | Silent, reviewed on Fridays |

Plus a side lane, Waiting on, for when someone else has the ball. It carries a check back date.

## The rules the app enforces

- A Must ends four ways: done, moved to a specific time, handed off, or dropped a level. There is no snooze.
- Moves are counted. The third move needs a reason. Only a later time counts, and fixing a Must in its
  first 5 minutes is free. The time can be changed from Move or from Edit; the rule is the same.
- A Must can repeat: weekly, every 2 weeks, monthly, quarterly or yearly. Marking it done sets up the next one.
  A monthly, quarterly or yearly repeat follows a day of the month and keeps it when one is pushed back.
- A sixth Must inside the window is refused until one is dropped or moved.
- A This week item that rolls over twice has to be decided: make it a Must, shrink it, hand it off, or send it back.
- Queue items older than 30 days come up for a keep or kill on Fridays.
- Adding is type it, then tap where it goes: Must, This week, Queue or Waiting on. The tap adds it.
  Nothing becomes a Must without a date and time, so Must asks for one first; a shortcut time adds it right away.

## How it is put together

- Plain HTML, CSS and JavaScript. No build step, no outside scripts.
- `core.js` holds every rule and has no browser code in it, so it is tested with Node.
- `app.js` is the screen, the local copy, and the sync.
- `sw.js` keeps a copy of the app on the device so it opens with no signal.
- The list itself is not in this repo. It lives in a private repo (`front-burner-data`) as `tasks.json`.
  The app reads and writes it through the GitHub API with a fine-grained token that is kept
  only on the device. Each task carries its own last-edited time; when two sides changed
  things, the newest edit of each task wins.
- Claude's scheduled reminders read the same file with `tools/fb.py`. The helper lives in this
  repo on purpose: the private repo holds data only, so a token that can write the list
  cannot change the code that reads it.
- Every app served from creekdawg12.github.io shares one browser storage area. Keep the token
  scoped to the one list repo, with Contents access and nothing more.

## Reminders

Two scheduled tasks in Claude drive them, both in Central time:

- Morning rundown, 6:34 am daily: sends what `fb.py rundown` prints. Missed Musts lead, then today's Musts,
  the rest of the week, This week, and check backs. Quiet weekends and empty days send nothing.
- Must check, 2 minutes before every hour from 6:58 am to 6:58 pm: sends what `fb.py check` prints. A Must
  gets a heads-up inside its last 75 minutes, so one due on the hour hears about it an hour ahead and again
  at the deadline ("Due now"). Once it is overdue it gets a ping each hour, slowing to every three hours
  after the third. A check that finds nothing due ends without a word.

Replying to a reminder in plain words ("done", "move to Thu 2 pm", "hand off to the county", "drop")
updates the list. A scheduled run cannot create other scheduled tasks, so exact-time one-off reminders
can only be made from a chat; `fb.py plan` lists the times worth one.

## Working on it

    node --test tests/core.test.mjs          # the rules, in whatever time zone the machine is in
    TZ=Pacific/Honolulu node --test tests/core.test.mjs
    python3 -m unittest discover -s tests -p "test_*.py"     # the reminder helper

`tests/browser/` has two browser runs against a fake GitHub: `chrome_flow.py` (Playwright and Chrome,
phone sized) and `webkit_smoke.py` (WebKitGTK through WebDriver, the engine family behind iPhone Safari).
Both take three arguments: the app folder, a list to seed the fake with (`tests/browser/seed-tasks.json`), and a folder for screenshots.
Everything in the tests is made-up sample data.

To release: bump `VERSION` in both `core.js` and `sw.js` (a test checks they match), commit, push to `main`.
GitHub Pages serves `main`. Phones pick up the new files the next time the app is opened with a signal.

Fonts are Barlow and Barlow Condensed, under the SIL Open Font License (`fonts/OFL.txt`).
