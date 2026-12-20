import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from build import build, FILES


class Package(unittest.TestCase):
    def test_isolated_command(self):
        with tempfile.TemporaryDirectory(prefix="gateway isolated ") as tmp:
            cmd = Path(tmp) / "bin/gemini-gateway"
            build(cmd)
            with ZipFile(cmd) as bundle:
                self.assertEqual(set(x.filename for x in bundle.infolist() if not x.is_dir()),
                                 {"__main__.py", *FILES})
                self.assertIn("xsj0413abc-ui", bundle.read("gateway/vendor/LICENSE").decode())
            env = {"HOME": tmp, "PATH": "/usr/bin:/bin"}
            out = subprocess.check_output([sys.executable, "-I", str(cmd), "status"], env=env, cwd=tmp)
            self.assertEqual(json.loads(out), {"pending": None})
            invalid = subprocess.run([sys.executable, "-I", str(cmd), "ask", "--schema", "/dev/null"],
                                     input=b"sample", capture_output=True, env=env, cwd=tmp)
            self.assertEqual(invalid.returncode, 1)
            self.assertEqual(json.loads(invalid.stderr)["error"], "invalid_schema")
            with self.assertRaises(SystemExit):
                build(cmd)
