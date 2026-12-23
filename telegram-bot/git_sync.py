"""Async Git synchronization helper for committing menu updates to GitHub."""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import tempfile
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)


class GitSyncError(RuntimeError):
    """Raised when a Git synchronization or push operation fails."""


class GitSync:
    """Manages a dedicated local Git checkout synced with GitHub."""

    def __init__(
        self,
        repo_dir: Path,
        repo_url: str,
        branch: str = "main",
        github_token: Optional[str] = None,
        ssh_key_path: Optional[str] = None,
        author_name: str = "Hiran Menu Bot",
        author_email: str = "bot@hiranhouse.com",
        command_timeout: float = 45.0,
    ) -> None:
        self.repo_dir = Path(repo_dir)
        self.repo_url = repo_url.strip()
        self.branch = branch.strip() or "main"
        self.github_token = (github_token or "").strip() or None
        self.ssh_key_path = (ssh_key_path or "").strip() or None
        self.author_name = author_name
        self.author_email = author_email
        self.command_timeout = command_timeout
        self._lock = asyncio.Lock()
        self._askpass_path: Optional[Path] = None

    def _sanitize(self, text: str) -> str:
        if self.github_token:
            return text.replace(self.github_token, "***")
        return text

    def _ensure_askpass_script(self) -> Path:
        if self._askpass_path and self._askpass_path.is_file():
            return self._askpass_path
        fd, path_str = tempfile.mkstemp(prefix="hiran_git_askpass_", suffix=".sh")
        script = (
            "#!/bin/sh\n"
            'case "$1" in\n'
            '  *Username*|*username*) printf "%s\\n" "x-access-token" ;;\n'
            '  *) printf "%s\\n" "$HIRAN_GIT_TOKEN" ;;\n'
            "esac\n"
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(script)
        os.chmod(path_str, stat.S_IRWXU)
        self._askpass_path = Path(path_str)
        return self._askpass_path

    def cleanup(self) -> None:
        if self._askpass_path and self._askpass_path.exists():
            try:
                self._askpass_path.unlink()
            except OSError:
                pass
            self._askpass_path = None

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        if self.github_token and self.repo_url.startswith(("http://", "https://")):
            askpass = self._ensure_askpass_script()
            env["GIT_ASKPASS"] = str(askpass)
            env["HIRAN_GIT_TOKEN"] = self.github_token
        if self.ssh_key_path:
            key = os.path.expanduser(self.ssh_key_path)
            env["GIT_SSH_COMMAND"] = (
                f'ssh -i "{key}" -o BatchMode=yes -o StrictHostKeyChecking=accept-new'
            )
        return env

    async def _run_git(self, args: Sequence[str], cwd: Optional[Path] = None) -> str:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(cwd) if cwd else None,
            env=self._build_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=self.command_timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise GitSyncError(f"git {' '.join(args)} timed out after {self.command_timeout}s")

        stdout = self._sanitize(stdout_b.decode("utf-8", errors="replace").strip())
        stderr = self._sanitize(stderr_b.decode("utf-8", errors="replace").strip())
        if proc.returncode != 0:
            detail = stderr or stdout or f"exit code {proc.returncode}"
            raise GitSyncError(f"git {args[0]} failed: {detail}")
        return stdout

    async def _configure_local_repo(self) -> None:
        await self._run_git(["config", "user.name", self.author_name], cwd=self.repo_dir)
        await self._run_git(["config", "user.email", self.author_email], cwd=self.repo_dir)
        await self._run_git(["remote", "set-url", "origin", self.repo_url], cwd=self.repo_dir)

    async def _sync_unlocked(self) -> None:
        if not (self.repo_dir / ".git").is_dir():
            self.repo_dir.parent.mkdir(parents=True, exist_ok=True)
            logger.info("Cloning repository %s (branch %s) into %s", self.repo_url, self.branch, self.repo_dir)
            await self._run_git(
                [
                    "clone",
                    "--branch",
                    self.branch,
                    "--single-branch",
                    self.repo_url,
                    str(self.repo_dir),
                ]
            )
            await self._configure_local_repo()
            return

        await self._configure_local_repo()
        await self._run_git(["fetch", "origin", self.branch], cwd=self.repo_dir)
        await self._run_git(["checkout", "-B", self.branch, f"origin/{self.branch}"], cwd=self.repo_dir)
        await self._run_git(["reset", "--hard", f"origin/{self.branch}"], cwd=self.repo_dir)

    async def ensure_ready(self) -> None:
        async with self._lock:
            await self._sync_unlocked()

    async def sync(self) -> None:
        async with self._lock:
            await self._sync_unlocked()

    async def apply_and_push(
        self,
        apply_fn: Callable[[], Tuple[bool, List[str], str]],
        max_retries: int = 2,
    ) -> bool:
        """Sync with remote, execute apply_fn(), commit changed paths, and push.

        apply_fn() must return (changed: bool, rel_paths: list[str], commit_message: str).
        Returns True if a commit was created and pushed, False if no change was needed.
        """
        async with self._lock:
            last_error: Optional[Exception] = None
            for attempt in range(1, max_retries + 1):
                await self._sync_unlocked()
                changed, rel_paths, commit_message = apply_fn()
                if not changed:
                    return False

                await self._run_git(["add", "--", *rel_paths], cwd=self.repo_dir)
                status = await self._run_git(["status", "--porcelain"], cwd=self.repo_dir)
                if not status:
                    return False

                await self._run_git(["commit", "-m", commit_message], cwd=self.repo_dir)
                try:
                    await self._run_git(["push", "origin", self.branch], cwd=self.repo_dir)
                    logger.info("Pushed commit: %s", commit_message)
                    return True
                except GitSyncError as exc:
                    last_error = exc
                    logger.warning(
                        "Push attempt %d/%d failed (%s); resetting working tree.",
                        attempt,
                        max_retries,
                        exc,
                    )
                    try:
                        await self._sync_unlocked()
                    except Exception:
                        pass

            assert last_error is not None
            raise last_error
