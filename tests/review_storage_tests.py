#!/usr/bin/env python
"""审查修复：账本失败不覆盖、运维独占、回归实例环境隔离

用法：python tests/review_storage_tests.py
全部文件和子进程均使用临时目录，Srv 复用 scenario_tests
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST
import app
import ops
import regress
from gq import store


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gq_storage_")
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state.json"
        self.patcher = patch.object(store, "STATE", str(self.state))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.old = b'{"passes":{"keep":{"pts":115}},"users":{}}'

    def test_missing_and_successful_roundtrip(self):
        data = store.load_state()
        self.assertEqual(data["users"], {})
        data["passes"]["new"] = {"pts": 42}
        store.save_state(data)
        self.assertEqual(store.load_state()["passes"]["new"]["pts"], 42)

    def test_existing_corrupt_file_is_preserved(self):
        for raw in (b"{broken", b"\xff\xfe"):
            self.state.write_bytes(raw)
            with self.assertRaises(store.StateReadError):
                data = store.load_state()
                store.save_state(data)
            self.assertEqual(self.state.read_bytes(), raw)

    def test_read_permission_failure_is_not_empty_state(self):
        self.state.write_bytes(self.old)
        with patch("builtins.open", side_effect=PermissionError("private-path")):
            with self.assertRaises(store.StateReadError):
                store.load_state()
        self.assertEqual(self.state.read_bytes(), self.old)

    def test_partial_temporary_write_preserves_original(self):
        self.state.write_bytes(self.old)

        def fail_dump(data, stream, **kwargs):
            stream.write("{partial")
            raise OSError("disk-full")

        with patch.object(store.json, "dump", side_effect=fail_dump):
            with self.assertRaises(store.StateWriteError):
                store.save_state({"passes": {}})
        self.assertEqual(self.state.read_bytes(), self.old)

    def test_failed_replace_preserves_original(self):
        self.state.write_bytes(self.old)
        for error in (PermissionError("sharing"), OSError("disk-full")):
            with patch.object(store.os, "replace", side_effect=error):
                with self.assertRaises(store.StateWriteError):
                    store.save_state({"passes": {}})
            self.assertEqual(self.state.read_bytes(), self.old)

    def test_transient_replace_and_read_retry(self):
        self.state.write_bytes(self.old)
        real_replace, real_open = os.replace, open
        failures = [True]

        def replace_once(src, dst):
            if failures:
                failures.pop()
                raise PermissionError("sharing")
            return real_replace(src, dst)

        with patch.object(store.os, "replace", side_effect=replace_once):
            store.save_state({"passes": {"keep": {"pts": 116}}})
        failures.append(True)

        def open_once(*args, **kwargs):
            if failures:
                failures.pop()
                raise PermissionError("sharing")
            return real_open(*args, **kwargs)

        with patch("builtins.open", side_effect=open_once):
            self.assertEqual(store.load_state()["passes"]["keep"]["pts"], 116)

    def test_http_error_does_not_expose_storage_details(self):
        h = ST.H()
        for kind in (store.StateReadError, store.StateWriteError):
            def fail():
                raise kind("private-path raw-errno")
            with contextlib.redirect_stderr(io.StringIO()):
                app.Handler._crash_safe(h, fail)
            self.assertEqual(h.resp[0], 500)
            self.assertNotIn("private-path", h.resp[1]["error"])
            self.assertNotIn("raw-errno", h.resp[1]["error"])

    def test_offline_ops_save_and_release_lock(self):
        self.state.write_bytes(self.old)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ops.main(["grant", "keep", "5"]), 0)
            self.assertEqual(ops.main(["honor", "keep", "--color", "mint"]), 0)
        rec = store.load_state()["passes"]["keep"]
        self.assertEqual(rec["pts"], 120)
        self.assertEqual(rec["honor"]["c"], "mint")
        self.assertIsNone(store._STATE_LOCK_FD)


class IsolationTests(unittest.TestCase):
    def test_ops_refuses_active_server_before_loading_or_writing(self):
        sv = ST.Srv()
        try:
            account = ST._acc(sv, "storage_ops", "StorageOps")
            before = Path(sv.state).read_bytes()
            env = dict(os.environ, GQ_STATE=sv.state,
                       GQ_PLAYLOG=os.path.join(sv.dir, "plays.db"), PYTHONUTF8="1")
            # maint 不在列：2026-11-16 起维护开关写 data/flags.json 在线生效，
            # 不碰账本、也不该被「服务在跑」拒绝（旧断言与在线化实现冲突）。
            # 顺带一提：以前这条会真写一次 draw on，把工作区 flags.json 污染成维护中，
            # 导致 regress 的 /api/draw/join 出现 503 假漂移。
            for args in (["grant", account["id"], "5"],
                         ["honor", account["id"], "--color", "mint", "--live"],
                         ["recheck"]):
                result = subprocess.run([sys.executable, "ops.py"] + args, cwd=ROOT,
                                        env=env, capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertEqual(Path(sv.state).read_bytes(), before)
            result = subprocess.run([sys.executable, "ops.py", "show", account["id"]],
                                    cwd=ROOT, env=env, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            sv.close()

    def test_regression_overrides_inherited_paths(self):
        with tempfile.TemporaryDirectory(prefix="gq_regress_") as tmp:
            external = Path(tmp) / "external.json"
            external_db = Path(tmp) / "external.db"
            external.write_bytes(b'{"must":"stay"}')
            external_db.write_bytes(b"untouched")
            sandbox = os.path.join(tmp, "instance")
            env = {"GQ_STATE": str(external), "GQ_PLAYLOG": str(external_db)}
            with patch.object(regress, "TMP", sandbox), patch.object(regress, "PORT", 0), \
                    patch.object(regress, "BASE", ""), patch.dict(os.environ, env):
                regress.prepare_tmp()
                real_popen = subprocess.Popen
                started = []

                def popen(*args, **kwargs):
                    started.append(kwargs["env"])
                    return real_popen(*args, **kwargs)

                with patch.object(regress.subprocess, "Popen", side_effect=popen):
                    proc = regress.start_server()
                try:
                    opener = regress.make_opener()
                    regress.request(opener, "GET", "/?k=" + regress.access_code())
                    status, _ = regress.request(opener, "POST", "/api/pass/boot", {})
                    self.assertEqual(status, 200)
                    self.assertEqual(started[0]["GQ_STATE"], os.path.join(sandbox, "state.json"))
                    self.assertEqual(started[0]["GQ_PLAYLOG"], os.path.join(sandbox, "plays.db"))
                    self.assertTrue(Path(sandbox, "state.json").is_file())
                    self.assertTrue(Path(sandbox, "js", "boot.js").is_file())
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)
            self.assertEqual(external.read_bytes(), b'{"must":"stay"}')
            self.assertEqual(external_db.read_bytes(), b"untouched")


if __name__ == "__main__":
    unittest.main()
