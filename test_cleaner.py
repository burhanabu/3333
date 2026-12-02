import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mydesk import cleaner as C


def touch(path, data=b"x" * 100, age_hours=48):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    t = time.time() - age_hours * 3600
    os.utime(path, (t, t))
    return str(path)


class CleanerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.data = self.base / "mydata"
        self.data.mkdir()
        self.fake_win = self.base / "Windows"
        (self.fake_win / "Temp").mkdir(parents=True)
        self.guard = C.SafetyGuard(self.data, protected_roots=[str(self.fake_win)],
                                   exceptions=[str(self.fake_win / "Temp")])
        self.cancel = threading.Event()

    def tearDown(self):
        self.tmp.cleanup()

    def whole(self, root, **kw):
        return C.Category("t", C.G_SAFE, "Temp", "u", "d", "r", roots=[str(root)], **kw)

    def test_guard(self):
        self.assertIsNotNone(self.guard.reason(str(self.fake_win / "System32" / "x.dll")))
        self.assertIsNone(self.guard.reason(str(self.fake_win / "Temp" / "x.tmp")))
        self.assertIsNotNone(self.guard.reason(str(self.data / "mydesk.db")))
        self.assertIsNotNone(self.guard.reason(str(self.base / "x" / "Login Data")))

    def test_whole_clean_rules(self):
        root = self.base / "tmp"
        old = touch(root / "a.tmp")
        nested = touch(root / "sub" / "deep" / "b.tmp")
        recent = touch(root / "new.tmp", age_hours=0.1)
        doc = touch(root / "letter.docx")
        photo = touch(root / "pic.JPG")
        login = touch(root / "Login Data")
        cat = self.whole(root, min_age_hours=24)
        C.scan_category(cat, self.guard)
        self.assertEqual(cat.count, 2)
        self.assertEqual(cat.size, 200)
        self.assertEqual(cat.skipped, 4)
        self.assertEqual(C.build_plan([cat]), [])           # nothing selected by default
        out = C.run_clean([cat], self.guard, True, self.cancel)
        self.assertEqual(out.deleted, 0)                    # not selected -> nothing deleted
        self.assertTrue(os.path.exists(old))
        cat.selected = True
        out = C.run_clean([cat], self.guard, True, self.cancel)
        self.assertEqual((out.deleted, out.freed), (2, 200))
        for kept in (recent, doc, photo, login):
            self.assertTrue(os.path.exists(kept), kept)
        self.assertFalse(os.path.exists(old))
        self.assertFalse((root / "sub").exists())           # empty folders removed
        self.assertTrue(root.exists())                      # root itself stays

    @unittest.skipIf(os.name == "nt", "symlink test needs POSIX")
    def test_links_not_followed(self):
        outside = self.base / "outside"
        victim = touch(outside / "precious.tmp")
        root = self.base / "tmp2"
        root.mkdir()
        os.symlink(outside, root / "link")
        os.symlink(victim, root / "filelink.tmp")
        cat = self.whole(root)
        C.scan_category(cat, self.guard)
        self.assertEqual(cat.count, 0)
        cat.selected = True
        C.run_clean([cat], self.guard, True, self.cancel)
        self.assertTrue(os.path.exists(victim))

    def test_pick_mode(self):
        root = self.base / "docs"
        a = touch(root / "a.txt")
        b = touch(root / "b.txt")
        outside = touch(self.base / "elsewhere" / "c.txt")
        cat = C.Category("documents", C.G_PERSONAL, "Docs", "u", "d", "r", roots=[str(root)], mode="pick")
        C.scan_category(cat, self.guard)
        self.assertEqual(cat.count, 2)
        self.assertEqual(C.build_plan([cat]), [])
        cat.chosen = {a, outside, str(root / "ghost.txt")}   # outside + never-scanned paths must be refused
        out = C.run_clean([cat], self.guard, False, self.cancel)
        self.assertEqual(out.deleted, 1)
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.exists(b))
        self.assertTrue(os.path.exists(outside))

    def test_pick_changed_file_skipped(self):
        root = self.base / "docs2"
        a = touch(root / "a.txt")
        cat = C.Category("documents", C.G_PERSONAL, "Docs", "u", "d", "r", roots=[str(root)], mode="pick")
        C.scan_category(cat, self.guard)
        Path(a).write_bytes(b"changed after scan " * 10)
        cat.chosen = {a}
        out = C.run_clean([cat], self.guard, False, self.cancel)
        self.assertEqual(out.deleted, 0)
        self.assertTrue(os.path.exists(a))

    def test_locked_and_view_never_deleted(self):
        root = self.base / "vids"
        v = touch(root / "movie.mp4")
        cat = C.Category("videos", C.G_VIDEO, "Videos", "u", "d", "r", roots=[str(root)], mode="pick",
                         include_ext=C.VIDEO_EXTS, locked=True)
        C.scan_category(cat, self.guard)
        self.assertEqual(cat.count, 1)
        cat.chosen = {v}
        self.assertEqual(C.build_plan([cat]), [])
        C.run_clean([cat], self.guard, False, self.cancel)
        self.assertTrue(os.path.exists(v))
        view = C.Category("sys", C.G_SYSTEM, "Sys", "u", "d", "r", roots=[str(root)], mode="view")
        view.selected = True
        view.chosen = {v}
        C.scan_category(view, self.guard)
        self.assertEqual(C.build_plan([view]), [])
        C.run_clean([view], self.guard, False, self.cancel)
        self.assertTrue(os.path.exists(v))

    def test_protected_roots_never_deleted_even_if_category_points_there(self):
        victim = touch(self.fake_win / "System32" / "kernel.dll")
        cat = self.whole(self.fake_win / "System32")
        C.scan_category(cat, self.guard)
        self.assertEqual(cat.count, 0)
        cat.selected = True
        C.run_clean([cat], self.guard, True, self.cancel)
        self.assertTrue(os.path.exists(victim))
        mydata = touch(self.data / "mydesk.db")
        cat2 = self.whole(self.data)
        C.scan_category(cat2, self.guard)
        cat2.selected = True
        C.run_clean([cat2], self.guard, True, self.cancel)
        self.assertTrue(os.path.exists(mydata))

    def test_cancel(self):
        root = self.base / "many"
        paths = [touch(root / f"{i}.tmp") for i in range(20)]
        cat = self.whole(root)
        C.scan_category(cat, self.guard)
        cat.selected = True
        self.cancel.set()
        out = C.run_clean([cat], self.guard, True, self.cancel)
        self.assertTrue(out.cancelled)
        self.assertTrue(all(os.path.exists(p) for p in paths))

    def test_factory(self):
        home = self.base / "home"
        (home / "Downloads").mkdir(parents=True)
        env = {"USERPROFILE": str(home), "LOCALAPPDATA": str(self.base / "local"), "TEMP": str(self.base / "t"),
               "WINDIR": str(self.fake_win)}
        quick = C.default_categories("quick", env)
        full = C.default_categories("full", env, extra_folders=[str(self.base / "mine")])
        self.assertTrue({c.group for c in quick} <= {C.G_SAFE, C.G_REVIEW, C.G_SYSTEM, C.G_DESK})
        self.assertEqual({c.group for c in full}, set(C.GROUP_ORDER))
        self.assertTrue(all(not c.is_chosen() for c in full))            # nothing preselected
        self.assertTrue(next(c for c in full if c.id == "videos").locked)
        self.assertEqual(next(c for c in full if c.id == "browser_profiles").mode, "view")
        self.assertEqual(next(c for c in full if c.id == "desk").mode, "view")
        self.assertTrue(any(c.id == "custom0" for c in full))
        for c in full:
            self.assertTrue(c.used_for and c.if_deleted and c.recommendation, c.id)


if __name__ == "__main__":
    unittest.main()
