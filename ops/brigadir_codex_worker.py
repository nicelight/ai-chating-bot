#!/usr/bin/env python3
"""Run the local Brigadir source worker under a dedicated unprivileged account."""

import argparse
import asyncio
from collections import deque
from contextlib import asynccontextmanager, closing, suppress
from dataclasses import dataclass
import fcntl
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import tempfile
from urllib.parse import quote
from uuid import uuid4

from aiohttp import web


LOGGER = logging.getLogger("brigadir.source_worker")
ACTIONS = {"read", "edit", "new", "rename", "compact", "status", "deploy"}
JOB_ID = re.compile(r"tg_(-?[0-9]{1,20})_[1-9][0-9]{0,19}\Z")
WORKSPACE = re.compile(r"(-?[0-9]{1,20})_[0-9]{1,20}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
THREAD_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}\Z")
RELEASE_REF = "refs/brigadir/prepared-release"
GITHUB_SOURCE = "https://github.com/nicelight/ai-chating-bot/blob"
READ_PROFILE = "brigadir-read"
EDIT_PROFILE = "brigadir-edit"
TEST_PROFILE = "brigadir-test"
TURN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "references": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "line": {"type": "integer"}},
                "required": ["path", "line"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "references"],
    "additionalProperties": False,
}


class JobError(Exception):
    """An error whose message can be shown to the requesting Telegram topic."""


@dataclass(frozen=True)
class Job:
    action: str
    thread_id: str | None
    text: str
    workspace: str
    allow_links: bool

    @classmethod
    def parse(cls, job_id, payload):
        match = JOB_ID.fullmatch(job_id)
        if not match or not isinstance(payload, dict):
            raise ValueError
        if set(payload) != {"action", "thread_id", "text", "workspace", "allow_links"}:
            raise ValueError

        job = cls(**payload)
        scope = WORKSPACE.fullmatch(job.workspace) if isinstance(job.workspace, str) else None
        if not scope or scope.group(1) != match.group(1):
            raise ValueError
        if not isinstance(job.action, str) or job.action not in ACTIONS:
            raise ValueError
        if job.thread_id is not None and (
            not isinstance(job.thread_id, str) or not THREAD_ID.fullmatch(job.thread_id)
        ):
            raise ValueError
        if not isinstance(job.text, str) or len(job.text) > 6000 or type(job.allow_links) is not bool:
            raise ValueError
        if job.action in {"read", "edit", "rename"} and not job.text.strip():
            raise ValueError
        return job


def clean_public_text(text, limit):
    text = re.sub(r"!?\[([^\]\n]+)\]\([^\n]+?\)", r"\1", text)
    text = re.sub(r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.|t\.me/)[^\s<>]+", "", text)
    text = re.sub(r"<[^>\n]+>", "", text)
    return "".join(c for c in text if c.isprintable() or c in "\n\t").strip()[:limit]


def permissions_args(executable, checkout, test_python, test_scratch):
    python_dir = Path(test_python).parent.parent
    codex_bin = Path(executable).resolve().parent
    arguments = ["-c", f'default_permissions="{READ_PROFILE}"']
    for profile in (READ_PROFILE, EDIT_PROFILE, TEST_PROFILE):
        access = {
            ":root": "deny", ":minimal": "read", ":tmpdir": "deny", ":slash_tmp": "deny",
            str(python_dir): "read",
            str(codex_bin): "read",
            str(checkout): "write" if profile == EDIT_PROFILE else "read",
            str(checkout / ".git"): "read",
            str(checkout / ".agents"): "read",
            str(checkout / ".codex"): "read",
        }
        if profile == TEST_PROFILE and test_scratch is not None:
            # The symbolic tmpdir follows command TMPDIR and its deny wins over the explicit grant.
            del access[":tmpdir"]
            access[str(test_scratch)] = "write"
        entries = ", ".join(f"{json.dumps(key)}={json.dumps(value)}" for key, value in access.items())
        arguments.extend((
            "-c", f"permissions.{profile}.filesystem={{{entries}}}",
            "-c", f"permissions.{profile}.network.enabled={'true' if profile == TEST_PROFILE else 'false'}",
        ))
    return arguments


# Tests need local sockets for asyncio and Unix-socket integrations. A fresh
# namespace allows those operations without giving the process external interfaces.
TEST_NETWORK_NAMESPACE = ("/usr/bin/unshare", "--user", "--map-root-user", "--net", "--")


class AppServer:
    def __init__(self, process):
        self.process = process
        self.request_id = 0
        self.events = deque(maxlen=512)

    async def send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        await self.process.stdin.drain()

    async def receive(self):
        while line := await self.process.stdout.readline():
            message = json.loads(line)
            if "method" in message and "id" in message:
                await self.send({
                    "id": message["id"],
                    "error": {"code": -32601, "message": "This client does not grant external tools."},
                })
                continue
            return message
        raise RuntimeError("App Server closed its transport")

    async def call(self, method, params):
        self.request_id += 1
        request_id = self.request_id
        await self.send({"id": request_id, "method": method, "params": params})
        while True:
            response = await self.receive()
            if response.get("id") == request_id:
                if "error" in response:
                    raise RuntimeError(f"App Server rejected {method}")
                return response["result"]
            if response.get("method") in {
                "item/completed", "thread/tokenUsage/updated", "turn/completed",
            }:
                self.events.append(response)

    async def turn_result(self, thread_id, turn_id):
        final_message = None
        usage = None
        while True:
            event = self.events.popleft() if self.events else await self.receive()
            params = event.get("params", {})
            method = event.get("method")
            if params.get("threadId") != thread_id:
                continue
            if method == "turn/completed":
                turn = params["turn"]
                if turn_id is not None and turn["id"] != turn_id:
                    continue
                if turn["status"] != "completed":
                    raise JobError("Codex завершил действие с ошибкой.")
                return final_message, usage
            if turn_id is not None and params.get("turnId") != turn_id:
                continue
            if method == "thread/tokenUsage/updated":
                usage = params["tokenUsage"]
            if method == "item/completed":
                item = params["item"]
                if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                    final_message = item.get("text")


@asynccontextmanager
async def app_server(executable, checkout, test_python, test_scratch=None):
    process = await asyncio.create_subprocess_exec(
        executable, "app-server", "--listen", "stdio://",
        "-c", 'web_search="disabled"',
        "-c", 'shell_environment_policy.inherit="none"',
        "-c", "allow_login_shell=false",
        "-c", "mcp_servers={}",
        "-c", f'projects.{json.dumps(str(checkout))}.trust_level="untrusted"',
        "--disable", "apps",
        "--disable", "plugins",
        "--disable", "hooks",
        "--disable", "browser_use",
        "--disable", "in_app_browser",
        "--disable", "computer_use",
        "--disable", "skill_mcp_dependency_install",
        *permissions_args(executable, checkout, test_python, test_scratch),
        cwd=checkout, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024,
    )
    try:
        rpc = AppServer(process)
        await asyncio.wait_for(
            rpc.call("initialize", {
                "clientInfo": {"name": "brigadir_source_worker", "version": "1"},
                "capabilities": {"experimentalApi": True},
            }),
            timeout=20,
        )
        await rpc.send({"method": "initialized"})
        yield rpc
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()


class Ledger:
    def __init__(self, filename):
        self.filename = filename
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    request TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS active_workspace
                    ON jobs(workspace) WHERE status IN ('pending', 'running');
                CREATE TABLE IF NOT EXISTS threads (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    checkout_key TEXT NOT NULL,
                    base TEXT NOT NULL,
                    name TEXT NOT NULL,
                    used INTEGER,
                    window INTEGER,
                    draft_tree TEXT,
                    release_sha TEXT
                );
            """)

    def connect(self):
        return closing(sqlite3.connect(self.filename))

    def get_job(self, job_id):
        with self.connect() as db:
            return db.execute("SELECT request, status, result FROM jobs WHERE id=?", (job_id,)).fetchone()

    def get_thread(self, thread_id, workspace):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM threads WHERE id=? AND workspace=?", (thread_id, workspace),
            ).fetchone()
            return dict(row) if row else None

    def insert_job(self, job_id, job, request):
        with self.connect() as db, db:
            db.execute(
                "INSERT INTO jobs(id, workspace, request, status) VALUES (?, ?, ?, 'pending')",
                (job_id, job.workspace, request),
            )

    def start_job(self, job_id):
        with self.connect() as db, db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (job_id,))

    def finish_job(self, job_id, result):
        with self.connect() as db, db:
            db.execute(
                "UPDATE jobs SET status=?, result=? WHERE id=?",
                (result["status"], json.dumps(result), job_id),
            )

    def recover_jobs(self):
        interrupted = json.dumps(
            {"status": "failed", "summary": "Работа прервана перезапуском Codex. Проверьте состояние задачи."}
        )
        with self.connect() as db, db:
            db.execute("UPDATE jobs SET status='failed', result=? WHERE status='running'", (interrupted,))
            return db.execute("SELECT id, request FROM jobs WHERE status='pending' ORDER BY rowid").fetchall()

    def insert_thread(self, thread):
        with self.connect() as db, db:
            db.execute(
                "INSERT INTO threads(id, workspace, checkout_key, base, name) VALUES (?, ?, ?, ?, ?)",
                tuple(thread[key] for key in ("id", "workspace", "checkout_key", "base", "name")),
            )

    def update_thread(self, thread):
        with self.connect() as db, db:
            db.execute(
                "UPDATE threads SET name=?, used=?, window=?, draft_tree=?, release_sha=? WHERE id=?",
                tuple(thread[key] for key in ("name", "used", "window", "draft_tree", "release_sha", "id")),
            )


async def git(cwd, *args):
    process = await asyncio.create_subprocess_exec(
        "git", "-c", "core.hooksPath=/dev/null", "-C", str(cwd), *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=180)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode:
        raise RuntimeError(f"Git {args[0]} failed")
    return output.decode(errors="replace").strip()


async def make_checkout(source, base_ref, checkout):
    trusted_source = ("-c", f"safe.directory={source}")
    base = await git(source, *trusted_source, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    if not SHA.fullmatch(base):
        raise RuntimeError("Invalid source commit")
    await git(
        source, *trusted_source, "clone", "--no-local", "--no-checkout", "--", str(source), str(checkout),
    )
    await git(checkout, "checkout", "--detach", base)
    return base


async def verify_profile(rpc, checkout, python, private_file, profile):
    probe = """
import os
import sys

def allows(path, mode):
    try:
        fd = os.open(path, mode)
    except OSError:
        return False
    os.close(fd)
    return True

own, private, git_config, parent_env, workspace_writable = sys.argv[1:6]
passed = (
    allows(own, os.O_RDONLY)
    and allows(own, os.O_WRONLY) == (workspace_writable == "yes")
    and not allows(private, os.O_RDONLY)
    and not allows(git_config, os.O_WRONLY)
    and not allows(parent_env, os.O_RDONLY)
)
sys.exit(0 if passed else 1)
"""
    with tempfile.NamedTemporaryFile(prefix=".brigadir-profile-check-", dir=checkout) as own:
        result = await rpc.call("command/exec", {
            "command": [
                *(TEST_NETWORK_NAMESPACE if profile == TEST_PROFILE else ()),
                python, "-I", "-c", probe, own.name, str(private_file),
                str(checkout / ".git" / "config"), f"/proc/{os.getpid()}/environ",
                "yes" if profile == EDIT_PROFILE else "no",
            ],
            "cwd": str(checkout),
            "permissionProfile": profile,
            "timeoutMs": 15_000,
            "outputBytesCap": 1024,
        })
    if result.get("exitCode") != 0:
        raise JobError("Изоляция Codex не прошла проверку. Действие остановлено.")


async def verify_draft(rpc, checkout, python, temp):
    probe = await rpc.call("command/exec", {
        "command": [
            *TEST_NETWORK_NAMESPACE, python, "-I", "-c",
            "from tempfile import TemporaryFile; TemporaryFile().close()",
        ],
        "cwd": str(checkout),
        "env": {"TMPDIR": temp},
        "permissionProfile": TEST_PROFILE,
        "timeoutMs": 15_000,
        "outputBytesCap": 1024,
    })
    if probe.get("exitCode") != 0:
        raise JobError("Песочница тестов не разрешила запись во временную папку.")

    result = await rpc.call("command/exec", {
        "command": [*TEST_NETWORK_NAMESPACE, python, "-m", "unittest", "discover", "-s", "tests"],
        "cwd": str(checkout),
        "env": {
            "BOT_TOKEN": "123456:brigadir-release-test",
            "OPENAI_API_KEY": "brigadir-release-test",
            "DEEPSEEK_API_KEY": "",
            "DATABASE_PATH": f"{temp}/db.sqlite3",
            "TMPDIR": temp,
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        "permissionProfile": TEST_PROFILE,
        "timeoutMs": 180_000,
        "outputBytesCap": 8192,
    })
    if result.get("exitCode") != 0:
        raise JobError("Тесты правки не прошли. Релиз не подготовлен.")


async def bundle_commit(checkout, release_dir, sha):
    if not SHA.fullmatch(sha):
        raise RuntimeError("Invalid release commit")
    await git(checkout, "update-ref", RELEASE_REF, sha)
    with tempfile.TemporaryDirectory(prefix=".bundle-", dir=release_dir) as directory:
        bundle = Path(directory) / "release.bundle"
        await git(checkout, "bundle", "create", str(bundle), RELEASE_REF, f"^{sha}^")
        bundle.chmod(0o640)
        with bundle.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(bundle, release_dir / f"{sha}.bundle")
        directory_fd = os.open(release_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    return sha


def apply_usage(thread, usage):
    if isinstance(usage, dict):
        used = usage.get("last", {}).get("totalTokens")
        window = usage.get("modelContextWindow")
        thread["used"] = used if type(used) is int and used >= 0 else None
        thread["window"] = window if type(window) is int and window > 0 else None


def repository_links(raw, checkout, base):
    links = []
    if not isinstance(raw, list):
        return links
    for ref in raw[:5]:
        if not isinstance(ref, dict) or not isinstance(ref.get("path"), str):
            continue
        path = PurePosixPath(ref["path"])
        line = ref.get("line")
        if path.is_absolute() or not path.parts or any(part.startswith(".") for part in path.parts):
            continue
        file = checkout / path
        if not file.is_file() or not file.resolve().is_relative_to(checkout):
            continue
        if type(line) is int and 0 < line <= 1_000_000:
            url = f"{GITHUB_SOURCE}/{base}/{quote(path.as_posix(), safe='/')}#L{line}"
            if url not in links:
                links.append(url)
    return links


class Worker:
    def __init__(self, args):
        self.args = args
        self.ledger = Ledger(args.state_dir / "jobs.sqlite3")
        self.jobs = {}
        self.waiters = {}
        self.serial = asyncio.Lock()

    def start(self):
        for job_id, request in self.ledger.recover_jobs():
            self.schedule(job_id, Job.parse(job_id, json.loads(request)))

    def schedule(self, job_id, job):
        self.jobs[job_id] = asyncio.create_task(self.run(job_id, job))

    async def shutdown(self):
        tasks = tuple(self.jobs.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, job_id, job):
        try:
            async with self.serial:
                self.ledger.start_job(job_id)
                try:
                    result = await asyncio.wait_for(self.execute(job), timeout=900)
                except JobError as exc:
                    result = {"status": "failed", "summary": str(exc)}
                except Exception as exc:
                    LOGGER.error("Source operation %s failed (%s)", job.action, type(exc).__name__)
                    result = {"status": "failed", "summary": "Не удалось завершить задачу Codex."}
                self.ledger.finish_job(job_id, result)
        finally:
            self.jobs.pop(job_id, None)
            if event := self.waiters.pop(job_id, None):
                event.set()

    async def execute(self, job):
        thread = self.ledger.get_thread(job.thread_id, job.workspace) if job.thread_id else None
        if job.thread_id and not thread:
            raise JobError("Сессия Codex недоступна в этой теме.")
        if job.action == "status":
            return self.result(thread, "Сессия Codex готова." if thread else "В этой теме пока нет сессии Codex.")
        if not thread and job.action in {"rename", "compact", "deploy"}:
            raise JobError("В этой теме пока нет сессии Codex.")
        if job.action == "deploy":
            return await self.release(thread)

        new = not thread or job.action == "new"
        checkout_key = uuid4().hex if new else thread["checkout_key"]
        checkout = self.args.state_dir / "workspaces" / checkout_key
        if new:
            base = await make_checkout(self.args.source_repo, self.args.base_ref, checkout)

        editing = job.action == "edit"
        profile = EDIT_PROFILE if editing else READ_PROFILE
        async with app_server(self.args.codex_bin, checkout, self.args.test_python) as rpc:
            await verify_profile(rpc, checkout, self.args.test_python, self.ledger.filename, profile)
            settings = {"cwd": str(checkout), "approvalPolicy": "never", "permissions": profile}
            if new:
                response = await rpc.call("thread/start", {**settings, "ephemeral": False})
                self.verify_thread_profile(response, profile)
                thread_id = response["thread"]["id"]
                if not isinstance(thread_id, str) or not THREAD_ID.fullmatch(thread_id):
                    raise RuntimeError("Invalid thread identifier")
                thread = {
                    "id": thread_id, "workspace": job.workspace, "checkout_key": checkout_key,
                    "base": base, "name": "Исходники Бригадира",
                    "used": None, "window": None, "draft_tree": None, "release_sha": None,
                }
                self.ledger.insert_thread(thread)
                await rpc.call("thread/name/set", {"threadId": thread_id, "name": thread["name"]})
            else:
                response = await rpc.call(
                    "thread/resume", {**settings, "threadId": thread["id"], "excludeTurns": True},
                )
                self.verify_thread_profile(response, profile)

            if job.action == "new":
                return self.result(thread, "Создал новую сессию Codex.")
            if job.action == "rename":
                name = " ".join(clean_public_text(job.text, 120).split())
                if not name:
                    raise JobError("Укажите название сессии.")
                await rpc.call("thread/name/set", {"threadId": thread["id"], "name": name})
                thread["name"] = name
                self.ledger.update_thread(thread)
                return self.result(thread, "Переименовал сессию Codex.")
            if job.action == "compact":
                await rpc.call("thread/compact/start", {"threadId": thread["id"]})
                _, usage = await rpc.turn_result(thread["id"], None)
                thread.update(used=None, window=None)
                apply_usage(thread, usage)
                self.ledger.update_thread(thread)
                return self.result(thread, "Контекст сессии сжат.")

            if editing:
                thread.update(draft_tree=None, release_sha=None)
                self.ledger.update_thread(thread)
            result = await self.ask(rpc, thread, checkout, job, profile)

        if editing:
            await git(checkout, "add", "-A", "--", ".")
            tree = await git(checkout, "write-tree")
            if tree != await git(checkout, "rev-parse", "--verify", "HEAD^{tree}"):
                thread["draft_tree"] = tree
        self.ledger.update_thread(thread)
        return self.result(thread, **result)

    @staticmethod
    def verify_thread_profile(response, expected):
        profile = response.get("activePermissionProfile") or {}
        if profile.get("id") != expected or response.get("approvalPolicy") != "never":
            raise JobError("App Server не подтвердил безопасные разрешения сессии.")

    async def ask(self, rpc, thread, checkout, job, profile):
        write = job.action == "edit"
        instruction = (
            "Внеси запрошенные изменения только в рабочую копию и опиши их. "
            "Сохрани все требования проекта. Коммиты и релизы выполняет отдельный процесс."
            if write else
            "Объясни, как работает код. Проанализируй только исходники текущего проекта."
        )
        prompt = (
            f"{instruction}\nОтветь по-русски и кратко. В summary дай только объяснение или "
            "итог по проекту без секретов, логов, имен переменных окружения, служебных путей "
            "и ссылок. Имя сессии и заполнение контекста показываются в подтверждении бота. "
            "Начни summary сразу с ответа. Если заказаны ссылки, укажи пути относительно корня и номера строк "
            "отдельно в references. Иначе references должен быть пуст. Ниже — запрос Telegram.\n\n"
            f"Ссылки заказаны: {'да' if job.allow_links else 'нет'}.\n\n{job.text}"
        )
        response = await rpc.call("turn/start", {
            "threadId": thread["id"], "cwd": str(checkout),
            "approvalPolicy": "never", "permissions": profile,
            "input": [{"type": "text", "text": prompt}], "outputSchema": TURN_SCHEMA,
        })
        final, usage = await rpc.turn_result(thread["id"], response["turn"]["id"])
        apply_usage(thread, usage)
        try:
            response = json.loads(final)
            summary = clean_public_text(response["summary"], 2300)
        except (TypeError, KeyError, ValueError, AttributeError):
            raise JobError("Codex не вернул резюме в ожидаемом формате.") from None
        if not summary:
            raise JobError("Codex не вернул резюме задачи.")
        links = []
        if job.allow_links and not write and not await git(checkout, "status", "--porcelain"):
            if await git(checkout, "rev-parse", "--verify", "HEAD") == thread["base"]:
                links = repository_links(response.get("references"), checkout, thread["base"])
        return {"summary": summary, "links": links}

    async def release(self, thread):
        checkout = self.args.state_dir / "workspaces" / thread["checkout_key"]
        head = await git(checkout, "rev-parse", "--verify", "HEAD")
        if not thread["draft_tree"]:
            if thread["release_sha"] == head and not await git(checkout, "status", "--porcelain"):
                await bundle_commit(checkout, self.args.release_dir, head)
                return self.result(thread, "Подготовил ранее проверенный коммит.", release_sha=head)
            raise JobError("В этой сессии нет готовой правки для релиза.")

        await git(checkout, "add", "-A", "--", ".")
        tree = await git(checkout, "write-tree")
        if tree != thread["draft_tree"]:
            raise JobError("Рабочая копия изменилась после подготовки правки. Проверьте изменения.")
        with tempfile.TemporaryDirectory(prefix="release-tests-", dir=self.args.state_dir) as temp:
            async with app_server(self.args.codex_bin, checkout, self.args.test_python, temp) as rpc:
                await verify_profile(rpc, checkout, self.args.test_python, self.ledger.filename, TEST_PROFILE)
                await verify_draft(rpc, checkout, self.args.test_python, temp)
        await git(checkout, "add", "-A", "--", ".")
        if await git(checkout, "write-tree") != tree:
            raise JobError("Рабочая копия изменилась во время тестов. Проверьте правку.")
        sha = await git(
            checkout, "-c", "user.name=Brigadir", "-c", "user.email=brigadir@localhost",
            "commit-tree", tree, "-p", head, "-m", "Local Brigadir release",
        )
        await bundle_commit(checkout, self.args.release_dir, sha)
        await git(checkout, "update-ref", "HEAD", sha, head)
        thread.update(draft_tree=None, release_sha=sha)
        self.ledger.update_thread(thread)
        return self.result(thread, "Тесты прошли. Подготовил локальный коммит.", release_sha=sha)

    @staticmethod
    def result(thread, summary, **extra):
        return {
            "status": "done",
            "thread_id": thread["id"] if thread else None,
            "name": thread["name"] if thread else None,
            "used": thread["used"] if thread else None,
            "window": thread["window"] if thread else None,
            "summary": summary,
            "draft": bool(thread and (thread["draft_tree"] or thread["release_sha"])),
            **extra,
        }

    @staticmethod
    def public_job(stored):
        _, status, result = stored
        if status in {"pending", "running"}:
            return {"status": "pending"}
        return json.loads(result)

    async def put(self, request):
        job_id = request.match_info["id"]
        try:
            payload = await request.json()
            job = Job.parse(job_id, payload)
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="Invalid source job") from None
        encoded = json.dumps(payload, sort_keys=True)
        if existing := self.ledger.get_job(job_id):
            if existing[0] != encoded:
                raise web.HTTPConflict(text="Job identifier already used")
            return web.json_response(self.public_job(existing))
        try:
            self.ledger.insert_job(job_id, job, encoded)
        except sqlite3.IntegrityError:
            raise web.HTTPConflict(text="Source workspace is busy") from None
        self.schedule(job_id, job)
        return web.json_response({"status": "pending"}, status=202)

    async def get(self, request):
        job_id = request.match_info["id"]
        if not JOB_ID.fullmatch(job_id):
            raise web.HTTPNotFound()
        try:
            wait = min(25, max(0, int(request.query.get("wait", "0"))))
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid wait") from None
        job = self.ledger.get_job(job_id)
        if not job:
            raise web.HTTPNotFound()
        if wait and job[1] in {"pending", "running"}:
            event = self.waiters.setdefault(job_id, asyncio.Event())
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(event.wait(), timeout=wait)
            job = self.ledger.get_job(job_id)
        return web.json_response(self.public_job(job))


def absolute_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("an absolute path is required")
    return path


async def serve(args):
    args.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    (args.state_dir / "workspaces").mkdir(mode=0o700, exist_ok=True)
    if not args.release_dir.is_dir() or not args.source_repo.is_dir():
        raise RuntimeError("Provision the local source repository and release handoff directory")
    if args.socket.exists() and not stat.S_ISSOCK(args.socket.lstat().st_mode):
        raise RuntimeError("Socket path exists and is not a socket")

    worker = Worker(args)
    app = web.Application(client_max_size=64 * 1024)
    app.router.add_put("/jobs/{id}", worker.put)
    app.router.add_get("/jobs/{id}", worker.get)
    runner = web.AppRunner(app, handle_signals=True, access_log=None)
    await runner.setup()
    try:
        await web.UnixSite(runner, str(args.socket)).start()
        args.socket.chmod(0o660)
        worker.start()
        await asyncio.Future()
    finally:
        await worker.shutdown()
        await runner.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=absolute_path, required=True)
    parser.add_argument("--state-dir", type=absolute_path, required=True)
    parser.add_argument("--source-repo", type=absolute_path, required=True)
    parser.add_argument("--base-ref", default="refs/heads/main")
    parser.add_argument("--release-dir", type=absolute_path, required=True)
    parser.add_argument("--codex-bin", type=absolute_path, required=True)
    parser.add_argument("--test-python", type=absolute_path, required=True)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("run the source worker as its dedicated unprivileged user")
    args.codex_bin = str(args.codex_bin)
    args.test_python = str(args.test_python)
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    args.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.state_dir / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("a worker already owns this state directory")
        with suppress(KeyboardInterrupt, web.GracefulExit):
            asyncio.run(serve(args))


if __name__ == "__main__":
    main()
