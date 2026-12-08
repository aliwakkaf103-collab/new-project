"""Auto-PR (self-learning loop stage 3, PR mode): an approved forged skill is proposed to GitHub as a pull request, never pushed to main.
Files: app/forged/<name>.py (the code) and app/forged/<name>.json (manifest with the code's sha256, tests, scope). Ali reviews and merges;
the next deploy loads merged skills through Forge.load_repo() which re-checks every sha256, so edited or half-merged code never runs.
Uses githubkit (typed async client). The token is a fine-grained one for one repo (Contents + Pull requests), read from env only."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from dataclasses import dataclass

from app import freeze

log = logging.getLogger("autopr")
DIR = "app/forged"
NAME_OK = re.compile(r"^[a-z0-9_]{3,30}$")


@dataclass
class PRResult:
    url: str = ""
    error: str = ""
    number: int = 0


def sha256(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def manifest(name: str, description: str, code: str, scope: str, tests) -> str:
    return json.dumps({"name": name, "description": description, "sha256": sha256(code), "scope": scope, "tests": tests}, ensure_ascii=False, indent=1)


class AutoPR:
    def __init__(self, token: str, repo: str, base: str = "", gh=None):
        self.repo, self.base = repo, base
        self.owner, _, self.name = repo.partition("/")
        if gh is None:
            from githubkit import GitHub
            gh = GitHub(token)
        self.gh = gh

    async def propose(self, name: str, description: str, code: str, scope: str, tests) -> PRResult:
        if not NAME_OK.match(name) or not self.owner or not self.name:
            return PRResult(error="bad name or repo")
        try:
            r = self.gh.rest
            base = self.base or (await r.repos.async_get(self.owner, self.name)).parsed_data.default_branch
            sha = (await r.git.async_get_ref(self.owner, self.name, f"heads/{base}")).parsed_data.object_.sha
            branch = f"forge/{name}-{sha256(code)[:8]}"
            try:
                await r.git.async_create_ref(self.owner, self.name, data={"ref": f"refs/heads/{branch}", "sha": sha})
            except Exception as e:  # same code proposed twice: the branch exists, open nothing new
                if "422" in str(e) or "already exists" in str(e).lower() or "Reference" in str(e):
                    return PRResult(error="already proposed")
                raise
            for path, content in ((f"{DIR}/{name}.py", code), (f"{DIR}/{name}.json", manifest(name, description, code, scope, tests))):
                await r.repos.async_create_or_update_file_contents(
                    self.owner, self.name, path, data={"message": f"forge: add {name}", "content": base64.b64encode(content.encode()).decode(), "branch": branch})
            body = (f"**Forged skill `{name}`**\n\n{description}\n\nScope: `{scope}`\nsha256: `{sha256(code)}`\n\n"
                    f"Tests passed in the E2B sandbox ({len(tests)}). Opened automatically after the owner typed the approval in Telegram. "
                    "Review the code, then merge; the bot loads it on the next deploy and re-checks the sha256. Close the PR to reject.")
            pr = (await r.pulls.async_create(self.owner, self.name, data={"title": f"Forge: {name}", "head": branch, "base": base, "body": body})).parsed_data
            return PRResult(url=pr.html_url, number=int(getattr(pr, "number", 0) or 0))
        except Exception as e:
            log.warning("autopr failed: %s", type(e).__name__)
            return PRResult(error=type(e).__name__)


    async def read_file(self, path: str, ref: str = "") -> str | None:
        """Text of a file at the base branch (or ref), None when missing. Used by the Operator to patch the deployed code."""
        try:
            r = self.gh.rest
            ref = ref or self.base or (await r.repos.async_get(self.owner, self.name)).parsed_data.default_branch
            data = (await r.repos.async_get_content(self.owner, self.name, path, params={"ref": ref})).parsed_data
            return base64.b64decode(data.content).decode("utf-8")
        except Exception:
            return None

    async def propose_change(self, slug: str, title: str, body: str, files: dict[str, str], prefix: str = "fix") -> PRResult:
        """Open a PR with the given full-file contents on a new branch <prefix>/<slug>. Never pushes to the base branch.
        Protected paths (CI, auth, vault, this machinery) can never appear in an automated PR."""
        if not re.match(r"^[a-z0-9_\-]{3,50}$", slug) or not files:
            return PRResult(error="bad slug or no files")
        if any(freeze.protected(p) for p in files):
            return PRResult(error="protected path")
        try:
            r = self.gh.rest
            base = self.base or (await r.repos.async_get(self.owner, self.name)).parsed_data.default_branch
            sha = (await r.git.async_get_ref(self.owner, self.name, f"heads/{base}")).parsed_data.object_.sha
            branch = f"{prefix}/{slug}"
            try:
                await r.git.async_create_ref(self.owner, self.name, data={"ref": f"refs/heads/{branch}", "sha": sha})
            except Exception as e:
                if "422" in str(e) or "already exists" in str(e).lower() or "Reference" in str(e):
                    return PRResult(error="already proposed")
                raise
            for path, content in files.items():
                cur = None
                try:
                    cur = (await r.repos.async_get_content(self.owner, self.name, path, params={"ref": branch})).parsed_data.sha
                except Exception:
                    pass
                data = {"message": f"fix: {title}"[:200], "content": base64.b64encode(content.encode()).decode(), "branch": branch}
                if cur:
                    data["sha"] = cur
                await r.repos.async_create_or_update_file_contents(self.owner, self.name, path, data=data)
            pr = (await r.pulls.async_create(self.owner, self.name, data={"title": title[:200], "head": branch, "base": base, "body": body})).parsed_data
            return PRResult(url=pr.html_url, number=int(getattr(pr, "number", 0) or 0))
        except Exception as e:
            log.warning("autopr change failed: %s", type(e).__name__)
            return PRResult(error=type(e).__name__)


    async def get_pr(self, number: int) -> dict | None:
        """{state, merged, head_ref, head_sha, merge_sha, mergeable} or None."""
        try:
            pr = (await self.gh.rest.pulls.async_get(self.owner, self.name, number)).parsed_data
            return {"state": pr.state, "merged": bool(pr.merged), "head_ref": pr.head.ref, "head_sha": pr.head.sha,
                    "merge_sha": getattr(pr, "merge_commit_sha", None), "mergeable": pr.mergeable}
        except Exception:
            return None

    async def merge_pr(self, number: int, title: str = "") -> tuple[bool, str]:
        """Squash-merge. Returns (ok, merge_sha or error name). A merge writes the base branch (= deploys),
        so it is frozen by default (external review 5:43): Ali merges on GitHub, the bot never does."""
        if freeze.frozen("merge"):
            return False, "frozen: self-merge is off, merge on GitHub"
        try:
            res = (await self.gh.rest.pulls.async_merge(self.owner, self.name, number, data={"merge_method": "squash", "commit_title": title[:200]} if title else {"merge_method": "squash"})).parsed_data
            return bool(res.merged), (res.sha or "")
        except Exception as e:
            return False, type(e).__name__

    async def close_pr(self, number: int) -> bool:
        try:
            await self.gh.rest.pulls.async_update(self.owner, self.name, number, data={"state": "closed"})
            return True
        except Exception:
            return False

    async def head_sha(self) -> str:
        r = self.gh.rest
        base = self.base or (await r.repos.async_get(self.owner, self.name)).parsed_data.default_branch
        return (await r.git.async_get_ref(self.owner, self.name, f"heads/{base}")).parsed_data.object_.sha

    async def revert_to_parent(self, merge_sha: str, message: str) -> tuple[bool, str]:
        """Restore the tree of merge_sha's first parent as ONE new commit on the base branch (fast-forward, no force).
        Refuses when something else landed after merge_sha, so nobody's later work is silently undone.
        This is the brake Ali explicitly pre-authorized (11:13: auto-revert of a bad deploy to the previous
        known-good); it stays live unless SELF_DEPLOY is flipped to False."""
        if freeze.frozen("deploy"):
            return False, "frozen: auto-revert is off"
        try:
            r = self.gh.rest
            base = self.base or (await r.repos.async_get(self.owner, self.name)).parsed_data.default_branch
            head = await self.head_sha()
            if head != merge_sha:
                return False, "newer commits exist"
            commit = (await r.git.async_get_commit(self.owner, self.name, merge_sha)).parsed_data
            parent = commit.parents[0].sha
            tree = (await r.git.async_get_commit(self.owner, self.name, parent)).parsed_data.tree.sha
            new = (await r.git.async_create_commit(self.owner, self.name, data={"message": message[:200], "tree": tree, "parents": [head]})).parsed_data.sha
            await r.git.async_update_ref(self.owner, self.name, f"heads/{base}", data={"sha": new, "force": False})
            return True, new
        except Exception as e:
            return False, type(e).__name__
