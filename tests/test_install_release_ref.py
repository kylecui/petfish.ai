"""Remote source ref resolution for the core monorepo (plan unit 1a).

Contract (``.sisyphus/plans/installer-global-upgrade.md`` — "Remote source"):

- ``--branch X`` -> ref ``X`` and no network call.
- otherwise ``GET releases/latest`` and read ``tag_name``; any failure ->
  ``master`` plus exactly one warning line.
- ``--repo owner/name`` replaces the hardcoded owner/repo of the core monorepo.
- resolution is lazy (only when a remote fetch happens) and cached per process.
- the resolved ref reaches the actual fetch (tarball URL / ``git clone --branch``).
"""

from __future__ import annotations

import argparse
import json
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

import install as inst


class _Resp:
    """Minimal urlopen() context-manager response."""

    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *exc) -> bool:
        return False


def _fake_urlopen(calls, *, body: bytes = b"{}", status: int = 200, exc=None):
    def _open(req, timeout=None, **kwargs):
        calls.append(
            {
                "url": req.full_url,
                "headers": dict(req.headers),
                "timeout": timeout,
            }
        )
        if exc is not None:
            raise exc
        return _Resp(body, status=status)

    return _open


def _one_warning(capsys) -> str:
    err = capsys.readouterr().err
    assert "Traceback" not in err
    warnings = [ln for ln in err.splitlines() if ln.strip().startswith("!")]
    assert len(warnings) == 1, err
    return warnings[0]


@pytest.fixture(autouse=True)
def _fresh_source(monkeypatch):
    inst.configure_source()
    monkeypatch.setattr(inst, "_core_repo_extracted", None)
    yield
    inst._cleanup_staging()
    inst.configure_source()


class TestBranchOverride:
    def test_branch_sets_ref_without_network(self, monkeypatch, capsys):
        def _boom(*args, **kwargs):
            raise AssertionError("no network call expected when --branch is given")

        monkeypatch.setattr(inst, "urlopen", _boom)
        inst.configure_source(branch="dev-branch")

        owner, repo, ref, reason = inst.resolve_core_source()

        assert (owner, repo, ref) == ("kylecui", "petfish.ai", "dev-branch")
        assert reason == "--branch"
        assert "source: kylecui/petfish.ai@dev-branch (--branch)" in capsys.readouterr().err


class TestLatestRelease:
    def test_success_uses_tag_headers_and_info(self, monkeypatch, capsys):
        calls: list[dict] = []
        body = json.dumps({"tag_name": "v9.9.9"}).encode()
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen(calls, body=body))

        owner, repo, ref, reason = inst.resolve_core_source()

        assert (owner, repo, ref) == ("kylecui", "petfish.ai", "v9.9.9")
        assert reason == "latest release"
        assert calls[0]["url"] == (
            "https://api.github.com/repos/kylecui/petfish.ai/releases/latest"
        )
        headers = {k.lower(): v for k, v in calls[0]["headers"].items()}
        assert headers["accept"] == "application/vnd.github+json"
        assert headers["user-agent"] == "petfish-install"
        assert calls[0]["timeout"] == 10
        err = capsys.readouterr().err
        assert "source: kylecui/petfish.ai@v9.9.9 (latest release)" in err

    def test_cached_single_call_and_single_info(self, monkeypatch, capsys):
        calls: list[dict] = []
        body = json.dumps({"tag_name": "v1.0.0"}).encode()
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen(calls, body=body))

        inst.resolve_core_source()
        inst.resolve_core_source()

        assert len(calls) == 1
        assert capsys.readouterr().err.count("source:") == 1

    @pytest.mark.parametrize("tag", [None, "", 123, [], {}])
    def test_missing_or_non_string_tag_falls_back(self, monkeypatch, capsys, tag):
        body = json.dumps({"tag_name": tag}).encode()
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen([], body=body))

        _, _, ref, reason = inst.resolve_core_source()

        assert ref == "master"
        assert reason.startswith("fallback:")
        _one_warning(capsys)

    def test_invalid_json_falls_back(self, monkeypatch, capsys):
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen([], body=b"not json"))
        _, _, ref, reason = inst.resolve_core_source()
        assert ref == "master"
        assert "invalid json" in reason.lower()
        _one_warning(capsys)

    def test_network_error_falls_back(self, monkeypatch, capsys):
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen([], exc=URLError("boom")))
        _, _, ref, reason = inst.resolve_core_source()
        assert ref == "master"
        assert reason.startswith("fallback:")
        _one_warning(capsys)

    def test_http_error_falls_back(self, monkeypatch, capsys):
        err = HTTPError("u", 404, "not found", Message(), None)
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen([], exc=err))
        _, _, ref, reason = inst.resolve_core_source()
        assert ref == "master"
        assert "404" in reason
        _one_warning(capsys)

    def test_non_200_status_falls_back(self, monkeypatch, capsys):
        body = json.dumps({"tag_name": "v2"}).encode()
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen([], body=body, status=500))
        _, _, ref, reason = inst.resolve_core_source()
        assert ref == "master"
        assert "500" in reason
        _one_warning(capsys)


class TestRepoOverride:
    def test_repo_overrides_api_source(self, monkeypatch, capsys):
        calls: list[dict] = []
        body = json.dumps({"tag_name": "v3"}).encode()
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen(calls, body=body))
        inst.configure_source(repo="acme/fork")

        owner, repo, _, _ = inst.resolve_core_source()

        assert (owner, repo) == ("acme", "fork")
        assert calls[0]["url"] == (
            "https://api.github.com/repos/acme/fork/releases/latest"
        )

    def test_repo_spec_accepts_owner_name(self):
        assert inst._repo_spec("acme/fork") == "acme/fork"

    @pytest.mark.parametrize("bad", ["acme", "acme/", "/fork", "a/b/c", ""])
    def test_repo_spec_rejects_invalid(self, bad):
        with pytest.raises(argparse.ArgumentTypeError):
            inst._repo_spec(bad)

    def test_argparse_rejects_invalid_repo(self):
        parser = inst.build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--pack", "companion", "--repo", "bad"])


class TestRefReachesFetch:
    def _spy_fetch(self, monkeypatch):
        seen: dict[str, list] = {"tarball": [], "clone": []}

        def _fake_tarball(url, dest, github_token=None, max_retries=3):
            seen["tarball"].append(url)
            return False

        def _fake_clone(repo_url, dest_dir, ref=None, github_token=None, max_retries=3):
            seen["clone"].append({"url": repo_url, "ref": ref})
            dest_dir.mkdir(parents=True, exist_ok=True)
            return True

        monkeypatch.setattr(inst, "download_tarball", _fake_tarball)
        monkeypatch.setattr(inst, "download_git_clone", _fake_clone)
        return seen

    def test_branch_ref_reaches_tarball_and_clone(self, monkeypatch):
        seen = self._spy_fetch(monkeypatch)
        inst.configure_source(branch="feature-x")

        inst._ensure_core_repo_extracted()

        tarball_url = seen["tarball"][0]
        clone = seen["clone"][0]
        # A tag/branch ref must go through the generic tarball endpoint, not
        # refs/heads/ (which fails for tags).
        assert "/feature-x" in tarball_url
        assert "refs/heads/" not in tarball_url
        assert clone["ref"] == "feature-x"

    def test_repo_override_reaches_fetch(self, monkeypatch):
        seen = self._spy_fetch(monkeypatch)
        inst.configure_source(repo="acme/fork", branch="main")

        inst._ensure_core_repo_extracted()

        tarball_url = seen["tarball"][0]
        clone = seen["clone"][0]
        assert "acme/fork" in tarball_url
        assert "acme/fork" in clone["url"]
        assert clone["ref"] == "main"


class TestLocalDevCheckoutNoNetwork:
    def test_local_pack_found_without_api_call(self, monkeypatch, tmp_path):
        def _boom(*args, **kwargs):
            raise AssertionError("no network call in local dev-checkout mode")

        monkeypatch.setattr(inst, "urlopen", _boom)

        fake_root = tmp_path / "root"
        pack_dir = fake_root / "packs" / "core" / "petfish-companion-skill"
        pack_dir.mkdir(parents=True)
        (pack_dir / "pack-manifest.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(inst, "SCRIPT_ROOT", fake_root)

        found = inst.find_pack_dir_enhanced("petfish-companion-skill")

        assert found == pack_dir
