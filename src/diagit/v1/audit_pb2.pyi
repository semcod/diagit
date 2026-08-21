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

class ControlActionKind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CONTROL_ACTION_UNSPECIFIED: _ClassVar[ControlActionKind]
    CONTROL_ACTION_CLOSE_PULL_REQUEST: _ClassVar[ControlActionKind]
    CONTROL_ACTION_DELETE_BRANCH: _ClassVar[ControlActionKind]
    CONTROL_ACTION_SUBMIT_REPAIR: _ClassVar[ControlActionKind]
    CONTROL_ACTION_RENAME_BRANCH_TO_MAIN: _ClassVar[ControlActionKind]
    CONTROL_ACTION_ARCHIVE_BRANCH: _ClassVar[ControlActionKind]
    CONTROL_ACTION_RESTORE_BRANCH: _ClassVar[ControlActionKind]
    CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION: _ClassVar[ControlActionKind]
SEVERITY_UNSPECIFIED: Severity
SEVERITY_INFO: Severity
SEVERITY_WARNING: Severity
SEVERITY_ERROR: Severity
SEVERITY_CRITICAL: Severity
CONTROL_ACTION_UNSPECIFIED: ControlActionKind
CONTROL_ACTION_CLOSE_PULL_REQUEST: ControlActionKind
CONTROL_ACTION_DELETE_BRANCH: ControlActionKind
CONTROL_ACTION_SUBMIT_REPAIR: ControlActionKind
CONTROL_ACTION_RENAME_BRANCH_TO_MAIN: ControlActionKind
CONTROL_ACTION_ARCHIVE_BRANCH: ControlActionKind
CONTROL_ACTION_RESTORE_BRANCH: ControlActionKind
CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION: ControlActionKind

class Finding(_message.Message):
    __slots__ = ("code", "severity", "message", "fingerprint", "evidence", "diagnostic_id", "category", "error_class", "retryable")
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
    DIAGNOSTIC_ID_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    ERROR_CLASS_FIELD_NUMBER: _ClassVar[int]
    RETRYABLE_FIELD_NUMBER: _ClassVar[int]
    code: str
    severity: Severity
    message: str
    fingerprint: str
    evidence: _containers.ScalarMap[str, str]
    diagnostic_id: str
    category: str
    error_class: str
    retryable: bool
    def __init__(self, code: _Optional[str] = ..., severity: _Optional[_Union[Severity, str]] = ..., message: _Optional[str] = ..., fingerprint: _Optional[str] = ..., evidence: _Optional[_Mapping[str, str]] = ..., diagnostic_id: _Optional[str] = ..., category: _Optional[str] = ..., error_class: _Optional[str] = ..., retryable: _Optional[bool] = ...) -> None: ...

class RepositorySnapshot(_message.Message):
    __slots__ = ("repository_id", "path", "branch", "head_sha", "upstream", "remote_url", "dirty", "changed_files", "untracked_files", "ahead", "behind", "last_commit_unix", "traits", "workflow_count", "has_local_verify", "has_readme", "has_license", "findings")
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
    def __init__(self, repository_id: _Optional[str] = ..., path: _Optional[str] = ..., branch: _Optional[str] = ..., head_sha: _Optional[str] = ..., upstream: _Optional[str] = ..., remote_url: _Optional[str] = ..., dirty: _Optional[bool] = ..., changed_files: _Optional[int] = ..., untracked_files: _Optional[int] = ..., ahead: _Optional[int] = ..., behind: _Optional[int] = ..., last_commit_unix: _Optional[int] = ..., traits: _Optional[_Iterable[str]] = ..., workflow_count: _Optional[int] = ..., has_local_verify: _Optional[bool] = ..., has_readme: _Optional[bool] = ..., has_license: _Optional[bool] = ..., findings: _Optional[_Iterable[_Union[Finding, _Mapping]]] = ...) -> None: ...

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
    def __init__(self, run_id: _Optional[str] = ..., snapshot: _Optional[_Union[RepositorySnapshot, _Mapping]] = ...) -> None: ...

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
    def __init__(self, run_id: _Optional[str] = ..., repository_count: _Optional[int] = ..., finding_count: _Optional[int] = ..., duration_ms: _Optional[int] = ...) -> None: ...

class BranchSnapshot(_message.Message):
    __slots__ = ("name", "head_sha", "ahead_of_main", "behind_main", "merged_into_main")
    NAME_FIELD_NUMBER: _ClassVar[int]
    HEAD_SHA_FIELD_NUMBER: _ClassVar[int]
    AHEAD_OF_MAIN_FIELD_NUMBER: _ClassVar[int]
    BEHIND_MAIN_FIELD_NUMBER: _ClassVar[int]
    MERGED_INTO_MAIN_FIELD_NUMBER: _ClassVar[int]
    name: str
    head_sha: str
    ahead_of_main: int
    behind_main: int
    merged_into_main: bool
    def __init__(self, name: _Optional[str] = ..., head_sha: _Optional[str] = ..., ahead_of_main: _Optional[int] = ..., behind_main: _Optional[int] = ..., merged_into_main: _Optional[bool] = ...) -> None: ...

class PullRequestSnapshot(_message.Message):
    __slots__ = ("number", "title", "head_branch", "head_sha", "base_branch", "draft", "url", "mergeable", "merge_state_status", "check_state", "created_at", "updated_at", "review_decision")
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    HEAD_BRANCH_FIELD_NUMBER: _ClassVar[int]
    HEAD_SHA_FIELD_NUMBER: _ClassVar[int]
    BASE_BRANCH_FIELD_NUMBER: _ClassVar[int]
    DRAFT_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    MERGEABLE_FIELD_NUMBER: _ClassVar[int]
    MERGE_STATE_STATUS_FIELD_NUMBER: _ClassVar[int]
    CHECK_STATE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    REVIEW_DECISION_FIELD_NUMBER: _ClassVar[int]
    number: int
    title: str
    head_branch: str
    head_sha: str
    base_branch: str
    draft: bool
    url: str
    mergeable: str
    merge_state_status: str
    check_state: str
    created_at: str
    updated_at: str
    review_decision: str
    def __init__(self, number: _Optional[int] = ..., title: _Optional[str] = ..., head_branch: _Optional[str] = ..., head_sha: _Optional[str] = ..., base_branch: _Optional[str] = ..., draft: _Optional[bool] = ..., url: _Optional[str] = ..., mergeable: _Optional[str] = ..., merge_state_status: _Optional[str] = ..., check_state: _Optional[str] = ..., created_at: _Optional[str] = ..., updated_at: _Optional[str] = ..., review_decision: _Optional[str] = ...) -> None: ...

class RemoteRepositorySnapshot(_message.Message):
    __slots__ = ("repository_id", "default_branch", "archived", "branches", "open_pull_requests", "findings")
    REPOSITORY_ID_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_BRANCH_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_FIELD_NUMBER: _ClassVar[int]
    BRANCHES_FIELD_NUMBER: _ClassVar[int]
    OPEN_PULL_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    FINDINGS_FIELD_NUMBER: _ClassVar[int]
    repository_id: str
    default_branch: str
    archived: bool
    branches: _containers.RepeatedCompositeFieldContainer[BranchSnapshot]
    open_pull_requests: _containers.RepeatedCompositeFieldContainer[PullRequestSnapshot]
    findings: _containers.RepeatedCompositeFieldContainer[Finding]
    def __init__(self, repository_id: _Optional[str] = ..., default_branch: _Optional[str] = ..., archived: _Optional[bool] = ..., branches: _Optional[_Iterable[_Union[BranchSnapshot, _Mapping]]] = ..., open_pull_requests: _Optional[_Iterable[_Union[PullRequestSnapshot, _Mapping]]] = ..., findings: _Optional[_Iterable[_Union[Finding, _Mapping]]] = ...) -> None: ...

class OrganizationAuditStarted(_message.Message):
    __slots__ = ("run_id", "organization")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    ORGANIZATION_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    organization: str
    def __init__(self, run_id: _Optional[str] = ..., organization: _Optional[str] = ...) -> None: ...

class RemoteRepositoryAudited(_message.Message):
    __slots__ = ("run_id", "snapshot")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    snapshot: RemoteRepositorySnapshot
    def __init__(self, run_id: _Optional[str] = ..., snapshot: _Optional[_Union[RemoteRepositorySnapshot, _Mapping]] = ...) -> None: ...

class OrganizationAuditCompleted(_message.Message):
    __slots__ = ("run_id", "repository_count", "finding_count", "duration_ms")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_COUNT_FIELD_NUMBER: _ClassVar[int]
    FINDING_COUNT_FIELD_NUMBER: _ClassVar[int]
    DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    repository_count: int
    finding_count: int
    duration_ms: int
    def __init__(self, run_id: _Optional[str] = ..., repository_count: _Optional[int] = ..., finding_count: _Optional[int] = ..., duration_ms: _Optional[int] = ...) -> None: ...

class ControlAction(_message.Message):
    __slots__ = ("action_id", "kind", "repository_id", "process_uri", "parameters")
    class ParametersEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    ACTION_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_ID_FIELD_NUMBER: _ClassVar[int]
    PROCESS_URI_FIELD_NUMBER: _ClassVar[int]
    PARAMETERS_FIELD_NUMBER: _ClassVar[int]
    action_id: str
    kind: ControlActionKind
    repository_id: str
    process_uri: str
    parameters: _containers.ScalarMap[str, str]
    def __init__(self, action_id: _Optional[str] = ..., kind: _Optional[_Union[ControlActionKind, str]] = ..., repository_id: _Optional[str] = ..., process_uri: _Optional[str] = ..., parameters: _Optional[_Mapping[str, str]] = ...) -> None: ...

class AqlAuthority(_message.Message):
    __slots__ = ("model", "actor", "allow", "deny")
    MODEL_FIELD_NUMBER: _ClassVar[int]
    ACTOR_FIELD_NUMBER: _ClassVar[int]
    ALLOW_FIELD_NUMBER: _ClassVar[int]
    DENY_FIELD_NUMBER: _ClassVar[int]
    model: str
    actor: str
    allow: _containers.RepeatedScalarFieldContainer[str]
    deny: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, model: _Optional[str] = ..., actor: _Optional[str] = ..., allow: _Optional[_Iterable[str]] = ..., deny: _Optional[_Iterable[str]] = ...) -> None: ...

class EqlExpectation(_message.Message):
    __slots__ = ("id", "expected", "verified_by", "verified_by_control")
    ID_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_FIELD_NUMBER: _ClassVar[int]
    VERIFIED_BY_FIELD_NUMBER: _ClassVar[int]
    VERIFIED_BY_CONTROL_FIELD_NUMBER: _ClassVar[int]
    id: str
    expected: str
    verified_by: _containers.RepeatedScalarFieldContainer[str]
    verified_by_control: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, id: _Optional[str] = ..., expected: _Optional[str] = ..., verified_by: _Optional[_Iterable[str]] = ..., verified_by_control: _Optional[_Iterable[str]] = ...) -> None: ...

class OqlOperation(_message.Message):
    __slots__ = ("id", "op", "target", "depends_on")
    ID_FIELD_NUMBER: _ClassVar[int]
    OP_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    DEPENDS_ON_FIELD_NUMBER: _ClassVar[int]
    id: str
    op: str
    target: str
    depends_on: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, id: _Optional[str] = ..., op: _Optional[str] = ..., target: _Optional[str] = ..., depends_on: _Optional[_Iterable[str]] = ...) -> None: ...

class UriProcess(_message.Message):
    __slots__ = ("id", "uri", "actor", "payload", "depends_on", "human_approval")
    class PayloadEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    ID_FIELD_NUMBER: _ClassVar[int]
    URI_FIELD_NUMBER: _ClassVar[int]
    ACTOR_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    DEPENDS_ON_FIELD_NUMBER: _ClassVar[int]
    HUMAN_APPROVAL_FIELD_NUMBER: _ClassVar[int]
    id: str
    uri: str
    actor: str
    payload: _containers.ScalarMap[str, str]
    depends_on: _containers.RepeatedScalarFieldContainer[str]
    human_approval: bool
    def __init__(self, id: _Optional[str] = ..., uri: _Optional[str] = ..., actor: _Optional[str] = ..., payload: _Optional[_Mapping[str, str]] = ..., depends_on: _Optional[_Iterable[str]] = ..., human_approval: _Optional[bool] = ...) -> None: ...

class ProcessEnvelope(_message.Message):
    __slots__ = ("schema", "plan_id", "reason", "requested_by", "idempotency_key", "aql", "eql", "oql", "uri")
    SCHEMA_FIELD_NUMBER: _ClassVar[int]
    PLAN_ID_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    REQUESTED_BY_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    AQL_FIELD_NUMBER: _ClassVar[int]
    EQL_FIELD_NUMBER: _ClassVar[int]
    OQL_FIELD_NUMBER: _ClassVar[int]
    URI_FIELD_NUMBER: _ClassVar[int]
    schema: str
    plan_id: str
    reason: str
    requested_by: str
    idempotency_key: str
    aql: _containers.RepeatedCompositeFieldContainer[AqlAuthority]
    eql: _containers.RepeatedCompositeFieldContainer[EqlExpectation]
    oql: _containers.RepeatedCompositeFieldContainer[OqlOperation]
    uri: _containers.RepeatedCompositeFieldContainer[UriProcess]
    def __init__(self, schema: _Optional[str] = ..., plan_id: _Optional[str] = ..., reason: _Optional[str] = ..., requested_by: _Optional[str] = ..., idempotency_key: _Optional[str] = ..., aql: _Optional[_Iterable[_Union[AqlAuthority, _Mapping]]] = ..., eql: _Optional[_Iterable[_Union[EqlExpectation, _Mapping]]] = ..., oql: _Optional[_Iterable[_Union[OqlOperation, _Mapping]]] = ..., uri: _Optional[_Iterable[_Union[UriProcess, _Mapping]]] = ...) -> None: ...

class ControlPlan(_message.Message):
    __slots__ = ("schema", "plan_id", "source_run_id", "organization", "actions", "digest", "authority_required", "independent_validation_required", "blockers", "process_envelope")
    SCHEMA_FIELD_NUMBER: _ClassVar[int]
    PLAN_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_RUN_ID_FIELD_NUMBER: _ClassVar[int]
    ORGANIZATION_FIELD_NUMBER: _ClassVar[int]
    ACTIONS_FIELD_NUMBER: _ClassVar[int]
    DIGEST_FIELD_NUMBER: _ClassVar[int]
    AUTHORITY_REQUIRED_FIELD_NUMBER: _ClassVar[int]
    INDEPENDENT_VALIDATION_REQUIRED_FIELD_NUMBER: _ClassVar[int]
    BLOCKERS_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ENVELOPE_FIELD_NUMBER: _ClassVar[int]
    schema: str
    plan_id: str
    source_run_id: str
    organization: str
    actions: _containers.RepeatedCompositeFieldContainer[ControlAction]
    digest: str
    authority_required: bool
    independent_validation_required: bool
    blockers: _containers.RepeatedCompositeFieldContainer[Finding]
    process_envelope: ProcessEnvelope
    def __init__(self, schema: _Optional[str] = ..., plan_id: _Optional[str] = ..., source_run_id: _Optional[str] = ..., organization: _Optional[str] = ..., actions: _Optional[_Iterable[_Union[ControlAction, _Mapping]]] = ..., digest: _Optional[str] = ..., authority_required: _Optional[bool] = ..., independent_validation_required: _Optional[bool] = ..., blockers: _Optional[_Iterable[_Union[Finding, _Mapping]]] = ..., process_envelope: _Optional[_Union[ProcessEnvelope, _Mapping]] = ...) -> None: ...

class ControlPlanGenerated(_message.Message):
    __slots__ = ("plan",)
    PLAN_FIELD_NUMBER: _ClassVar[int]
    plan: ControlPlan
    def __init__(self, plan: _Optional[_Union[ControlPlan, _Mapping]] = ...) -> None: ...

class ActionReceipt(_message.Message):
    __slots__ = ("action_id", "status", "detail", "evidence_uri")
    ACTION_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DETAIL_FIELD_NUMBER: _ClassVar[int]
    EVIDENCE_URI_FIELD_NUMBER: _ClassVar[int]
    action_id: str
    status: str
    detail: str
    evidence_uri: str
    def __init__(self, action_id: _Optional[str] = ..., status: _Optional[str] = ..., detail: _Optional[str] = ..., evidence_uri: _Optional[str] = ...) -> None: ...

class ControlPlanApplied(_message.Message):
    __slots__ = ("plan_id", "grant_id", "receipts")
    PLAN_ID_FIELD_NUMBER: _ClassVar[int]
    GRANT_ID_FIELD_NUMBER: _ClassVar[int]
    RECEIPTS_FIELD_NUMBER: _ClassVar[int]
    plan_id: str
    grant_id: str
    receipts: _containers.RepeatedCompositeFieldContainer[ActionReceipt]
    def __init__(self, plan_id: _Optional[str] = ..., grant_id: _Optional[str] = ..., receipts: _Optional[_Iterable[_Union[ActionReceipt, _Mapping]]] = ...) -> None: ...

class OneDevControlSnapshot(_message.Message):
    __slots__ = ("endpoint", "repository_count", "execution_eligible_count", "task_control_available", "task_control_error", "execution_eligible_repositories", "findings")
    ENDPOINT_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_COUNT_FIELD_NUMBER: _ClassVar[int]
    EXECUTION_ELIGIBLE_COUNT_FIELD_NUMBER: _ClassVar[int]
    TASK_CONTROL_AVAILABLE_FIELD_NUMBER: _ClassVar[int]
    TASK_CONTROL_ERROR_FIELD_NUMBER: _ClassVar[int]
    EXECUTION_ELIGIBLE_REPOSITORIES_FIELD_NUMBER: _ClassVar[int]
    FINDINGS_FIELD_NUMBER: _ClassVar[int]
    endpoint: str
    repository_count: int
    execution_eligible_count: int
    task_control_available: bool
    task_control_error: str
    execution_eligible_repositories: _containers.RepeatedScalarFieldContainer[str]
    findings: _containers.RepeatedCompositeFieldContainer[Finding]
    def __init__(self, endpoint: _Optional[str] = ..., repository_count: _Optional[int] = ..., execution_eligible_count: _Optional[int] = ..., task_control_available: _Optional[bool] = ..., task_control_error: _Optional[str] = ..., execution_eligible_repositories: _Optional[_Iterable[str]] = ..., findings: _Optional[_Iterable[_Union[Finding, _Mapping]]] = ...) -> None: ...

class OneDevControlAudited(_message.Message):
    __slots__ = ("snapshot",)
    SNAPSHOT_FIELD_NUMBER: _ClassVar[int]
    snapshot: OneDevControlSnapshot
    def __init__(self, snapshot: _Optional[_Union[OneDevControlSnapshot, _Mapping]] = ...) -> None: ...

class ForgeSubject(_message.Message):
    __slots__ = ("id", "username", "display_name", "account_type")
    ID_FIELD_NUMBER: _ClassVar[int]
    USERNAME_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_TYPE_FIELD_NUMBER: _ClassVar[int]
    id: str
    username: str
    display_name: str
    account_type: str
    def __init__(self, id: _Optional[str] = ..., username: _Optional[str] = ..., display_name: _Optional[str] = ..., account_type: _Optional[str] = ...) -> None: ...

class ForgeScope(_message.Message):
    __slots__ = ("id", "name", "kind", "role", "private", "url", "parent_id")
    ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    ROLE_FIELD_NUMBER: _ClassVar[int]
    PRIVATE_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    PARENT_ID_FIELD_NUMBER: _ClassVar[int]
    id: str
    name: str
    kind: str
    role: str
    private: bool
    url: str
    parent_id: str
    def __init__(self, id: _Optional[str] = ..., name: _Optional[str] = ..., kind: _Optional[str] = ..., role: _Optional[str] = ..., private: _Optional[bool] = ..., url: _Optional[str] = ..., parent_id: _Optional[str] = ...) -> None: ...

class ForgeRepository(_message.Message):
    __slots__ = ("id", "full_name", "scope_id", "project_id", "default_branch", "visibility", "archived", "fork", "url", "updated_at", "size_bytes", "features")
    ID_FIELD_NUMBER: _ClassVar[int]
    FULL_NAME_FIELD_NUMBER: _ClassVar[int]
    SCOPE_ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_BRANCH_FIELD_NUMBER: _ClassVar[int]
    VISIBILITY_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_FIELD_NUMBER: _ClassVar[int]
    FORK_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    SIZE_BYTES_FIELD_NUMBER: _ClassVar[int]
    FEATURES_FIELD_NUMBER: _ClassVar[int]
    id: str
    full_name: str
    scope_id: str
    project_id: str
    default_branch: str
    visibility: str
    archived: bool
    fork: bool
    url: str
    updated_at: str
    size_bytes: int
    features: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, id: _Optional[str] = ..., full_name: _Optional[str] = ..., scope_id: _Optional[str] = ..., project_id: _Optional[str] = ..., default_branch: _Optional[str] = ..., visibility: _Optional[str] = ..., archived: _Optional[bool] = ..., fork: _Optional[bool] = ..., url: _Optional[str] = ..., updated_at: _Optional[str] = ..., size_bytes: _Optional[int] = ..., features: _Optional[_Iterable[str]] = ...) -> None: ...

class ForgeAccountTwin(_message.Message):
    __slots__ = ("schema", "provider", "instance_id", "subject", "scopes", "repositories", "capabilities", "complete", "requests", "errors", "map_hash", "observed_at")
    class CapabilitiesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: bool
        def __init__(self, key: _Optional[str] = ..., value: _Optional[bool] = ...) -> None: ...
    SCHEMA_FIELD_NUMBER: _ClassVar[int]
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    SUBJECT_FIELD_NUMBER: _ClassVar[int]
    SCOPES_FIELD_NUMBER: _ClassVar[int]
    REPOSITORIES_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    COMPLETE_FIELD_NUMBER: _ClassVar[int]
    REQUESTS_FIELD_NUMBER: _ClassVar[int]
    ERRORS_FIELD_NUMBER: _ClassVar[int]
    MAP_HASH_FIELD_NUMBER: _ClassVar[int]
    OBSERVED_AT_FIELD_NUMBER: _ClassVar[int]
    schema: str
    provider: str
    instance_id: str
    subject: ForgeSubject
    scopes: _containers.RepeatedCompositeFieldContainer[ForgeScope]
    repositories: _containers.RepeatedCompositeFieldContainer[ForgeRepository]
    capabilities: _containers.ScalarMap[str, bool]
    complete: bool
    requests: int
    errors: _containers.RepeatedScalarFieldContainer[str]
    map_hash: str
    observed_at: str
    def __init__(self, schema: _Optional[str] = ..., provider: _Optional[str] = ..., instance_id: _Optional[str] = ..., subject: _Optional[_Union[ForgeSubject, _Mapping]] = ..., scopes: _Optional[_Iterable[_Union[ForgeScope, _Mapping]]] = ..., repositories: _Optional[_Iterable[_Union[ForgeRepository, _Mapping]]] = ..., capabilities: _Optional[_Mapping[str, bool]] = ..., complete: _Optional[bool] = ..., requests: _Optional[int] = ..., errors: _Optional[_Iterable[str]] = ..., map_hash: _Optional[str] = ..., observed_at: _Optional[str] = ...) -> None: ...

class ForgeAccountTwinObserved(_message.Message):
    __slots__ = ("snapshot",)
    SNAPSHOT_FIELD_NUMBER: _ClassVar[int]
    snapshot: ForgeAccountTwin
    def __init__(self, snapshot: _Optional[_Union[ForgeAccountTwin, _Mapping]] = ...) -> None: ...

class WorktreeSnapshot(_message.Message):
    __slots__ = ("repository_id", "path", "branch", "head_sha", "present", "dirty", "changed_files", "untracked_files", "ahead", "behind", "last_commit_unix", "writer", "ticket_ref")
    REPOSITORY_ID_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    HEAD_SHA_FIELD_NUMBER: _ClassVar[int]
    PRESENT_FIELD_NUMBER: _ClassVar[int]
    DIRTY_FIELD_NUMBER: _ClassVar[int]
    CHANGED_FILES_FIELD_NUMBER: _ClassVar[int]
    UNTRACKED_FILES_FIELD_NUMBER: _ClassVar[int]
    AHEAD_FIELD_NUMBER: _ClassVar[int]
    BEHIND_FIELD_NUMBER: _ClassVar[int]
    LAST_COMMIT_UNIX_FIELD_NUMBER: _ClassVar[int]
    WRITER_FIELD_NUMBER: _ClassVar[int]
    TICKET_REF_FIELD_NUMBER: _ClassVar[int]
    repository_id: str
    path: str
    branch: str
    head_sha: str
    present: bool
    dirty: bool
    changed_files: int
    untracked_files: int
    ahead: int
    behind: int
    last_commit_unix: int
    writer: bool
    ticket_ref: str
    def __init__(self, repository_id: _Optional[str] = ..., path: _Optional[str] = ..., branch: _Optional[str] = ..., head_sha: _Optional[str] = ..., present: _Optional[bool] = ..., dirty: _Optional[bool] = ..., changed_files: _Optional[int] = ..., untracked_files: _Optional[int] = ..., ahead: _Optional[int] = ..., behind: _Optional[int] = ..., last_commit_unix: _Optional[int] = ..., writer: _Optional[bool] = ..., ticket_ref: _Optional[str] = ...) -> None: ...

class WorktreeObserved(_message.Message):
    __slots__ = ("run_id", "snapshot")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    snapshot: WorktreeSnapshot
    def __init__(self, run_id: _Optional[str] = ..., snapshot: _Optional[_Union[WorktreeSnapshot, _Mapping]] = ...) -> None: ...

class WorktreeRunCompleted(_message.Message):
    __slots__ = ("run_id", "repository_count", "worktree_count", "dirty_count", "duration_ms")
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_COUNT_FIELD_NUMBER: _ClassVar[int]
    WORKTREE_COUNT_FIELD_NUMBER: _ClassVar[int]
    DIRTY_COUNT_FIELD_NUMBER: _ClassVar[int]
    DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    run_id: str
    repository_count: int
    worktree_count: int
    dirty_count: int
    duration_ms: int
    def __init__(self, run_id: _Optional[str] = ..., repository_count: _Optional[int] = ..., worktree_count: _Optional[int] = ..., dirty_count: _Optional[int] = ..., duration_ms: _Optional[int] = ...) -> None: ...

class AuditEvent(_message.Message):
    __slots__ = ("event_id", "stream_id", "sequence", "occurred_at", "schema_version", "previous_hash", "event_hash", "run_started", "repository_audited", "run_completed", "organization_run_started", "remote_repository_audited", "organization_run_completed", "control_plan_generated", "control_plan_applied", "onedev_control_audited", "forge_account_twin_observed", "worktree_observed", "worktree_run_completed")
    EVENT_ID_FIELD_NUMBER: _ClassVar[int]
    STREAM_ID_FIELD_NUMBER: _ClassVar[int]
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    OCCURRED_AT_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_VERSION_FIELD_NUMBER: _ClassVar[int]
    PREVIOUS_HASH_FIELD_NUMBER: _ClassVar[int]
    EVENT_HASH_FIELD_NUMBER: _ClassVar[int]
    RUN_STARTED_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_AUDITED_FIELD_NUMBER: _ClassVar[int]
    RUN_COMPLETED_FIELD_NUMBER: _ClassVar[int]
    ORGANIZATION_RUN_STARTED_FIELD_NUMBER: _ClassVar[int]
    REMOTE_REPOSITORY_AUDITED_FIELD_NUMBER: _ClassVar[int]
    ORGANIZATION_RUN_COMPLETED_FIELD_NUMBER: _ClassVar[int]
    CONTROL_PLAN_GENERATED_FIELD_NUMBER: _ClassVar[int]
    CONTROL_PLAN_APPLIED_FIELD_NUMBER: _ClassVar[int]
    ONEDEV_CONTROL_AUDITED_FIELD_NUMBER: _ClassVar[int]
    FORGE_ACCOUNT_TWIN_OBSERVED_FIELD_NUMBER: _ClassVar[int]
    WORKTREE_OBSERVED_FIELD_NUMBER: _ClassVar[int]
    WORKTREE_RUN_COMPLETED_FIELD_NUMBER: _ClassVar[int]
    event_id: str
    stream_id: str
    sequence: int
    occurred_at: _timestamp_pb2.Timestamp
    schema_version: int
    previous_hash: str
    event_hash: str
    run_started: AuditRunStarted
    repository_audited: RepositoryAudited
    run_completed: AuditRunCompleted
    organization_run_started: OrganizationAuditStarted
    remote_repository_audited: RemoteRepositoryAudited
    organization_run_completed: OrganizationAuditCompleted
    control_plan_generated: ControlPlanGenerated
    control_plan_applied: ControlPlanApplied
    onedev_control_audited: OneDevControlAudited
    forge_account_twin_observed: ForgeAccountTwinObserved
    worktree_observed: WorktreeObserved
    worktree_run_completed: WorktreeRunCompleted
    def __init__(self, event_id: _Optional[str] = ..., stream_id: _Optional[str] = ..., sequence: _Optional[int] = ..., occurred_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., schema_version: _Optional[int] = ..., previous_hash: _Optional[str] = ..., event_hash: _Optional[str] = ..., run_started: _Optional[_Union[AuditRunStarted, _Mapping]] = ..., repository_audited: _Optional[_Union[RepositoryAudited, _Mapping]] = ..., run_completed: _Optional[_Union[AuditRunCompleted, _Mapping]] = ..., organization_run_started: _Optional[_Union[OrganizationAuditStarted, _Mapping]] = ..., remote_repository_audited: _Optional[_Union[RemoteRepositoryAudited, _Mapping]] = ..., organization_run_completed: _Optional[_Union[OrganizationAuditCompleted, _Mapping]] = ..., control_plan_generated: _Optional[_Union[ControlPlanGenerated, _Mapping]] = ..., control_plan_applied: _Optional[_Union[ControlPlanApplied, _Mapping]] = ..., onedev_control_audited: _Optional[_Union[OneDevControlAudited, _Mapping]] = ..., forge_account_twin_observed: _Optional[_Union[ForgeAccountTwinObserved, _Mapping]] = ..., worktree_observed: _Optional[_Union[WorktreeObserved, _Mapping]] = ..., worktree_run_completed: _Optional[_Union[WorktreeRunCompleted, _Mapping]] = ...) -> None: ...
