"""Event type constants."""

from enum import StrEnum


class EventTypes(StrEnum):
    """Core event types used throughout the system."""

    # ─── User Input ───────────────────────────────────────────
    USER_MESSAGE = "user.message"
    CONVERSATION_MESSAGE = "conversation.message"
    CONVERSATION_ENDED = "conversation.ended"

    # ─── Minion Input (sensory) ───────────────────────────────
    LOCATION = "location"
    PAYMENT = "payment"
    ACTIVITY = "activity"
    CALENDAR = "calendar"
    CALL_LOG = "call_log"
    APP_USAGE = "app_usage"

    # ─── Learning Output ──────────────────────────────────────
    PATTERN_DETECTED = "pattern.detected"
    PREFERENCE_LEARNED = "preference.learned"
    RECOMMENDATION_GENERATED = "recommendation.generated"
    RECOMMENDATION_EXECUTED = "recommendation.executed"

    # ─── Tool/Goal ────────────────────────────────────────────
    TOOL_REQUEST = "tool.request"
    TOOL_RESULT = "tool.result"
    GOAL_CREATED = "goal.created"
    GOAL_STATUS = "goal.status"
    GOAL_COMPLETED = "goal.completed"
    GOAL_FAILED = "goal.failed"
    GOAL_RESUMED = "goal.resumed"

    # ─── Consent ──────────────────────────────────────────────
    CONSENT_REQUESTED = "consent.requested"

    # ─── Rules ────────────────────────────────────────────────
    RULE_PROMOTED = "rule.promoted"

    # ─── Validation ───────────────────────────────────────────
    CONCEPT_VALIDATED = "concept.validated"
    CONCEPT_REJECTED = "concept.rejected"
    CONCEPT_ABDUCED = "concept.abduced"

    # ─── Context inference ────────────────────────────────────
    CONTEXT_INFERRED = "context.inferred"

    # ─── Orchestration ────────────────────────────────────────
    MODULE_SPAWN = "module.spawn"
    MODULE_TERMINATE = "module.terminate"

    # ─── Wildcard ─────────────────────────────────────────────
    ALL = "*"
