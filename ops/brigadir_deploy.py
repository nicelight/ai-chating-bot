#!/usr/bin/env python3
"""Operator-installed host service for local Brigadir releases."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, contextmanager
import fcntl
import grp
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time

from aiohttp import web

REPOSITORY = Path("/root/projects/Brigadir")
PRODUCTION = Path("/opt/Brigadir")
STATE = Path("/var/lib/brigadir-deploy")
BUNDLES = Path("/var/lib/brigadir-codex/releases")
SOURCE_SEED = Path("/var/lib/brigadir-source/source.git")
ENV_FILE = Path("/etc/brigadir/brigadir.env")
SOURCE_WORK_COMPOSE = Path("/etc/brigadir/source-work.compose.yml")
SOCKET = Path("/run/brigadir-deploy/deploy.sock")
CONTAINER = "ai-chating-bot"
BUNDLE_REFS = ("refs/brigadir/prepared-release", "refs/heads/brigadir-release")
RELEASE_REF = "refs/heads/brigadir-local-release"
SHA = re.compile(r"[0-9a-f]{40}")
JOB_ID = re.compile(r"tg_-[1-9][0-9]{0,19}_[1-9][0-9]{0,19}")
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
BUILD_PATHS = ("Dockerfile", ".dockerignore", "requirements.txt", "src")
DOCKER = "/usr/bin/docker"
GIT = "/usr/bin/git"
COMMAND_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "GIT_CONFIG_NOSYSTEM": "1"}
UNCERTAIN = "Процесс деплоя прервался. Текущий релиз нужно проверить на сервере."
logger = logging.getLogger(__name__)


class ReleaseError(Exception):
    """A message safe to report back to the initiating chat."""


def command(arguments, *, timeout=30, **kwargs):
    return subprocess.run(
        arguments, check=True, env=COMMAND_ENV, timeout=timeout, **kwargs
    )


def git_args(repository, *arguments):
    return [
        GIT, "-C", str(repository), "-c", "core.hooksPath=/dev/null",
        "-c", "core.fsmonitor=false", "-c", "gc.auto=0", *arguments,
    ]


def git_output(repository, *arguments):
    return command(git_args(repository, *arguments), stdout=subprocess.PIPE).stdout


def trusted_path(path, *, directory=False):
    metadata = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
        raise ReleaseError("Файлы управления релизом требуют проверки оператором.")


@contextmanager
def exclusive_lock(name):
    with (STATE / name).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ReleaseError("На сервере уже выполняется операция деплоя.") from exc
        yield


def import_bundle(sha, destination):
    with closing_fd(os.open(BUNDLES, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)) as directory:
        fd = os.open(
            f"{sha}.bundle",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory,
        )
        with os.fdopen(fd, "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_BUNDLE_BYTES:
                raise ReleaseError("Пакет коммита имеет недопустимый формат или размер.")
            with destination.open("xb") as copy:
                remaining = MAX_BUNDLE_BYTES
                while data := source.read(1024 * 1024):
                    remaining -= len(data)
                    if remaining < 0:
                        raise ReleaseError("Пакет коммита превышает допустимый размер.")
                    copy.write(data)

    advertised_refs = git_output(REPOSITORY, "bundle", "list-heads", str(destination))
    if advertised_refs.splitlines() not in ([f"{sha} {ref}".encode()] for ref in BUNDLE_REFS):
        raise ReleaseError("Пакет содержит неожиданный коммит или ветку.")
    command(
        git_args(REPOSITORY, "bundle", "unbundle", str(destination)),
        timeout=120, stdout=subprocess.DEVNULL,
    )
    if git_output(REPOSITORY, "cat-file", "-t", sha).strip() != b"commit":
        raise ReleaseError("В пакете отсутствует заявленный коммит.")


@contextmanager
def closing_fd(number):
    try:
        yield number
    finally:
        os.close(number)


def validate_candidate(previous, sha):
    try:
        git_output(REPOSITORY, "merge-base", "--is-ancestor", previous, sha)
    except subprocess.CalledProcessError as exc:
        raise ReleaseError(
            "Черновик не основан на текущем релизе. Сначала обновите его относительно продакшена."
        ) from exc
    paths = git_output(REPOSITORY, "diff", "--name-only", "--no-renames", "-z", previous, sha)
    for path in paths.split(b"\0"):
        if path and path != b"README.md" and not path.startswith((b"src/", b"tests/", b"spec/")):
            raise ReleaseError("Этот коммит меняет файлы за пределами разрешённой области релиза.")


def export_build(sha, temp):
    archive = temp / "source.tar"
    staging = temp / "build"
    staging.mkdir()
    with archive.open("xb") as output:
        command(
            git_args(REPOSITORY, "archive", "--format=tar", sha, "--", *BUILD_PATHS),
            timeout=120, stdout=output,
        )
    with tarfile.open(archive) as build:
        for member in build:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
                raise ReleaseError("Исходники содержат недопустимую ссылку или тип файла.")
            destination = staging / path
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("xb") as output:
                    source = build.extractfile(member)
                    if source is None:
                        raise ReleaseError("Не удалось прочитать исходники для сборки.")
                    with source:
                        shutil.copyfileobj(source, output)
    return staging


def docker_output(*arguments):
    return command(
        [DOCKER, *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ).stdout


def container_state():
    fields = docker_output(
        "inspect", "--format", "{{.Id}} {{.Image}} {{.State.Status}} {{.State.StartedAt}}",
        CONTAINER,
    ).decode().split()
    if len(fields) != 4:
        raise ReleaseError("Docker вернул неожиданный статус контейнера.")
    return fields


def check_ready(container_id, image_id, marker, started_at):
    deadline = time.monotonic() + 90
    expected = f"BRIGADIR_TELEGRAM_READY {marker}".encode()
    while time.monotonic() < deadline:
        candidate_id, candidate_image, state, candidate_start = container_state()
        if (candidate_id, candidate_image) != (container_id, image_id):
            raise ReleaseError("После замены Docker запустил другой контейнер или образ.")
        if candidate_start != started_at or state != "running":
            raise ReleaseError("Новый контейнер остановился или перезапустился на этапе проверки.")
        logs = command(
            [DOCKER, "logs", "--since", started_at, "--tail", "500", container_id],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        ).stdout
        if any(line.rstrip().endswith(expected) for line in logs.splitlines()):
            if container_state() == [container_id, image_id, "running", started_at]:
                return
            raise ReleaseError("Состояние контейнера изменилось при проверке готовности.")
        time.sleep(2)
    raise ReleaseError("Новый контейнер не подтвердил получение обновлений Telegram.")


def clean_main_head():
    try:
        head_ref = git_output(REPOSITORY, "symbolic-ref", "--quiet", "HEAD").strip()
    except subprocess.CalledProcessError as exc:
        raise ReleaseError("Для релиза основной репозиторий должен быть на ветке main.") from exc
    if head_ref != b"refs/heads/main":
        raise ReleaseError("Для релиза основной репозиторий должен быть на ветке main.")
    if git_output(REPOSITORY, "status", "--porcelain"):
        raise ReleaseError("В основном репозитории есть локальные изменения.")
    return git_output(REPOSITORY, "rev-parse", "HEAD").decode().strip()


def perform_release(sha):
    if not SHA.fullmatch(sha):
        raise ReleaseError("Ожидался полный SHA коммита.")
    trusted_path(REPOSITORY, directory=True)
    trusted_path(PRODUCTION, directory=True)
    trusted_path(PRODUCTION / "docker-compose.yml")
    trusted_path(ENV_FILE)
    if (PRODUCTION / ".env").resolve() != ENV_FILE:
        raise ReleaseError("Конфигурация продакшена требует проверки оператором.")
    optional_compose = []
    if SOURCE_WORK_COMPOSE.exists() or SOURCE_WORK_COMPOSE.is_symlink():
        trusted_path(SOURCE_WORK_COMPOSE)
        optional_compose = ["-f", str(SOURCE_WORK_COMPOSE)]
    update_seed = SOURCE_SEED.exists() or SOURCE_SEED.is_symlink()
    if update_seed:
        trusted_path(SOURCE_SEED.parent, directory=True)
        trusted_path(SOURCE_SEED, directory=True)

    with exclusive_lock("release.lock"), tempfile.TemporaryDirectory(dir=STATE) as directory:
        temp = Path(directory)
        if git_output(PRODUCTION, "status", "--porcelain"):
            raise ReleaseError("В продакшен-каталоге есть локальные изменения.")
        previous = git_output(PRODUCTION, "rev-parse", "HEAD").decode().strip()
        main_before = clean_main_head()
        old_container, _, old_status, _ = container_state()
        if old_status != "running":
            raise ReleaseError("Текущий контейнер не запущен. Деплой требует проверки оператором.")
        bundle = temp / "release.bundle"
        try:
            import_bundle(sha, bundle)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReleaseError("Не удалось импортировать проверенный пакет коммита.") from exc
        validate_candidate(previous, sha)
        try:
            git_output(REPOSITORY, "merge-base", "--is-ancestor", main_before, sha)
        except subprocess.CalledProcessError as exc:
            raise ReleaseError("Черновик отстал от main. Подготовьте правку заново на актуальном коде.") from exc
        if sha == previous:
            raise ReleaseError("Этот коммит уже находится в продакшен-каталоге.")
        if update_seed:
            try:
                command(
                    git_args(SOURCE_SEED, "-c", "core.sharedRepository=0644",
                             "bundle", "unbundle", str(bundle)),
                    timeout=120,
                    stdout=subprocess.DEVNULL,
                    umask=0o022,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ReleaseError("Не удалось подготовить обновление копии исходников.") from exc

        staging = export_build(sha, temp)
        image = f"brigadir-local:{sha}"
        marker = secrets.token_hex(16)
        try:
            command(
                [DOCKER, "build", "--tag", image, "--label", f"org.opencontainers.image.revision={sha}", str(staging)],
                timeout=900,
            )
            image_id = docker_output("image", "inspect", "--format", "{{.Id}}", image).decode().strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReleaseError("Сборка завершилась ошибкой. Работающий контейнер сохранён.") from exc
        if re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None:
            raise ReleaseError("Docker не подтвердил ID образа. Работающий контейнер сохранён.")

        override = temp / "image.compose.yml"
        override.write_text(json.dumps({"services": {"bot": {
            "image": image,
            "environment": {"BRIGADIR_READINESS_MARKER": marker},
        }}}), encoding="utf-8")
        compose = [
            DOCKER, "compose", "-p", CONTAINER, "--project-directory", str(PRODUCTION),
            "--env-file", str(ENV_FILE), "-f", str(PRODUCTION / "docker-compose.yml"),
            *optional_compose, "-f", str(override),
        ]
        try:
            command([*compose, "config", "--quiet"])
            if clean_main_head() != main_before:
                raise ReleaseError("main изменилась во время сборки. Деплой нужно запустить заново.")
            command(git_args(PRODUCTION, "switch", "--detach", sha))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReleaseError("Не удалось подготовить релиз. Работающий контейнер сохранён.") from exc
        try:
            command(
                [*compose, "up", "-d", "--no-build", "--no-deps", "--pull", "never",
                 "--force-recreate", "bot"],
                timeout=120,
            )
            container_id, actual_image, state, started_at = container_state()
            if container_id == old_container or actual_image != image_id or state != "running":
                raise ReleaseError("Docker не запустил новый контейнер с проверенным образом.")
            check_ready(container_id, image_id, marker, started_at)
        except (OSError, subprocess.SubprocessError, ReleaseError) as exc:
            previous_is_running = False
            try:
                surviving_id, _, surviving_state, _ = container_state()
                previous_is_running = surviving_id == old_container and surviving_state == "running"
                if previous_is_running:
                    command(git_args(PRODUCTION, "switch", "--detach", previous))
            except (OSError, subprocess.SubprocessError, ReleaseError):
                logger.exception("Could not restore the previous checkout after release failure")
            else:
                if previous_is_running:
                    raise ReleaseError("Замена не удалась. Предыдущий контейнер продолжает работать.") from exc
            detail = str(exc) if isinstance(exc, ReleaseError) else "Docker не подтвердил замену контейнера."
            raise ReleaseError(f"{detail} Состояние сервиса нужно проверить на сервере.") from exc

        try:
            if clean_main_head() != main_before:
                raise ReleaseError("main изменилась во время запуска.")
            command(git_args(REPOSITORY, "merge", "--ff-only", "--no-edit", sha))
            command(git_args(REPOSITORY, "update-ref", RELEASE_REF, sha))
            if update_seed:
                # New pack files are source-only and must stay readable to the Codex service.
                command(
                    git_args(SOURCE_SEED, "-c", "core.sharedRepository=0644",
                             "update-ref", RELEASE_REF, sha),
                    umask=0o022,
                )
        except (OSError, subprocess.SubprocessError, ReleaseError) as exc:
            raise ReleaseError(
                f"Релиз {sha[:12]} запущен, но не удалось обновить main или указатель локальных релизов."
            ) from exc
        return f"Релиз {sha[:12]} запущен. Telegram polling подтверждён."


def connection():
    return closing(sqlite3.connect(STATE / "jobs.sqlite3"))


def result(row):
    release_sha, status, summary = row
    return {"release_sha": release_sha, "status": status, "summary": summary}


def job_row(db, job_id):
    return db.execute(
        "SELECT release_sha, status, summary FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()


def deploy_app():
    with connection() as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, release_sha TEXT NOT NULL, "
            "status TEXT NOT NULL, summary TEXT)"
        )
        db.execute("UPDATE jobs SET status = 'failed', summary = ? WHERE status = 'pending'", (UNCERTAIN,))

    running = {}

    async def execute(job_id, release_sha):
        try:
            summary = await asyncio.to_thread(perform_release, release_sha)
            status = "done"
        except ReleaseError as exc:
            summary, status = str(exc), "failed"
        except Exception:
            logger.exception("Release failed for %s", release_sha)
            summary, status = "Деплой завершился ошибкой. Состояние сервиса нужно проверить на сервере.", "failed"
        with connection() as db, db:
            db.execute("UPDATE jobs SET status = ?, summary = ? WHERE id = ?", (status, summary, job_id))

    async def submit(request):
        job_id = request.match_info["id"]
        try:
            body = await request.json()
        except ValueError as exc:
            raise web.HTTPBadRequest() from exc
        if not isinstance(body, dict) or set(body) != {"release_sha"}:
            raise web.HTTPBadRequest()
        release_sha = body["release_sha"]
        if not isinstance(release_sha, str) or not SHA.fullmatch(release_sha):
            raise web.HTTPBadRequest()
        with connection() as db, db:
            row = job_row(db, job_id)
            if row:
                if row[0] != release_sha:
                    return web.json_response({"error": "job_sha_conflict"}, status=409)
                return web.json_response(result(row))
            if db.execute("SELECT 1 FROM jobs WHERE status = 'pending'").fetchone():
                return web.json_response({"error": "release_busy"}, status=409)
            db.execute("INSERT INTO jobs VALUES (?, ?, 'pending', NULL)", (job_id, release_sha))
        task = asyncio.create_task(execute(job_id, release_sha))
        running[job_id] = task
        task.add_done_callback(lambda _: running.pop(job_id, None))
        return web.json_response(result((release_sha, "pending", None)))

    async def read(request):
        job_id = request.match_info["id"]
        try:
            wait = int(request.query.get("wait", "0"))
        except ValueError as exc:
            raise web.HTTPBadRequest() from exc
        if not 0 <= wait <= 25:
            raise web.HTTPBadRequest()
        task = running.get(job_id)
        if task is not None and wait:
            await asyncio.wait((task,), timeout=wait)
        with connection() as db:
            row = job_row(db, job_id)
        if row is None:
            raise web.HTTPNotFound()
        return web.json_response(result(row))

    async def finish(_application):
        if running:
            await asyncio.gather(*running.values(), return_exceptions=True)

    @web.middleware
    async def check_job_id(request, handler):
        if not JOB_ID.fullmatch(request.match_info.get("id", "")):
            raise web.HTTPNotFound()
        return await handler(request)

    app = web.Application(client_max_size=1024, middlewares=[check_job_id])
    app.add_routes([web.put("/jobs/{id}", submit), web.get("/jobs/{id}", read)])
    app.on_cleanup.append(finish)
    return app


def serve(socket_path, socket_group):
    trusted_path(socket_path.parent, directory=True)
    gid = int(socket_group) if socket_group.isdecimal() else grp.getgrnam(socket_group).gr_gid
    with exclusive_lock("broker.lock"), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        if socket_path.exists() or socket_path.is_symlink():
            metadata = socket_path.lstat()
            if metadata.st_uid != 0 or not stat.S_ISSOCK(metadata.st_mode):
                raise ReleaseError("Путь сокета занят.")
            socket_path.unlink()
        listener.bind(str(socket_path))
        os.chown(socket_path, 0, gid)
        os.chmod(socket_path, 0o660)
        try:
            web.run_app(deploy_app(), sock=listener, print=None, access_log=None)
        finally:
            socket_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", help="serve or a full local release SHA")
    parser.add_argument("--socket", type=Path, default=SOCKET)
    parser.add_argument("--socket-group", default="brigadir-bot")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if os.geteuid() != 0:
        parser.exit(1, "Deploy helper requires the operator-installed root service.\n")
    os.umask(0o077)
    STATE.mkdir(mode=0o700, exist_ok=True)
    trusted_path(STATE, directory=True)
    try:
        if args.action == "serve":
            serve(args.socket, args.socket_group)
        else:
            print(perform_release(args.action))
    except ReleaseError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
