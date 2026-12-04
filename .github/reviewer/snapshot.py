import base64
import json
import os
import re
import subprocess
import time
from pathlib import Path


def database():
    return Path(os.environ["RUNNER_TEMP"]) / "review-objects.git"


def prepare(repo, url, refs, token):
    start = time.monotonic()
    if not repo.exists():
        subprocess.run(["git", "init", "--bare", str(repo)], check=True)
    git = ["git", "--git-dir", str(repo)]
    objects = repo / "objects"

    def size():
        return sum(p.stat().st_size for p in objects.rglob("*") if p.is_file())

    before = size()
    fetches = 0
    for label, (sha, source) in refs.items():
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("Invalid snapshot SHA")
        # A PR ref can move independently of the payload.
        present = subprocess.run(git + ["cat-file", "-e", sha + "^{commit}"],
                                 stderr=subprocess.DEVNULL).returncode == 0
        if not present:
            auth = base64.b64encode(("x-access-token:" + token).encode()).decode()
            env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader",
                       GIT_CONFIG_VALUE_0="Authorization: Basic " + auth)
            subprocess.run(git + ["fetch", "--no-tags", "--depth=1", url, source],
                           env=env, check=True)
            fetches += 1
            actual = subprocess.check_output(git + ["rev-parse", "FETCH_HEAD"], text=True).strip()
            if actual != sha:
                raise ValueError("Snapshot changed since review request")
        subprocess.run(git + ["update-ref", "refs/review/" + label, sha], check=True)
    print(f"Snapshot fetches={fetches} object_bytes_delta={size()-before} seconds={time.monotonic()-start:.2f}")


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    pr = event.get("pull_request")
    base = pr["base"]["sha"] if pr else os.environ["GITHUB_SHA"]
    refs = {"base": (base, base)}
    if pr:
        refs["head"] = (pr["head"]["sha"], f"refs/pull/{int(pr['number'])}/head")
    url = os.environ["GITHUB_SERVER_URL"] + "/" + os.environ["GITHUB_REPOSITORY"] + ".git"
    prepare(database(), url, refs, os.environ["GITHUB_TOKEN"])
