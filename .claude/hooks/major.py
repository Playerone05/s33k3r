"""python .claude/hooks/major.py <base commit>  — which files in this change are MAJOR ones?"""
import fnmatch
import subprocess
import sys

from guard import protected

names = subprocess.run(["git", "diff", "--name-only", f"{sys.argv[1]}...HEAD"], capture_output=True, text=True, check=True)
hits = [n for n in names.stdout.splitlines() if any(fnmatch.fnmatch(n, p) for p in protected())]
if hits:
    print("## MAJOR change: read before you merge\n\nThis touches trading rules, the Proof record, the model or safety settings:\n")
    print("\n".join(f"- `{h}`" for h in hits))
else:
    print("## Normal change\n\nNo trading rules, Proof, model or safety files are touched.")
