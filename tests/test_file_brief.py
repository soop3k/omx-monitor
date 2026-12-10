import json
import unittest
from unittest.mock import patch, MagicMock

from monitor.brief import evidence, file_facts, request_summary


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
