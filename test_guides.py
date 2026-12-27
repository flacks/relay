"""Private library suggestions on a disposable board and simulated worker."""

import unittest
from unittest.mock import patch

import guides
import host
import library
import test_retrieval as fixtures
from test_retrieval import action, link, view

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


def find(card, query=""):
    return host.find_guides(card["id"], card["rev"], query)


def attach(card, row, op="include-guide", **kw):
    return action(
        card, op, version=row["version"], skill=row["id"], line=row["line"], **kw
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

    def test_topic_search_matches_safe_paragraphs(self):
        body = (
            "\ufeff\n---\nname: clock\ndescription: Private\n---\n"
            "> ~~~\n> hidden\n> ~~~\n"
            "## Routine\nUse a fixed timer.\n\n"
            "## Timezones\nRecord the offset before trying again.\n"
        )
        self.assertEqual(
            [(line, text) for line, _, text, _ in guides.passages(body)],
            [(10, RULE), (13, "Record the offset before trying again.")],
        )
        self.assertFalse(list(guides.passages("\n---\nprivate: SECRET")))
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

    def test_task_and_path_evidence_with_two_excerpt_budget(self):
        card = self.new(TITLE)
        (row,) = find(card)
        one = host.change(
            host.cli(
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
