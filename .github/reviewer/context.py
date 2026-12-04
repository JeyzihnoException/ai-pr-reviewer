import fnmatch
import re
import subprocess
from contextlib import contextmanager


SECRET_NAMES = (".env*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx", "*.jks",
                "id_rsa*", "id_ed25519*", ".netrc", ".npmrc", ".pypirc",
                "*credentials*", "secrets", "secrets.*", ".ssh", ".aws", ".git")
SENSITIVE = re.compile(r"-----BEGIN .*PRIVATE KEY-----|\b(?:sk-[\w-]{16,}|gh[pousr]_[\w]{16,}|github_pat_\w+)")


def allowed(path):
    return all(not any(fnmatch.fnmatchcase(part.lower(), pat) for pat in SECRET_NAMES)
               for part in path.split("/"))


def schema(name, description, fields, required):
    return {"type": "function", "name": name, "description": description, "strict": False,
            "parameters": {"type": "object", "additionalProperties": False, "required": required,
                           "properties": {"revision": {"type": "string", "enum": ["base", "head"]},
                                          **{key: {"type": kind} for key, kind in fields.items()}}}}


TOOLS = [
    schema("list_files", "List one directory. Root is ''. Cursor is a zero-based offset.",
           {"directory": "string", "cursor": "integer"}, []),
    schema("search_code", "Search literal text in tracked text files, optionally below directory.",
           {"text": "string", "directory": "string", "cursor": "integer"}, ["text"]),
    schema("read_file", "Read numbered lines of a tracked file. start_line is one-based.",
           {"path": "string", "start_line": "integer", "line_count": "integer"}, ["path"]),
]


@contextmanager
def stream(cmd):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        yield proc.stdout
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def output_lines(pipe):
    while True:
        raw = pipe.readline(65536)
        if not raw:
            break
        prefix = raw
        while raw and not raw.endswith(b"\n"):
            raw = pipe.readline(65536)
        yield prefix


def lookup(repo, name, args):
    spec = next((t["parameters"] for t in TOOLS if t["name"] == name), None)
    if not spec or not isinstance(args, dict) or args.keys() - spec["properties"].keys():
        raise ValueError("Invalid tool arguments")
    for key in spec["required"]:
        if key not in args:
            raise ValueError("Missing argument")
    for key, value in args.items():
        typ = spec["properties"][key]["type"]
        if typ == "integer" and (type(value) is not int or not 0 <= value <= 10000000):
            raise ValueError("Invalid integer")
        if typ == "string" and (not isinstance(value, str) or len(value) > 1024 or
                                any(ord(c) < 32 for c in value)):
            raise ValueError("Invalid text")
    revision = args.get("revision", "head")
    if revision not in ("base", "head"):
        raise ValueError("Unknown revision")
    ref = "refs/review/" + revision
    git = ["git", "--no-pager", "--literal-pathspecs", "--git-dir", str(repo)]
    path = args.get("path", args.get("directory", ""))
    if path and (any(p in ("", ".", "..") for p in path.split("/")) or not allowed(path)):
        raise ValueError("Unavailable path")
    cursor = args.get("cursor", 0)
    rows = []
    seen = 0
    if name == "list_files":
        tree = ref + (":" + path if path else "^{tree}")
        if subprocess.run(git + ["cat-file", "-e", tree], stderr=subprocess.DEVNULL).returncode:
            raise ValueError("Directory unavailable")
        data = subprocess.run(git + ["ls-tree", "-z", tree], capture_output=True, check=True).stdout
        items = []
        for entry in data.split(b"\0"):
            if entry:
                meta, filename = entry.split(b"\t", 1)
                filename = filename.decode("utf-8", "replace")
                if allowed(filename):
                    items.append({"name": filename, "mode": meta.split()[0].decode()})
        end = cursor + 40
        return {"entries": items[cursor:end], "next_cursor": end if len(items) > end else None}
    if name == "read_file":
        if not path or args.get("start_line", 1) < 1 or args.get("line_count", 40) < 1:
            raise ValueError("Invalid range or path")
        entry = subprocess.check_output(git + ["ls-tree", "-z", ref, "--", path])
        meta = entry.partition(b"\t")[0].split()
        if len(meta) != 3 or meta[0] not in (b"100644", b"100755"):
            raise ValueError("Regular file required")
        start = args.get("start_line", 1)
        count = min(args.get("line_count", 40), 100)
        with stream(git + ["cat-file", "blob", meta[2].decode()]) as pipe:
            for n, line in enumerate(output_lines(pipe), 1):
                if b"\0" in line:
                    raise ValueError("Binary file")
                if n < start:
                    continue
                if len(rows) == count:
                    return {"lines": rows, "next_line": n}
                value = line.decode("utf-8", "replace").rstrip()
                rows.append([n, "[redacted]" if SENSITIVE.search(value) else value[:1500]])
        return {"lines": rows, "next_line": None}
    needle = args["text"]
    if not needle.strip():
        raise ValueError("Empty search")
    cmd = git + ["grep", "--no-color", "--no-textconv", "-I", "-n", "-z", "-F", "-e", needle, ref, "--"]
    with stream(cmd + ([path] if path else [])) as pipe:
        for line in output_lines(pipe):
            parts = line.split(b"\0", 2)
            if len(parts) != 3:
                continue
            filename = parts[0].decode("utf-8", "replace").removeprefix(ref + ":")
            value = parts[2].decode("utf-8", "replace").rstrip()
            if not allowed(filename) or SENSITIVE.search(value):
                continue
            if seen >= cursor:
                if len(rows) == 20:
                    return {"matches": rows, "next_cursor": seen}
                rows.append([filename, int(parts[1]), value[:1000]])
            seen += 1
    return {"matches": rows, "next_cursor": None}
