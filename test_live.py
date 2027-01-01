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
STANDARD = dict(model="gpt-6.3-astra", effort="medium", speed="standard")
FAST = dict(model="gpt-6.3-astra", effort="ultra", speed="fast")
ULTRAFAST = dict(model="gpt-6.2-astra", effort="max", speed="ultrafast")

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
        if r["id"] == "child-request":
            assert "error" in r and "result" not in r
            Path("refused").touch()
            end("completed")
            continue
        assert r["id"] == 0
        Path("decision").write_text(r["result"]["decision"])
        end("completed")
        continue
    if method == "initialized":
        continue
    result = {}
    if method == "model/list":
        params = r["params"]
        assert params["modelProvider"] == "openai"
        def model(name, efforts, tiers, hidden=False):
            return dict(model=name, hidden=hidden,
                        supportedReasoningEfforts=[dict(reasoningEffort=e) for e in efforts],
                        serviceTiers=[dict(id=t) for t in tiers])
        if Path("invalid-page").exists():
            result = dict(data=[], nextCursor="loop")
        elif "cursor" not in params:
            result = dict(data=[
                model("gpt-6.3-astra", ["medium", "ultra"], ["priority"]),
                model("gpt-6.3-astra", ["max"], ["ultrafast"], hidden=True)
            ], nextCursor="another/page")
        else:
            assert params["cursor"] == "another/page"
            result = dict(data=[model("gpt-6.2-astra", ["max"], ["ultrafast"])], nextCursor=None)
    if method in ("thread/start", "thread/resume"):
        params = r["params"]
        if method == "thread/resume":
            assert params["threadId"] == thread
            assert params["excludeTurns"] is True
        with open("starts", "a") as f:
            print(method, file=f)
        Path("policy").write_text(json.dumps(params))
        if params["sandbox"] == "danger-full-access":
            assert params["approvalPolicy"] == "never"
            sandbox = dict(type="dangerFullAccess")
        else:
            assert params["sandbox"] == "workspace-write" and params["approvalPolicy"] == "on-request"
            sandbox = dict(type="workspaceWrite",writableRoots=[],networkAccess=False,
                           excludeSlashTmp=True,excludeTmpdirEnvVar=True)
        result = dict(thread=dict(id=thread,ephemeral=False,cwd=cwd,
            status={"type":"idle"},modelProvider="openai"),cwd=cwd,
            model=params["model"],modelProvider=params["modelProvider"],
            reasoningEffort=params["config"]["model_reasoning_effort"],
            serviceTier=params["serviceTier"],approvalPolicy=params["approvalPolicy"],
            approvalsReviewer=params["approvalsReviewer"],sandbox=sandbox)
        if Path("override").exists():
            result.update(json.loads(Path("override").read_text()))
    if method == "turn/start":
        assert r["params"]["effort"] == params["config"]["model_reasoning_effort"]
        assert r["params"]["serviceTierForTurn"] == params["serviceTier"]
        Path("sent").write_text(r["params"]["input"][0]["text"])
        if "thread/resume" in Path("starts").read_text():
            turn = "00000000-0000-7000-8000-000000000003"
            ids["turnId"] = turn
        result = {"turn":{"id":turn}}
    emit(id=r["id"],result=result)
    if method == "turn/interrupt":
        assert r["params"] == ids
        Path("parent-stopped").touch()
        end("interrupted")
    if method != "turn/start":
        continue
    text = r["params"]["input"][0]["text"]
    child = "00000000-0000-7000-8000-000000000004"
    nested = "00000000-0000-7000-8000-000000000005"
    if text.startswith("child "):
        emit(method="item/completed", params=dict(threadId=child, turnId=nested,
             item=dict(type="agentMessage", id="private", text="child message")))
        if text == "child approval":
            emit(id="child-request",method="item/commandExecution/requestApproval",
                 params=dict(threadId=child, turnId=nested, itemId="a", kind="command",
                             cwd=cwd, command="echo child"))
            continue
        if text == "child failed":
            emit(method="error",params=dict(threadId=child,turnId=nested,willRetry=False))
            emit(method="model/rerouted",params=dict(threadId=child,turnId=nested))
        emit(method="turn/completed",params=dict(threadId=child,
             turn=dict(id=nested,status="failed" if text == "child failed" else "completed")))
        if text == "child only":
            Path("child-sent").touch()
            continue
    if text == "wrong turn":
        emit(method="turn/completed",params=dict(threadId=thread,turn=dict(id=nested,status="completed")))
    if text == "contradiction":
        emit(method="turn/completed",params=dict(threadId=thread,turnId=nested,
             turn=dict(id=turn,status="completed")))
    if text == "embedded error":
        emit(method="turn/completed",params=dict(threadId=thread,
             turn=dict(id=turn,status="completed",error=dict(message="private detail"))))
    if text == "parent error":
        emit(method="error",params=dict(ids,willRetry=False,error=dict(message="private detail")))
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
        self.env = os.environ.copy()
        self.env.pop("RELAY_ALLOW_YOLO", None)
        self.args = [LIVE, "Example", self.work, fake, "Docs", self.work, fake]
        self.key = self.call("new", project="Example", title="Check")["id"]

    def call(self, op, **params):
        raw = json.dumps(dict(op=op, **params)) + "\n"
        result = subprocess.run(self.args, cwd=self.state, input=raw, text=True, env=self.env,
                                capture_output=True, check=True, timeout=8)
        return json.loads(result.stdout)

    def launch(self, text, **options):
        job = subprocess.Popen(self.args, cwd=self.state, text=True, env=self.env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE)
        self.addCleanup(self.close, job)
        job.stdin.write(json.dumps(dict(op="send", id=self.key, text=text, rev=1, **options)) + "\n")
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

    def test_personal_choices_survive_resume_but_only_sends_consult_the_account(self):
        key = self.call("new", project="Docs", title="Guide", choice=FAST)["id"]
        self.assertEqual(self.call("read", id=key)["choice"], FAST)
        self.assertFalse((self.work / "starts").exists())
        self.assertNotIn("choice", json.dumps(self.call("list")))
        self.assertEqual(self.call("send", id=key, rev=1, text="first"), {"ok": True})
        policy = json.loads((self.work / "policy").read_text())
        self.assertEqual((policy["serviceTier"], policy["config"]["model_reasoning_effort"]),
                         ("priority", "ultra"))
        page = self.call("read", id=key)
        self.assertEqual(self.call("send", id=key, rev=page["rev"], text="second", choice=ULTRAFAST),
                         {"ok": True, "project": "Docs"})
        policy = json.loads((self.work / "policy").read_text())
        self.assertEqual((policy["model"], policy["serviceTier"]), ("gpt-6.2-astra", "ultrafast"))
        resumed = self.call("read", id=key)
        self.assertEqual(resumed["choice"], ULTRAFAST)
        self.assertEqual(self.call("send", id=key, rev=page["rev"], text="stale", choice=STANDARD),
                         {"error": "stale"})
        (self.work / "override").write_text(json.dumps({"thread": {"id": "other"}}))
        self.assertEqual(self.call("send", id=key, rev=resumed["rev"], text="stale", choice=STANDARD),
                         {"error": "policy"})
        self.assertEqual(self.call("read", id=key), resumed)
        self.assertEqual((self.work / "sent").read_text(), "second")

    def test_legacy_choice_and_invalid_modes(self):
        path = self.state / (self.key + ".session")
        session = json.loads(path.read_text())
        del session["choice"], session["yolo"]
        path.write_text(json.dumps(session))
        self.assertEqual(self.call("read", id=self.key)["choice"], STANDARD)
        for bad in [dict(STANDARD, model="other"), dict(STANDARD, speed="priority"),
                    dict(STANDARD, effort="extreme"), dict(model="gpt-6.3-astra"),
                    dict(STANDARD, yolo=True)]:
            self.assertIn("error", self.call("new", project="Docs", title="Bad", choice=bad))
            self.assertIn("error", self.call("send", id=self.key, rev=1, text="ignored", choice=bad))
        self.assertIn("error", self.call("new", project="Docs", title="Bad", yolo=True))
        path.write_text(json.dumps(dict(session, choice=dict(STANDARD, model="bad"))))
        self.assertIn("error", self.call("send", id=self.key, rev=1, text="ignored"))
        self.assertFalse((self.work / "starts").exists())

    def test_unavailable_routes_and_wrong_provider_policy_preserve_unsent_draft(self):
        key = self.call("new", project="Example", title="Plan", starter="Original")["id"]
        page = self.call("read", id=key)
        request = dict(id=key, rev=1, text="Private")
        for unavailable in [dict(STANDARD, speed="ultrafast"), dict(STANDARD, effort="max")]:
            self.assertEqual(self.call("send", **request, choice=unavailable), {"error": "choice"})
        (self.work / "invalid-page").touch()
        self.assertEqual(self.call("send", **request), {"error": "catalog"})
        (self.work / "invalid-page").unlink()
        self.assertFalse((self.work / "starts").exists())
        for override in [dict(model="other"), dict(serviceTier="priority"), dict(reasoningEffort="max"),
                         dict(approvalPolicy="never"), dict(sandbox=dict(type="dangerFullAccess")),
                         dict(cwd="/elsewhere"), dict(approvalsReviewer="auto_review")]:
            (self.work / "override").write_text(json.dumps(override))
            self.assertEqual(self.call("send", **request), {"error": "policy"})
        self.assertEqual(self.call("read", id=key), page)
        self.assertFalse((self.work / "sent").exists())

    def test_yolo_requires_the_operator_and_an_explicit_turn_then_reverts(self):
        self.assertEqual(self.call("send", id=self.key, rev=1, text="test", yolo=True), {"error": "yolo"})
        self.assertFalse((self.work / "starts").exists())
        self.env["RELAY_ALLOW_YOLO"] = "1"
        (self.work / "override").write_text(json.dumps(dict(approvalPolicy="on-request")))
        self.assertEqual(self.call("send", id=self.key, rev=1, text="test", yolo=True), {"error": "policy"})
        self.assertFalse((self.work / "sent").exists())
        (self.work / "override").unlink()
        self.assertEqual(self.call("send", id=self.key, rev=1, text="approve", yolo=True), {"ok": True})
        self.assertEqual((self.work / "decision").read_text(), "decline")
        policy = json.loads((self.work / "policy").read_text())
        self.assertEqual(policy["sandbox"], "danger-full-access")
        page = self.wait_for("idle")
        self.assertFalse(page["yolo"])
        self.assertEqual(self.call("send", id=self.key, rev=page["rev"], text="again"), {"ok": True})
        policy = json.loads((self.work / "policy").read_text())
        self.assertEqual(policy["sandbox"], "workspace-write")
        self.assertEqual(policy["approvalPolicy"], "on-request")

    def test_yolo_indicator_is_active_only_until_interrupted(self):
        self.env["RELAY_ALLOW_YOLO"] = "1"
        job = self.launch("wait", yolo=True)
        page = self.wait_for("running")
        self.assertTrue(page["yolo"])
        self.assertEqual(self.call("stop", id=self.key, rev=page["rev"]), {"ok": True})
        self.assertEqual(job.wait(timeout=6), 0)
        self.assertFalse(self.wait_for("interrupted")["yolo"])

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

    def wait_marker(self, name):
        for _ in range(200):
            if (self.work / name).exists():
                return
            time.sleep(.01)
        self.fail(f"Mock provider did not write {name}")

    def test_resumed_parent_survives_child_completion(self):
        job = self.launch("wait")
        self.wait_marker("sent")
        self.call("stop", id=self.key, rev=self.wait_for("running")["rev"])
        self.assertEqual(job.wait(timeout=6), 0)
        self.assertTrue((self.work / "parent-stopped").exists())
        page = self.wait_for("interrupted")
        for text in ("child completed", "child failed"):
            self.call("send", id=self.key, rev=page["rev"], text=text, choice=FAST)
            page = self.call("read", id=self.key)
            self.assertEqual(page["status"], "idle")
            self.assertEqual(page["items"][-1]["text"], "saved")
            self.assertNotIn("child message", json.dumps(page))
        self.assertEqual((self.work / "starts").read_text().splitlines(),
                         ["thread/start", "thread/resume", "thread/resume"])

    def test_child_approval_does_not_inherit_parent_permission(self):
        self.call("send", id=self.key, rev=1, text="child approval")
        page = self.call("read", id=self.key)
        self.assertEqual(page["status"], "idle")
        self.assertTrue((self.work / "refused").exists())
        self.assertFalse((self.work / "decision").exists())
        self.assertNotIn("echo child", json.dumps(page))

    def test_parent_failure_and_mismatched_turn_stay_interrupted(self):
        for text, reason in (("wrong turn", "unexpected thread or turn ID"),
                             ("parent error", "non-retryable error"),
                             ("contradiction", "unexpected thread or turn ID"),
                             ("embedded error", "non-retryable error")):
            rev = self.call("read", id=self.key)["rev"]
            self.call("send", id=self.key, rev=rev, text=text)
            page = self.call("read", id=self.key)
            self.assertEqual(page["status"], "interrupted")
            self.assertNotIn("private detail", json.dumps(page))
            self.assertIn(reason, page["items"][-1]["text"])

    def test_child_cannot_complete_parent_or_prevent_stop(self):
        job = self.launch("child only")
        self.wait_marker("child-sent")
        page = self.wait_for("running")
        self.assertEqual(self.call("stop", id=self.key, rev=page["rev"]), {"ok": True})
        self.assertEqual(job.wait(timeout=6), 0)
        self.assertTrue((self.work / "parent-stopped").exists())
        self.assertEqual(self.call("read", id=self.key)["status"], "interrupted")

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
        orphan.update(status="running", yolo=True)
        path.write_text(json.dumps(orphan))
        recovered = self.wait_for("interrupted")
        self.assertFalse(recovered["yolo"])
        self.assertIn("process exited", recovered["items"][-1]["text"])
        orphan.update(status="approval", yolo=False, approval="should expire")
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
