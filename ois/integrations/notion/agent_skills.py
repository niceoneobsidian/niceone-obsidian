"""Notion Agent Skills and Agent Plugins API integration."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .client import NotionApiClient
from .contracts import (
    NotionApiResponse,
    NotionOperationContext,
    NotionOperationContract,
    NotionResourceRef,
)
from .registry import NOTION_OPERATIONS

MAX_SKILL_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True)
class SignedDirectory:
    resource_id: str
    version_id: str
    url: str = field(repr=False)
    request_id: str | None = None


@dataclass(frozen=True)
class PreparedSkillUpload:
    skill_id: str
    archive: bytes = field(repr=False)
    body: bytes = field(repr=False)
    content_type: str
    payload_sha256: str


@dataclass(frozen=True)
class SkillArchive:
    files: Mapping[str, bytes]
    version_id: str | None = None


class _AmazonS3RedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ):
        parsed = urlsplit(newurl)
        if (
            parsed.scheme != "https"
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or not SignedArchiveDownloader._is_allowed_s3_host(parsed.hostname)
        ):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class SignedArchiveDownloader:
    """Download temporary Notion S3 archives without forwarding Notion credentials."""

    def __init__(self, *, max_download_bytes: int = MAX_DOWNLOAD_BYTES) -> None:
        self._max_download_bytes = max_download_bytes
        self._opener = build_opener(_AmazonS3RedirectHandler())

    @staticmethod
    def _is_allowed_s3_host(host: str | None) -> bool:
        if not host:
            return False
        return bool(
            re.fullmatch(
                r"(?:s3(?:\.[a-z0-9-]+)?|[a-z0-9.-]+\.s3(?:\.[a-z0-9-]+)?)\.amazonaws\.com",
                host,
            )
        )

    def download(self, signed_url: str) -> bytes:
        parsed = urlsplit(signed_url)
        if (
            parsed.scheme != "https"
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or not self._is_allowed_s3_host(parsed.hostname)
        ):
            raise ValueError("Notion archive URL must be an HTTPS Amazon S3 URL")
        request = Request(signed_url, headers={"Accept": "application/gzip"})
        try:
            with self._opener.open(request, timeout=30) as response:
                content = response.read(self._max_download_bytes + 1)
        except HTTPError as exc:
            raise RuntimeError(f"Notion archive download failed with HTTP {exc.code}") from exc
        if len(content) > self._max_download_bytes:
            raise ValueError("Notion archive exceeds the configured download size limit")
        return content


def read_safe_tar_gz(archive: bytes) -> dict[str, bytes]:
    """Read a gzip tar archive without extracting paths or accepting links."""
    if len(archive) > MAX_DOWNLOAD_BYTES:
        raise ValueError("compressed archive exceeds the download size limit")
    files: dict[str, bytes] = {}
    total_size = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            members = tar.getmembers()
            if len(members) > 5000:
                raise ValueError("archive contains too many entries")
            for member in members:
                path = PurePosixPath(member.name)
                if (
                    path.is_absolute()
                    or not path.parts
                    or any(part in {"", ".", ".."} for part in path.parts)
                    or "\\" in member.name
                ):
                    raise ValueError("archive contains an unsafe path")
                if member.issym() or member.islnk() or member.isdev():
                    raise ValueError("archive contains an unsupported link or device entry")
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("archive contains an unsupported entry type")
                total_size += member.size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    raise ValueError("archive uncompressed size exceeds the safety limit")
                stream = tar.extractfile(member)
                if stream is None:
                    raise ValueError("archive contains an unreadable file")
                files[str(path)] = stream.read(member.size + 1)
                if len(files[str(path)]) != member.size:
                    raise ValueError("archive file size does not match its header")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValueError("invalid gzip tar archive") from exc
    return files


def _validate_skill_markdown(content: bytes) -> None:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SKILL.md must be UTF-8") from exc
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md requires YAML frontmatter")
    end = text.find("\n---", 4)
    if end < 0:
        raise ValueError("SKILL.md frontmatter is not closed")
    frontmatter = text[4:end]
    required = {"name", "description"}
    present = {
        match.group(1)
        for line in frontmatter.splitlines()
        if (match := re.match(r"^([a-zA-Z0-9_-]+)\s*:", line))
    }
    missing = required - present
    if missing:
        raise ValueError("SKILL.md frontmatter missing: " + ", ".join(sorted(missing)))


def build_skill_archive(files: Mapping[str, bytes]) -> bytes:
    """Build and validate a gzip tar archive suitable for the Agent Skills API."""
    normalized: dict[str, bytes] = {}
    total_size = 0
    if len(files) > 5000:
        raise ValueError("skill archive contains too many files")
    for raw_path, content in files.items():
        path = PurePosixPath(raw_path)
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {"", ".", ".."} for part in path.parts)
            or "\\" in raw_path
        ):
            raise ValueError("skill archive contains an unsafe path")
        if not isinstance(content, bytes):
            raise TypeError("skill archive file contents must be bytes")
        total_size += len(content)
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("skill archive uncompressed size exceeds the safety limit")
        normalized[str(path)] = content
    skill_paths = [path for path in normalized if PurePosixPath(path).name == "SKILL.md"]
    if len(skill_paths) != 1:
        raise ValueError("skill archive must contain exactly one SKILL.md")
    skill_path = PurePosixPath(skill_paths[0])
    if len(skill_path.parts) > 2:
        raise ValueError("SKILL.md must be at archive root or one skill-named directory")
    _validate_skill_markdown(normalized[skill_paths[0]])

    output = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as tar,
    ):
            for path, content in sorted(normalized.items()):
                info = tarfile.TarInfo(path)
                info.size = len(content)
                info.mode = 0o644
                info.mtime = 0
                tar.addfile(info, io.BytesIO(content))
    archive = output.getvalue()
    if len(archive) > MAX_SKILL_ARCHIVE_BYTES:
        raise ValueError("skill archive exceeds the 20 MiB Notion upload limit")
    return archive


class NotionAgentSkillsClient:
    """Read plugin/skill directories and submit guarded skill-page replacements."""

    def __init__(
        self,
        client: NotionApiClient,
        *,
        downloader: SignedArchiveDownloader | None = None,
    ) -> None:
        self._client = client
        self._downloader = downloader or SignedArchiveDownloader()

    @staticmethod
    def _operation(capability_id: str) -> NotionOperationContract:
        return next(
            item.operation
            for item in NOTION_OPERATIONS
            if item.operation.capability_id == capability_id
        )

    def list_plugins(
        self,
        *,
        context: NotionOperationContext,
        page_size: int = 100,
        start_cursor: str | None = None,
    ) -> NotionApiResponse:
        if not 1 <= page_size <= 100:
            raise ValueError("plugin page_size must be between 1 and 100")
        query: dict[str, object] = {"page_size": page_size}
        if start_cursor is not None:
            query["start_cursor"] = start_cursor
        return self._client.request(
            self._operation("provider.notion.agent_plugins.list"),
            context=context,
            query=query,
        )

    def get_plugin_directory(
        self,
        plugin_id: str,
        *,
        context: NotionOperationContext,
    ) -> SignedDirectory:
        response = self._client.request(
            self._operation("provider.notion.agent_plugins.retrieve"),
            context=context,
            path_params={"plugin_id": plugin_id},
            resource=NotionResourceRef(
                context.tenant_id,
                context.workspace_id,
                "plugin",
                plugin_id,
            ),
        )
        return self._signed_directory(response.payload, response.request_id)

    def get_skill_directory(
        self,
        skill_id: str,
        *,
        context: NotionOperationContext,
    ) -> SignedDirectory:
        response = self._client.request(
            self._operation("provider.notion.agent_skills.retrieve"),
            context=context,
            path_params={"skill_id": skill_id},
            resource=NotionResourceRef(
                context.tenant_id,
                context.workspace_id,
                "page",
                skill_id,
            ),
        )
        return self._signed_directory(response.payload, response.request_id)

    def download_plugin(
        self,
        plugin_id: str,
        *,
        context: NotionOperationContext,
    ) -> SkillArchive:
        directory = self.get_plugin_directory(plugin_id, context=context)
        files = read_safe_tar_gz(self._downloader.download(directory.url))
        manifest_path = next(
            (path for path in files if path == "plugin.json" or path.endswith("/plugin.json")),
            None,
        )
        if manifest_path is None:
            raise ValueError("plugin archive is missing plugin.json")
        try:
            manifest = json.loads(files[manifest_path].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("plugin.json is not valid UTF-8 JSON") from exc
        if not isinstance(manifest, dict):
            raise ValueError("plugin.json must contain a JSON object")
        return SkillArchive(files=files, version_id=directory.version_id)

    def download_skill(
        self,
        skill_id: str,
        *,
        context: NotionOperationContext,
    ) -> SkillArchive:
        directory = self.get_skill_directory(skill_id, context=context)
        files = read_safe_tar_gz(self._downloader.download(directory.url))
        skill_files = [path for path in files if PurePosixPath(path).name == "SKILL.md"]
        if len(skill_files) != 1:
            raise ValueError("skill archive must contain exactly one SKILL.md")
        _validate_skill_markdown(files[skill_files[0]])
        return SkillArchive(files=files, version_id=directory.version_id)

    def prepare_skill_upload(
        self,
        skill_id: str,
        files: Mapping[str, bytes],
        *,
        context: NotionOperationContext,
    ) -> PreparedSkillUpload:
        archive = build_skill_archive(files)
        boundary = "ois-ncep-" + hashlib.sha256(archive).hexdigest()[:32]
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="skill.tar.gz"\r\n'
            "Content-Type: application/gzip\r\n\r\n"
        ).encode("ascii") + archive + f"\r\n--{boundary}--\r\n".encode("ascii")
        operation = self._operation("provider.notion.agent_skills.upload")
        content_type = f"multipart/form-data; boundary={boundary}"
        payload_sha256 = self._client.compute_approval_digest(
            operation=operation,
            context=context,
            target_resource_id=skill_id,
            path_params={"skill_id": skill_id},
            query={},
            body=None,
            raw_body=body,
        )
        return PreparedSkillUpload(
            skill_id=skill_id,
            archive=archive,
            body=body,
            content_type=content_type,
            payload_sha256=payload_sha256,
        )

    def upload_skill(
        self,
        prepared: PreparedSkillUpload,
        *,
        context: NotionOperationContext,
    ) -> NotionApiResponse:
        operation = self._operation("provider.notion.agent_skills.upload")
        response = self._client.request(
            operation,
            context=context,
            path_params={"skill_id": prepared.skill_id},
            resource=NotionResourceRef(
                context.tenant_id,
                context.workspace_id,
                "page",
                prepared.skill_id,
            ),
            raw_body=prepared.body,
            content_type=prepared.content_type,
        )
        directory = self.get_skill_directory(prepared.skill_id, context=context)
        if (
            not response.payload.get("version_id")
            or response.payload.get("version_id") != directory.version_id
        ):
            raise RuntimeError("Notion skill upload version_id did not match read-back")
        return replace(
            response,
            read_back_verified=True,
            read_back_request_id=directory.request_id,
        )

    @staticmethod
    def _signed_directory(
        payload: Mapping[str, Any],
        request_id: str | None = None,
    ) -> SignedDirectory:
        resource_id = str(payload.get("id", ""))
        version_id = str(payload.get("version_id", ""))
        url = str(payload.get("url", ""))
        if not resource_id or not version_id or not url:
            raise ValueError("Notion Agent Skills response is missing directory metadata")
        if len(version_id) != 64:
            raise ValueError("Notion Agent Skills version_id must be a 64-character opaque hash")
        return SignedDirectory(
            resource_id=resource_id,
            version_id=version_id,
            url=url,
            request_id=request_id,
        )


class NotionPluginClient:
    """Focused plugin-directory facade over the Agent Skills API client."""

    def __init__(self, skills_client: NotionAgentSkillsClient) -> None:
        self._skills = skills_client

    def list_plugins(
        self,
        *,
        context: NotionOperationContext,
        page_size: int = 100,
        start_cursor: str | None = None,
    ) -> NotionApiResponse:
        return self._skills.list_plugins(
            context=context,
            page_size=page_size,
            start_cursor=start_cursor,
        )

    def get_plugin_directory(
        self,
        plugin_id: str,
        *,
        context: NotionOperationContext,
    ) -> SignedDirectory:
        return self._skills.get_plugin_directory(plugin_id, context=context)

    def download_plugin(
        self,
        plugin_id: str,
        *,
        context: NotionOperationContext,
    ) -> SkillArchive:
        return self._skills.download_plugin(plugin_id, context=context)
