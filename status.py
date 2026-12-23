#!/usr/bin/env python3
"""Update status.json for the Mission Control page and (optionally) publish it.

  status.py set <agent> <working|idle|paused|blocked> "<task>" [--note "..."] [--log "..."]
  status.py log "<text>" [--who NAME]
  status.py waiting "<item>" "<item>" ...      # replaces the Waiting-on-you list
  status.py coordinator <online|paused>
  status.py push [file]                       # upload status.json (or another file) to GitHub via Composio

Agents: gurb, girb, frob, frib, glorb, zorb.
"""
import json, os, subprocess, sys, base64
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "status.json")
CONF = os.path.join(HERE, "publish.json")   # {"owner": "...", "repo": "...", "branch": "main"}
COMPOSIO = os.environ.get("COMPOSIO", os.path.expanduser("~/.local/bin/composio"))
AGENTS = {"gurb": "Gurb", "girb": "Girb", "frob": "Frob", "frib": "Frib", "glorb": "Glorb", "zorb": "Zorb"}
STATES = {"working", "idle", "paused", "blocked"}
LOG_KEEP = 40


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load():
    try:
        with open(PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"updated": now(), "coordinator": "online",
                "agents": {a: {"state": "idle", "task": "", "since": now()} for a in AGENTS},
                "waiting_on_you": [], "log": []}


def save(d):
    d["updated"] = now()
    with open(PATH, "w") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
        f.write("\n")


def add_log(d, text, who=None):
    d.setdefault("log", []).insert(0, {"at": now(), "who": who, "text": text})
    d["log"] = d["log"][:LOG_KEEP]


def opt(args, name):
    if name in args:
        i = args.index(name)
        val = args[i + 1]
        del args[i:i + 2]
        return val
    return None


def composio(slug, payload):
    r = subprocess.run([COMPOSIO, "execute", slug, "-d", "-"], input=json.dumps(payload),
                       capture_output=True, text=True, stdin=None)
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"successful": False, "error": (r.stdout + r.stderr)[-600:]}


def push(path="status.json"):
    with open(CONF) as f:
        c = json.load(f)
    with open(os.path.join(HERE, path), "rb") as f:
        content = base64.b64encode(f.read()).decode()
    got = composio("GITHUB_GET_REPOSITORY_CONTENT",
                   {"owner": c["owner"], "repo": c["repo"], "path": path, "ref": c.get("branch", "main")})
    sha = None
    if got.get("successful"):
        def find(o):
            if isinstance(o, dict):
                if isinstance(o.get("sha"), str):
                    return o["sha"]
                for v in o.values():
                    s = find(v)
                    if s:
                        return s
            return None
        sha = find(got.get("data"))
    payload = {"owner": c["owner"], "repo": c["repo"], "path": path,
               "message": "update " + path, "content": content, "branch": c.get("branch", "main")}
    if sha:
        payload["sha"] = sha
    res = composio("GITHUB_CREATE_OR_UPDATE_FILE_CONTENTS", payload)
    print("pushed" if res.get("successful") else f"push failed: {str(res.get('error'))[:400]}")
    return 0 if res.get("successful") else 1


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    d = load()
    if cmd == "set":
        note, logtxt = opt(args, "--note"), opt(args, "--log")
        agent, state, task = args[0].lower(), args[1], (args[2] if len(args) > 2 else "")
        if agent not in AGENTS or state not in STATES:
            sys.exit(f"agent must be one of {list(AGENTS)}, state one of {sorted(STATES)}")
        a = d["agents"].setdefault(agent, {})
        if a.get("state") != state or a.get("task") != task:
            a["since"] = now()
        a.update({"state": state, "task": task})
        if note is not None:
            a["note"] = note
        elif "note" in a and state == "idle":
            a.pop("note")
        if logtxt:
            add_log(d, logtxt, AGENTS[agent])
    elif cmd == "log":
        who = opt(args, "--who")
        add_log(d, args[0], who)
    elif cmd == "waiting":
        d["waiting_on_you"] = list(args)
    elif cmd == "coordinator":
        d["coordinator"] = args[0]
    elif cmd == "push":
        return push(args[0] if args else "status.json")
    else:
        print(__doc__)
        return 2
    save(d)
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
