"""Tests for tools/fb.py, the helper Claude's scheduled reminders use. Run with:

    python3 -m unittest discover -s tests -p "test_*.py"
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FB = ROOT / "tools" / "fb.py"


class List:
    """A throwaway list folder and a clock."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fb-test-"))
        (self.dir / "tasks.json").write_text('{"schema": 1, "settings": {}, "tasks": []}\n', encoding="utf-8")
        (self.dir / "notices.json").write_text("{}\n", encoding="utf-8")

    def run(self, now, *args, code=0):
        env = {**os.environ, "FB_NOW": now}
        r = subprocess.run([sys.executable, str(FB), "--dir", str(self.dir), *args], capture_output=True, text=True, env=env)
        assert r.returncode == code, f"{args}: exit {r.returncode}\n{r.stdout}{r.stderr}"
        return r.stdout.strip()

    def tasks(self):
        return json.loads((self.dir / "tasks.json").read_text(encoding="utf-8"))["tasks"]

    def notices(self):
        return json.loads((self.dir / "notices.json").read_text(encoding="utf-8"))

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


FRI_9AM = "2026-12-04T15:00:00Z"  # Fri Dec 4 2026, 9:00 am Central
MON = "2026-12-07T{}:00Z"  # Mon Dec 7, UTC clock (Central is 6 hours behind)


class HelperTest(unittest.TestCase):
    def setUp(self):
        self.l = List()
        self.addCleanup(self.l.close)
        run = self.l.run
        run(FRI_9AM, "add", "Call the county about the plats", "--level", "must", "--due", "2026-12-07 14:30", "--project", "24-117")
        run(FRI_9AM, "add", "Submit the drainage report", "--level", "must", "--due", "2026-12-07 12:00")
        run(FRI_9AM, "add", "Bid opening", "--level", "must", "--due", "2026-12-08 10:00")
        run(FRI_9AM, "add", "Review the plans", "--level", "week")
        run(FRI_9AM, "add", "Clean up the drawing templates")
        run(FRI_9AM, "add", "Permit status", "--level", "waiting", "--who", "State DOT", "--check", "2026-12-07")

    def test_morning_rundown(self):
        text = self.l.run(MON.format("12:34"), "rundown")
        self.assertTrue(text.startswith("Front Burner, Mon Dec 7: 2 Musts today."), text)
        self.assertIn("- 12:00 pm: Submit the drainage report", text)
        self.assertIn("- 2:30 pm: Call the county about the plats [24-117]", text)
        self.assertIn("- Tomorrow 10:00 am: Bid opening", text)
        self.assertIn("- Review the plans (rolled over once)", text)
        self.assertIn("Check back today:\n- State DOT: Permit status", text)
        self.assertNotIn("Clean up the drawing templates", text, "the queue never shows up in a rundown")
        self.assertNotIn("—", text)
        self.assertNotIn("–", text)
        # Next morning the unanswered ones lead as missed.
        text = self.l.run("2026-12-08T12:34:00Z", "rundown")
        self.assertTrue(text.startswith("Front Burner, Tue Dec 8: 1 Must today, 2 missed."), text)
        self.assertIn("Missed, still open:\n- Submit the drainage report (was due Yesterday 12:00 pm)", text)

    def test_quiet_days_say_nothing(self):
        for t in self.l.tasks():
            self.l.run(FRI_9AM, "remove", t["id"])
        self.assertEqual(self.l.run(MON.format("12:34"), "rundown"), "NOTHING")
        self.l.run(FRI_9AM, "add", "Only a week item", "--level", "week")
        self.assertIn("no Musts today", self.l.run(MON.format("12:34"), "rundown"))
        self.assertEqual(self.l.run("2026-12-05T12:34:00Z", "rundown"), "NOTHING", "weekends stay quiet unless a Must is due")

    def test_check_pings_then_backs_off(self):
        run = self.l.run
        self.assertEqual(run(MON.format("16:30"), "check"), "NOTHING")
        self.assertTrue(run(MON.format("17:00"), "check").startswith("Must in 1 h: Submit the drainage report (12:00 pm)"))
        self.assertIn("Overdue 10 min: Submit the drainage report (was due 12:00 pm). Ping 1.", run(MON.format("18:10"), "check"))
        self.assertIn("Ping 2.", run(MON.format("19:10"), "check"))
        both = run(MON.format("20:10"), "check")
        self.assertIn("Ping 3.", both)
        self.assertIn("Must in 20 min: Call the county about the plats [24-117] (2:30 pm)", both)
        # After three overdue pings the report goes quiet for about three hours; the other one is now overdue.
        later = run(MON.format("21:10"), "check")
        self.assertNotIn("drainage", later)
        self.assertIn("Overdue 40 min: Call the county", later)
        self.assertIn("Submit the drainage report", run(MON.format("23:10"), "check"))
        counts = self.l.notices()
        report = next(t for t in self.l.tasks() if t["title"].startswith("Submit"))
        self.assertEqual(counts[report["id"]]["count"], 5)
        # Answering it ends the pings.
        run(MON.format("23:20"), "done", "drainage")
        run(MON.format("23:20"), "move", "plats", "2026-12-08 09:00")
        self.assertEqual(run(MON.format("23:59"), "check"), "NOTHING")

    def test_plan_hands_out_each_time_once(self):
        run = self.l.run
        first = run(MON.format("12:34"), "plan").splitlines()
        self.assertEqual(first, [
            "2026-12-07T11:00:00[America/Chicago]",
            "2026-12-07T12:10:00[America/Chicago]",
            "2026-12-07T13:10:00[America/Chicago]",
            "2026-12-07T13:30:00[America/Chicago]",
            "2026-12-07T14:40:00[America/Chicago]",
            "2026-12-07T15:40:00[America/Chicago]",
        ])
        self.assertEqual(run(MON.format("12:40"), "plan"), "NOTHING")
        # Something added mid-morning gets its own times at the midday sweep; times already past are skipped.
        run(MON.format("16:00"), "drop", "Bid opening")
        run(MON.format("16:00"), "add", "Late add", "--level", "must", "--due", "2026-12-07 19:50")
        self.assertEqual(run(MON.format("18:13"), "plan").splitlines(), ["2026-12-07T18:50:00[America/Chicago]", "2026-12-07T20:00:00[America/Chicago]"],
                         "nothing is planned past 8:30 pm")
        self.assertEqual(run("2026-12-08T12:34:00Z", "plan"), "NOTHING", "a new day starts clean, and overdue items ride the fixed sweeps")
        self.assertIn("_planned", self.l.notices())
        run("2026-12-08T12:40:00Z", "check")
        self.assertIn("_planned", self.l.notices(), "check keeps the plan record")

    def test_due_now_at_the_deadline(self):
        run = self.l.run
        # The check that lands just before the hour says so plainly.
        self.assertTrue(run(MON.format("17:56"), "check").startswith("Must in 4 min: Submit the drainage report (12:00 pm)"))
        self.assertTrue(run(MON.format("17:57"), "check").startswith("Due now: Submit the drainage report (12:00 pm)"))
        self.assertTrue(run(MON.format("17:59"), "check").startswith("Due now: Submit the drainage report (12:00 pm)"))
        self.assertIn("Overdue 1 min: Submit the drainage report (was due 12:00 pm). Ping 1.", run(MON.format("18:00"), "check"))

    def test_fixing_a_new_repeat_moves_its_day(self):
        run = self.l.run
        t = "2026-12-01T15:00:00Z"
        day = lambda title: next(x for x in self.l.tasks() if x["title"] == title and x["status"] == "open")
        run(t, "add", "Fixed right away", "--level", "must", "--due", "2026-12-10 17:00", "--repeat", "monthly")
        self.assertEqual(day("Fixed right away")["repeat"], {"n": 1, "unit": "month", "day": 10})
        run("2026-12-01T15:02:00Z", "move", "Fixed right away", "2026-12-12 17:00")
        self.assertEqual(day("Fixed right away")["repeat"], {"n": 1, "unit": "month", "day": 12}, "inside the first 5 minutes the repeat follows the fix")
        self.assertEqual(day("Fixed right away")["moves"], 0)
        run(t, "add", "Pushed back once", "--level", "must", "--due", "2026-12-10 17:00", "--repeat", "monthly")
        run("2026-12-01T15:10:00Z", "move", "Pushed back once", "2026-12-12 17:00")
        self.assertEqual(day("Pushed back once")["repeat"]["day"], 10, "a later move leaves the series on its day")
        self.assertEqual(day("Pushed back once")["moves"], 1)
        self.assertIn("Next one is due Sun Jan 10, 2027 5:00 pm", run("2026-12-12T15:00:00Z", "done", "Pushed back once"))
        # The next one of the series is brand new too, but moving it right away leaves the series on its day.
        run("2026-12-12T15:01:00Z", "move", "Pushed back once", "2027-01-12 17:00")
        nxt = day("Pushed back once")
        self.assertEqual((nxt["due"], nxt["repeat"]["day"], nxt["moves"]), ("2027-01-12T23:00:00.000Z", 10, 0))

    def test_rules_refuse_out_loud(self):
        run = self.l.run
        t = MON.format("15:00")
        run(t, "move", "plats", "2026-12-08 09:00")
        run(t, "move", "plats", "2026-12-09 09:00")
        self.assertTrue(run(t, "move", "plats", "2026-12-10 09:00", code=2).startswith("REFUSED: This has been moved twice already."))
        self.assertIn("moved 3 times", run(t, "move", "plats", "2026-12-10 09:00", "--why", "Waiting on the field crew"))
        self.assertTrue(run(t, "add", "Past", "--level", "must", "--due", "2026-12-01 09:00", code=2).startswith("REFUSED: That time has already passed."))
        self.assertTrue(run(t, "add", "No time", "--level", "must", code=2).startswith("REFUSED: A Must needs a date and a time."))
        self.assertTrue(run(t, "done", "o", code=2).startswith('REFUSED: "o" matches'))
        self.assertTrue(run(t, "done", "nothing like this", code=2).startswith("REFUSED: No open item matches"))
        for i in range(2):  # three Musts are already inside the window
            run(t, "add", f"Filler {i}", "--level", "must", "--due", f"2026-12-1{i} 10:00")
        self.assertTrue(run(t, "add", "Sixth", "--level", "must", "--due", "2026-12-12 10:00", code=2).startswith("REFUSED: All 5 burners are in use."))
        self.assertIn("Added as a Must", run(t, "add", "Far off", "--level", "must", "--due", "2027-03-01 10:00"))

    def test_levels_and_handoff(self):
        run = self.l.run
        t = MON.format("15:00")
        self.assertEqual(run(t, "drop", "plats"), "Dropped to This week: Call the county about the plats")
        self.assertEqual(run(t, "drop", "plats"), "Dropped to the queue: Call the county about the plats")
        queue = self.l.run(t, "list", "queue").splitlines()
        self.assertIn("Call the county", queue[1], "a demoted item lands on top of the queue")
        self.assertIn("Waiting on County, check back 2026-12-10", run(t, "handoff", "plats", "County"))
        self.assertTrue(run(t, "nudge", "plats", "2026-12-07", code=2).startswith("REFUSED"))
        run(t, "nudge", "plats", "2026-12-12")
        self.assertIn("Now on must: Call the county about the plats, due Wed 9:00 am", run(t, "put", "plats", "must", "--due", "2026-12-09 09:00"))

    def test_recurring_matches_the_app(self):
        run = self.l.run
        t = "2026-12-01T15:00:00Z"
        run(t, "add", "Quarterly request", "--level", "must", "--due", "2026-12-31 17:00", "--repeat", "quarterly")
        self.assertIn("Next one is due Wed Mar 31, 2027 5:00 pm", run("2026-12-28T15:00:00Z", "done", "Quarterly request"))
        dues = sorted(x["due"] for x in self.l.tasks() if x["title"] == "Quarterly request")
        self.assertEqual(dues, ["2026-12-31T23:00:00.000Z", "2027-03-31T22:00:00.000Z"])

    def test_show_and_edit(self):
        run = self.l.run
        t = "2026-12-01T15:00:00Z"
        run(t, "add", "Yearly filing", "--level", "must", "--due", "2026-12-15 17:00", "--repeat", "yearly",
            "--project", "AG", "--notes=Open jobs:\n- Job one")
        text = run(t, "show", "Yearly filing")
        self.assertIn("Yearly filing [AG]", text)
        self.assertIn("Must, due Tue Dec 15 5:00 pm, repeats yearly", text)
        self.assertTrue(text.endswith("Notes:\nOpen jobs:\n- Job one"), text)

        before = next(x for x in self.l.tasks() if x["title"] == "Yearly filing")
        out = run("2026-12-02T15:00:00Z", "edit", "Yearly filing", "--notes=Open jobs:\n- Job one\n- Job two")
        self.assertEqual(out, "Edited notes: Yearly filing")
        after = next(x for x in self.l.tasks() if x["id"] == before["id"])
        self.assertEqual(after["notes"], "Open jobs:\n- Job one\n- Job two")
        self.assertEqual((after["due"], after["moves"]), (before["due"], 0), "an edit never moves the date")
        self.assertGreater(after["updatedAt"], before["updatedAt"], "the edit has to win the merge with the phone")

        # The notes ride along to the next one, on the same calendar day.
        run("2026-12-14T15:00:00Z", "done", "Yearly filing")
        nxt = [x for x in self.l.tasks() if x["title"] == "Yearly filing" and x["status"] == "open"]
        self.assertEqual([(x["due"], x["notes"]) for x in nxt], [("2027-12-15T23:00:00.000Z", after["notes"])])

        later = "2026-12-20T15:00:00Z"
        self.assertEqual(run(later, "edit", nxt[0]["id"], "--repeat", "quarterly", "--title", "Quarterly  filing"),
                         "Edited title, repeat: Quarterly filing")
        self.assertEqual(self.l.tasks()[-1]["repeat"], {"n": 3, "unit": "month", "day": 15})
        run(later, "edit", "Quarterly filing", "--repeat", "none")
        self.assertIsNone(self.l.tasks()[-1]["repeat"])

        for args in (["Quarterly filing"], ["Review the plans", "--repeat", "monthly"], ["Review the plans", "--title", "  "]):
            self.assertTrue(run(later, "edit", *args, code=2).startswith("REFUSED"), args)
        self.assertTrue(run(later, "edit", before["id"], "--notes", "x", code=2).startswith("REFUSED"), "a done item stays as it was")
        self.assertIn("Done, Must, due", run(later, "show", before["id"]))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_file_layout_matches_the_app(self):
        script = (
            "import * as fb from '" + (ROOT / "core.js").as_posix() + "';"
            "import fs from 'node:fs';"
            "const text = fs.readFileSync(process.argv[1], 'utf8');"
            "process.stdout.write(String(fb.serialize(fb.normalize(JSON.parse(text))) === text));"
        )
        r = subprocess.run(["node", "--input-type=module", "-e", script, str(self.l.dir / "tasks.json")], capture_output=True, text=True)
        self.assertEqual(r.stdout, "true", r.stderr)


if __name__ == "__main__":
    unittest.main()
