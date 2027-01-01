import json
from pathlib import Path
import runpy
import tempfile
import unittest

SARIF = runpy.run_path(str(Path(__file__).with_name("check-sarif.py")))["sarif"]

class Gates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def report(self, severity="6.9", results=True):
        return {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "CodeQL"}, "extensions": [
            {"rules": [{"id": "sample/rule", "properties": {"security-severity": severity}}]}]},
            "results": [{"ruleId": "sample/rule", "level": "warning"}] if results else []}]}

    def scan(self, doc):
        (self.folder / "result.sarif").write_text(json.dumps(doc))
        SARIF(self.folder)

    def test_sarif_empty_results(self):
        self.scan(self.report(results=False))

    def test_sarif_nonblocking_finding(self):
        self.scan(self.report())

    def test_sarif_high_warning(self):
        with self.assertRaises(ValueError):
            self.scan(self.report("7.0"))

    def test_sarif_no_report(self):
        with self.assertRaises(ValueError):
            SARIF(self.folder)

    def test_sarif_malformed(self):
        with self.assertRaises(ValueError):
            self.scan({"version": "2.1.0", "runs": []})

    def test_sarif_missing_rule(self):
        doc = self.report()
        doc["runs"][0]["results"][0]["ruleId"] = "not-analyzed"
        with self.assertRaises(ValueError):
            self.scan(doc)

    def test_sarif_failing_invocation(self):
        doc = self.report()
        doc["runs"][0]["invocations"] = [{"executionSuccessful": False}]
        with self.assertRaises(ValueError):
            self.scan(doc)


if __name__ == "__main__":
    unittest.main()
