"""Regression checks for the host release boundary and polling signal."""

import asyncio
from pathlib import Path
import subprocess
import tempfile
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from aiogram.methods import GetMe, GetUpdates

from ops import brigadir_deploy as release
from ops.brigadir_codex_worker import permissions_args, verify_draft
from src.infrastructure.telegram.readiness import register_readiness_probe


class DeployBoundaryTests(TestCase):
    def git(self, repo, *args):
        return subprocess.check_output(
            ["/usr/bin/git", "-C", str(repo), *args], stderr=subprocess.DEVNULL
        ).decode().strip()

    def test_commit_must_descend_production_and_keep_release_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.git(repo, "init")
            self.git(repo, "config", "user.name", "Release test")
            self.git(repo, "config", "user.email", "release@example.invalid")
            (repo / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            self.git(repo, "add", "Dockerfile")
            self.git(repo, "commit", "-m", "Deployed version")
            previous = self.git(repo, "rev-parse", "HEAD")

            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("print('build')\n", encoding="utf-8")
            self.git(repo, "add", "src")
            self.git(repo, "commit", "-m", "Source change")
            approved = self.git(repo, "rev-parse", "HEAD")

            (repo / "Dockerfile").write_text("FROM python:3.11\n", encoding="utf-8")
            self.git(repo, "add", "Dockerfile")
            self.git(repo, "commit", "-m", "Change privileged build inputs")
            rejected = self.git(repo, "rev-parse", "HEAD")

            with patch.object(release, "REPOSITORY", repo):
                release.validate_candidate(previous, approved)
                with self.assertRaisesRegex(release.ReleaseError, "области релиза"):
                    release.validate_candidate(previous, rejected)
                with self.assertRaisesRegex(release.ReleaseError, "не основан"):
                    release.validate_candidate(approved, previous)

    def test_release_requires_clean_main_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.git(repo, "init", "-b", "main")
            self.git(repo, "config", "user.name", "Release test")
            self.git(repo, "config", "user.email", "release@example.invalid")
            self.git(repo, "commit", "--allow-empty", "-m", "Base")
            sha = self.git(repo, "rev-parse", "HEAD")
            with patch.object(release, "REPOSITORY", repo):
                self.assertEqual(release.clean_main_head(), sha)
                (repo / "draft").touch()
                with self.assertRaisesRegex(release.ReleaseError, "локальные изменения"):
                    release.clean_main_head()
                (repo / "draft").unlink()
                self.git(repo, "switch", "--detach")
                with self.assertRaisesRegex(release.ReleaseError, "ветке main"):
                    release.clean_main_head()

    def test_only_release_test_profile_allows_its_explicit_scratch(self):
        scratch = Path("/srv/brigadir/state/release-test")
        options = permissions_args("/usr/bin/codex", Path("/srv/checkout"), "/venv/bin/python", scratch)
        for profile in ("brigadir-read", "brigadir-edit", "brigadir-test"):
            rule = next(value for value in options if value.startswith(f"permissions.{profile}.filesystem="))
            self.assertIn('":root"="deny"', rule)
            self.assertIn('":slash_tmp"="deny"', rule)
            if profile == "brigadir-test":
                self.assertNotIn('":tmpdir"="deny"', rule)
                self.assertIn(f'"{scratch}"="write"', rule)
            else:
                self.assertIn('":tmpdir"="deny"', rule)
                self.assertNotIn(str(scratch), rule)

    def test_interrupted_deploy_is_marked_uncertain(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(release, "STATE", Path(directory)):
            release.deploy_app()
            with release.connection() as db, db:
                db.execute(
                    "INSERT INTO jobs VALUES (?, ?, 'pending', NULL)", ("tg_-7_21", "a" * 40),
                )
            release.deploy_app()
            with release.connection() as db:
                self.assertEqual(
                    release.job_row(db, "tg_-7_21"), ("a" * 40, "failed", release.UNCERTAIN)
                )


class ReleaseTestIsolationTests(IsolatedAsyncioTestCase):
    async def test_every_test_command_enters_an_offline_network_namespace(self):
        rpc = AsyncMock()
        rpc.call.return_value = {"exitCode": 0}
        await verify_draft(rpc, Path("/checkout"), "/venv/bin/python", "/scratch")
        self.assertEqual(rpc.call.await_count, 2)
        for call in rpc.call.await_args_list:
            self.assertEqual(call.args[1]["command"][:5], [
                "/usr/bin/unshare", "--user", "--map-root-user", "--net", "--",
            ])
            self.assertEqual(call.args[1]["permissionProfile"], "brigadir-test")


class TelegramReadinessTests(IsolatedAsyncioTestCase):
    async def test_marker_requires_successful_get_updates_and_is_logged_once(self):
        mark = "a" * 32
        bot = Mock()
        callbacks = []
        bot.session.middleware.return_value = callbacks.append
        with patch.dict("os.environ", BRIGADIR_READINESS_MARKER=mark):
            register_readiness_probe(bot)

        callback, = callbacks
        request = AsyncMock(side_effect=[object(), asyncio.TimeoutError(), [], []])
        with self.assertLogs("src.infrastructure.telegram.readiness", level="INFO") as captured:
            await callback(request, bot, GetMe())
            with self.assertRaises(asyncio.TimeoutError):
                await callback(request, bot, GetUpdates())
            self.assertEqual(await callback(request, bot, GetUpdates()), [])
            await callback(request, bot, GetUpdates())
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            [f"BRIGADIR_TELEGRAM_READY {mark}"],
        )
