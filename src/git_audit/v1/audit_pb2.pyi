import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Severity(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SEVERITY_UNSPECIFIED: _ClassVar[Severity]
    SEVERITY_INFO: _ClassVar[Severity]
    SEVERITY_WARNING: _ClassVar[Severity]
    SEVERITY_ERROR: _ClassVar[Severity]
    SEVERITY_CRITICAL: _ClassVar[Severity]

SEVERITY_UNSPECIFIED: Severity
SEVERITY_INFO: Severity
SEVERITY_WARNING: Severity
SEVERITY_ERROR: Severity
SEVERITY_CRITICAL: Severity

class Finding(_message.Message):
    __slots__ = ("code", "severity", "message", "fingerprint", "evidence")
    class EvidenceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...

    CODE_FIELD_NUMBER: _ClassVar[int]
    SEVERITY_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    FINGERPRINT_FIELD_NUMBER: _ClassVar[int]
    EVIDENCE_FIELD_NUMBER: _ClassVar[int]
    code: str
    severity: Severity
    message: str
    fingerprint: str
    evidence: _containers.ScalarMap[str, str]
    def __init__(
        self,
        code: _Optional[str] = ...,
        severity: _Optional[_Union[Severity, str]] = ...,
        message: _Optional[str] = ...,
        fingerprint: _Optional[str] = ...,
        evidence: _Optional[_Mapping[str, str]] = ...,
    ) -> None: ...

class RepositorySnapshot(_message.Message):
    __slots__ = (
        "repository_id",
        "path",
        "branch",
        "head_sha",
        "upstream",
        "remote_url",
        "dirty",
        "changed_files",
        "untracked_files",
        "ahead",
        "behind",
        "last_commit_unix",
        "traits",
        "workflow_count",
        "has_local_verify",
        "has_readme",
        "has_license",
        "findings",
    )
    REPOSITORY_ID_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    HEAD_SHA_FIELD_NUMBER: _ClassVar[int]
    UPSTREAM_FIELD_NUMBER: _ClassVar[int]
    REMOTE_URL_FIELD_NUMBER: _ClassVar[int]
    DIRTY_FIELD_NUMBER: _ClassVar[int]
    CHANGED_FILES_FIELD_NUMBER: _ClassVar[int]
    UNTRACKED_FILES_FIELD_NUMBER: _ClassVar[int]
    AHEAD_FIELD_NUMBER: _ClassVar[int]
    BEHIND_FIELD_NUMBER: _ClassVar[int]
    LAST_COMMIT_UNIX_FIELD_NUMBER: _ClassVar[int]
    TRAITS_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_COUNT_FIELD_NUMBER: _ClassVar[int]
    HAS_LOCAL_VERIFY_FIELD_NUMBER: _ClassVar[int]
    HAS_README_FIELD_NUMBER: _ClassVar[int]
    HAS_LICENSE_FIELD_NUMBER: _ClassVar[int]
    FINDINGS_FIELD_NUMBER: _ClassVar[int]
    repository_id: str
    path: str
    branch: str
    head_sha: str
    upstream: str
    remote_url: str
    dirty: bool
    changed_files: int
    untracked_files: int
    ahead: int
    behind: int
    last_commit_unix: int
    traits: _containers.RepeatedScalarFieldContainer[str]
    workflow_count: int
    has_local_verify: bool
    has_readme: bool
    has_license: bool
    findings: _containers.RepeatedCompositeFieldContainer[Finding]
    def __init__(
        self,
        repository_id: _Optional[str] = ...,
        path: _Optional[str] = ...,
        branch: _Optional[str] = ...,
        head_sha: _Optional[str] = ...,
        upstream: _Optional[str] = ...,
        remote_url: _Optional[str] = ...,
        dirty: _Optional[bool] = ...,
        changed_files: _Optional[int] = ...,
        untracked_files: _Optional[int] = ...,
        ahead: _Optional[int] = ...,
        behind: _Optional[int] = ...,
        last_commit_unix: _Optional[int] = ...,
        traits: _Optional[_Iterable[str]] = ...,
        workflow_count: _Optional[int] = ...,
        has_local_verify: _Optional[bool] = ...,
        has_readme: _Optional[bool] = ...,
        has_license: _Optional[bool] = ...,
        findings: _Optional[_Iterable[_Union[Finding, _Mapping]]] = ...,
    ) -> None: ...

class AuditRunStarted(_message.Message):
    __slots__ = ("run_id", "root")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    ROOT_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    root: str
    def __init__(self, run_id: _Optional[str] = ..., root: _Optional[str] = ...) -> None: ...

class RepositoryAudited(_message.Message):
    __slots__ = ("run_id", "snapshot")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    snapshot: RepositorySnapshot
    def __init__(
        self, run_id: _Optional[str] = ..., snapshot: _Optional[_Union[RepositorySnapshot, _Mapping]] = ...
    ) -> None: ...

class AuditRunCompleted(_message.Message):
    __slots__ = ("run_id", "repository_count", "finding_count", "duration_ms")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_COUNT_FIELD_NUMBER: _ClassVar[int]
    FINDING_COUNT_FIELD_NUMBER: _ClassVar[int]
    DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    repository_count: int
    finding_count: int
    duration_ms: int
    def __init__(
        self,
        run_id: _Optional[str] = ...,
        repository_count: _Optional[int] = ...,
        finding_count: _Optional[int] = ...,
        duration_ms: _Optional[int] = ...,
    ) -> None: ...

class AuditEvent(_message.Message):
    __slots__ = (
        "event_id",
        "stream_id",
        "sequence",
        "occurred_at",
        "schema_version",
        "run_started",
        "repository_audited",
        "run_completed",
    )
    EVENT_ID_FIELD_NUMBER: _ClassVar[int]
    STREAM_ID_FIELD_NUMBER: _ClassVar[int]
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    OCCURRED_AT_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_VERSION_FIELD_NUMBER: _ClassVar[int]
    RUN_STARTED_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_AUDITED_FIELD_NUMBER: _ClassVar[int]
    RUN_COMPLETED_FIELD_NUMBER: _ClassVar[int]
    event_id: str
    stream_id: str
    sequence: int
    occurred_at: _timestamp_pb2.Timestamp
    schema_version: int
    run_started: AuditRunStarted
    repository_audited: RepositoryAudited
    run_completed: AuditRunCompleted
    def __init__(
        self,
        event_id: _Optional[str] = ...,
        stream_id: _Optional[str] = ...,
        sequence: _Optional[int] = ...,
        occurred_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...,
        schema_version: _Optional[int] = ...,
        run_started: _Optional[_Union[AuditRunStarted, _Mapping]] = ...,
        repository_audited: _Optional[_Union[RepositoryAudited, _Mapping]] = ...,
        run_completed: _Optional[_Union[AuditRunCompleted, _Mapping]] = ...,
    ) -> None: ...
