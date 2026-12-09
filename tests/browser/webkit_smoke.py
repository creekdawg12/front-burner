"""Smoke test of Front Burner in WebKit (the engine behind iPhone Safari), via WebKitGTK + WebDriver.
The app copy under test is patched only to point its GitHub calls at a local fake."""
import base64
import hashlib
import http.server
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.webkitgtk.options import Options
from selenium.webdriver.webkitgtk.service import Service

APP_DIR, SEED_PATH, SHOTS = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
WORK = Path("/tmp/fb-webkit")
APP_PORT, API_PORT = 8766, 9001
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""), flush=True)


FILES = {"tasks.json": SEED_PATH.read_text(encoding="utf-8"), "notices.json": "{}"}
PUTS = []
sha = lambda text: hashlib.sha1(text.encode()).hexdigest()


class Api(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, status, body=None):
        raw = json.dumps(body or {}).encode()
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, PUT, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self.send(204)

    def route(self):
        if self.headers.get("Authorization") != "Bearer good-token":
            return self.send(401, {"message": "Bad credentials"})
        m = re.match(r"/repos/creekdawg12/front-burner-data/contents/([^?]+)", self.path)
        if m and self.command == "GET":
            path = m.group(1)
            if path not in FILES:
                return self.send(404, {"message": "Not Found"})
            return self.send(200, {"content": base64.encodebytes(FILES[path].encode()).decode(), "sha": sha(FILES[path])})
        if m and self.command == "PUT":
            path = m.group(1)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if path in FILES and body.get("sha") != sha(FILES[path]):
                return self.send(409, {"message": "sha does not match"})
            FILES[path] = base64.b64decode(body["content"]).decode()
            PUTS.append(body["message"])
            return self.send(200, {"content": {"sha": sha(FILES[path])}})
        if self.path == "/repos/creekdawg12/front-burner-data":
            return self.send(200, {"full_name": "creekdawg12/front-burner-data"})
        return self.send(404, {"message": "Not Found"})

    do_GET = route
    do_PUT = route


class Static(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(WORK), **k)

    def log_message(self, *a):
        pass


def serve(handler, port):
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def prepare():
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(APP_DIR, WORK, ignore=shutil.ignore_patterns(".git", "tests"))
    app = (WORK / "app.js").read_text()
    assert "const API = 'https://api.github.com';" in app
    (WORK / "app.js").write_text(app.replace("const API = 'https://api.github.com';", f"const API = 'http://127.0.0.1:{API_PORT}';"))
    html = (WORK / "index.html").read_text()
    assert "connect-src 'self' https://api.github.com" in html
    html = html.replace("connect-src 'self' https://api.github.com", f"connect-src 'self' http://127.0.0.1:{API_PORT}")
    html = html.replace('<script type="module" src="app.js"></script>', '<script src="trap.js"></script>\n<script type="module" src="app.js"></script>')
    (WORK / "index.html").write_text(html)
    (WORK / "trap.js").write_text(
        "window.__errs = [];\n"
        "addEventListener('error', (e) => __errs.push('error: ' + (e.message || e)));\n"
        "addEventListener('unhandledrejection', (e) => __errs.push('rejection: ' + ((e.reason && e.reason.message) || e.reason)));\n"
        "document.addEventListener('securitypolicyviolation', (e) => __errs.push('csp: ' + e.violatedDirective + ' ' + e.blockedURI));\n"
    )
    (WORK / "sw.js").write_text("// no offline worker in this test copy\n")


def main():
    prepare()
    serve(Api, API_PORT)
    serve(Static, APP_PORT)
    options = Options()
    options.binary_location = "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser"
    options.add_argument("--automation")
    driver = webdriver.WebKitGTK(options=options, service=Service("/usr/bin/WebKitWebDriver"))
    wait = WebDriverWait(driver, 12)
    js = driver.execute_script
    q = lambda css: driver.find_elements(By.CSS_SELECTOR, css)
    one = lambda css: driver.find_element(By.CSS_SELECTOR, css)
    text = lambda css: js("const e = document.querySelector(arguments[0]); return e ? e.innerText : null;", css)
    gone = lambda css: wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, css))
    try:
        driver.set_window_size(390, 844)
        print("engine:", js("return navigator.userAgent"))
        driver.get(f"http://127.0.0.1:{APP_PORT}/")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".cooktop"))
        check("WebKit: the app starts", len(q(".hob .burner.off")) == 5 and text("#pilot-text") == "This device only", str(js("return window.__errs")))
        check("WebKit: fonts load", js("return document.fonts.check('600 20px Barlow') && document.fonts.check('600 20px \"Barlow Condensed\"')"))
        check("WebKit: home zone math works", js("return import('./core.js').then(fb => fb.nextDue('2026-12-31T23:00:00.000Z', {n:3, unit:'month', day:31}, 'America/Chicago'))") == "2027-03-31T22:00:00.000Z")

        def open_add(words):
            one("#capture").click()
            wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog.sheet.top[open]"))
            one(".bigin").send_keys(words)
            time.sleep(0.2)

        tap = lambda css, label: js("[...document.querySelectorAll(arguments[0])].find(b => b.firstChild.textContent === arguments[1]).click()", css, label)
        note = lambda: text(".toast span") or ""

        one("#capture").click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog.sheet.top[open]"))
        check("WebKit: add sheet opens with the text box focused", js("return document.activeElement.classList.contains('bigin')"))
        shape = js("const d = document.querySelector('dialog'); return [getComputedStyle(d).position, Math.round(document.querySelector('.sheet-body').getBoundingClientRect().width), innerWidth];")
        check("WebKit: the add sheet is pinned to the screen and spans it", shape[0] == "fixed" and shape[1] == shape[2], str(shape))
        box = one(".bigin")
        box.send_keys("Clean up the drawing templates" + Keys.ENTER)
        check("WebKit: Return does not add by itself", len(q("dialog[open]")) == 1 and len(q(".sec .row")) == 0 and "Choose where it goes" in (text("dialog .pick-foot .msg") or ""), text("dialog .pick-foot .msg"))
        time.sleep(0.3)
        driver.save_screenshot(str(SHOTS / "30a-webkit-levels.png"))
        tap("dialog .levels .btn", "Queue")
        gone("dialog")
        check("WebKit: Queue adds it and closes the sheet", note() == "Added to the queue: Clean up the drawing templates", note())
        open_add("Call the county about the plats tomorrow 2pm #24-117 !")
        check("WebKit: ! opens the Must step, date read back and due filled", "Tomorrow 2:00 pm" in (text("dialog .read") or "") and one("dialog input[type=datetime-local]").get_attribute("value").endswith("T14:00") and js("return document.querySelector('dialog .levels').hidden"), text("dialog .read"))
        driver.save_screenshot(str(SHOTS / "30-webkit-add.png"))
        one(".bigin").send_keys(Keys.ENTER)
        gone("dialog")
        check("WebKit: Must add", note() == "Added a Must, due Tomorrow 2:00 pm: Call the county about the plats", note())
        open_add("Order stakes")
        tap("dialog .levels .btn", "This week")
        gone("dialog")
        check("WebKit: This week add", note() == "Added to This week: Order stakes", note())
        check("WebKit: main list shows all three", len(q(".must")) == 1 and len(q(".sec .row")) == 2)

        # Must sheet, then Move without a time, then Drop a level with an undo toast above everything.
        one(".must .open").click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog.sheet[open] .grid2"))
        labels = js("return [...document.querySelectorAll('dialog .grid2 .btn')].map(b => b.firstChild.textContent)")
        check("WebKit: four endings", labels == ["Done", "Move", "Hand off", "Drop a level"], str(labels))
        time.sleep(0.4)
        driver.save_screenshot(str(SHOTS / "31-webkit-sheet.png"))
        js("[...document.querySelectorAll('dialog .grid2 .btn')][3].click()")
        gone("dialog")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".toast"))
        check("WebKit: drop a level moves it to This week", len(q(".must")) == 0 and len(q(".sec .row")) == 3)
        check("WebKit: toast sits in the top layer", js("return document.getElementById('toasts').matches(':popover-open')"))
        box = js("const r = document.getElementById('toasts').getBoundingClientRect(); return [Math.round(r.y), Math.round(r.height), innerHeight];")
        check("WebKit: toast is a small strip near the bottom", box[1] < 140 and box[0] > box[2] * 0.6, str(box))
        driver.save_screenshot(str(SHOTS / "31b-webkit-toast.png"))
        js("document.querySelector('.toast button').click()")
        check("WebKit: undo brings the Must back", len(q(".must")) == 1)

        # Connect and sync against the fake GitHub.
        one("#open-settings").click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog input[type=password]"))
        check("WebKit: settings does not grab the keyboard", js("return document.activeElement.classList.contains('sheet-body')"))
        one("dialog input[type=password]").send_keys("good-token")
        js("document.querySelector('dialog .btn.primary').click()")
        wait.until(lambda d: (text("dialog .msg") or "").startswith("Connected"))
        js("[...document.querySelectorAll('dialog .btn')].find(b => b.textContent === 'Close').click()")
        gone("dialog")
        check("WebKit: synced", (text("#pilot-text") or "").startswith("Synced"), text("#pilot-text"))
        remote = json.loads(FILES["tasks.json"])["tasks"]
        check("WebKit: remote has seeds plus the three local items", len(remote) == 6 and len(PUTS) == 1, f"{len(remote)} tasks, {PUTS}")
        check("WebKit: seeded deadlines arrived", "Coming up, 3" in text(".cooktop"))
        one(".cooktop .fold").click()
        js("[...document.querySelectorAll('.later')].find(b => b.textContent.includes('Monthly progress report')).click()")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog.sheet[open] .grid2"))
        sheet = text("dialog")
        check("WebKit: seeded Must shows its date and repeat", "Sun Jan 10, 2027 5:00 pm" in sheet and "Monthly" in sheet, sheet[:160])
        js("document.querySelector('dialog .btn.primary').click()")
        gone("dialog")
        wait.until(lambda d: any(t["title"].startswith("Monthly progress report") and t["status"] == "done" for t in json.loads(FILES["tasks.json"])["tasks"]))
        nxt = [t["due"] for t in json.loads(FILES["tasks.json"])["tasks"] if t["title"].startswith("Monthly progress report") and t["status"] == "open"]
        check("WebKit: recurring done pushes the next one", nxt == ["2027-02-10T23:00:00.000Z"], str(nxt))
        # A Must by the level button and a shortcut time, then fixing its time from Edit.
        open_add("Stake the driveway")
        tap("dialog .levels .btn", "Must")
        check("WebKit: the Must step shows its shortcut times and puts the keyboard away", len(q("dialog .step .pick")) >= 3 and js("return !document.activeElement.classList.contains('bigin') && document.querySelector('dialog .levels').hidden"))
        js("document.querySelector('dialog .pillsel select').value = 'month'; document.querySelector('dialog .pillsel select').dispatchEvent(new Event('change'))")
        time.sleep(0.3)
        driver.save_screenshot(str(SHOTS / "33-webkit-must-step.png"))
        tap("dialog .step .pick", "Tomorrow 9 am")
        gone("dialog")
        check("WebKit: a shortcut time adds the Must and closes", note() == "Added a Must, due Tomorrow 9:00 am: Stake the driveway", note())
        stored = lambda: js("return JSON.parse(localStorage.getItem('fb.state')).tasks.find(t => t.title === 'Stake the driveway' && t.status === 'open')")
        first = stored()
        check("WebKit: the repeat chosen on the add sheet is saved", first["repeat"] == {"n": 1, "unit": "month", "day": js("return import('./core.js').then(fb => fb.zoneDay(arguments[0], 'America/Chicago'))", first["due"])}, json.dumps(first["repeat"]))
        js("[...document.querySelectorAll('.must .open')].find(b => b.textContent.includes('Stake the driveway')).click()")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog.sheet[open] .grid2"))
        js("[...document.querySelectorAll('dialog .link')].find(b => b.textContent === 'Edit').click()")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "dialog input[type=datetime-local]"))
        hint = lambda: js("return document.querySelector('dialog input[type=datetime-local]').closest('.field').querySelector('.hint').textContent")
        check("WebKit: Edit shows the time and says a fresh fix is free", hint() == "Just added, so fixing the time is free." and (text("dialog .under") or "").startswith("After this one: "), hint())
        js("""const i = document.querySelector('dialog input[type=datetime-local]');
              return import('./core.js').then(fb => { const d = fb.addDays(fb.fromLocalInput(i.value), 2); d.setHours(7, 30, 0, 0); i.value = fb.toLocalInput(d); i.dispatchEvent(new Event('input', { bubbles: true })); });""")
        time.sleep(0.2)
        check("WebKit: the hint follows the new time", hint() == "This change does not count as a move.", hint())
        time.sleep(0.3)
        driver.save_screenshot(str(SHOTS / "34-webkit-edit.png"))
        js("document.querySelector('dialog .btn.primary').click()")
        gone("dialog")
        fixed = stored()
        check("WebKit: the time changed from Edit, no move counted, repeat follows", fixed["due"] != first["due"] and fixed["moves"] == 0 and fixed["repeat"]["day"] != first["repeat"]["day"] and note().startswith("Time set to ") and note().endswith("7:30 am"), json.dumps([fixed["due"], fixed["repeat"], note()]))
        js("document.querySelector('.toast button').click()")
        check("WebKit: Undo puts the time back", stored()["due"] == first["due"] and stored()["repeat"] == first["repeat"])

        time.sleep(0.3)
        driver.save_screenshot(str(SHOTS / "32-webkit-main.png"))
        errs = js("return window.__errs")
        check("WebKit: no script errors or CSP violations", not errs, " | ".join(errs[:4]))
    finally:
        driver.quit()

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} WebKit checks passed")
    sys.exit(1 if failed else 0)


main()
