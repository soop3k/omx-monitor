import json
import unittest
from unittest.mock import patch, MagicMock

from monitor.brief import Briefs, evidence, file_facts, request_summary, current_description


class FileBriefTest(unittest.TestCase):
    def test_only_bounded_file_metadata_is_sent(self):
        agent = {"progress": {"activity": {"edits": [
            {"path": "/private/project/backend/api.py", "operation": "update",
             "time": "now", "outcome": "reported_success", "added": 4, "removed": 2,
             "raw_diff": "PRIVATE_SOURCE_CODE"},
        ]}}}
        facts = evidence(agent)
        self.assertEqual(facts["edits"][0]["file"], "api.py")
        self.assertNotIn("/private/project", json.dumps(facts))
        self.assertNotIn("PRIVATE_SOURCE_CODE", json.dumps(facts))
        self.assertEqual(file_facts(agent)[0]["path"], "/private/project/backend/api.py")

    def test_ai_file_descriptions_must_match_known_ids(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "goal": "Integracja API", "current": "Implementuje retry.",
                "file_summaries": [
                    {"id": "0", "description": "Obsługa ponawiania."},
                    {"id": "999", "description": "Invented file"},
                ],
            })}}],
        }).encode()
        with patch("monitor.brief.urlopen", return_value=response):
            result = request_summary({"model": "test", "api_key": "test"}, {
                "edits": [{"id": "0", "file": "api.py"}],
            })
        self.assertEqual(result["file_summaries"], {"0": "Obsługa ponawiania."})


    def test_patch_symbols_and_ranked_evidence(self):
        from monitor.file_edits import patch_changes
        changes = patch_changes(
            "*** Begin Patch\n*** Update File: api.py\n@@ def fetch_market():\n"
            "-def old_retry():\n+def retry_request():\n+    return 'PRIVATE_LITERAL'\n*** End Patch"
        )
        self.assertEqual(changes[0]["symbols"], ["fetch_market", "old_retry", "retry_request"])
        agent = {"progress": {"activity": {"edits": [
            {"path": "tiny.py", "operation": "update", "added": 1, "removed": 0},
            changes[0],
            {"path": "uncertain.py", "operation": "possible", "added": 100},
        ]}}}
        facts = evidence(agent)
        self.assertEqual([item["file"] for item in facts["edits"]], ["api.py", "tiny.py", "uncertain.py"])
        self.assertEqual(facts["edits"][0]["symbols"], changes[0]["symbols"])
        self.assertNotIn("PRIVATE_LITERAL", json.dumps(facts))

    def test_current_summary_describes_phase_not_log_audit(self):
        audit = "Zarejestrowano jedynie żądania odczytu plików kontekstowych; brak dowodów na ich odczyt."
        facts = {"current_actions": [{"kind": "inspect", "outcome": "requested"}]}
        result = current_description(audit, facts)
        self.assertIn("analizę kontekstu", result)
        self.assertNotIn("brak dowodów", result)
        self.assertEqual(current_description("Implementuje filtry historii zadań.", facts),
                         "Implementuje filtry historii zadań.")
        self.assertEqual(current_description(audit, {}), "Przygotowuje się do realizacji przypisanego zadania.")

    def test_current_evidence_excludes_polling_and_preserves_outcome(self):
        facts = evidence({"display_status": "working", "progress": {"activity": {
            "current": [{"kind": "inspect", "files": ["context.md"], "outcome": "requested", "time": "now"}],
            "timeline": [{"kind": "inspect", "outcome": "requested"}, {"kind": "poll"}],
        }}})
        self.assertEqual(facts["status"], "working")
        self.assertEqual(facts["current_actions"][0]["outcome"], "requested")
        self.assertEqual(len(facts["actions"]), 1)

    def test_unchanged_cached_summary_does_not_expire(self):
        monitor = Briefs()
        monitor.config = {"model": "test", "api_key": "test"}
        monitor.busy = True
        agent = {"id": "agent", "display_status": "working", "task": "Implement API", "last": 20}
        monitor.cache["agent"] = {
            "goal": "Implementacja API", "current": "Weryfikuje filtry.",
            "time": 1, "last": 20, "goal_key": "Implement API",
        }
        with patch("monitor.brief.time.time", return_value=500):
            monitor.enrich([{"active": True, "agents": [agent]}])
            self.assertEqual(agent["brief"]["current"], "Weryfikuje filtry.")
            self.assertFalse(agent["brief_pending"])
            agent["last"] = 21
            monitor.enrich([{"active": True, "agents": [agent]}])
            self.assertEqual(agent["brief"]["goal"], "Implementacja API")
            self.assertNotIn("current", agent["brief"])
            agent["task"] = "Build UI"
            monitor.enrich([{"active": True, "agents": [agent]}])
            self.assertNotIn("brief", agent)
