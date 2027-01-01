"""Fail closed on missing analysis, errors, or security severity >= 7."""
import json
import math
import sys
from pathlib import Path

def require(value, message):
    if not value:
        raise ValueError(message)


def sarif(folder):
    reports = sorted(folder.rglob("*.sarif"))
    require(reports, "missing CodeQL SARIF")
    result_count = high = runs = 0
    for report in reports:
        document = json.loads(report.read_bytes())
        require(document.get("version") == "2.1.0", "invalid SARIF version")
        for run in document["runs"]:
            tool = run["tool"]
            require(tool["driver"]["name"] == "CodeQL", "unexpected analysis tool")
            rules = {}
            for component in [tool["driver"], *tool.get("extensions", [])]:
                for rule in component.get("rules", []):
                    if "security-severity" in rule.get("properties", {}):
                        severity = float(rule["properties"]["security-severity"])
                        require(math.isfinite(severity) and 0 <= severity <= 10, "invalid severity")
                        rules[rule["id"]] = severity
                    elif rule["id"] not in rules:
                        rules[rule["id"]] = None
            require(any(v is not None for v in rules.values()), "missing security rule metadata")
            for inv in run.get("invocations", []):
                require(inv.get("executionSuccessful", True), "unsuccessful analysis")
                require(not any(n.get("level") == "error" for n in inv.get("toolExecutionNotifications", [])), "scanner error")
            for result in run["results"]:
                if result.get("kind") in {"pass", "notApplicable"}:
                    continue
                rule = result.get("ruleId") or result.get("rule", {}).get("id")
                require(rule in rules, "unknown rule in analysis")
                result_count += 1
                if (rules[rule] is not None and rules[rule] >= 7) or result.get("level") == "error":
                    high += 1
                    for location in result.get("locations", []):
                        physical = location.get("physicalLocation", {})
                        print(f"Blocking rule {rule} at {physical.get('artifactLocation',{}).get('uri','?')}:{physical.get('region',{}).get('startLine','?')}")
            runs += 1
    require(runs, "missing CodeQL run")
    print(f"CodeQL: {runs} runs; {result_count} reported results; {high} blocking.")
    require(high == 0, "high-severity or error-level static findings")


if __name__ == '__main__':
    sarif(Path(sys.argv[1]))
