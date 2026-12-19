import hashlib
import io
import tarfile

import pytest

from ois.integrations.notion.agent_skills import (
    NotionAgentSkillsClient,
    NotionPluginClient,
    SignedArchiveDownloader,
    build_skill_archive,
    read_safe_tar_gz,
)
from ois.infrastructure.source_gateway.credentials import CredentialRef
from ois.integrations.notion.contracts import NotionApiResponse, NotionOperationContext


class FakeClient:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def request(self, operation, **kwargs):
        self.calls.append((operation, kwargs))
        return self.responses.pop(0)

    def compute_approval_digest(self, **kwargs):
        return hashlib.sha256(kwargs["raw_body"]).hexdigest()


def _context():
    return NotionOperationContext(
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        actor_id="test-agent",
        credential_ref=CredentialRef(
            "notion-token",
            "tenant-a",
            "notion",
            ("read_content", "insert_content", "update_content"),
        ),
        correlation_id="notion-agent-skills-test",
        permission_scopes=(
            "notion.plugins.read",
            "notion.skills.read",
            "notion.skills.write",
        ),
    )


def _skill_files():
    return {
        "SKILL.md": (
            b"---\nname: test-skill\ndescription: A test skill.\n---\n\n"
            b"# Test skill\n"
        ),
        "references/guide.md": b"# Guide\n",
    }


def test_build_skill_archive_round_trips_valid_skill_directory():
    archive = build_skill_archive(_skill_files())
    files = read_safe_tar_gz(archive)
    assert files["SKILL.md"].startswith(b"---\n")
    assert files["references/guide.md"] == b"# Guide\n"


def test_build_skill_archive_requires_name_and_description_frontmatter():
    with pytest.raises(ValueError, match="frontmatter missing"):
        build_skill_archive({"SKILL.md": b"---\nname: no-description\n---\n"})


def test_build_skill_archive_rejects_path_traversal():
    with pytest.raises(ValueError, match="unsafe path"):
        build_skill_archive({"../outside.txt": b"no"})


def test_safe_archive_reader_rejects_symlink_entries():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        info = tarfile.TarInfo("skill/SKILL.md")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../outside"
        tar.addfile(info)
    with pytest.raises(ValueError, match="unsupported link"):
        read_safe_tar_gz(stream.getvalue())


def test_signed_archive_downloader_rejects_non_s3_urls_before_network():
    downloader = SignedArchiveDownloader()
    with pytest.raises(ValueError, match="Amazon S3"):
        downloader.download("https://example.com/skill.tar.gz")


def test_plugin_and_skill_directory_routes_use_official_api_contracts():
    client = FakeClient(
        [
            NotionApiResponse(200, {"results": [], "has_more": False}),
            NotionApiResponse(
                200,
                {
                    "id": "plugin-1",
                    "version_id": "a" * 64,
                    "url": "https://s3.us-west-2.amazonaws.com/file",
                },
            ),
            NotionApiResponse(
                200,
                {
                    "id": "skill-1",
                    "version_id": "b" * 64,
                    "url": "https://s3.us-west-2.amazonaws.com/file",
                },
            ),
        ]
    )
    skills = NotionAgentSkillsClient(client)
    plugins = NotionPluginClient(skills)
    context = _context()

    listed = plugins.list_plugins(context=context)
    plugin = plugins.get_plugin_directory("plugin-1", context=context)
    skill = skills.get_skill_directory("skill-1", context=context)

    assert listed.status_code == 200
    assert plugin.version_id == "a" * 64
    assert skill.version_id == "b" * 64
    assert client.calls[0][0].endpoint == "/v1/ai/plugins"
    assert client.calls[1][0].endpoint == "/v1/ai/plugins/{plugin_id}"
    assert client.calls[2][0].endpoint == "/v1/ai/skills/{skill_id}"


def test_upload_skill_uses_multipart_and_existing_skill_page_route():
    client = FakeClient(
        [
            NotionApiResponse(200, {"status": "completed", "version_id": "c" * 64}),
            NotionApiResponse(
                200,
                {
                    "id": "skill-page-1",
                    "version_id": "c" * 64,
                    "url": "https://s3.us-west-2.amazonaws.com/file",
                },
                request_id="readback-1",
            ),
        ]
    )
    skills = NotionAgentSkillsClient(client)
    context = _context()
    prepared = skills.prepare_skill_upload("skill-page-1", _skill_files(), context=context)
    result = skills.upload_skill(prepared, context=context)

    operation, kwargs = client.calls[0]
    assert result.payload["status"] == "completed"
    assert result.read_back_verified is True
    assert result.read_back_request_id == "readback-1"
    assert operation.endpoint == "/v1/ai/skills/{skill_id}/upload"
    assert kwargs["path_params"] == {"skill_id": "skill-page-1"}
    assert kwargs["content_type"].startswith("multipart/form-data; boundary=")
    assert b"Content-Disposition: form-data; name=\"file\"" in kwargs["raw_body"]
    assert b"SKILL.md" in kwargs["raw_body"]
    assert prepared.payload_sha256 == hashlib.sha256(prepared.body).hexdigest()



class FakeDownloader:
    def __init__(self, archive):
        self.archive = archive

    def download(self, signed_url):
        assert signed_url.startswith("https://s3.")
        return self.archive


def _tar_archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for path, content in files.items():
            info = tarfile.TarInfo(path)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def test_plugin_download_validates_plugin_manifest():
    archive = _tar_archive({"plugin.json": b'{"name":"test-plugin","version":"1.0.0"}'})
    client = FakeClient(
        [
            NotionApiResponse(
                200,
                {
                    "id": "plugin-1",
                    "version_id": "d" * 64,
                    "url": "https://s3.us-west-2.amazonaws.com/plugin",
                },
            )
        ]
    )
    skills = NotionAgentSkillsClient(client, downloader=FakeDownloader(archive))
    result = skills.download_plugin("plugin-1", context=_context())
    assert result.version_id == "d" * 64
    assert "plugin.json" in result.files


def test_plugin_download_rejects_invalid_manifest_json():
    archive = _tar_archive({"plugin.json": b"{invalid"})
    client = FakeClient(
        [
            NotionApiResponse(
                200,
                {
                    "id": "plugin-1",
                    "version_id": "e" * 64,
                    "url": "https://s3.us-west-2.amazonaws.com/plugin",
                },
            )
        ]
    )
    skills = NotionAgentSkillsClient(client, downloader=FakeDownloader(archive))
    with pytest.raises(ValueError, match="valid UTF-8 JSON"):
        skills.download_plugin("plugin-1", context=_context())



def test_signed_archive_downloader_allows_only_expected_s3_host_patterns():
    assert SignedArchiveDownloader._is_allowed_s3_host("s3.amazonaws.com")
    assert SignedArchiveDownloader._is_allowed_s3_host(
        "prod-files-secure.s3.us-west-2.amazonaws.com"
    )
    assert not SignedArchiveDownloader._is_allowed_s3_host("evil.amazonaws.com")
    assert not SignedArchiveDownloader._is_allowed_s3_host(
        "s3.amazonaws.com.attacker.example"
    )



def test_agent_skill_version_id_is_treated_as_opaque():
    client = FakeClient(
        [
            NotionApiResponse(
                200,
                {
                    "id": "skill-page-1",
                    "version_id": "notion-version-2026-12-01",
                    "url": "https://s3.us-west-2.amazonaws.com/skill",
                },
            )
        ]
    )
    result = NotionAgentSkillsClient(client).get_skill_directory(
        "skill-page-1",
        context=_context(),
    )
    assert result.version_id == "notion-version-2026-12-01"
