"""Exercise relay-live over stdio without a login, a model or real checkouts."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parent
LIVE = Path(os.getenv("RELAY_NATIVE_DIR", ROOT / "build")).resolve() / "relay-live"

APP_SERVER = r'''
import json, os, sys
from pathlib import Path

thread = "00000000-0000-7000-8000-000000000001"
turn = "00000000-0000-7000-8000-000000000002"
cwd = os.getcwd()
ids = dict(threadId=thread, turnId=turn)
def emit(**event):
    print(json.dumps(event), flush=True)

def end(status):
    emit(method="turn/completed",params=dict(threadId=thread,turn=dict(id=turn,status=status)))

for line in sys.stdin:
    r = json.loads(line)
    method = r.get("method")
    if not method:
        assert r["id"] == 0
        Path("decision").write_text(r["result"]["decision"])
        end("completed")
        continue
    if method == "initialized":
        continue
    result = {}
    if method in ("thread/start", "thread/resume"):
        if method == "thread/resume":
            assert r["params"]["threadId"] == thread
        with open("starts", "a") as f:
            print(method, file=f)
        result = dict(thread=dict(id=thread,ephemeral=False,cwd=cwd,
            status={"type":"idle"},modelProvider="openai"),cwd=cwd,
            model="gpt-6.3-astra",modelProvider="openai",reasoningEffort="medium",
            serviceTier="default",approvalPolicy="on-request",approvalsReviewer="user",
            sandbox=dict(type="workspaceWrite",writableRoots=[],networkAccess=False,
                         excludeSlashTmp=True,excludeTmpdirEnvVar=True))
    if method == "turn/start":
        result = {"turn":{"id":turn}}
    emit(id=r["id"],result=result)
    if method == "turn/interrupt":
        end("interrupted")
    if method != "turn/start":
        continue
    text = r["params"]["input"][0]["text"]
    if text == "approve":
        emit(id=0,method="item/commandExecution/requestApproval",
             params=dict(ids, itemId="a",kind="command",cwd=cwd,command="echo fixture"))
    elif text != "wait":
        for part in ["saving"," now"]:
            emit(method="item/agentMessage/delta",params=dict(ids,itemId="msg",delta=part))
        emit(method="item/completed",params=dict(ids,item=dict(type="agentMessage",id="msg",text="saved")))
        end("completed")
'''


class Live(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.work = self.state / "work"
        self.work.mkdir()
        fake = self.state / "app"
        fake.write_text(f"#!{sys.executable}\n" + APP_SERVER)
        fake.chmod(0o700)
        self.args = [LIVE, "Example", self.work, fake, "Docs", self.work, fake]
        self.key = self.call("new", project="Example", title="Check")["id"]

    def call(self, op, **params):
        raw = json.dumps(dict(op=op, **params)) + "\n"
        result = subprocess.run(self.args, cwd=self.state, input=raw, text=True,
                                capture_output=True, check=True, timeout=8)
        return json.loads(result.stdout)

    def launch(self, text):
        job = subprocess.Popen(self.args, cwd=self.state, text=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE)
        self.addCleanup(self.close, job)
        job.stdin.write(json.dumps(dict(op="send", id=self.key, text=text, rev=1)) + "\n")
        job.stdin.close()
        self.assertEqual(json.loads(job.stdout.readline()), {"ok": True})
        job.stdout.close()
        return job

    @staticmethod
    def close(job):
        if job.poll() is None:
            job.kill()
        job.wait(timeout=3)

    def wait_for(self, status):
        for _ in range(100):
            page = self.call("read", id=self.key)
            if page.get("status") == status:
                return page
            time.sleep(.04)
        self.fail(page)

    def test_starter_is_private_to_unsubmitted_session(self):
        self.assertNotIn("starter", self.call("read", id=self.key))
        starter = "é" * 2048
        for invalid in [starter + "x", "  ", "a\x00b", 1]:
            self.assertIn("error", self.call("new", project="Example", title="Draft", starter=invalid))
        created = self.call("new", project="Example", title="Draft", starter=starter)
        self.assertEqual(set(created), {"id"})
        key = created["id"]
        self.assertNotIn("starter", json.dumps(self.call("list")))
        self.assertEqual(self.call("send", id=key, rev=2, text="stale"), {"error": "stale"})
        page = self.call("read", id=key)
        self.assertEqual((page["rev"], page["items"], page["starter"]), (1, [], starter))
        self.assertFalse((self.work / "starts").exists())
        self.assertEqual(self.call("send", id=key, rev=1, text="Edited"), {"ok": True})
        page = self.call("read", id=key)
        self.assertEqual(page["items"][0]["text"], "Edited")
        self.assertNotIn("starter", page)
        self.assertNotIn("starter", json.loads((self.state / (key + ".session")).read_text()))

    def test_disconnect_review_and_resume(self):
        job = self.launch("approve")
        page = self.wait_for("approval")
        rev = page["rev"]
        self.assertIn("echo fixture", page["approval"])
        self.assertNotIn("thread", page)
        other = self.call("new", project="Docs", title="Guide", starter="Unsent")["id"]
        self.assertEqual(self.call("send", id=other, rev=1, text="test"), {"error":"busy"})
        self.assertEqual(self.call("read", id=other)["starter"], "Unsent")
        self.assertEqual(self.call("send", id=self.key, rev=1, text="repeat"), {"error":"stale"})
        self.assertIn("error", self.call("allow", id=self.key, rev=rev-1))
        self.assertEqual(self.call("allow", id=self.key, rev=rev), {"ok":True})
        self.assertIn("error", self.call("allow", id=self.key, rev=rev))
        self.assertEqual(job.wait(timeout=4), 0)
        self.assertEqual((self.work / "decision").read_text(), "accept")
        page = self.wait_for("idle")
        self.call("send", id=self.key, rev=page["rev"], text="resume")
        page = self.wait_for("idle")
        self.assertEqual((self.work / "starts").read_text().splitlines(),
                         ["thread/start", "thread/resume"])
        self.assertEqual([x["text"] for x in page["items"] if x["kind"] == "assistant"], ["saved"])

    def test_stop_idle_provider_and_recover_dead_owner(self):
        job = self.launch("wait")
        self.assertEqual(self.call("stop", id=self.key, rev=2), {"ok":True})
        self.assertEqual(job.wait(timeout=6), 0)
        page = self.wait_for("interrupted")
        self.assertEqual(page["items"][0]["text"], "wait")
        path = self.state / (self.key + ".session")
        orphan = json.loads(path.read_text())
        orphan.update(status="approval", approval="should expire")
        path.write_text(json.dumps(orphan))
        self.assertIn("error", self.call("allow", id=self.key, rev=page["rev"]))
        self.assertEqual(self.wait_for("interrupted")["approval"], "")

    def test_live_history_paging_and_fixed_project_scope(self):
        self.assertIn("error", self.call("new", project="Unknown", title="Example"))
        path = self.state / (self.key + ".session")
        session = json.loads(path.read_text())
        session.update(serial=128, items=[dict(kind="tool",text="same",id=i+1) for i in range(128)])
        path.write_text(json.dumps(session))
        self.call("send", id=self.key, rev=1, text="more")
        page = self.wait_for("idle")
        cursor = page["items"][0]["id"]
        older = self.call("read", id=self.key, before=cursor)
        self.assertEqual([row["id"] for row in older["items"] + page["items"]], list(range(1,131)))
        self.assertNotIn("same", json.dumps(self.call("list")))
