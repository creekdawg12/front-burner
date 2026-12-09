"""End-to-end check of the Front Burner app in headless Chrome, against a fake GitHub contents API."""
import base64
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

APP_DIR = sys.argv[1]
SEED = Path(sys.argv[2]).read_text(encoding="utf-8")
SHOTS = Path(sys.argv[3])
PORT = 8765
BASE = f"http://localhost:{PORT}/"
REPO = "https://api.github.com/repos/creekdawg12/front-burner-data"
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "GET, PUT, OPTIONS"}
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


class FakeGitHub:
    def __init__(self, files):
        self.files = dict(files)
        self.puts = 0
        self.gets = 0
        self.conflict_once = None  # a function that rewrites the file just before a PUT lands
        self.log = []

    @staticmethod
    def sha(text):
        return hashlib.sha1(text.encode()).hexdigest()

    def handle(self, route, request):
        method, url = request.method, request.url
        if method == "OPTIONS":
            return route.fulfill(status=204, headers=CORS)
        if request.headers.get("authorization") != "Bearer good-token":
            return route.fulfill(status=401, headers=CORS, json={"message": "Bad credentials"})
        m = re.match(re.escape(REPO) + r"/contents/([^?]+)", url)
        if m:
            path = m.group(1)
            if method == "GET":
                self.gets += 1
                if path not in self.files:
                    return route.fulfill(status=404, headers=CORS, json={"message": "Not Found"})
                text = self.files[path]
                b64 = base64.encodebytes(text.encode()).decode()  # GitHub wraps base64 in newlines too
                return route.fulfill(status=200, headers=CORS, json={"content": b64, "encoding": "base64", "sha": self.sha(text)})
            if method == "PUT":
                body = json.loads(request.post_data)
                if self.conflict_once:
                    self.files[path] = self.conflict_once(self.files.get(path, ""))
                    self.conflict_once = None
                current = self.files.get(path)
                if current is not None and body.get("sha") != self.sha(current):
                    return route.fulfill(status=409, headers=CORS, json={"message": "sha does not match"})
                self.files[path] = base64.b64decode(body["content"]).decode()
                self.puts += 1
                self.log.append(body["message"])
                return route.fulfill(status=200, headers=CORS, json={"content": {"sha": self.sha(self.files[path])}})
        if url == REPO and method == "GET":
            return route.fulfill(status=200, headers=CORS, json={"full_name": "creekdawg12/front-burner-data"})
        return route.fulfill(status=404, headers=CORS, json={"message": "Not Found"})

    def tasks(self):
        return json.loads(self.files["tasks.json"])["tasks"]


RICH_STATE_JS = """
async () => {
  const fb = await import('./core.js');
  const s = fb.emptyState();
  const now = new Date();
  const ago = (d, h = 9) => { const x = fb.addDays(now, -d); x.setHours(h, 0, 0, 0); return x; };
  const at = (d, h, m = 0) => { const x = fb.addDays(now, d); x.setHours(h, m, 0, 0); return x; };
  const must = (title, due, extra = {}, when = ago(3)) => { const r = fb.addTask(s, { title, level: 'must', due, ...extra }, when); if (!r.ok) throw new Error(title + ' ' + r.error); return r.task; };
  const hyd = must('Submit the drainage report', new Date(now.getTime() - 2.2 * 3600000), { project: 'BR-12(3)' });
  const call = must('Call the county about the plats', new Date(now.getTime() + 95 * 60000), { project: '24-117' });
  fb.moveMust(s, call.id, new Date(now.getTime() + 96 * 60000), {}, ago(2));
  fb.moveMust(s, call.id, new Date(now.getTime() + 97 * 60000), {}, ago(1));
  must('Bid opening at the airport', at(2, 10));
  must('Send quantities to the contractor', at(4, 15), { project: '24-203' });
  must('File the quarterly reimbursement request', at(32, 17), { project: '23-062', repeat: { n: 3, unit: 'month' } });
  must('Monthly progress report', at(42, 17), { project: '23-062', repeat: { n: 1, unit: 'month' } });
  fb.addTask(s, { title: 'Review the plans', level: 'week', project: '24-117' }, ago(16));
  fb.addTask(s, { title: 'Order stakes', level: 'week' }, ago(9));
  fb.addTask(s, { title: 'Draft the scope for the new job', level: 'week' }, ago(1));
  fb.addTask(s, { title: 'Permit status', level: 'waiting', who: 'State DOT', checkBack: fb.ymd(fb.addDays(now, -1)) }, ago(6));
  fb.addTask(s, { title: 'Signed agreement', level: 'waiting', who: 'County attorney', checkBack: fb.ymd(fb.addDays(now, 4)) }, ago(2));
  const q = ['Clean up the drawing templates', 'Read the new stormwater guidance', 'Price a plotter service contract', 'Sort the site photos', 'Renew the software seat', 'Update the project notes', 'Look at building quotes'];
  q.forEach((title, i) => fb.addTask(s, { title }, ago(i < 2 ? 41 - i : 12 - i)));
  const d1 = fb.addTask(s, { title: 'Email the report draft to the county' }, ago(5)).task;
  fb.completeTask(s, d1.id, ago(1, 15));
  const d2 = fb.addTask(s, { title: 'Stake the driveway' }, ago(5)).task;
  fb.completeTask(s, d2.id, ago(2, 11));
  localStorage.setItem('fb.state', JSON.stringify(s));
  localStorage.setItem('fb.notices', JSON.stringify({ [hyd.id]: { due: hyd.due, count: 3, over: 2, lastAt: now.toISOString() } }));
  return { hyd: hyd.id, call: call.id };
}
"""


def run():
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--directory", APP_DIR], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"])
            phone = dict(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                timezone_id="America/Chicago", locale="en-US", service_workers="block", bypass_csp=True,
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1",
            )

            # ---------- 1. first run, no connection ----------
            ctx = browser.new_context(**phone)
            page = ctx.new_page()
            errors = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            gh = FakeGitHub({"tasks.json": SEED, "notices.json": "{}"})
            ctx.route("https://api.github.com/**", gh.handle)
            page.goto(BASE)
            page.wait_for_selector(".cooktop")
            check("first run shows the setup card", page.locator(".setup").count() == 1)
            check("first run: five unlit burners", page.locator(".hob .burner.off").count() == 5)
            check("first run: status says this device only", page.inner_text("#pilot-text") == "This device only")
            check("fonts loaded", page.evaluate("document.fonts.ready.then(() => document.fonts.check('600 20px Barlow') && document.fonts.check('600 20px \"Barlow Condensed\"'))"))
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "01-first-run.png"))

            # ---------- 2. add: type it, then tap where it goes ----------
            def open_add(words=None):
                page.click("#capture")
                page.wait_for_selector("dialog.sheet.top[open]")
                if words is not None:
                    page.fill(".bigin", words)
                    page.wait_for_timeout(60)

            def closed():
                page.wait_for_selector("dialog", state="detached")

            open_add()
            check("add sheet focuses the text box", page.evaluate("document.activeElement && document.activeElement.classList.contains('bigin')"))
            labels = [b.inner_text().split("\n")[0] for b in page.locator("dialog .levels .btn").all()]
            check("the level buttons are the add buttons", labels == ["Must", "This week", "Queue", "Waiting on"], str(labels))
            shape = page.evaluate("(() => { const d = document.querySelector('dialog'); return [getComputedStyle(d).position, Math.round(document.querySelector('.sheet-body').getBoundingClientRect().width), innerWidth]; })()")
            check("the add sheet is pinned to the screen and spans it", shape[0] == "fixed" and shape[1] == shape[2], str(shape))
            page.click("dialog .levels .btn:has-text('Queue')")
            check("a level tap with no words asks for a name", "Give it a name first" in page.inner_text("dialog .pick-foot .msg") and page.locator("dialog[open]").count() == 1)
            page.fill(".bigin", "Clean up the drawing templates")
            page.keyboard.press("Enter")
            check("Return never picks a level by itself", page.locator("dialog[open]").count() == 1 and page.locator(".sec .row").count() == 0 and "Choose where it goes" in page.inner_text("dialog .pick-foot .msg"))
            check("Return puts the keyboard away", page.evaluate("!document.activeElement.classList.contains('bigin')"))
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "02a-add-levels.png"))
            page.click("dialog .levels .btn:has-text('Queue')")
            closed()
            check("Queue adds it and closes the sheet", page.inner_text(".toast span") == "Added to the queue: Clean up the drawing templates", page.inner_text(".toast"))
            check("the new item is on the list", page.locator(".sec .row").count() == 1)
            page.click(".toast button:has-text('Undo')")
            check("Undo takes the new item back off", page.locator(".sec .row").count() == 0)
            open_add("Clean up the drawing templates")
            page.click("dialog .levels .btn:has-text('Queue')")
            closed()

            open_add("Call the county about the plats tomorrow 2pm #24-117 !")
            check("typing ! opens the Must step", page.is_visible("dialog .step .picks") and not page.is_visible("dialog .levels"))
            check("the words keep the keyboard while typing", page.evaluate("document.activeElement.classList.contains('bigin')"))
            check("the date is read back", page.inner_text("dialog .read").replace("\n", " ").startswith("Reads as Tomorrow 2:00 pm"), repr(page.inner_text("dialog .read")))
            check("no stray text in the reading line", "null" not in page.inner_text("dialog .read"))
            due_val = page.input_value("dialog input[type=datetime-local]")
            check("the due box is filled from the text", due_val.endswith("T14:00"), due_val)
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "02-add-must.png"))
            page.keyboard.press("Enter")
            closed()
            toast = page.inner_text(".toast span")
            check("Must added with clean title", toast == "Added a Must, due Tomorrow 2:00 pm: Call the county about the plats", toast)

            # A Must without a time is refused, and Back returns to the levels.
            open_add("Something vague")
            page.click("dialog .levels .btn:has-text('Must')")
            check("Must asks for its time and puts the keyboard away", page.is_visible("dialog .step .picks") and page.evaluate("!document.activeElement.classList.contains('bigin')"))
            page.click("dialog .btn:has-text('Add Must')")
            check("Must without a time is refused", "needs a date and a time" in page.inner_text("dialog .msg:visible") and page.locator("dialog[open]").count() == 1)
            page.click("dialog .btn:has-text('Back'):visible")
            check("Back returns to the levels", page.is_visible("dialog .levels") and not page.is_visible("dialog .step .picks"))
            page.click("dialog .levels .btn:has-text('This week')")
            closed()
            check("same text goes to This week", page.inner_text(".toast span") == "Added to This week: Something vague", page.inner_text(".toast"))

            open_add("Permit status")
            page.click("dialog .levels .btn:has-text('Waiting on')")
            check("Waiting on asks who has it", page.evaluate("document.activeElement.placeholder") == "Name or agency")
            page.click("dialog .btn:has-text('Add to Waiting on')")
            check("Waiting on needs a name", "Say who has it" in page.inner_text("dialog .msg:visible"))
            page.fill("dialog input[placeholder='Name or agency']", "State DOT")
            page.keyboard.press("Enter")
            closed()
            check("waiting item added", page.inner_text(".toast span") == "Added to Waiting on: Permit status", page.inner_text(".toast"))

            # Words that look like a date show on the Must button. "Not a date" keeps them in the title.
            open_add("Prep for Monday")
            reading = page.evaluate("import('./core.js').then((fb) => fb.fmtDue(fb.iso(fb.parseQuickAdd('Prep for Monday').due), new Date()))")
            check("a date in the words shows on the Must button", page.inner_text("dialog .levels .btn.iron small") == reading, page.inner_text("dialog .levels .btn.iron"))
            page.click("dialog .levels .btn.iron")
            check("the Must step starts from the time it read", page.input_value("dialog input[type=datetime-local]") != "")
            page.click("dialog .read button:has-text('Not a date')")
            check("'Not a date' empties the time it had read", page.input_value("dialog input[type=datetime-local]") == "" and not page.is_visible("dialog .read"))
            page.click("dialog .step .pick:has-text('Tomorrow 9 am')")
            closed()
            toast = page.inner_text(".toast span")
            check("a shortcut time adds the Must and closes, words kept", toast == "Added a Must, due Tomorrow 9:00 am: Prep for Monday", toast)
            check("two burners lit after adding", page.locator(".hob .burner.lit, .hob .burner.today").count() == 2)
            check("queue, week and waiting rows render", page.locator(".sec .row").count() == 3)
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "03-after-adds.png"))

            # ---------- 3. connect and sync ----------
            page.click("#open-settings")
            page.wait_for_selector("dialog.sheet[open]")
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "04-settings.png"))
            page.fill("dialog input[type=password]", "wrong-token")
            page.click("dialog .btn.primary")
            page.wait_for_function("document.querySelector('dialog .msg').textContent.includes('rejected')")
            check("bad token is reported plainly", page.inner_text("#pilot-text") == "Token rejected")
            page.fill("dialog input[type=password]", "good-token")
            page.click("dialog .btn.primary")
            page.wait_for_function("document.querySelector('dialog .msg').textContent.startsWith('Connected')")
            check("connected after the right token", True)
            check("the token is never shown back", page.input_value("dialog input[type=password]") == "")
            page.click("dialog .btn:has-text('Close')")
            page.wait_for_selector("dialog", state="detached")
            check("status shows synced", page.inner_text("#pilot-text").startswith("Synced"), page.inner_text("#pilot-text"))
            remote = gh.tasks()
            check("remote now has seeds plus local items", len(remote) == 9, str(len(remote)))
            check("the undone add is kept as dropped, never deleted", sorted(t["status"] for t in remote if t["title"] == "Clean up the drawing templates") == ["dropped", "open"])
            check("local pulled the three seeded deadlines", "Coming up, 3" in page.inner_text(".cooktop"))
            check("setup card is gone", page.locator(".setup").count() == 0)
            check("one tidy commit", gh.puts == 1 and gh.log[0] == "Front Burner app: sync from iPhone", str(gh.log))
            first_line = gh.files["tasks.json"].split("\n")[0:4]
            check("file keeps one task per line", gh.files["tasks.json"].count('\n{"id"') == 9, str(first_line))

            # ---------- 4. the four endings ----------
            page.click(".must .open")
            page.wait_for_selector("dialog.sheet[open]")
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "05-must-sheet.png"))
            labels = [b.inner_text().split("\n")[0] for b in page.locator("dialog .grid2 .btn").all()]
            check("a Must ends four ways", labels == ["Done", "Move", "Hand off", "Drop a level"], str(labels))
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog input[type=datetime-local]")
            page.click("dialog .btn.primary")
            check("move needs a specific time", "Pick the new date and time" in page.inner_text("dialog .msg"))
            page.keyboard.press("Escape")
            page.wait_for_selector("dialog", state="detached")

            # Age the task so moves count, then move it twice; the third asks why.
            page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('fb.state')); for (const t of s.tasks) if (t.title.startsWith('Call the county')) t.createdAt = new Date(Date.now() - 3600000).toISOString(); localStorage.setItem('fb.state', JSON.stringify(s)); }""")
            page.reload()
            page.wait_for_selector(".cooktop")
            def local_in(days, hour=10):
                return page.evaluate("async ([d, h]) => { const fb = await import('./core.js'); const x = fb.addDays(new Date(), d); x.setHours(h, 0, 0, 0); return fb.toLocalInput(x); }", [days, hour])

            for n in (2, 3):
                page.click(".must:has-text('Call the county') .open")
                page.click("dialog .btn:has-text('Move')")
                page.wait_for_selector("dialog input[type=datetime-local]")
                page.fill("dialog input[type=datetime-local]", local_in(n))
                page.click("dialog .btn.primary")
                page.wait_for_selector("dialog", state="detached")
            check("moves are counted on the card", "Moved twice" in page.inner_text(".must:has-text('Call the county')"), page.inner_text(".must:has-text('Call the county')"))
            page.click(".must:has-text('Call the county') .open")
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog textarea")
            check("third move asks what is in the way", "Moved twice already" in page.inner_text("dialog .nudge-note"))
            picks = [b.inner_text() for b in page.locator("dialog .picks .pick").all()]
            check("quick times are offered", "Tomorrow 9 am" in picks and "Friday 5 pm" in picks, str(picks))
            page.fill("dialog input[type=datetime-local]", local_in(5))
            page.click("dialog .btn.primary")
            check("no reason, no move", "Say what is in the way first" in page.inner_text("dialog .msg"))
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "06-move-blocker.png"))
            page.fill("dialog textarea", "Waiting on the field crew")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            check("with a reason it moves", "Moved 3 times" in page.inner_text(".must:has-text('Call the county')"))
            check("undo toast is offered", page.locator(".toast button:has-text('Undo')").count() == 1)
            box = page.evaluate("(() => { const r = document.getElementById('toasts').getBoundingClientRect(); return [Math.round(r.y), Math.round(r.height), innerHeight]; })()")
            check("toast is a small strip near the bottom", box[1] < 140 and box[0] > box[2] * 0.6, str(box))
            page.screenshot(path=str(SHOTS / "06b-toast.png"))
            page.click(".toast button:has-text('Undo')")
            check("undo restores the count", "Moved twice" in page.inner_text(".must:has-text('Call the county')"))

            # Hand off, then take it back as done.
            page.click(".must:has-text('Call the county') .open")
            page.click("dialog .btn:has-text('Hand off')")
            page.wait_for_selector("dialog input[placeholder='Name or agency']")
            page.click("dialog .btn.primary")
            check("hand off needs a name", "Say who has it" in page.inner_text("dialog .msg"))
            page.click("dialog .pick:has-text('State DOT')")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            check("handed off item is under Waiting on", "State DOT: Call the county about the plats" in page.inner_text(".sec.wait"))
            check("its burner is free again", page.locator(".hob .burner.off").count() == 4)

            # ---------- 5. cap of five ----------
            page.evaluate("""async () => { const fb = await import('./core.js'); const s = fb.normalize(JSON.parse(localStorage.getItem('fb.state'))); for (let i = 1; i <= 4; i++) { const d = fb.addDays(new Date(), i); d.setHours(10, 0, 0, 0); fb.addTask(s, { title: 'Must number ' + i, level: 'must', due: d }, new Date()); } localStorage.setItem('fb.state', JSON.stringify(s)); }""")
            page.reload()
            page.wait_for_selector(".cooktop")
            check("five burners in use", page.inner_text(".tally").replace("\n", "") == "5 of 5", page.inner_text(".tally"))
            open_add("One too many tomorrow 9am !")
            page.keyboard.press("Enter")
            page.wait_for_selector("dialog:has-text('burners are in use')")
            check("sixth Must opens the capacity sheet", page.locator("dialog:has-text('All 5 burners are in use') .rv-item").count() == 5)
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "07-capacity.png"))
            page.click("dialog:has-text('burners are in use') .pick >> nth=0")
            closed()
            check("after freeing a burner the add goes through and both sheets close", page.inner_text(".toast span").startswith("Added a Must, due Tomorrow 9:00 am: One too many"), page.inner_text(".toast"))
            check("still exactly five on the burners", page.locator(".must").count() == 5)

            # ---------- 6. recurring done ----------
            page.click(".cooktop .fold")
            page.click(".later:has-text('reimbursement')")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            toast = page.inner_text(".toast")
            check("done on a recurring Must sets up the next", "Next one is due Wed Mar 31, 2027 5:00 pm" in toast, toast)
            page.wait_for_function("document.getElementById('pilot-text').textContent.startsWith('Synced')")
            sf = [t for t in gh.tasks() if t["title"].startswith("File the quarterly reimbursement")]
            check("remote has the done one and the next one", sorted(t["status"] for t in sf) == ["done", "open"] and any(t["due"] == "2027-03-31T22:00:00.000Z" for t in sf), json.dumps([(t["status"], t["due"]) for t in sf]))

            # ---------- 7. changes from Claude's side arrive, and a write conflict is survived ----------
            data = json.loads(gh.files["tasks.json"])
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S.999Z", time.gmtime(time.time() + 5))
            data["tasks"].append({"id": "tclaude01", "title": "Added by Claude from chat", "level": "queue", "status": "open", "rank": 99999, "queuedAt": stamp, "createdAt": stamp, "updatedAt": stamp, "src": "claude"})
            gh.files["tasks.json"] = json.dumps(data)
            page.click("#pilot")
            page.wait_for_function("document.body.innerText.includes('Added by Claude from chat')")
            check("a remote add shows up after sync", True)

            def sneak(text):
                d = json.loads(text)
                d["tasks"].append({"id": "tclaude02", "title": "Landed mid-sync", "level": "queue", "status": "open", "rank": 199999, "createdAt": stamp, "updatedAt": stamp, "src": "claude"})
                return json.dumps(d)

            gh.conflict_once = sneak
            puts_before = gh.puts
            page.click(".sec .check >> nth=0")  # done on a This week item: a local change to push
            page.wait_for_function("document.body.innerText.includes('Landed mid-sync')", timeout=8000)
            page.wait_for_function("document.getElementById('pilot-text').textContent.startsWith('Synced')")
            titles = [t["title"] for t in gh.tasks()]
            done_week = [t for t in gh.tasks() if t["title"] == "Something vague"]
            check("conflict: both sides kept", "Landed mid-sync" in titles and done_week and done_week[0]["status"] == "done" and gh.puts == puts_before + 1, f"{gh.puts - puts_before} puts")

            real = [e for e in errors if not re.search(r"status of (401|409)", e)]  # those two answers are staged by this test
            check("no console errors in the main flow", not real, " | ".join(real[:5]))
            ctx.close()

            # ---------- 8. a busy list, for looks and for the review flow ----------
            for scheme in ("light", "dark"):
                ctx = browser.new_context(**phone, color_scheme=scheme)
                page = ctx.new_page()
                errors2 = []
                page.on("pageerror", lambda e: errors2.append(str(e)))
                page.goto(BASE)
                ids = page.evaluate(RICH_STATE_JS)
                page.reload()
                page.wait_for_selector(".cooktop")
                page.evaluate("document.fonts.ready")
                page.wait_for_timeout(300)
                page.screenshot(path=str(SHOTS / f"10-busy-{scheme}.png"), full_page=True)
                if scheme == "light":
                    txt = page.inner_text(".cooktop")
                    check("busy: overdue, today and lit burners", page.locator(".hob .burner.over").count() == 1 and page.locator(".hob .burner.today").count() == 1 and page.locator(".hob .burner.lit").count() == 2)
                    check("busy: ping count shows", "Pinged 3 times" in txt)
                    strip = page.inner_text(".attn")
                    check("busy: attention strip counts decisions", "things need a decision" in strip, strip)
                    page.click(".attn")
                    page.wait_for_selector("dialog.sheet[open]")
                    page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "11-decide.png"))
                    body = page.inner_text("dialog")
                    check("review lists rolled items and check backs", "Rolled over twice" in body and "Time to check back" in body, body[:200])
                    page.click("dialog .rv-item:has-text('Review the plans') .pick:has-text('Back to the queue')")
                    check("deciding in place updates the sheet", "Review the plans" not in page.inner_text("dialog"))
                    page.click("dialog .btn:has-text('Close')")
                    page.wait_for_selector("dialog", state="detached")
                    page.click(".must.over .open")
                    page.wait_for_selector("dialog.sheet[open]")
                    page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "12-overdue-sheet.png"))
                    page.keyboard.press("Escape")
                    page.click(".sec:has-text('Queue') .row:has(.aside.warm) .open >> nth=0")
                    page.wait_for_selector("dialog.sheet[open]")
                    page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "13-queue-sheet.png"))
                    check("stale queue item offers Keep", page.locator("dialog .btn:has-text('Keep')").count() == 1)
                    page.keyboard.press("Escape")
                    check("no page errors on the busy list", not errors2, " | ".join(errors2[:3]))
                ctx.close()

            # ---------- 8b. the real Content Security Policy, nothing bypassed ----------
            ctx = browser.new_context(**{**phone, "bypass_csp": False})
            page = ctx.new_page()
            csp = []
            page.on("console", lambda m: csp.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: csp.append(str(e)))
            page.goto(BASE)
            page.evaluate(RICH_STATE_JS)
            page.reload()
            page.wait_for_selector(".cooktop")
            for opener in ("#capture", "#open-settings", ".attn", ".must .open", ".sec .row .open", ".sec.wait .row .open", ".cooktop .fold"):
                page.locator(opener).first.click()
                page.wait_for_timeout(120)
                if page.locator("dialog[open]").count():
                    page.keyboard.press("Escape")
                    page.wait_for_selector("dialog", state="detached")
            page.locator(".must .tick").first.click()
            page.wait_for_selector(".toast")
            page.click("#capture")
            page.fill(".bigin", "Added under the real policy")
            page.click("dialog .levels .btn.iron")
            page.click("dialog .btn:has-text('Back'):visible")
            page.click("dialog .levels .btn:has-text('This week')")
            page.wait_for_selector("dialog", state="detached")
            page.click(".sec .row:has-text('Added under the real policy') .open")
            page.click("dialog .link:has-text('Edit')")
            page.wait_for_selector("dialog .sh-title:has-text('Edit')")
            page.keyboard.press("Escape")
            page.wait_for_selector("dialog", state="detached")
            check("strict CSP: every sheet and the toast work with no violations", not csp, " | ".join(csp[:4]))
            ctx.close()

            # ---------- 9. desktop width ----------
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, timezone_id="America/Chicago", service_workers="block", bypass_csp=True)
            page = ctx.new_page()
            page.goto(BASE)
            page.evaluate(RICH_STATE_JS)
            page.reload()
            page.wait_for_selector(".cooktop")
            page.wait_for_timeout(300)
            page.click(".must .open >> nth=1")
            page.wait_for_selector("dialog.sheet[open]")
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "20-desktop.png"))
            ctx.close()

            # ---------- 9b. repeats from the start, shortcut times, and fixing a time from Edit ----------
            ctx = browser.new_context(**phone)
            page = ctx.new_page()
            errors3 = []
            page.on("console", lambda m: errors3.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors3.append(str(e)))
            page.goto(BASE)
            page.evaluate(RICH_STATE_JS)
            page.reload()
            page.wait_for_selector(".cooktop")
            DT = "dialog input[type=datetime-local]"

            def task(title):  # the open item whose name starts with these words, as stored
                return page.evaluate("(t) => JSON.parse(localStorage.getItem('fb.state')).tasks.find((x) => x.title.startsWith(t) && x.status === 'open')", title)

            def when(days, hour, minute=0):  # a value for a date and time box
                return page.evaluate("async ([d, h, m]) => { const fb = await import('./core.js'); const x = fb.addDays(new Date(), d); x.setHours(h, m, 0, 0); return fb.toLocalInput(x); }", [days, hour, minute])

            def day_of(iso):  # the day of the month a due time falls on, in the list's home zone
                return page.evaluate("(d) => import('./core.js').then((fb) => fb.zoneDay(d, 'America/Chicago'))", iso)

            def edit(selector):
                page.click(selector)
                page.click("dialog .link:has-text('Edit')")
                page.wait_for_selector("dialog .sh-title:has-text('Edit')")

            def save():
                page.click("dialog .btn.primary")
                page.wait_for_selector("dialog", state="detached")

            hint = lambda: page.inner_text("dialog .field:has(input[type=datetime-local]) .hint")
            under = lambda: page.inner_text("dialog .under").replace("\n", " ")
            note = lambda: page.inner_text(".toast span")

            # The list stays where it was scrolled to when the add sheet opens.
            page.evaluate("window.scrollTo(0, 500)")
            open_add()
            page.wait_for_timeout(300)  # let the sheet finish sliding in
            spot = page.evaluate("[Math.round(scrollY), Math.round(document.querySelector('dialog').getBoundingClientRect().y)]")
            check("opening Add leaves the list where it was", spot == [500, 0], str(spot))
            page.keyboard.press("Escape")
            closed()
            page.evaluate("window.scrollTo(0, 0)")

            # An empty burner opens straight on the Must step. Repeats can be set before it is added.
            page.click(".hob button[aria-label='Add a Must']")
            page.wait_for_selector("dialog.sheet.top[open]")
            check("an empty burner opens the Must step, ready to type", page.is_visible("dialog .step .picks") and page.evaluate("document.activeElement.classList.contains('bigin')"))
            page.fill(".bigin", "Weekly report")
            page.select_option("dialog .pillsel select", label="Weekly")
            page.fill(DT, when(30, 15))
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "02b-add-must-repeat.png"))
            page.click("dialog .btn:has-text('Add Must')")
            closed()
            t = task("Weekly report")
            check("a Must can repeat from the moment it is added", bool(t) and t["level"] == "must" and t["repeat"] == {"n": 1, "unit": "week"}, json.dumps(t and t.get("repeat")))
            check("a time set in the box is the time it gets", note().startswith("Added a Must, due ") and note().endswith("3:00 pm: Weekly report"), note())

            open_add("Monthly billing")
            page.click("dialog .levels .btn.iron")
            page.select_option("dialog .pillsel select", label="Monthly")
            first = when(40, 17)
            page.fill(DT, first)
            page.click("dialog .btn:has-text('Add Must')")
            closed()
            t = task("Monthly billing")
            check("a monthly repeat follows the day of the month it was given", t["repeat"] == {"n": 1, "unit": "month", "day": day_of(t["due"])}, json.dumps(t["repeat"]))

            # Fixing the time of a Must that was only just added is free, and its repeat follows the fix.
            page.click(".cooktop .fold")
            edit(".later:has-text('Monthly billing')")
            check("Edit shows the time, free to fix right after adding", page.input_value(DT) == first and hint() == "Just added, so fixing the time is free.", hint())
            check("a repeat shows when the next one would be due", under().startswith("After this one: ") and page.locator("dialog .under button").count() == 0, under())
            page.fill(DT, when(43, 16, 30))
            check("a fix right after adding does not count as a move", hint() == "This change does not count as a move." and page.locator("dialog .under button").count() == 0, hint() + " | " + under())
            save()
            t2 = task("Monthly billing")
            check("the fixed time is saved, no move counted, repeat on the new day", t2["due"] != t["due"] and t2["moves"] == 0 and t2["repeat"]["day"] == day_of(t2["due"]) != t["repeat"]["day"], json.dumps([t2["due"], t2["moves"], t2["repeat"]]))
            check("the note says the time was set", note().startswith("Time set to ") and note().endswith("4:30 pm"), note())

            # A repeat that was pushed back keeps its own day through an unrelated edit.
            page.click(".later:has-text('Monthly progress report')")
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog .sh-title:has-text('Move it to when')")
            page.fill(DT, when(44, 17))
            page.click("dialog .btn.primary")
            closed()
            before = task("Monthly progress report")
            check("a move pushes this one back and leaves the repeat's day alone", before["moves"] == 1 and before["repeat"]["day"] != day_of(before["due"]), json.dumps([before["due"], before["repeat"]]))
            edit(".later:has-text('Monthly progress report')")
            nth = page.evaluate("(n) => import('./core.js').then((fb) => fb.ordinal(n))", day_of(before["due"]))
            check("Edit offers to repeat on the new day instead", page.inner_text("dialog .under button") == f"Repeat on the {nth} instead", under())
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "14-edit-repeat.png"))
            page.locator("dialog textarea").last.fill("Only the notes changed")
            save()
            after = task("Monthly progress report")
            check("editing the notes leaves the repeat and the time alone", after["notes"] == "Only the notes changed" and after["repeat"] == before["repeat"] and after["due"] == before["due"] and after["moves"] == 1, json.dumps(after["repeat"]))
            edit(".later:has-text('Monthly progress report')")
            page.click("dialog .under button")
            check("the link shows the new next date and goes away", under().startswith("After this one: ") and page.locator("dialog .under button").count() == 0, under())
            save()
            again = task("Monthly progress report")
            check("the repeat now follows the day it is due, with no move counted", again["repeat"]["day"] == day_of(again["due"]) and again["due"] == after["due"] and again["moves"] == 1, json.dumps(again["repeat"]))

            # From Edit: earlier is free, later counts, and Undo takes back the whole save.
            was = task("Send quantities")
            edit(".must:has-text('Send quantities') .open")
            check("the hint under the time states the rule", hint() == "A later time counts as a move. An earlier one does not.", hint())
            page.locator("dialog .field input[type=text]").first.fill("Send quantities to the contractor first")
            page.fill(DT, when(4, 14))
            check("an earlier time is free", hint() == "This change does not count as a move.", hint())
            save()
            now_ = task("Send quantities")
            check("an earlier time and a new name save together, no move", now_["title"] == "Send quantities to the contractor first" and now_["moves"] == 0 and now_["due"] < was["due"] and note().startswith("Time set to "), json.dumps([now_["title"], now_["due"], note()]))
            page.click(".toast button:has-text('Undo')")
            back = task("Send quantities")
            check("Undo takes back the whole save", back["title"] == was["title"] and back["due"] == was["due"] and back["moves"] == 0, json.dumps([back["title"], back["due"]]))
            edit(".must:has-text('Send quantities') .open")
            page.fill(DT, when(5, 15))
            check("a later time says which move it will be", hint() == "This will be move 1.", hint())
            save()
            check("a later time from Edit counts as a move", task("Send quantities")["moves"] == 1 and "Moved once" in page.inner_text(".must:has-text('Send quantities')") and note().startswith("Moved to "), note())

            # The third move needs a reason, in Edit just as in Move.
            edit(".must:has-text('Call the county') .open")
            check("no reason box until it is needed", not page.is_visible("dialog textarea[placeholder='What is in the way']"))
            page.fill(DT, when(1, 11))
            check("the third move asks what is in the way", hint() == "This will be move 3. Say what is in the way." and page.is_visible("dialog textarea[placeholder='What is in the way']"), hint())
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "15-edit-third-move.png"))
            page.click("dialog .btn.primary")
            check("no reason, no move", "Say what is in the way first" in page.inner_text("dialog .msg") and task("Call the county")["moves"] == 2)
            page.fill("dialog textarea[placeholder='What is in the way']", "Waiting on the field crew")
            save()
            c3 = task("Call the county")
            check("with a reason it moves", c3["moves"] == 3 and c3["blocker"] == "Waiting on the field crew", json.dumps([c3["moves"], c3["blocker"]]))

            # A time already past is refused, and nothing typed alongside it is saved.
            edit(".must:has-text('Bid opening') .open")
            page.locator("dialog .field input[type=text]").first.fill("Bid opening, renamed")
            page.fill(DT, when(-1, 10))
            page.click("dialog .btn.primary")
            check("a time already past is refused and nothing is saved", "already passed" in page.inner_text("dialog .msg") and task("Bid opening")["title"] == "Bid opening at the airport")
            page.keyboard.press("Escape")
            closed()
            check("the refused edit left the card as it was", "Bid opening at the airport" in page.inner_text(".must:has-text('Bid opening')"))
            edit(".sec .row:has-text('Draft the scope') .open")
            check("only a Must has a time to edit", page.locator(DT).count() == 0 and page.locator("dialog .under").count() == 0)
            page.keyboard.press("Escape")
            closed()

            # Shortcut times finish the sheet wherever a due time is being set.
            page.click(".must:has-text('Bid opening') .open")
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog .sh-title:has-text('Move it to when')")
            page.click("dialog .pick:has-text('Tomorrow 10 am')")
            closed()
            check("a shortcut time in Move moves it right away", note() == "Moved to Tomorrow 10:00 am" and task("Bid opening")["moves"] == 0, note())
            page.click(".must:has-text('Call the county') .open")
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog textarea")
            page.click("dialog .pick:has-text('Tomorrow 9 am')")
            check("when a reason is needed, a shortcut time only fills the box", page.locator("dialog[open]").count() == 1 and page.input_value(DT).endswith("T09:00") and page.evaluate("document.activeElement.tagName") == "TEXTAREA")
            page.keyboard.press("Escape")
            closed()
            page.click(".sec .row:has-text('Order stakes') .open")
            page.click("dialog .btn:has-text('Make it a Must')")
            page.wait_for_selector("dialog .sh-title:has-text('When is it due')")
            page.click("dialog .pick:has-text('Tomorrow 9 am')")
            closed()
            check("a shortcut time makes it a Must right away", note() == "Must, due Tomorrow 9:00 am" and page.locator(".must:has-text('Order stakes')").count() == 1 and page.inner_text(".tally").replace("\n", "") == "5 of 5", note())

            # A repeat set some other way, one that none of the choices describes, survives an edit.
            kept_day = task("Monthly billing")["repeat"]["day"]
            page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('fb.state')); const t = s.tasks.find((x) => x.title === 'Monthly billing' && x.status === 'open'); t.repeat = { n: 2, unit: 'month', day: t.repeat.day }; t.updatedAt = new Date().toISOString(); localStorage.setItem('fb.state', JSON.stringify(s)); }""")
            page.reload()
            page.wait_for_selector(".cooktop")
            edit(".later:has-text('Monthly billing')")
            check("a repeat no choice describes is offered as it is", page.evaluate("(() => { const s = document.querySelector('dialog .field select'); return s.options[s.selectedIndex].textContent; })()") == "Every 2 months")
            page.locator("dialog textarea").last.fill("Notes only")
            save()
            odd = task("Monthly billing")
            check("and it survives the edit untouched", odd["repeat"] == {"n": 2, "unit": "month", "day": kept_day} and odd["notes"] == "Notes only", json.dumps(odd["repeat"]))
            check("no console errors in the add and edit checks", not errors3, " | ".join(errors3[:4]))
            ctx.close()

            # ---------- 10. offline: opens from the saved copy ----------
            ctx = browser.new_context(**{**phone, "service_workers": "allow"})
            page = ctx.new_page()
            page.goto(BASE)
            page.wait_for_selector(".cooktop")
            page.evaluate("navigator.serviceWorker.ready.then(() => true)")
            page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=10000)
            page.click("#capture")
            page.fill(".bigin", "Written with no signal")
            ctx.set_offline(True)
            page.click("dialog .levels .btn:has-text('Queue')")
            page.wait_for_selector("dialog", state="detached")
            page.reload()
            page.wait_for_selector(".cooktop", timeout=10000)
            check("offline: the app still opens and keeps what was typed", "Written with no signal" in page.inner_text("#app"))
            check("offline: fonts come from the saved copy", page.evaluate("document.fonts.ready.then(() => document.fonts.check('600 20px Barlow'))"))
            ctx.close()
            browser.close()
    finally:
        server.terminate()

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    if failed:
        print("FAILED: " + "; ".join(failed))
        sys.exit(1)


run()
