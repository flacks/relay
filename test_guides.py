"""Private library suggestions on a disposable board and simulated worker."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import board_fixture as board
import test_retrieval as fixtures
from test_retrieval import action, link, view
from testsupport import guides, host, library

TITLE = "Check clock boundary dates"
RULE = "Use a fixed timer."


def snapshot(rev="a", body=RULE):
    guide = "---\nname: clock\ndescription: Check clock boundary dates.\nprivate: META_ONLY\n---\n# Clock\n"
    guide += "~~~sh\nFENCE_ONLY\n~~~\n" + "🍃" * 141 + "\n"
    return library.Library(
        {
            "revision": rev * 40,
            "files": [
                {"path": "testing/clock/SKILL.md", "text": guide + body + "\n"},
                {"path": "testing/clock/references/date.md", "text": "REFERENCE_ONLY"},
                {"path": "testing/other/SKILL.md", "text": "# Other\nOTHER_ONLY\n"},
            ],
        }
    )


def passages(body):
    (spans,) = host.engine("guide-spans", bodies=[body])
    lines = body.split("\n")
    result = []
    for span in spans:
        first, end, title = span["first"], span["end"], span["heading"]
        heading = lines[title - 1].strip().lstrip("# ").strip() if title else ""
        result.append((first, end, "\n".join(lines[first - 1 : end]), heading))
    return result


def find(card, query=""):
    return host.find_guides(card["id"], card["rev"], query)


def attach(card, row, op="include-guide", **kw):
    return action(
        card, op, version=row["version"], skill=row["id"], line=row["line"], **kw
    )


def rate(card, row, rating, previous=""):
    return action(
        card,
        "rate-guide",
        skill=row["id"],
        version=row["version"],
        previous=previous,
        rating=rating,
    )


def feedback():
    return host.read("/api/settings")["guideFeedback"]


class Selection(unittest.TestCase):
    def test_votes_break_ties_across_batches_without_changing_excerpt_versions(self):
        text = '  Read the clock "verbatim" in Zürich.  \nKeep the café test.'
        docs = [
            {"path": f"dev-{i:02d}/clock/SKILL.md", "text": "## Dates\n" + text}
            for i in range(13)
        ]
        lib = library.Library({"revision": "c" * 40, "files": docs})
        task = {
            "id": 13,
            "rev": 7,
            "stage": "Ready",
            "project": "Trial",
            "title": "Clock tests",
            "brief": "",
        }
        votes = [{"skill": "dev-12/clock", "passage": text, "helpful": 2, "missed": 1}]
        with patch.object(host, "engine", wraps=host.engine) as engine:
            rows = guides.find(lib, task, [], "", set(), "", engine, votes)
        self.assertEqual(
            [r["id"] for r in rows], ["dev-12/clock", "dev-00/clock", "dev-01/clock"]
        )
        self.assertEqual(
            [c.args[0] for c in engine.call_args_list],
            ["guide-rank", "guide-select", "guide-select"],
        )
        self.assertEqual(
            rows[0]["reasons"],
            ["Task · clock", "This project · 2 helpful, 1 not useful"],
        )
        self.assertEqual(rows[0]["text"], text)
        self.assertEqual(
            rows[0]["version"],
            "32d26ca1ae8728022e402eb8495644399d3000018b0f091de299b1e67a5a83b7",
        )


class Guides(unittest.TestCase):
    new = fixtures.Retrieval.new
    finish = fixtures.Retrieval.finish
    accept = fixtures.Retrieval.accept

    def setUp(self):
        fixtures.Retrieval.setUp(self)
        self.enterContext(patch.multiple(host, LIBRARY=snapshot(), LIBRARY_EDITOR=None))
        self.addCleanup(host.completion.assert_not_called)
        self.addCleanup(host.memory_search.assert_not_called)

    def test_private_until_selected_and_frozen_for_this_task(self):
        card = self.new(TITLE)
        before = view(card)
        (hit,) = find(card)
        self.assertEqual(hit["id"], "testing/clock")
        self.assertEqual(hit["path"], "SKILL.md")
        self.assertEqual(hit["text"], RULE)
        self.assertEqual((hit["line"], hit["end"]), (11, 11))
        self.assertTrue(hit["reasons"])
        self.assertRegex(hit["version"], r"^[0-9a-f]{64}$")
        self.assertEqual(find(card, "testing/other")[0]["id"], "testing/other")
        self.assertEqual(view(card), before)
        self.assertNotIn(RULE, str(before))
        selected = attach(card, hit)
        host.LIBRARY = snapshot("b", "REPLACEMENT_ONLY")
        host.init()
        data = view(selected)
        self.assertEqual(data["guides"][0]["revision"], "a" * 40)
        self.assertEqual(data["context"].count(hit["text"]), 1)
        self.assertFalse(data["previews"])
        fork = action(selected, "fork", text="Independent work")
        self.assertEqual(view(fork)["guides"], [])
        self.assertNotIn(RULE, view(fork)["context"])
        closed, prompt = self.finish(selected, "Reviewed.")
        with self.assertRaises(ValueError):
            find(closed)
        self.assertEqual(prompt.count(hit["text"]), 1)
        self.assertLessEqual(len(prompt.encode()), 20000)
        for hidden in (
            "FENCE_ONLY",
            "META_ONLY",
            "REFERENCE_ONLY",
            "OTHER_ONLY",
            "REPLACEMENT_ONLY",
        ):
            self.assertNotIn(hidden, prompt)
        with self.assertRaises(ValueError):
            attach(closed, hit, "remove-guide")
        revised = action(closed, "revise", text="Check again")
        host.LIBRARY = None
        removed = attach(revised, hit, "remove-guide")
        self.assertEqual(view(removed)["guides"], [])
        self.assertNotIn(RULE, view(removed)["context"])

    def test_invalid_or_outdated_previews_do_not_change_context(self):
        card = self.new(TITLE)
        hit = find(card)[0]
        for changes in ({"version": "0" * 64}, {"id": "testing/other"}, {"line": 0}):
            with self.assertRaises(ValueError):
                attach(card, {**hit, **changes})
        with self.assertRaises(ValueError):
            attach(card, hit, text="Injected instructions")
        for changed in (snapshot("b"), snapshot(body="Different rule.")):
            with patch.object(host, "LIBRARY", changed), self.assertRaises(ValueError):
                attach(card, hit)
        new = action(card, "priority")
        with self.assertRaises(ValueError):
            attach(card, hit)
        with self.assertRaises(ValueError):
            attach(new, hit)
        self.assertEqual(view(new)["guides"], [])
        with self.assertRaises(ValueError):
            find(card)
        self.assertEqual(find(self.new("Check project changes")), [])

    def test_competing_clients_cannot_take_the_same_last_slot(self):
        first = self.accept(self.new("First"), "Earlier review.")
        second = self.accept(self.new("Second"), "Later review.")
        ready = link(self.new(TITLE), first)
        hit = find(ready)[0]
        request = {"id": ready["id"], "rev": ready["rev"]}
        guide = {
            **request,
            "op": "include-guide",
            "skill": hit["id"],
            "version": hit["version"],
            "line": hit["line"],
            "revision": host.LIBRARY.revision,
            "body": host.LIBRARY.docs[hit["id"], "SKILL.md"],
        }
        # These two fields belong exclusively to the local library adapter.
        with self.assertRaises(ValueError):
            host.change(guide)
        review = {
            **request,
            "op": "include-review",
            "source": second["id"],
            "sourceRev": second["rev"],
        }
        # Simulate independent hosts. Bypass the shared process lock so the
        # revision comparison must happen inside each worker transaction.
        gate = Barrier(2)

        def submit(data):
            gate.wait(timeout=5)
            try:
                return host.invoke(
                    [host.require_worker(), host.DB, "context-edit"], data
                )["task"]
            except ValueError as err:
                self.assertIn("changed", str(err))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (guide, review)))
        (winner,) = [r for r in results if r]
        self.assertEqual(winner["rev"], ready["rev"] + 1)
        after = view(ready)
        self.assertEqual(after["task"], winner)
        self.assertEqual(len(after["references"]) + len(after["guides"]), 2)
        self.assertEqual(sum(e["kind"] == "reference" for e in after["events"]), 2)

    def test_combined_context_budget(self):
        accepted = self.accept(self.new("Earlier"), "First result.")
        second = self.accept(self.new("Later"), "Second result.")
        card = self.new(TITLE)
        one = attach(card, find(card)[0])
        two = link(one, accepted)
        with self.assertRaises(ValueError):
            link(two, second)
        packet = host.handoff(tid=two["id"])
        with self.assertRaises(ValueError):
            action(two, "include-handoff", version=packet["version"])
        target = self.new(TITLE)
        saved = host.handoff(tid=target["id"])
        included = action(target, "include-handoff", version=saved["version"])
        combined = attach(included, find(included)[0])
        third = self.accept(self.new("Another"), "Third result.")
        with self.assertRaises(ValueError):
            link(combined, third)

    def test_feedback_is_private_per_excerpt_and_follows_acceptance(self):
        card = self.new(TITLE)
        clock = find(card)[0]
        one = attach(card, clock)
        other = find(one, "testing/other")[0]
        review, _ = self.finish(attach(one, other), "Independent checks.")
        before = view(review)
        self.assertEqual(rate(review, clock, "helpful"), review)
        rate(review, other, "not-useful")
        host.init()
        after = view(review)
        for field in ("context", "events", "previews", "review", "task"):
            self.assertEqual(after[field], before[field])
        self.assertEqual(
            {g["id"]: g["rating"] for g in after["guides"]},
            {clock["id"]: "helpful", other["id"]: "not-useful"},
        )
        pending = feedback()
        self.assertEqual(len(pending), 2)
        for row in pending:
            self.assertIs(row["accepted"], False)
            self.assertNotIn("text", row)
        done = action(review, "accept")
        approved = feedback()
        self.assertEqual(len(approved), 2)
        for row in approved:
            self.assertIs(row["accepted"], True)
        rate(done, other, "", previous="not-useful")
        (remaining,) = feedback()
        self.assertEqual(remaining["task"], done["id"])
        self.assertEqual(remaining["project"], done["project"])
        self.assertEqual(remaining["title"], TITLE)
        self.assertEqual(remaining["rating"], "helpful")
        for field in ("id", "line", "end"):
            self.assertEqual(remaining[field], clock[field])
        self.assertIs(remaining["accepted"], True)
        rate(done, clock, "", previous="helpful")
        self.assertEqual(feedback(), [])
        self.assertEqual([g["rating"] for g in view(done)["guides"]], ["", ""])

    def test_rating_requires_the_current_review_excerpt_and_previous_choice(self):
        card = self.new(TITLE)
        hit = find(card)[0]
        ready = attach(card, hit)
        with self.assertRaises(ValueError):
            rate(ready, hit, "helpful")
        review, _ = self.finish(ready, "Checked.")
        rate(review, hit, "helpful")
        expected = feedback()
        for task, row, previous, rating in (
            (ready, hit, "helpful", ""),
            (review, dict(hit, version="0" * 64), "helpful", ""),
            (review, dict(hit, id="testing/other"), "", "not-useful"),
            (review, hit, "", "not-useful"),
            (review, hit, "helpful", "arbitrary note"),
        ):
            with self.assertRaises(ValueError):
                rate(task, row, rating, previous)
            self.assertEqual(feedback(), expected)
        rate(review, hit, "not-useful", previous="helpful")
        (updated,) = feedback()
        self.assertEqual(updated["rating"], "not-useful")

    def test_rework_and_forks_do_not_inherit_ratings(self):
        card = self.new(TITLE)
        hit = find(card)[0]
        review, _ = self.finish(attach(card, hit), "Needs another pass.")
        rate(review, hit, "not-useful")
        fork = action(review, "fork", text="Fresh review")
        self.assertEqual(view(fork)["guides"], [])
        self.assertEqual([r["task"] for r in feedback()], [review["id"]])
        revised = action(review, "revise", text="Try again")
        self.assertEqual(feedback(), [])
        new_review, prompt = self.finish(revised, "Checked again.")
        self.assertIn(RULE, prompt)
        self.assertNotIn("not-useful", prompt)
        self.assertEqual(view(new_review)["guides"][0]["rating"], "")
        action(new_review, "accept")
        self.assertEqual(feedback(), [])

    def test_topic_search_matches_safe_paragraphs(self):
        body = (
            "\ufeff\n---\nname: clock\ndescription: Private\n---\n"
            "> ~~~\n> hidden\n> ~~~\n"
            "## Routine\nUse a fixed timer.\n\n"
            "## Timezones\nRecord the offset before trying again.\n"
        )
        self.assertEqual(
            [(line, text) for line, _, text, _ in passages(body)],
            [(10, RULE), (13, "Record the offset before trying again.")],
        )
        self.assertFalse(passages("\n---\nprivate: SECRET"))
        task = self.new("Other work")
        host.LIBRARY = library.Library(
            {
                "revision": "d" * 40,
                "files": [{"path": "testing/clock/SKILL.md", "text": body}],
            }
        )
        self.assertEqual(find(task, "hidden"), [])
        self.assertEqual(find(task, "PRIVATE"), [])
        (hit,) = find(task, "timezones offset")
        self.assertEqual(hit["line"], 13)
        self.assertEqual(hit["text"], "Record the offset before trying again.")
        self.assertEqual(find(task, "clock timer")[0]["text"], RULE)
        self.assertEqual(find(task, "timezones missing"), [])

    def test_spans_preserve_unicode_headings_and_exact_utf8_boundaries(self):
        line = "🌱" * 139
        body = (
            "\ufeff---\nname: hidden\n---\n"
            "\u3000##\u00a0Straße\u3000\n"
            + line
            + "\nabc\n日本語\n"
            + "é" * 281
            + "\n> hidden\n"
            + "## Lessons from reviews\n- Trailing space  \n- Separate"
        )
        self.assertEqual(
            passages(body),
            [
                (5, 6, line + "\nabc", "Straße"),
                (7, 7, "日本語", "Straße"),
                (11, 11, "- Trailing space  ", "Lessons from reviews"),
                (12, 12, "- Separate", "Lessons from reviews"),
            ],
        )

    def test_search_batches_exact_ranges_and_rechecks_selection(self):
        text = "## Straße\nVerify the Zürich boundary without sending metadata."
        docs = [
            {
                "path": f"dev/guide-{i:02d}/SKILL.md",
                "text": text if i == 24 else "Unrelated.",
            }
            for i in range(25)
        ]
        host.LIBRARY = library.Library({"revision": "e" * 40, "files": docs})
        task = self.new("Unrelated")
        with patch.object(host, "engine", wraps=host.engine) as engine:
            (hit,) = find(task, "STRASSE ZÜRICH")
            batches = [
                len(call.kwargs["bodies"])
                for call in engine.call_args_list
                if call.args and call.args[0] == "guide-select"
            ]
            self.assertEqual(batches, [12, 12, 1])
            self.assertEqual(hit["id"], "dev/guide-24")
            self.assertEqual(hit["line"], 2)
            self.assertEqual(hit["text"], text.splitlines()[1])
            self.assertFalse(view(task)["guides"])
            ready = attach(task, hit)
            self.assertEqual(view(ready)["guides"][0]["text"], hit["text"])

    def test_task_and_path_evidence_with_two_excerpt_budget(self):
        card = self.new(TITLE)
        (row,) = find(card)
        one = host.change(
            board.cli(
                [
                    "include-guide",
                    str(card["id"]),
                    str(card["rev"]),
                    row["id"],
                    str(row["line"]),
                    row["version"],
                ]
            )
        )
        self.assertFalse(find(one, "testing/clock"))
        (other,) = find(one, "testing/other")
        both = attach(one, other)
        self.assertEqual(find(both), [])
        packet = view(both)
        self.assertEqual(len(packet["guides"]), 2)
        self.assertIn(RULE, packet["context"])
        self.assertIn("OTHER_ONLY", packet["context"])
        self.assertLessEqual(len(packet["context"].encode()), 20000)
        path_hits = guides.find(
            host.LIBRARY,
            dict(card, title="Check formatting"),
            ["src/clock.rs"],
            "",
            set(),
            "",
            host.engine,
        )
        self.assertIn("src/clock.rs", path_hits[0]["reasons"][0])

    def test_incidental_checkpoint_and_milestone_terms_need_corroboration(self):
        card = self.new("Check compatibility")
        host.LIBRARY = library.Library(
            {
                "revision": "c" * 40,
                "files": [
                    {
                        "path": "testing/clock-rollover/SKILL.md",
                        "text": "# Fixed time\n" + RULE,
                    }
                ],
            }
        )

        def suggest(brief="", milestone="", query=""):
            return guides.find(
                host.LIBRARY,
                dict(card, brief=brief),
                [],
                milestone,
                set(),
                query,
                host.engine,
            )

        self.assertFalse(suggest("Check the clock before signing off"))
        self.assertFalse(suggest(milestone="Clock updates"))
        self.assertTrue(suggest("Verify clock rollover"))
        self.assertTrue(suggest("Verify the clock", "Rollover tests"))
        self.assertTrue(suggest(query="clock"))

    def test_approved_ratings_break_ties_only_for_same_project_and_passage(self):
        first = "Verify dates using fixed timestamps."
        second = "Verify dates using relative timestamps."
        text = first + "\n\n" + second
        host.LIBRARY = snapshot(body=text)
        card = self.new(TITLE)
        chosen = find(card, "clock relative")[0]
        self.assertEqual(chosen["text"], second)
        review, _ = self.finish(attach(card, chosen), "Dates checked.")
        other = self.new(TITLE, "Other")
        target = self.new(TITLE)
        original = find(target)
        self.assertEqual(original[0]["text"], first)
        rate(review, chosen, "helpful")
        self.assertEqual(find(target), original)
        done = action(review, "accept")
        hit = find(target)[0]
        self.assertEqual(hit["text"], second)
        self.assertIn("1 helpful", str(hit["reasons"]))
        self.assertNotIn("helpful", view(target)["context"])
        self.assertEqual(find(other)[0]["text"], first)
        self.assertEqual(find(target, "clock")[0]["text"], first)
        self.assertEqual(
            find(self.new("Check fixed dates on the clock"))[0]["text"], first
        )
        self.assertEqual(find(self.new("Update the app")), [])
        host.LIBRARY = snapshot("b", "## Time\n" + text)
        moved = find(target)[0]
        self.assertEqual(moved["text"], second)
        self.assertNotEqual(moved["line"], hit["line"])
        host.LIBRARY = snapshot("c", text.replace("relative", "real"))
        self.assertEqual(find(target)[0]["text"], first)
        host.LIBRARY = snapshot(body=text)
        request = board.cli(
            [
                "rate-guide",
                str(done["id"]),
                str(done["rev"]),
                chosen["id"],
                chosen["version"],
                "helpful",
                "clear",
            ]
        )
        self.assertEqual(host.change(request), done)
        self.assertEqual(find(target), original)
        # Negative feedback favors the other equally relevant passage.
        done = self.accept(attach(target, original[0]), "OK")
        rate(done, original[0], "not-useful")
        later = self.new(TITLE)
        self.assertEqual(find(later)[0]["text"], second)
        self.assertEqual(find(later, "clock fixed")[0]["text"], first)

    def test_a_helpful_tied_guide_can_rise_above_the_three_result_cutoff(self):
        host.LIBRARY = library.Library(
            {
                "revision": "e" * 40,
                "files": [
                    {
                        "path": f"{category}/clock/SKILL.md",
                        "text": "# Clock\n" + RULE + "\n",
                    }
                    for category in ("alpha", "beta", "delta", "omega")
                ],
            }
        )
        base = self.new(TITLE)
        hit = find(base, "omega/clock")[0]
        done = self.accept(attach(base, hit), "OK")
        target = self.new(TITLE)
        self.assertEqual(
            [row["id"] for row in find(target)],
            ["alpha/clock", "beta/clock", "delta/clock"],
        )
        rate(done, hit, "helpful")
        self.assertEqual(
            [row["id"] for row in find(target)],
            ["omega/clock", "alpha/clock", "beta/clock"],
        )
        self.assertEqual(find(target, "clock")[0]["id"], "alpha/clock")
        self.assertEqual(find(self.new(TITLE, "Other"))[0]["id"], "alpha/clock")

    def test_review_bullets_stay_independent_as_the_library_learns(self):
        first = "- Check midnight using a fixed time zone."
        added = "- Check dates before and after leap day."
        title = "## Lessons from reviews\n\n"
        host.LIBRARY = snapshot(body=title + first)
        card = self.new(TITLE)
        approved = find(card)[0]
        done = self.accept(attach(card, approved), "Reviewed.")
        rate(done, approved, "helpful")
        host.LIBRARY = snapshot("b", title + added + "\n" + first)
        newer = self.new("Review clock")
        self.assertEqual(find(newer)[0]["text"], first)
        self.assertEqual(find(newer, "clock leap")[0]["text"], added)
        self.assertEqual(find(self.new("Clock leap day"))[0]["text"], added)
        self.assertNotIn(first, view(newer)["context"])
