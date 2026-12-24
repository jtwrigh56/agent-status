#!/usr/bin/env python3
"""Update status.json for the Mission Control page and (optionally) publish it.

  status.py set <agent> <working|idle|paused|blocked> "<task>" [--note "..."] [--log "..."]
  status.py log "<text>" [--who NAME]
  status.py waiting "<item>" "<item>" ...      # replaces the Waiting-on-you list
  status.py coordinator <online|paused>
  status.py push [file]                       # upload status.json (or another file) to GitHub via Composio
  status.py spend <service> <calls> [--usd X] [--seconds S] [--credits N]   # add paid generation calls (gemini|elevenlabs|davinci)
  status.py subs                              # copy AI plan names + renewal dates (no amounts) from ../ai-subscriptions/known_plans.json
  status.py goal "<goal>" "<item>" <done|doing|next|waiting>  # set one roadmap item (adds it if new)
  status.py progress                          # recompute review stats (+ chapters) from the mission's repo
  status.py mission "<name>" <repo-path> [--kind K] [--chapters]   # start a new mission; archives the current one

Agents: gurb, girb, frob, frib, pixie, dj.
"""
import json, os, re, glob, subprocess, sys, base64
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "status.json")
CONF = os.path.join(HERE, "publish.json")   # {"owner": "...", "repo": "...", "branch": "main"}
COMPOSIO = os.environ.get("COMPOSIO", os.path.expanduser("~/.local/bin/composio"))
AGENTS = {"gurb": "Gurb", "girb": "Girb", "frob": "Frob", "frib": "Frib", "pixie": "Pixie", "dj": "DJ"}
STATES = {"working", "idle", "paused", "blocked"}
LOG_KEEP = 40
REPO = os.path.join(os.path.dirname(HERE), "my-game")
GOAL_STATES = {"done", "doing", "next", "waiting"}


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


def blocking_count(text):
    m = re.search(r"(?ms)^## Blocking[^\n]*\n(.*?)(?=^## |\Z)", text)
    if not m:
        return 0
    body = m.group(1)
    if re.search(r"(?i)^\s*(none|no blocking)", body.strip()):
        return 0
    items = re.findall(r"(?m)^(?:\d+\.|###|- \*\*|\*\*\d)", body)
    return len(items) or (1 if body.strip() else 0)


def git_log(repo):
    r = subprocess.run(["git", "-C", repo, "log", "--format=%ad\t%s", "--date=short"], capture_output=True, text=True)
    return [l.split("\t", 1) for l in r.stdout.splitlines() if "\t" in l]


def progress(repo, with_chapters=True):
    units = {}
    for f in glob.glob(os.path.join(repo, "docs", "reviews", "*.md")):
        m = re.match(r"(code|story)-(.+)-r(\d+)\.md$", os.path.basename(f))
        if not m:
            continue
        kind, unit, rnd = m.group(1), m.group(2), int(m.group(3))
        text = open(f, encoding="utf-8", errors="replace").read()
        v = re.search(r"(?mi)^\**verdict:?\**\s*\**\s*([A-Z][A-Z ]+)", text)
        verdict = (v.group(1).strip() if v else "").upper()
        u = units.setdefault((kind, unit), {"rounds": 0, "final": "", "blocking": 0})
        u["blocking"] += blocking_count(text)
        if rnd >= u["rounds"]:
            u["rounds"], u["final"] = rnd, verdict
    stats = {}
    for kind, maker, reviewer in (("story", "Gurb", "Girb"), ("code", "Frob", "Frib")):
        us = [u for (k, _), u in units.items() if k == kind]
        appr = [u for u in us if u["final"].startswith("APPROVED")]
        stats[kind] = {"maker": maker, "reviewer": reviewer, "units": len(us), "approved": len(appr),
                       "first_time": sum(1 for u in appr if u["rounds"] == 1),
                       "rounds": sum(u["rounds"] for u in us),
                       "blocking": sum(u["blocking"] for u in us)}
    log = git_log(repo)
    approved = [(d, s) for d, s in log if re.match(r"(story|feat): \S+ approved", s)]
    chapters = []
    names = {}
    for (k, unit) in units:
        m = re.match(r"ch(\d\d)_(.+)", unit)
        if k == "story" and m and not m.group(2).startswith(("comments", "dm")):
            names.setdefault(m.group(1), m.group(2).replace("_", " "))
    scripts = os.path.join(repo, "docs", "story", "scripts")
    for n in (range(1, 10) if with_chapters else []):
        c = f"{n:02d}"
        written = bool(glob.glob(os.path.join(scripts, f"ch{c}_*.json")))
        s_ok = any(re.match(rf"story: ch{c}_\S+ approved", s) for _, s in approved)
        p_ok = any(re.match(rf"feat: ch{c}_\S+ approved", s) for _, s in approved)
        chapters.append({"n": n, "name": names.get(c, ""), "written": written, "approved": s_ok, "playable": p_ok})
    return {"computed": now(), "stats": stats, "chapters": chapters, "approved_units": len(approved),
            "recent": [{"date": d, "text": s} for d, s in approved[:6]],
            "first_date": approved[-1][0] if approved else None}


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
    elif cmd == "spend":
        usd, secs, cr = opt(args, "--usd"), opt(args, "--seconds"), opt(args, "--credits")
        sp = d.setdefault("spend", {}).setdefault(args[0], {"calls": 0})
        sp["calls"] = sp.get("calls", 0) + int(args[1])
        if usd:
            sp["usd"] = round(sp.get("usd", 0) + float(usd), 2)
        if secs:
            sp["seconds"] = round(sp.get("seconds", 0) + float(secs), 1)
        if cr:
            sp["credits_used"] = round(sp.get("credits_used", 0) + float(cr), 1)
    elif cmd == "goal":
        goal, item, st = args[0], args[1], args[2]
        if st not in GOAL_STATES:
            sys.exit(f"state must be one of {sorted(GOAL_STATES)}")
        goals = d.setdefault("roadmap", [])
        g = next((x for x in goals if x["name"] == goal), None)
        if not g:
            g = {"name": goal, "items": []}
            goals.append(g)
        it = next((x for x in g["items"] if x["t"] == item), None)
        if it:
            it["s"] = st
        else:
            g["items"].append({"t": item, "s": st})
    elif cmd == "subs":
        src = os.path.join(os.path.dirname(HERE), "ai-subscriptions", "known_plans.json")
        with open(src) as f:
            plans = json.load(f)
        # public page: names, plan tier and renewal dates only, never amounts or notes
        d["subscriptions"] = [{"name": k["name"], "plan": k.get("plan", ""), "next": k.get("next"),
                               "every_months": k.get("every_months")} for k in plans]
    elif cmd == "progress":
        m = d.get("mission") or {}
        repo = os.path.normpath(os.path.join(HERE, m["repo"])) if m.get("repo") else REPO
        d["progress"] = progress(args[0] if args else repo, m.get("chapters", False))
    elif cmd == "mission":
        kind, chapters = opt(args, "--kind"), "--chapters" in args
        args = [a for a in args if a != "--chapters"]
        old = d.get("mission")
        if old:
            p = d.get("progress") or {}
            st = p.get("stats") or {}
            d.setdefault("past_missions", []).insert(0, {
                "name": old["name"], "kind": old.get("kind"), "started": old.get("started"),
                "ended": now()[:10], "approved_units": p.get("approved_units", 0),
                "blocking": sum(x.get("blocking", 0) for x in st.values()),
                "usd": round(sum(x.get("usd", 0) for x in (d.get("spend") or {}).values()), 2)})
            add_log(d, f"Mission complete: {old['name']}")
        d["mission"] = {"name": args[0], "repo": os.path.relpath(os.path.abspath(args[1]), HERE),
                        "kind": kind, "started": now()[:10], "chapters": chapters}
        for k in ("progress", "roadmap", "spend"):
            d.pop(k, None)
        add_log(d, f"New mission: {args[0]}")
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
