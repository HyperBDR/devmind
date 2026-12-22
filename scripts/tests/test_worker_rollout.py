"""Exercise deployment ordering with fake Docker/Compose and no live services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
OLD = "1.55.16"
NEW = "1.55.17"
RENDER_REPO = (
    "registry.cn-beijing.aliyuncs.com/hypermotion_dockers/"
    "devmind-backend-render"
)

FAKE_DOCKER = r'''
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
root = Path(os.environ["DEPLOY_PATH"])
state_file = root / "fake-state.json"
state = json.loads(state_file.read_text())
version = os.environ.get("APP_VERSION", "")
old, new = "1.55.16", "1.55.17"
repo = os.environ["BACKEND_RENDER_IMAGE_REPO"]
mode = state["mode"]

def finish(event=None, code=0):
    if event:
        state["events"].append(event)
    state_file.write_text(json.dumps(state))
    raise SystemExit(code)

def renderer(v):
    return "quotation-preview-xlsx-v" + ("17" if v == new else "16")

if args[0] == "compose":
    sub = args[1:]
    if sub[0] == "version":
        finish()
    if sub[0] == "--profile":
        sub = sub[2:]
    action = sub[0]
    if action in ("build", "pull"):
        finish("images-" + action + "-" + version,
               int(mode == "worker-pull-fails" and "backend-worker" in sub))
    if action == "run":
        required = next(a.split("=", 1)[1] for a in sub
                        if a.startswith("DEPLOY_REQUIRED_RENDERER_VERSIONS="))
        assert renderer(new) in required
        assert "ExportJob.objects.filter" in sub[-1]
        state["required"] = required
        finish("compat-preflight", int(mode == "incompatible"))
    if action == "up":
        if "backend-worker" in sub:
            state["worker"] = version
            if mode == "worker-start-fails" and version == new:
                state["worker"] = None
                finish("worker-start-failed", 1)
            finish("worker-up-" + version)
        if "backend-scheduler" in sub:
            finish("scheduler-up-" + version)
        for name in sub:
            if name.startswith("backend-api-"):
                state["apis"][name] = version
        finish("up-" + "-".join(a for a in sub[1:] if not a.startswith("-")))
    if action in ("stop", "rm", "restart", "ps"):
        finish(action + "-" + "-".join(sub[1:]))
    finish("unexpected-compose-" + repr(sub), 1)

if args[0] == "image":
    if args[1] == "inspect":
        print("id-" + args[-1].rsplit(":", 1)[-1])
        finish()
    if args[1] == "tag":
        finish("worker-retag-" + args[2])
    finish()
if args[0] == "inspect":
    name = args[-1]
    if name == "backend-worker":
        worker = state["worker"]
        if worker is None:
            finish(code=1)
        fmt = args[-2]
        print(repo + ":" + worker if "Config.Image" in fmt
              else "id-" + worker)
        finish()
    if "State.Running" in args[-2]:
        print("true" if name in state["apis"] else "false")
        finish()
    if "State.Health" in args[-2]:
        print("unhealthy" if mode == "api-unhealthy"
              and name == "backend-api-green" else "healthy")
        finish()
    finish(code=1)
if args[0] == "exec":
    sub = args[1:]
    if sub[0] == "-e":
        assert sub[1].startswith("DEPLOY_REQUIRED_RENDERER_VERSIONS=")
        assert renderer(old) in sub[1]
        if mode != "rollback-active-down":
            assert renderer(new) in sub[1]
        assert "ExportJob.objects.filter" in sub[-1]
        finish("rollback-compat", int(mode == "rollback-incompatible"))
    name = sub[0]
    if name.startswith("backend-api-"):
        if name not in state["apis"]:
            finish(code=1)
        print(renderer(state["apis"][name]))
        finish("read-renderer-" + name)
    if name == "backend-worker":
        worker = state["worker"]
        assert "document_archive" in sub[-1]
        assert "quotation_render" in sub[-1]
        assert "render_quotation_export" in sub[-1]
        if mode == "worker-not-ready" and worker == new:
            finish("worker-unready-" + worker, 1)
        finish("worker-ready-" + worker)
    if name == "nginx":
        upstream = (root / "docker/nginx/conf.d/upstream.conf").read_text()
        color = "green" if "backend-api-green" in upstream else "blue"
        if sub[-1] == "-t":
            finish("nginx-test-" + color,
                   int(mode == "nginx-fails" and color == "green"))
        finish("nginx-reload-" + color,
               int(mode == "nginx-reload-fails" and color == "green"))
if args[0] == "rm":
    finish()
finish("unexpected-" + repr(args), 1)
'''

FAKE_CURL = r'''
import os
from pathlib import Path
import shutil
import sys

args = sys.argv[1:]
url = next(a for a in args if a.startswith("https://"))
path = url.split("/", 6)[-1]
dest = args[args.index("-o") + 1]
shutil.copyfile(Path(os.environ["TEST_REPO"]) / path, dest)
'''


class WorkerRolloutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / "scripts", self.root / "scripts")
        nginx = self.root / "docker/nginx"
        (nginx / "conf.d").mkdir(parents=True)
        (nginx / "certs").mkdir()
        for filename in ("nginx-selfsigned.crt", "nginx-selfsigned.key"):
            (nginx / "certs" / filename).touch()
        self.upstream = nginx / "conf.d/upstream.conf"
        self.upstream.write_text("backend-api-blue frontend-blue\n")
        (self.root / ".active_color").write_text("blue\n")
        (self.root / ".color_versions").write_text(
            f"blue={OLD}\ngreen={NEW}\n",
        )
        (self.root / ".env").touch()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name, source in (
            ("docker", FAKE_DOCKER),
            ("curl", FAKE_CURL),
            ("sleep", "pass"),
        ):
            path = bin_dir / name
            path.write_text(f"#!{sys.executable}\n" + source)
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
            "TEST_REPO": str(ROOT),
            "DEPLOY_PATH": str(self.root),
            "DEPLOY_LOCK_FILE": str(self.root / "install.lock"),
            "DEPLOY_PRUNE_OLD_IMAGES": "false",
            "DEPLOY_GITHUB_TOKEN": "mock-token",
            "BACKEND_RENDER_IMAGE_REPO": RENDER_REPO,
            "GRACE_HEALTH_RETRIES": "2",
            "GRACE_HEALTH_INTERVAL": "0",
            "POST_SWITCH_OBSERVE_SECONDS": "0",
        }
        self.env.pop("APP_VERSION", None)
        self.env.pop("DEPLOY_APP_VERSION", None)

    def run_flow(self, mode="ok", rollback=False, fresh=False, local=False):
        self.state_file = self.root / "fake-state.json"
        initial = {
            "mode": mode,
            "worker": None if fresh else (NEW if rollback else OLD),
            "apis": {} if fresh or mode == "rollback-active-down" else (
                {"backend-api-green": NEW} if rollback
                else {"backend-api-blue": OLD}
            ),
            "events": [],
        }
        self.state_file.write_text(json.dumps(initial))
        if rollback:
            self.upstream.write_text("backend-api-green frontend-green\n")
            (self.root / ".active_color").write_text("green\n")
            argv = ["devmindctl.sh", "rollback"]
        elif local:
            argv = ["install.sh", "--local", NEW]
        else:
            argv = ["install.sh", "v" + NEW]
        result = subprocess.run(
            ["/bin/bash", str(self.root / "scripts" / argv[0]), *argv[1:]],
            env=self.env, text=True, capture_output=True, timeout=30,
        )
        state = json.loads(self.state_file.read_text())
        return result, state

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_active(self, color):
        self.assertEqual(
            (self.root / ".active_color").read_text().strip(), color,
        )
        self.assertIn("backend-api-" + color, self.upstream.read_text())

    def assert_order(self, events, *ordered):
        positions = [events.index(event) for event in ordered]
        self.assertEqual(positions, sorted(positions), events)

    def test_production_upgrade_checks_worker_before_switch(self):
        result, state = self.run_flow()
        self.assert_success(result)
        self.assert_active("green")
        self.assert_order(
            state["events"], "compat-preflight", "worker-up-" + NEW,
            "worker-ready-" + NEW, "nginx-reload-green",
            "scheduler-up-" + NEW,
        )
        self.assertIn("quotation-preview-xlsx-v16", state["required"])
        self.assertIn("quotation-preview-xlsx-v17", state["required"])

    def test_local_upgrade_uses_same_worker_barrier(self):
        result, state = self.run_flow(local=True)
        self.assert_success(result)
        self.assert_order(
            state["events"], "compat-preflight", "worker-up-" + NEW,
            "worker-ready-" + NEW, "nginx-reload-green",
        )

    def test_first_install_checks_worker_before_exposing_api(self):
        result, state = self.run_flow(fresh=True)
        self.assert_success(result)
        self.assert_active("blue")
        self.assert_order(
            state["events"], "compat-preflight", "worker-up-" + NEW,
            "worker-ready-" + NEW, "nginx-reload-blue",
        )

    def test_incompatible_worker_never_replaces_old_consumer(self):
        result, state = self.run_flow(mode="incompatible")
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("blue")
        self.assertEqual(state["worker"], OLD)
        self.assertNotIn("worker-up-" + NEW, state["events"])
        self.assertNotIn("nginx-reload-green", state["events"])

    def test_failed_worker_start_or_readiness_restores_old_worker(self):
        for mode in ("worker-start-fails", "worker-not-ready"):
            with self.subTest(mode=mode):
                result, state = self.run_flow(mode=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assert_active("blue")
                self.assertEqual(state["worker"], OLD)
                self.assert_order(
                    state["events"], "compat-preflight",
                    "worker-retag-id-" + OLD, "worker-up-" + OLD,
                    "worker-ready-" + OLD,
                )
                self.assertNotIn("nginx-reload-green", state["events"])

    def test_worker_image_pull_failure_does_not_switch(self):
        result, state = self.run_flow(mode="worker-pull-fails")
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("blue")
        self.assertEqual(state["worker"], OLD)
        self.assertNotIn("worker-up-" + NEW, state["events"])

    def test_unhealthy_candidate_api_does_not_touch_worker(self):
        result, state = self.run_flow(mode="api-unhealthy")
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("blue")
        self.assertEqual(state["worker"], OLD)
        self.assertNotIn("worker-up-" + NEW, state["events"])

    def test_nginx_failure_restores_old_traffic_keeps_compatible_worker(self):
        result, state = self.run_flow(mode="nginx-fails")
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("blue")
        self.assertEqual(state["worker"], NEW)
        self.assert_order(
            state["events"], "worker-ready-" + NEW,
            "nginx-test-green", "nginx-reload-blue",
        )

    def test_rollback_keeps_new_worker_for_pending_new_jobs(self):
        result, state = self.run_flow(rollback=True)
        self.assert_success(result)
        self.assert_active("blue")
        self.assertEqual(state["worker"], NEW)
        self.assert_order(
            state["events"], "rollback-compat",
            "worker-ready-" + NEW, "nginx-reload-blue",
            "scheduler-up-" + OLD,
        )
        self.assertFalse(any(e.startswith("worker-up-")
                             for e in state["events"]))

    def test_rollback_can_recover_when_active_api_is_down(self):
        result, state = self.run_flow(
            mode="rollback-active-down", rollback=True,
        )
        self.assert_success(result)
        self.assert_active("blue")
        self.assertEqual(state["worker"], NEW)
        self.assert_order(
            state["events"], "rollback-compat",
            "worker-ready-" + NEW, "nginx-reload-blue",
        )

    def test_failed_nginx_reload_restores_previous_config(self):
        result, state = self.run_flow(mode="nginx-reload-fails")
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("blue")
        self.assertEqual(state["worker"], NEW)
        self.assert_order(
            state["events"], "worker-ready-" + NEW,
            "nginx-reload-green", "nginx-reload-blue",
        )

    def test_rollback_aborts_on_incompatible_worker(self):
        result, state = self.run_flow(
            mode="rollback-incompatible", rollback=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assert_active("green")
        self.assertEqual(state["worker"], NEW)
        self.assertNotIn("nginx-reload-blue", state["events"])


if __name__ == "__main__":
    unittest.main()
