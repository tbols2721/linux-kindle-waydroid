"""Parse tracked code without importing scripts or executing their entry points."""
import os
from pathlib import Path
import re
import subprocess
import ast
import sys
import json

def run(*args):
    return subprocess.check_output(args)
def paths():
    for record in run("git","ls-files","--stage","-z").split(b"\0"):
        if not record: continue
        meta,path=record.split(b"\t",1)
        mode=meta.split()[0]
        if mode in (b"100644",b"100755"):
            yield Path(os.fsdecode(path))
def main():
    py, shells = [], []
    for path in paths():
        with path.open("rb") as f:
            first=f.readline(512)
        if path.suffix==".py" or first.startswith(b"#!") and b"python" in first:
            ast.parse(path.read_bytes(), filename=str(path))
            py.append(str(path))
        elif path.suffix==".sh" or first.startswith(b"#!") and re.search(rb"(?:/|\s)(?:ba)?sh(?:\s|$)",first):
            shell="sh" if re.search(rb"#!/bin/sh(?:\s|$)",first) else "bash"
            subprocess.run([shell,"-n",str(path)],check=True)
            subprocess.run(["shellcheck","--severity=error","--shell",shell,str(path)],check=True)
            shells.append(str(path))
    if py:
        subprocess.run(["uvx","--from","ruff==0.17.4","ruff","check","--isolated",
                        "--select","S102,S307,S602,S605","--output-format","concise",*py], check=True)
    print(f"{len(py)} Python files parsed and checked; {len(shells)} shell scripts parsed and checked.")
    if not py and not shells:
        raise ValueError("No code parsed")
if __name__ == "__main__":
    main()
