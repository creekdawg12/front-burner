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
  const hyd = must('Submit White Road hydraulic report', new Date(now.getTime() - 2.2 * 3600000), { project: 'LSBP-46(23)' });
  const call = must('Call Marion County about the ROW plats', new Date(now.getTime() + 95 * 60000), { project: '1600L400' });
  fb.moveMust(s, call.id, new Date(now.getTime() + 96 * 60000), {}, ago(2));
  fb.moveMust(s, call.id, new Date(now.getTime() + 97 * 60000), {}, ago(1));
  must('Bid opening, Columbia airport taxiway', at(2, 10));
  must('Send PPMA restripe quantities to the contractor', at(4, 15), { project: '1471C447' });
  must('File FRA SF-270 reimbursement request', at(32, 17), { project: '2362C027', repeat: { n: 3, unit: 'month' } });
  must('LADOTD Monthly Progress Report', at(42, 17), { project: '2362C027', repeat: { n: 1, unit: 'month' } });
  fb.addTask(s, { title: 'Review OR plans', level: 'week', project: '1600L400' }, ago(16));
  fb.addTask(s, { title: 'Order survey stakes', level: 'week' }, ago(9));
  fb.addTask(s, { title: 'Draft the Magee runway extension scope', level: 'week' }, ago(1));
  fb.addTask(s, { title: 'Permit status', level: 'waiting', who: 'MDOT', checkBack: fb.ymd(fb.addDays(now, -1)) }, ago(6));
  fb.addTask(s, { title: 'Signed easement, parcel 12', level: 'waiting', who: 'County attorney', checkBack: fb.ymd(fb.addDays(now, 4)) }, ago(2));
  const q = ['Clean up the CAD templates', 'Read the new MDEQ stormwater guidance', 'Price a plotter service contract', 'Sort the pond survey photos', 'Renew the Civil 3D seat', 'Update the State Aid dashboard notes', 'Look at shop building quotes'];
  q.forEach((title, i) => fb.addTask(s, { title }, ago(i < 2 ? 41 - i : 12 - i)));
  const d1 = fb.addTask(s, { title: 'Email the hydraulic report draft to the county' }, ago(5)).task;
  fb.completeTask(s, d1.id, ago(1, 15));
  const d2 = fb.addTask(s, { title: 'Stake the driveway culvert' }, ago(5)).task;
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

            # ---------- 2. capture ----------
            page.click("#capture")
            page.wait_for_selector("dialog.sheet.top[open]")
            check("add sheet focuses the text box", page.evaluate("document.activeElement && document.activeElement.classList.contains('bigin')"))
            page.fill(".bigin", "Clean up the CAD templates")
            page.keyboard.press("Enter")
            check("plain add goes to the queue", "Added to the queue: Clean up the CAD templates" in page.inner_text("dialog .msg"))
            page.fill(".bigin", "Call Marion County about ROW tomorrow 2pm #1600L400 !")
            page.wait_for_timeout(100)
            check("typing ! switches to Must", page.is_checked("dialog input[value=must]"))
            check("the date is read back", page.inner_text("dialog .read").split("\n")[0].strip() in ("Reads as Tomorrow 2:00 pm", "Reads as Tomorrow 2:00 pmNot a date") or page.inner_text("dialog .read").replace("\n", " ").startswith("Reads as Tomorrow 2:00 pm Not a date"), repr(page.inner_text("dialog .read")))
            check("no stray text in the reading line", "null" not in page.inner_text("dialog .read"))
            due_val = page.input_value("dialog input[type=datetime-local]")
            check("the due box is filled from the text", due_val.endswith("T14:00"), due_val)
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "02-add-must.png"))
            page.keyboard.press("Enter")
            msg = page.inner_text("dialog .msg")
            check("Must added with clean title", "Added a Must, due Tomorrow 2:00 pm: Call Marion County about ROW" in msg, msg)
            # A Must without a time is refused.
            page.fill(".bigin", "Something vague")
            page.keyboard.press("Enter")
            check("Must without a time is refused", "needs a date and a time" in page.inner_text("dialog .msg"))
            page.check("dialog input[value=week]", force=True)
            page.keyboard.press("Enter")
            check("same text goes to This week", "Added to This week: Something vague" in page.inner_text("dialog .msg"))
            page.check("dialog input[value=waiting]", force=True)
            page.fill(".bigin", "Permit status")
            page.fill("dialog input[placeholder='Name or agency']", "MDOT")
            page.keyboard.press("Enter")
            check("waiting item added", "Added to Waiting on: Permit status" in page.inner_text("dialog .msg"))
            # "Not a date" keeps the words in the title.
            page.check("dialog input[value=must]", force=True)
            page.fill(".bigin", "Prep for Monday")
            page.wait_for_timeout(50)
            page.click("dialog .read button:has-text('Not a date')")
            page.fill("dialog input[type=datetime-local]", page.evaluate("(async () => { const fb = await import('./core.js'); return fb.toLocalInput(fb.addDays(new Date(), 2)); })()"))
            page.click("dialog .btn.primary")
            check("'Not a date' keeps the words", "Prep for Monday" in page.inner_text("dialog .msg"), page.inner_text("dialog .msg"))
            page.click("dialog .btn:has-text('Close')")
            page.wait_for_selector("dialog", state="detached")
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
            check("remote now has seeds plus local items", len(remote) == 8, str(len(remote)))
            check("local pulled the three seeded deadlines", "Coming up, 3" in page.inner_text(".cooktop"))
            check("setup card is gone", page.locator(".setup").count() == 0)
            check("one tidy commit", gh.puts == 1 and gh.log[0] == "Front Burner app: sync from iPhone", str(gh.log))
            first_line = gh.files["tasks.json"].split("\n")[0:4]
            check("file keeps one task per line", gh.files["tasks.json"].count('\n{"id"') == 8, str(first_line))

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
            page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('fb.state')); for (const t of s.tasks) if (t.title.startsWith('Call Marion')) t.createdAt = new Date(Date.now() - 3600000).toISOString(); localStorage.setItem('fb.state', JSON.stringify(s)); }""")
            page.reload()
            page.wait_for_selector(".cooktop")
            def local_in(days, hour=10):
                return page.evaluate("async ([d, h]) => { const fb = await import('./core.js'); const x = fb.addDays(new Date(), d); x.setHours(h, 0, 0, 0); return fb.toLocalInput(x); }", [days, hour])

            for n in (2, 3):
                page.click(".must:has-text('Call Marion') .open")
                page.click("dialog .btn:has-text('Move')")
                page.wait_for_selector("dialog input[type=datetime-local]")
                page.fill("dialog input[type=datetime-local]", local_in(n))
                page.click("dialog .btn.primary")
                page.wait_for_selector("dialog", state="detached")
            check("moves are counted on the card", "Moved twice" in page.inner_text(".must:has-text('Call Marion')"), page.inner_text(".must:has-text('Call Marion')"))
            page.click(".must:has-text('Call Marion') .open")
            page.click("dialog .btn:has-text('Move')")
            page.wait_for_selector("dialog textarea")
            check("third move asks what is in the way", "Moved twice already" in page.inner_text("dialog .nudge-note"))
            picks = [b.inner_text() for b in page.locator("dialog .picks .pick").all()]
            check("quick times are offered", "Tomorrow 9 am" in picks and "Friday 5 pm" in picks, str(picks))
            page.fill("dialog input[type=datetime-local]", local_in(5))
            page.click("dialog .btn.primary")
            check("no reason, no move", "Say what is in the way first" in page.inner_text("dialog .msg"))
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "06-move-blocker.png"))
            page.fill("dialog textarea", "Waiting on the survey crew")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            check("with a reason it moves", "Moved 3 times" in page.inner_text(".must:has-text('Call Marion')"))
            check("undo toast is offered", page.locator(".toast button:has-text('Undo')").count() == 1)
            box = page.evaluate("(() => { const r = document.getElementById('toasts').getBoundingClientRect(); return [Math.round(r.y), Math.round(r.height), innerHeight]; })()")
            check("toast is a small strip near the bottom", box[1] < 140 and box[0] > box[2] * 0.6, str(box))
            page.screenshot(path=str(SHOTS / "06b-toast.png"))
            page.click(".toast button:has-text('Undo')")
            check("undo restores the count", "Moved twice" in page.inner_text(".must:has-text('Call Marion')"))

            # Hand off, then take it back as done.
            page.click(".must:has-text('Call Marion') .open")
            page.click("dialog .btn:has-text('Hand off')")
            page.wait_for_selector("dialog input[placeholder='Name or agency']")
            page.click("dialog .btn.primary")
            check("hand off needs a name", "Say who has it" in page.inner_text("dialog .msg"))
            page.click("dialog .pick:has-text('MDOT')")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            check("handed off item is under Waiting on", "MDOT: Call Marion County about ROW" in page.inner_text(".sec.wait"))
            check("its burner is free again", page.locator(".hob .burner.off").count() == 4)

            # ---------- 5. cap of five ----------
            page.evaluate("""async () => { const fb = await import('./core.js'); const s = fb.normalize(JSON.parse(localStorage.getItem('fb.state'))); for (let i = 1; i <= 4; i++) { const d = fb.addDays(new Date(), i); d.setHours(10, 0, 0, 0); fb.addTask(s, { title: 'Must number ' + i, level: 'must', due: d }, new Date()); } localStorage.setItem('fb.state', JSON.stringify(s)); }""")
            page.reload()
            page.wait_for_selector(".cooktop")
            check("five burners in use", page.inner_text(".tally").replace("\n", "") == "5 of 5", page.inner_text(".tally"))
            page.click("#capture")
            page.fill(".bigin", "One too many tomorrow 9am !")
            page.keyboard.press("Enter")
            page.wait_for_selector("dialog:has-text('burners are in use')")
            check("sixth Must opens the capacity sheet", page.locator("dialog:has-text('All 5 burners are in use') .rv-item").count() == 5)
            page.wait_for_timeout(350); page.screenshot(path=str(SHOTS / "07-capacity.png"))
            page.click("dialog:has-text('burners are in use') .pick >> nth=0")
            page.wait_for_selector("dialog:has-text('burners are in use')", state="detached")
            check("after freeing a burner the add goes through", "Added a Must" in page.inner_text("dialog .msg"), page.inner_text("dialog .msg"))
            page.click("dialog .btn:has-text('Close')")
            page.wait_for_selector("dialog", state="detached")
            check("still exactly five on the burners", page.locator(".must").count() == 5)

            # ---------- 6. recurring done ----------
            page.click(".cooktop .fold")
            page.click(".later:has-text('SF-270')")
            page.click("dialog .btn.primary")
            page.wait_for_selector("dialog", state="detached")
            toast = page.inner_text(".toast")
            check("done on a recurring Must sets up the next", "Next one is due Wed Mar 31, 2027 5:00 pm" in toast, toast)
            page.wait_for_function("document.getElementById('pilot-text').textContent.startsWith('Synced')")
            sf = [t for t in gh.tasks() if t["title"].startswith("File FRA SF-270")]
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
                    page.click("dialog .rv-item:has-text('Review OR plans') .pick:has-text('Back to the queue')")
                    check("deciding in place updates the sheet", "Review OR plans" not in page.inner_text("dialog"))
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
            page.keyboard.press("Enter")
            page.click("dialog .btn:has-text('Close')")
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
