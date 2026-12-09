"""ContextProvider - bundle seam + cross-repository operations for the Memory module."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

from cortex.memory.fact_store import FactStore
from cortex.memory.interfaces import ConceptRepository, FactRepository
from cortex.memory.models import Concept, ConceptDerivation, Fact, FactType
from cortex.shared.bundle import AmbientContext, MemoryContext, PersonalityContext

if TYPE_CHECKING:
    from cortex.llm.base import LLMClient
    from cortex.memory.inference import ContextInferenceService, ContextPosterior
    from cortex.rules.models import Rule
    from cortex.rules.service import RuleService
    from cortex.validation.derivation_service import ConceptDerivationService

logger = logging.getLogger(__name__)


class ContextProvider:
    """Bundle seam + cross-repository operations.

    No CRUD (delegates to FactStore), no extraction (delegates to
    FactExtractor). The only LLM call is the query embedding used by
    semantic fact retrieval.
    """

    def __init__(
        self,
        fact_repository: FactRepository,
        fact_store: FactStore,
        concept_repository: ConceptRepository | None = None,
        rule_service: RuleService | None = None,
        concept_derivation_service: ConceptDerivationService | None = None,
        llm_client: LLMClient | None = None,
        context_inference: ContextInferenceService | None = None,
    ):
        self._fact_repo = fact_repository
        self._fact_store = fact_store
        self._concept_repo = concept_repository
        self._rule_service = rule_service
        self._concept_derivation_service = concept_derivation_service
        self._llm_client = llm_client
        self._context_inference = context_inference

        self._min_relevant_confidence = 0.4

    # ─── Bundle Seam ─────────────────────────────────────────────────────

    async def get_memory_context(
        self,
        session_id: UUID | None,
        query: str,
        *,
        max_facts: int = 10,
        fact_types: list[FactType] | None = None,
    ) -> MemoryContext:
        """
        Single call that returns everything Memory contributes to a reasoning step.

        Failures in any one dimension (facts, personality, ambient, rules,
        context) are caught and recorded in `degraded_dimensions` rather than
        raising.
        """
        bundle = MemoryContext()

        try:
            facts, degraded = await self._get_relevant_facts_with_status(
                session_id=session_id,
                query=query,
                limit=max_facts,
                fact_types=fact_types,
            )
            bundle.facts = facts
            if degraded:
                bundle.degraded_dimensions.append("facts")
        except Exception as e:
            logger.warning(f"MemoryContext: facts dimension failed: {e}")
            bundle.degraded_dimensions.append("facts")

        try:
            bundle.personality = await self.get_personality_context(session_id)
        except Exception as e:
            logger.warning(f"MemoryContext: personality dimension failed: {e}")
            bundle.degraded_dimensions.append("personality")

        try:
            bundle.ambient = await self.get_ambient_context()
        except Exception as e:
            logger.warning(f"MemoryContext: ambient dimension failed: {e}")
            bundle.degraded_dimensions.append("ambient")

        try:
            bundle.rules = await self.get_rules_context()
        except Exception as e:
            logger.warning(f"MemoryContext: rules dimension failed: {e}")
            bundle.degraded_dimensions.append("rules")

        try:
            bundle.context = await self.get_inferred_context()
        except Exception as e:
            logger.warning(f"MemoryContext: context dimension failed: {e}")
            bundle.degraded_dimensions.append("context")

        return bundle

    async def get_inferred_context(self) -> ContextPosterior | None:
        """The latent-context posterior, or None when no service is injected.

        The service always answers with a distribution (invariant 2); `None`
        means "this install has no inference", not "the model had no evidence".
        """
        if self._context_inference is None:
            return None
        return await self._context_inference.infer()

    async def get_rules_context(self) -> list[Rule]:
        """The active rules, or [] when no RuleService is injected.

        Goes through `RuleService.list_active`, which also applies expiry,
        promotion and demotion as a side effect of the sweep.
        """
        if self._rule_service is None:
            return []
        return await self._rule_service.list_active()

    # ─── Query Methods ───────────────────────────────────────────────────

    async def get_relevant_facts(
        self,
        session_id: UUID | None,
        query: str,
        *,
        limit: int = 10,
        fact_types: list[FactType] | None = None,
        min_confidence: float | None = None,
    ) -> list[Fact]:
        """
        Get facts relevant to a query.

        Uses semantic retrieval when an LLM client is configured and falls
        back to lexical search internally when that path degrades.
        """
        facts, _ = await self._get_relevant_facts_with_status(
            session_id=session_id,
            query=query,
            limit=limit,
            fact_types=fact_types,
            min_confidence=min_confidence,
        )
        return facts

    async def _get_relevant_facts_lexical(
        self,
        session_id: UUID | None,
        query: str,
        *,
        limit: int = 10,
        fact_types: list[FactType] | None = None,
        min_confidence: float | None = None,
    ) -> list[Fact]:
        """
        Get facts relevant to a query by lexical search.

        Strategy:
        1. Search repository by text
        2. Boost facts from current session
        3. Boost recent facts
        4. Boost high-confidence facts
        """
        # Search repository
        facts = await self._fact_repo.search(
            query,
            limit=limit * 2,  # Get more, filter down
            fact_types=fact_types,
            min_confidence=min_confidence or self._min_relevant_confidence,
        )

        # Boost and sort
        scored_facts = []
        for fact in facts:
            score = self._calculate_relevance_score(fact, query, session_id)
            scored_facts.append((score, fact))

        # Sort by score descending
        scored_facts.sort(key=lambda x: x[0], reverse=True)

        # Return top N
        return [fact for _, fact in scored_facts[:limit]]

    async def _get_relevant_facts_with_status(
        self,
        session_id: UUID | None,
        query: str,
        *,
        limit: int = 10,
        fact_types: list[FactType] | None = None,
        min_confidence: float | None = None,
    ) -> tuple[list[Fact], bool]:
        """Semantic retrieval with an ILIKE fallback.

        Returns the facts and whether the "facts" dimension degraded. With no
        LLM client the lexical path runs unchanged and is not degraded. With
        one, the query is embedded and the ANN + re-ranking path runs; an
        embedding/pgvector failure or an empty ANN pool (facts stored before
        embeddings existed) falls back to lexical search as degraded.
        """
        if self._llm_client is not None:
            try:
                embedding = await self._llm_client.embed(query)
                facts = await self._fact_repo.search_semantic(
                    embedding,
                    limit=limit,
                    fact_types=fact_types,
                    min_confidence=min_confidence or self._min_relevant_confidence,
                )
                if facts:
                    return facts, False
                logger.warning(
                    "Semantic fact search returned no candidates; "
                    "falling back to lexical search"
                )
            except Exception as e:
                logger.warning(f"Semantic fact search failed, falling back to lexical: {e}")

        facts = await self._get_relevant_facts_lexical(
            session_id=session_id,
            query=query,
            limit=limit,
            fact_types=fact_types,
            min_confidence=min_confidence,
        )
        return facts, self._llm_client is not None

    def _calculate_relevance_score(self, fact: Fact, query: str, session_id: UUID | None) -> float:
        """Calculate relevance score for a fact."""
        score = fact.confidence

        # Boost if query appears in text
        query_lower = query.lower()
        if query_lower in fact.symbolic_repr.lower():
            score += 0.3
        if query_lower in fact.natural_lang_repr.lower():
            score += 0.2

        # Boost session facts
        if session_id and fact.payload.get("session_id"):
            if str(fact.payload["session_id"]) == str(session_id):
                score += 0.25

        # Boost recent facts
        if fact.last_accessed_at:
            # More recent = higher boost
            import time

            age_hours = (time.time() - fact.last_accessed_at.timestamp()) / 3600
            if age_hours < 1:
                score += 0.15
            elif age_hours < 24:
                score += 0.1

        # Boost frequently accessed
        if fact.access_count > 5:
            score += 0.1

        return score

    async def get_ambient_context(self) -> AmbientContext | None:
        """
        Get current ambient context (time, location, activity, weather).

        Returns None when no ambient facts exist; otherwise an AmbientContext
        with whichever dimensions were populated.
        """
        time_facts = await self._fact_repo.get_by_type(FactType.TIME, limit=1)
        loc_facts = await self._fact_repo.get_by_type(FactType.LOCATION, limit=1)
        act_facts = await self._fact_repo.get_by_type(FactType.ACTIVITY, limit=1)
        weather_facts = await self._fact_repo.get_by_type(FactType.WEATHER, limit=1)

        if not any((time_facts, loc_facts, act_facts, weather_facts)):
            return None

        return AmbientContext(
            time_of_day=time_facts[0].natural_lang_repr if time_facts else None,
            location=loc_facts[0].natural_lang_repr if loc_facts else None,
            activity=act_facts[0].natural_lang_repr if act_facts else None,
            weather=weather_facts[0].natural_lang_repr if weather_facts else None,
        )

    async def get_personality_context(self, session_id: UUID | None = None) -> PersonalityContext:
        """
        Get personality traits for response formatting.

        Derived from USER_PREFERENCE facts in memory.
        """
        prefs = await self._fact_repo.get_by_type(FactType.USER_PREFERENCE, limit=20)

        # Aggregate preferences
        formality_scores = []
        verbosity_scores = []
        technical_scores = []

        for pref in prefs:
            payload = pref.payload or {}
            if "formality" in payload:
                formality_scores.append(float(payload["formality"]))
            if "verbosity" in payload:
                verbosity_scores.append(float(payload["verbosity"]))
            if "technical_level" in payload:
                technical_scores.append(float(payload["technical_level"]))

        # Compute averages
        return PersonalityContext(
            formality=_avg(formality_scores, 0.5),
            verbosity=_avg(verbosity_scores, 0.5),
            technical_level=_avg(technical_scores, 0.5),
            humor_level=_avg([], 0.5),  # Default
            empathy=_avg([], 0.5),
            directness=_avg([], 0.5),
        )

    # ─── Retraction ──────────────────────────────────────────────────────

    async def retract_fact(self, fact_id: UUID, reason: str | None = None) -> bool:
        """
        Retract a fact (soft delete).

        Also invalidates any concepts that depend on this fact, but only
        when the FactStore reports the fact was actually retracted.
        """
        deleted = await self._fact_store.retract_fact(fact_id, reason)

        # Cascade to concepts
        if deleted and self._concept_repo:
            await self._concept_repo.invalidate_from_fact(fact_id)

        return deleted

    # ─── Concept Management ───────────────────────────────────────────────

    async def store_concept(self, derivation: ConceptDerivation) -> Concept | None:
        """Store a concept only after it passes the validation pipeline.

        The active source facts are loaded into the validator, the derivation
        is validated, and the concept is written only when the outcome is
        valid. Rejected concepts are never stored. A provider constructed
        without a derivation service refuses the call: there is no unvalidated
        store path.
        """
        service = self._concept_derivation_service
        if service is None:
            raise RuntimeError("concept derivation service is not configured")

        facts: list[Fact] = []
        for fact_id in derivation.source_fact_ids:
            fact = await self._fact_repo.get(fact_id)
            if fact is not None and fact.is_active():
                facts.append(fact)

        service.load_facts(facts)
        outcome = await service.derive_and_validate(derivation)
        if outcome.status != "valid" or outcome.concept is None:
            return None

        concept = outcome.concept
        if self._concept_repo:
            concept = await self._concept_repo.store(concept)
        return concept

    async def build_concept(
        self,
        symbolic_repr: str,
        natural_lang_repr: str,
        source_facts: list[Fact],
        derivation_method: str = "manual",
        proof_chain: str = "",
    ) -> Concept:
        """
        Build a derived concept from facts.

        Args:
            symbolic_repr: Structured identifier (e.g., "concept.user_routine")
            natural_lang_repr: Human-readable description
            source_facts: Facts this concept is derived from
            derivation_method: How it was derived ("llm_inference", "rule_based", etc.)
            proof_chain: Explanation of derivation

        Returns:
            The created concept with computed confidence
        """
        # Compute confidence as weighted average of source facts
        confidence = (
            sum(f.confidence for f in source_facts) / len(source_facts) if source_facts else 0.5
        )

        concept = Concept(
            symbolic_repr=symbolic_repr,
            natural_lang_repr=natural_lang_repr,
            derivation_method=derivation_method,
            proof_chain=proof_chain or self._build_proof_chain(source_facts),
            source_facts=[f.id for f in source_facts],
            confidence=confidence,
            validated=False,
        )

        if self._concept_repo:
            concept = await self._concept_repo.store(concept)

        return concept

    def _build_proof_chain(self, facts: list[Fact]) -> str:
        """Build a proof chain from source facts."""
        if not facts:
            return "No source facts available."

        chain_parts = []
        for i, fact in enumerate(facts, 1):
            chain_parts.append(f"{i}. {fact.natural_lang_repr} (confidence: {fact.confidence:.2f})")

        return "Based on the following observations:\n" + "\n".join(chain_parts)


def _avg(values: list[float], default: float) -> float:
    """Compute average or return default."""
    if not values:
        return default
    return sum(values) / len(values)
