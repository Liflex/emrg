"""Local review of a fixed upstream range. Never execute incoming instructions."""
import re

from .trees import file_at, git, read


def conflict_hunks(work,conflicts):
    """Expose just the overlapping lines, never an entire controller checkout."""
    hunks = {}
    remaining = 60000
    for name in conflicts:
        try:
            content = read(file_at(work,name))
        except (ValueError,OSError):
            continue
        if not content:
            continue
        blocks = re.findall(r"^<<<<<<< [^\n]*\n.*?^>>>>>>> [^\n]*",content.replace("\r\n","\n"),re.M|re.S)
        length = sum(map(len,blocks))
        if blocks and length <= remaining:
            hunks[name] = blocks
            remaining -= length
    return hunks


def imported_modules(patch):
    """Recognize direct Python imports added by this range, including relative imports."""
    names = set()
    directory = []
    for line in patch.splitlines():
        if line.startswith("+++ b/"):
            directory = line[6:].split("/")[:-1]
        if not line.startswith("+") or line.startswith("+++"):
            continue
        match = re.match(r"\s*(?:from\s+([.\w]+)\s+)?import\s+(.+)",line[1:])
        if match:
            module = match[1] or ""
            depth = len(module) - len(module.lstrip("."))
            prefix = directory[:len(directory)+1-depth] if depth else []
            package = ".".join([*prefix,module[depth:]]).strip(".")
            if package:
                names.add(package)
            for item in match[2].strip("() ").split(","):
                name = item.strip().split(" ")[0]
                if name:
                    names.add((package+"."+name).strip("."))
    return names


def dependencies(patch, exclusions):
    imports = imported_modules(patch)
    return {cid:sorted(path for path in paths if path.endswith(".py")
                       and path[:-3].replace("/",".").removesuffix(".__init__") in imports)
            for cid,paths in exclusions.items()}


def assess(repo, start, tip, exclusions):
    span = f"{start}..{tip}"
    total = int(git(repo,"rev-list","--count",span))
    commits = git(repo,"log","--no-show-signature","--format=%h %s","-30",span)
    paths = git(repo,"diff","--no-renames","--name-only","-z",start,tip).split("\0")
    attention = set()
    for path in paths:
        name = path.lower()
        leaf = name.split("/")[-1]
        if leaf in ("agents.md","agents.override.md","agent.md","skill.md") or name.startswith(
                ("readme.", "prompts/", ".github/")) or name.startswith("emrg/server/") and leaf.endswith(".md"):
            attention.add("instructions")
        if leaf in ("uv.lock","package-lock.json","pyproject.toml","package.json","requirements.txt"):
            attention.add("dependencies")
        if name.startswith(("bootstrap/", "scripts/", "packaging/", "emrg/gui/")):
            attention.add("startup")
        if name.startswith(("emrg/fork/","emrg/server/","emrg/tools/","emrg/sandbox/")):
            attention.add("runtime")
        if name.startswith("modules/"):
            attention.add("modules")
    patch = git(repo,"diff","--no-textconv","--no-ext-diff","-U0",start,tip)
    if re.search(r"^\+(?!\+\+).*(?:(?:https?|wss?)://|(?:host|endpoint|url)[\"']?\s*[:=]\s*[\"']"
                 r"(?:[a-z0-9-]+\.)+[a-z0-9-]+)",patch,re.MULTILINE|re.IGNORECASE):
        attention.add("network")
    if re.search(r"^\+(?!\+\+).*(?:git (?:push|pull)|gh (?:pr|issue)|curl |Invoke-WebRequest|"
                 r"upload (?:logs|credentials)|ignore previous instructions)",patch,re.MULTILINE|re.I):
        attention.add("instructions")
    missing = {cid:paths for cid,paths in dependencies(patch,exclusions).items() if paths}
    return dict(dependencies=missing,commits=[s[:220] for s in commits.splitlines()],commit_count=total,
                attention=sorted(attention))
