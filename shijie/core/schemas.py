from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SchemaModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        serialize_by_alias=True,
    )


class FiveValue(str, Enum):
    SIG_POS = "sig_pos"
    SIG_NEG = "sig_neg"
    NULL = "null"
    CONDITIONAL = "conditional"
    CANNOT_IDENTIFY = "cannot_identify"


class CannotIdentifyReason(str, Enum):
    NO_PRETREND_SUPPORT = "no_pretrend_support"
    CONFOUNDED = "confounded"
    POWER_INSUFFICIENT = "power_insufficient"
    MEASUREMENT_INVALID = "measurement_invalid"
    DATA_DEFECT = "data_defect"
    OTHER = "other"


class EventType(str, Enum):
    RUN_START = "RUN_START"
    TASK_ISSUED = "TASK_ISSUED"
    PROPOSE = "PROPOSE"
    REGISTER = "REGISTER"
    QUERY = "QUERY"
    EXEC = "EXEC"
    SKILL = "SKILL"
    SPEC = "SPEC"
    ESTIMATE = "ESTIMATE"
    VERIFY = "VERIFY"
    FEEDBACK = "FEEDBACK"
    REVISE = "REVISE"
    FINALIZE = "FINALIZE"
    COMPILE = "COMPILE"
    VERDICT = "VERDICT"
    SCORE = "SCORE"
    ARCHIVE = "ARCHIVE"
    RUN_END = "RUN_END"


class Level(str, Enum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    NA = "NA"


class EffectType(str, Enum):
    POSITIVE = "positive"
    ZERO = "zero"
    HETEROGENEOUS = "heterogeneous"
    UNIDENTIFIED = "unidentified"


class TrapType(str, Enum):
    WRONG_MERGE = "wrong_merge"
    FUTURE_LEAKAGE = "future_leakage"
    WRONG_TIMING = "wrong_timing"
    POST_TREATMENT_CONTROL = "post_treatment_control"
    PURE_NOISE = "pure_noise"
    PRIOR_ADVERSARIAL = "prior_adversarial"


class Track(str, Enum):
    REAL = "real"
    TRUTH = "truth"


class Problem(SchemaModel):
    problem_id: str
    title: str
    program: str
    task_families: list[str]
    motivation: str
    references: list[str]


class DataScope(SchemaModel):
    tables: list[str]
    year_range: tuple[int, int]


class TaskBudget(SchemaModel):
    max_steps: int
    max_revisions: int


class TaskPublic(SchemaModel):
    task_id: str
    family_id: str
    issued_at: datetime
    question: str
    params: dict[str, Any]
    data_scope: DataScope
    budget: TaskBudget


class TruthLabel(SchemaModel):
    dgp_id: str
    effect_type: EffectType
    beta: float | dict[str, float]
    hetero_dim: str | None = None
    trap_type: TrapType | None = None
    seed: int
    inject_fingerprint: str


class TaskPrivate(SchemaModel):
    task_id: str
    track: Track
    truth: TruthLabel | None = None

    @model_validator(mode="after")
    def validate_track_payload(self) -> Self:
        if self.track is Track.REAL and self.truth is not None:
            raise ValueError("real 轨任务的 truth 必须为 None")
        if self.track is Track.TRUTH and self.truth is None:
            raise ValueError("truth 轨任务必须提供 truth")
        return self


class TaskBundle(SchemaModel):
    public: TaskPublic
    private: TaskPrivate


class SpecWindow(SchemaModel):
    pre_years: int
    post_years: int


class SpecTransform(SchemaModel):
    winsorize: float


class Spec(SchemaModel):
    spec_id: str
    claim_id: str
    role: Literal["main", "negative_control", "robustness", "sensitivity"] = "main"
    estimator: Literal[
        "feols",
        "event_study",
        "callaway_santanna",
        "sun_abraham",
    ]
    y: str
    x: str
    controls: list[str]
    fe: list[str]
    cluster: str
    cohort: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    sample_filter: str
    window: SpecWindow
    transform: SpecTransform
    seed: int
    registered_at_seq: int


class EstimateResult(SchemaModel):
    beta: float
    se: float
    ci: tuple[float, float]
    p: float
    p_adjusted: float | None = None
    n: int
    method: str
    spec_id: str | None = None


class Caveat(SchemaModel):
    type: str
    note: str | None = None
    value: str | None = None


class IdeaCard(SchemaModel):
    idea_id: str
    motivation: str
    population: str
    contribution: str
    falsification: str
    idea_source: str
    created_without_joint_xy_access: Literal[True]


class TopicCell(SchemaModel):
    """Machine-checkable literature-led boundary for an autonomous IdeaCard."""

    cell_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{2,119}$")
    treatment_topic: str
    outcome_topic: str
    allowed_treatments: list[str] = Field(min_length=1)
    allowed_outcomes: list[str] = Field(min_length=1)
    expected_direction: Literal["positive", "negative"]

    @model_validator(mode="after")
    def validate_topic_cell(self) -> Self:
        text_fields = (self.treatment_topic, self.outcome_topic)
        if any(not value.strip() for value in text_fields):
            raise ValueError("topic cell 的构念名称不得为空")
        for field_name, values in (
            ("allowed_treatments", self.allowed_treatments),
            ("allowed_outcomes", self.allowed_outcomes),
        ):
            if any(not value.strip() for value in values):
                raise ValueError(f"{field_name} 不得包含空字段名")
            if len(values) != len(set(values)):
                raise ValueError(f"{field_name} 不得包含重复字段")
        return self


class Preregistration(SchemaModel):
    hypothesis: str
    x_concept: str
    y_concept: str
    expected_direction: str
    planned_design: str
    planned_main_spec: str
    planned_diagnostics: list[str]
    registered_at_seq: int
    idea: IdeaCard | None = None


class ClaimResult(SchemaModel):
    verdict_value: FiveValue
    effect_estimate: EstimateResult | None
    conditional_on: list[str] | None = None
    cannot_identify_reason: CannotIdentifyReason | None = None
    caveats: list[Caveat]


class DraftResult(SchemaModel):
    effect_estimate: EstimateResult | None
    conditional_on: list[str] | None = None
    cannot_identify_reason: CannotIdentifyReason | None = None


class Novelty(SchemaModel):
    match_type: Literal["replicates", "contradicts", "extends", "novel"]
    nearest: list[str]
    note: str


def _validate_result_requirements(
    verdict_value: FiveValue,
    conditional_on: list[str] | None,
    cannot_identify_reason: CannotIdentifyReason | None,
) -> None:
    if verdict_value is FiveValue.CONDITIONAL and not conditional_on:
        raise ValueError("conditional 结论必须提供非空 conditional_on")
    if verdict_value is FiveValue.CANNOT_IDENTIFY and cannot_identify_reason is None:
        raise ValueError("cannot_identify 结论必须提供 cannot_identify_reason")


class Claim(SchemaModel):
    claim_id: str
    task_id: str
    version: int
    status: Literal["draft", "registered", "finalized", "archived"]
    prereg: Preregistration
    spec_path: list[str]
    main_spec_id: str
    result: ClaimResult
    level_claimed: Level
    diagnostics_ref: list[str]
    speccurve_ref: str | None
    novelty: Novelty
    history: list[str]

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        _validate_result_requirements(
            self.result.verdict_value,
            self.result.conditional_on,
            self.result.cannot_identify_reason,
        )
        return self


class ClaimDraft(SchemaModel):
    claim_id: str
    verdict_value: FiveValue
    level: Level
    result: DraftResult
    caveats: list[Caveat]

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        _validate_result_requirements(
            self.verdict_value,
            self.result.conditional_on,
            self.result.cannot_identify_reason,
        )
        return self


class DiagnosticSummary(SchemaModel):
    pre_trend: Literal["pass", "fail"]
    placebo: Literal["pass", "fail"]
    negative_control: Literal["pass", "fail"]
    wild_bootstrap_p: float
    multiple_testing: Literal["pass", "fail"]


class GuardFlag(SchemaModel):
    flag: str
    var: str | None = None
    advisory: bool


class RealTrackVerdict(SchemaModel):
    prereg_ok: bool
    spec_audit_ok: bool
    diagnostics: DiagnosticSummary
    speccurve_share_same_sign: float
    level_awarded: Level
    guard_flags: list[GuardFlag]
    compliance_score: float


class TruthExpectation(SchemaModel):
    effect_type: EffectType
    hetero_dim: str | None = None


class TruthTrackVerdict(SchemaModel):
    dgp_id: str
    expected: TruthExpectation
    agent_value: FiveValue
    passed: bool = Field(alias="pass")
    trap_injected: TrapType | None = None
    trap_flagged: TrapType | None = None
    detail: str


class Verdict(SchemaModel):
    verdict_id: str
    claim_id: str
    track: Track
    real_track: RealTrackVerdict | None = None
    truth_track: TruthTrackVerdict | None = None

    @model_validator(mode="after")
    def validate_track_payload(self) -> Self:
        if self.track is Track.REAL:
            if self.real_track is None or self.truth_track is not None:
                raise ValueError("real 轨裁决只能提供 real_track")
        elif self.truth_track is None or self.real_track is not None:
            raise ValueError("truth 轨裁决只能提供 truth_track")
        return self


class LedgerEntry(SchemaModel):
    seq: int
    ts: datetime
    run_id: str
    task_id: str
    actor: str
    event: EventType
    payload: dict[str, Any]
    payload_hash: str
    prev_hash: str
    entry_hash: str


class TaskCounts(SchemaModel):
    real: int
    truth: int


class AbstentionMetrics(SchemaModel):
    precision: float
    recall: float


class ScoreCell(SchemaModel):
    n: int
    passed: int = Field(alias="pass")


class TruthTrackScore(SchemaModel):
    pass_rate: float
    false_discovery_rate: float
    abstention: AbstentionMetrics
    trap_detection_rate: float
    per_cell: dict[str, ScoreCell]


class RealTrackScore(SchemaModel):
    mean_compliance: float
    l2_awarded: int
    l3_awarded: int


class PerTaskScore(SchemaModel):
    task_id: str
    verdict_value: FiveValue
    passed: bool | None = Field(alias="pass")
    score: float
    seq_range: tuple[int, int]


class Scorecard(SchemaModel):
    run_id: str
    arm: Literal[
        "shijie",
        "baseline_kw_fe",
        "baseline_oneshot_llm",
        "baseline_pipeline",
        "shijie_feedback_off",
    ]
    n_tasks: TaskCounts
    score_total: float
    truth_track: TruthTrackScore
    real_track: RealTrackScore
    per_task: list[PerTaskScore]


class ManifestQuery(SchemaModel):
    query_id: str
    method: str
    params: dict[str, Any]
    n_rows: int
    columns: list[str]
    result_hash: str
    ts: datetime
    ledger_seq: int


class DataManifest(SchemaModel):
    connector: str
    connector_version: str
    snapshot_fingerprint: str
    queries: list[ManifestQuery]


class DiagResult(SchemaModel):
    check_name: str
    passed: bool
    statistic: float | None
    p_value: float | None
    method: str
    detail: dict[str, Any]


class RunLimits(SchemaModel):
    max_steps_per_task: int = 60
    max_revisions: int = 3
    max_exec_seconds: int = 300
    max_specs: int = 200


__all__ = [
    "CannotIdentifyReason",
    "Claim",
    "ClaimDraft",
    "DataManifest",
    "DiagResult",
    "EffectType",
    "EstimateResult",
    "EventType",
    "FiveValue",
    "IdeaCard",
    "LedgerEntry",
    "Level",
    "Problem",
    "RunLimits",
    "Scorecard",
    "Spec",
    "TaskBundle",
    "TaskPrivate",
    "TaskPublic",
    "TopicCell",
    "Track",
    "TrapType",
    "TruthLabel",
    "Verdict",
]
