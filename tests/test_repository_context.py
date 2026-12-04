import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github/reviewer"))
from context import lookup
from snapshot import prepare


class SnapshotTest(unittest.TestCase):
    def test_contract_change_and_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source"
            src.mkdir()

            def git(*args):
                return subprocess.check_output(["git", "-C", str(src), *args], text=True).strip()

            def commit():
                git("add", ".")
                git("-c", "user.name=fixture", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "snapshot")
                return git("rev-parse", "HEAD")

            git("init", "-q")
            (src / "client").mkdir()
            caller = src / "client" / "use.py"
            caller.write_text('from api import result\nprint(result()["ok"])')
            (src / "other.py").write_text("def result(): return 42")
            (src / ".env").write_text("result hidden")
            api = src / "api.py"
            api.write_text('def result(): return {"ok": True}')
            base = commit()
            api.write_text("def result(): return True")
            head = commit()
            git("update-ref", "refs/pull/2/head", head)
            db = Path(tmp) / "snap.git"
            refs = {"base": (base, base), "head": (head, "refs/pull/2/head")}
            prepare(db, src.as_uri(), refs, "fixture")
            prepare(db, src.as_uri(), refs, "fixture")
            matches = lookup(db, "search_code", {"text": "result"})["matches"]
            self.assertEqual({row[0] for row in matches}, {"api.py", "other.py", "client/use.py"})
            def read(path, rev="head"):
                return lookup(db, "read_file", {"path": path, "revision": rev})["lines"]
            self.assertIn('"ok"', read("api.py", "base")[0][1])
            self.assertEqual(read("api.py")[0][1], "def result(): return True")
            self.assertIn('["ok"]', read("client/use.py")[1][1])
            for path in (".env", "../config"):
                with self.assertRaises(ValueError):
                    read(path)
            self.assertEqual(lookup(db, "list_files", {"directory": "client"})["entries"][0]["name"], "use.py")
            caller.write_text("from api import result\nprint(result())")
            control = commit()
            git("update-ref", "refs/pull/2/head", control)
            prepare(db, src.as_uri(), {"head": (control, "refs/pull/2/head")}, "fixture")
            self.assertEqual(read("client/use.py")[1][1], "print(result())")
