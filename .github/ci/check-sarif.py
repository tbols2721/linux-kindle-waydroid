"""Fail closed on missing analysis, errors, or security severity >= 7."""
import json
import math
import re
import sys
from pathlib import Path

def require(value, message):
    if not value:
        raise ValueError(message)


def resolve(items, index, field, value):
    """Find one descriptor by explicit index or an unambiguous identifier."""
    require(isinstance(items,list), "invalid SARIF descriptor list")
    if index is not None:
        require(type(index) is int and 0 <= index < len(items), "invalid SARIF reference index")
        item=items[index]
        require(value is None or item.get(field)==value, "inconsistent SARIF reference")
        return item
    require(isinstance(value,str) and bool(value), "missing SARIF descriptor identifier")
    matches=[item for item in items if item.get(field)==value]
    require(len(matches)==1, "unknown or ambiguous SARIF reference")
    return matches[0]


def index_value(value):
    require(type(value) is int and value >= -1, "invalid SARIF reference index")
    return None if value == -1 else value


def rule_for(tool,result):
    # SARIF 2.1.0 §§3.27.7, 3.52 and 3.54: default to the driver unless
    # an explicit toolComponent index/GUID identifies a query-pack extension.
    driver=tool["driver"]
    extensions=tool.get("extensions",[])
    ref=result.get("rule",{})
    component_ref=ref.get("toolComponent",{})
    component_index=index_value(component_ref.get("index",-1))
    component_guid=component_ref.get("guid")
    if component_index is not None:
        component=resolve(extensions,component_index,"guid",component_guid)
    elif component_guid is not None:
        component=resolve([driver,*extensions],None,"guid",component_guid)
    else:
        component=driver
    require("name" not in component_ref or component_ref["name"]==component.get("name"),
            "inconsistent SARIF component name")
    result_id=result.get("ruleId")
    ref_id=ref.get("id",result_id)
    require(result_id is None or result_id==ref_id, "inconsistent SARIF rule ID")
    result_index=index_value(result.get("ruleIndex",-1))
    ref_index=index_value(ref.get("index",result.get("ruleIndex",-1)))
    require(result_index is None or result_index==ref_index, "inconsistent SARIF rule index")
    guid=ref.get("guid")
    rules=component.get("rules",[])
    if ref_index is not None or guid is not None:
        rule=resolve(rules,ref_index,"guid",guid)
        if ref_id is not None and rule["id"]!=ref_id:
            require(isinstance(ref_id,str) and ref_id.rpartition("/")[0]==rule["id"],
                    "inconsistent SARIF rule descriptor ID")
    else:
        rule=resolve(rules,None,"id",ref_id)
    return rule


def severity_for(rule):
    props=rule.get("properties",{})
    if "security-severity" not in props:
        return None
    raw=props["security-severity"]
    require(not isinstance(raw,bool), "invalid severity")
    severity=float(raw)
    require(math.isfinite(severity) and 0 <= severity <= 10, "invalid severity")
    return severity


def checked_level(level):
    require(isinstance(level,str) and level in {"none","note","warning","error"},
            "invalid SARIF level")
    return level


def effective_level(run, result, rule):
    """SARIF 2.1.0 §3.27.10: explicit, invocation override, descriptor default, warning."""
    kind=result.get("kind","fail")
    require(isinstance(kind,str) and kind in {"fail","pass","open","informational","notApplicable","review"},
            "invalid SARIF result kind")
    if "level" in result:
        level=checked_level(result["level"])
        # Incorrect kind/level combinations are malformed; never let an error
        # masquerade as a successful or inapplicable result.
        require((kind=="fail" and level!="none") or (kind!="fail" and level=="none"),
                "inconsistent SARIF result kind and level")
        return level
    if kind!="fail":
        return "none"
    # A provenance index explicitly ties this result to its invocation.
    invocation_index=index_value(result.get("provenance",{}).get("invocationIndex",-1))
    if invocation_index is not None:
        invocations=run.get("invocations",[])
        require(isinstance(invocations,list) and invocation_index<len(invocations),
                "invalid SARIF invocation index")
        inv=invocations[invocation_index]
        overrides=inv.get("ruleConfigurationOverrides",[])
        require(isinstance(overrides,list),"invalid SARIF configuration overrides")
        matched=[]
        for override in overrides:
            target=rule_for(run["tool"],{"rule":override["descriptor"]})
            config=override["configuration"]
            require(isinstance(config,dict),"invalid SARIF rule configuration")
            if "level" in config:
                checked_level(config["level"])
            if target is rule:
                matched.append(config)
        require(len(matched)<=1,"ambiguous SARIF configuration override")
        if matched and "level" in matched[0]:
            level=checked_level(matched[0]["level"])
            require(level!="none","invalid failing-result override level")
            return level
    default=rule.get("defaultConfiguration",{})
    require(isinstance(default,dict),"invalid SARIF default configuration")
    level=checked_level(default.get("level","warning"))
    require(level!="none","invalid failing-result default level")
    return level


def sarif(folder):
    reports = sorted(folder.rglob("*.sarif"))
    require(reports, "missing CodeQL SARIF")
    result_count = high = runs = 0
    for report in reports:
        document = json.loads(report.read_bytes())
        require(document.get("version") == "2.1.0", "invalid SARIF version")
        require(isinstance(document.get("runs"),list) and document["runs"], "missing analysis runs")
        for run in document["runs"]:
            tool=run["tool"]
            require(tool["driver"]["name"]=="CodeQL", "unexpected analysis tool")
            descriptors=[rule for component in [tool["driver"],*tool.get("extensions",[])]
                         for rule in component.get("rules",[])]
            scores=[severity_for(rule) for rule in descriptors]
            require(any(score is not None for score in scores), "missing security rule metadata")
            for inv in run.get("invocations",[]):
                require(inv.get("executionSuccessful",True), "unsuccessful analysis")
                for field in ("toolExecutionNotifications","toolConfigurationNotifications"):
                    require(not any(n.get("level")=="error" for n in inv.get(field,[])), "scanner error")
            require(isinstance(run.get("results"),list), "missing CodeQL results")
            for result in run["results"]:
                rule=rule_for(tool,result)
                severity=severity_for(rule)
                tags=rule.get("properties",{}).get("tags",[])
                require(severity is not None or "security" not in tags, "missing severity for security result")
                # Error-level results always block; pass/notApplicable cannot conceal an error.
                level=effective_level(run,result,rule)
                if result.get("kind") in {"pass","notApplicable"} and level != "error":
                    continue
                result_count += 1
                if (severity is not None and severity>=7) or level=="error":
                    high += 1
                    # Do not reflect untrusted messages or source snippets into logs.
                    for loc in result.get("locations",[]):
                        physical=loc.get("physicalLocation",{})
                        uri=physical.get("artifactLocation",{}).get("uri","")
                        line=physical.get("region",{}).get("startLine")
                        if (isinstance(uri,str) and re.fullmatch(r"[A-Za-z0-9_.@/%+\-]{1,500}",uri)
                                and not uri.startswith("/") and type(line) is int and line>0
                                and re.fullmatch(r"[A-Za-z0-9._/\-]+",rule["id"])):
                            print(f"Blocking CodeQL rule {rule['id']} at {uri}:{line}")
            runs += 1
    require(runs, "missing CodeQL run")
    print(f"CodeQL: {runs} runs; {result_count} reported results; {high} blocking.")
    require(high == 0, "high-severity or error-level static findings")


if __name__ == '__main__':
    sarif(Path(sys.argv[1]))
