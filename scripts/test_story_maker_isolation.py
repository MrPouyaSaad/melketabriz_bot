"""Offline, cold-process checks for story_maker import isolation."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "story_maker.py"
PROBE = r'''
import importlib.util
import json
import pathlib
import socket
import sys
import time
import tracemalloc

def blocked(*args, **kwargs):
    raise AssertionError("network access attempted")

socket.socket.connect = blocked
socket.socket.connect_ex = blocked
socket.create_connection = blocked
root = pathlib.Path(sys.argv[1])
tracemalloc.start()
start = time.perf_counter()
spec = importlib.util.spec_from_file_location("story_maker", root / "story_maker.py")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
elapsed_ms = (time.perf_counter() - start) * 1000
_, peak = tracemalloc.get_traced_memory()
print(json.dumps({
    "elapsed_ms": round(elapsed_ms, 2),
    "peak_kib": round(peak / 1024, 1),
    "fonts_created": (root / "fonts").exists(),
    "stories_created": (root / "stories").exists(),
    "requests_loaded": "requests" in sys.modules,
    "pillow_loaded": "PIL.Image" in sys.modules,
    "signatures": [str(__import__("inspect").signature(getattr(module, name))) for name in
                   ("make_story", "create_story_for_property", "cleanup_old_stories")],
}))
'''
RENDER_PROBE = r'''
import importlib.util
import os
import pathlib
import socket
import sys

def blocked(*args, **kwargs):
    raise AssertionError("network access attempted")

socket.socket.connect = blocked
socket.socket.connect_ex = blocked
socket.create_connection = blocked
root = pathlib.Path(sys.argv[1])
os.environ["BOT_DATA_DIR"] = str(root / "runtime")
spec = importlib.util.spec_from_file_location("story_maker", root / "story_maker.py")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
module.FONT_URLS = {}
module._fetch_best_photo = lambda urls: module.Image.new("RGB", (1080, 1400), "#8493a2")
path = module.make_story({"title": "خانه", "city": "تبریز", "code": "123"}, ["offline"])
assert path is not None
assert pathlib.Path(path).is_file()
assert module.Image.open(path).size == (1080, 1920)
assert (root / "runtime" / "story_fonts").is_dir()
assert (root / "runtime" / "stories").is_dir()
module.cleanup_old_stories(max_age_hours=-1)
assert not pathlib.Path(path).exists()
'''


def probe():
    with tempfile.TemporaryDirectory(prefix="story-import-") as temp:
        shutil.copyfile(SOURCE, Path(temp) / "story_maker.py")
        result = subprocess.run(
            [sys.executable, "-B", "-c", PROBE, temp],
            check=True, capture_output=True, text=True, timeout=20,
        )
        return json.loads(result.stdout)


class StoryImportIsolationTest(unittest.TestCase):
    def test_cold_import_has_no_work_or_io(self):
        result = probe()
        self.assertFalse(result["fonts_created"], result)
        self.assertFalse(result["stories_created"], result)
        self.assertFalse(result["requests_loaded"], result)
        self.assertFalse(result["pillow_loaded"], result)

    def test_enabled_render_creates_output_and_cleanup_removes_it(self):
        with tempfile.TemporaryDirectory(prefix="story-render-") as temp:
            shutil.copyfile(SOURCE, Path(temp) / "story_maker.py")
            subprocess.run(
                [sys.executable, "-B", "-c", RENDER_PROBE, temp],
                check=True, capture_output=True, text=True, timeout=40,
            )


if __name__ == "__main__":
    samples = [probe() for _ in range(3)]
    print(json.dumps(samples, indent=2))
    unittest.main()
