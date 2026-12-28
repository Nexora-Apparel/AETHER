"""Bounded provider-neutral model/tool conversation loop.

This is an in-process orchestration primitive, not a durable agent service.
Callers must persist checkpoints before relying on restart recovery. Tools are
dispatched only through ModelToolRegistry and its central authorization policy.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Awaitable, Callable, Mapping, Sequence

from backend.app.persistence.sqlite_approvals import SQLiteApprovalRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelProvider,
    ModelProviderError,
    ModelRequest,
    TextPart,
    TokenUsage,
    validate_request_shape,
)
from backend.app.tools.policy import AuthorizationContext
from backend.app.tools.registry import (
    ModelToolExecutionResult,
    ModelToolExecutionStatus,
    ModelToolRegistry,
)


CheckpointCallback = Callable[[tuple[ModelMessage, ...], Mapping[str, object] | None, str | None], Awaitable[None]]


class AgentRunStatus(StrEnum):
    COMPLETED = "completed"
    APPROVAL_REQUIRED = "approval_required"
    TOOL_LIMIT_REACHED = "tool_limit_reached"
    TURN_LIMIT_REACHED = "turn_limit_reached"
    PROVIDER_ERROR = "provider_error"
    INVALID_PROVIDER_RESPONSE = "invalid_provider_response"
    TOOL_FAILED = "tool_failed"
    RECONCILIATION_REQUIRED = "reconciliation_required"


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    status: AgentRunStatus
    messages: tuple[ModelMessage, ...]
    final_text: str | None
    pending_tool: ModelToolExecutionResult | None
    tool_results: tuple[ModelToolExecutionResult, ...]
    model_calls: int
    tool_calls: int
    usage: TokenUsage
    error_kind: str | None = None
    approval_id: str | None = None
    provider_state: Mapping[str, object] | None = None


class ModelAgentLoop:
    def __init__(
        self,
        provider: ModelProvider,
        tool_registry: ModelToolRegistry,
        *,
        model: str,
        max_turns: int = 6,
        max_tool_calls: int = 12,
        max_tool_result_chars: int = 8000,
        max_output_tokens: int = 1200,
        approval_repository: SQLiteApprovalRepository | None = None,
        operation_repository: SQLiteToolOperationRepository | None = None,
        data_class: str = "confidential",
        allow_free_fallback: bool = False,
    ) -> None:
        if not model.strip():
            raise ValueError("model must not be empty")
        if max_turns <= 0 or max_tool_calls <= 0 or max_tool_result_chars <= 0:
            raise ValueError("agent limits must be positive")
        if max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        if data_class not in {"public", "internal", "confidential"}:
            raise ValueError("model request data_class must be public, internal, or confidential")
        self._provider = provider
        self._tools = tool_registry
        self._model = model
        self._max_turns = max_turns
        self._max_tool_calls = max_tool_calls
        self._max_tool_result_chars = max_tool_result_chars
        self._max_output_tokens = max_output_tokens
        self._approval_repository = approval_repository
        self._operation_repository = operation_repository
        if not isinstance(allow_free_fallback, bool):
            raise ValueError("allow_free_fallback must be a boolean")
        self._data_class = data_class
        self._allow_free_fallback = allow_free_fallback

    @property
    def model(self) -> str:
        return self._model

    async def run(
        self,
        messages: Sequence[ModelMessage],
        *,
        authorization: AuthorizationContext,
        task_id: str | None = None,
        owner_id: str | None = None,
        data_class: str | None = None,
        provider_state: Mapping[str, object] | None = None,
        checkpoint_callback: CheckpointCallback | None = None,
    ) -> AgentRunResult:
        request_data_class = self._data_class if data_class is None else data_class
        if request_data_class not in {"public", "internal", "confidential"}:
            raise ValueError("model request data_class must be public, internal, or confidential")
        if self._approval_repository is not None and (
            not task_id or not owner_id
        ):
            raise ValueError("task_id and owner_id are required when persistent approvals are enabled")
        history = list(messages)
        if not history:
            raise ValueError("at least one conversation message is required")
        results: list[ModelToolExecutionResult] = []
        seen_call_ids = {
            call.call_id
            for message in history
            for call in message.tool_calls
        }
        seen_call_ids.update(
            message.tool_call_id for message in history if message.tool_call_id is not None
        )
        model_calls = 0
        tool_calls_count = sum(len(message.tool_calls) for message in history)
        if tool_calls_count > self._max_tool_calls:
            return self._result(
                AgentRunStatus.TOOL_LIMIT_REACHED, history, results, model_calls,
                tool_calls_count, 0, 0, 0, provider_state=provider_state,
            )
        input_tokens = 0
        output_tokens = 0
        cached_tokens = 0
        available_approvals = set(authorization.approved_tool_calls)
        if checkpoint_callback is not None:
            await checkpoint_callback(tuple(history), provider_state, None)

        for _ in range(self._max_turns):
            request = ModelRequest(
                model=self._model,
                messages=tuple(history),
                tools=self._tools.definitions(),
                max_output_tokens=self._max_output_tokens,
                provider_state=provider_state,
                data_class=request_data_class,
                allow_free_fallback=self._allow_free_fallback,
            )
            validate_request_shape(request)
            try:
                response = await self._provider.generate(request)
            except ModelProviderError as exc:
                return self._result(
                    AgentRunStatus.PROVIDER_ERROR, history, results, model_calls,
                    tool_calls_count, input_tokens, output_tokens, cached_tokens,
                    error_kind=exc.kind.value,
                    provider_state=provider_state,
                )
            except Exception:
                return self._result(
                    AgentRunStatus.PROVIDER_ERROR, history, results, model_calls,
                    tool_calls_count, input_tokens, output_tokens, cached_tokens,
                    error_kind="unknown",
                    provider_state=provider_state,
                )

            model_calls += 1
            input_tokens += response.usage.input_tokens or 0
            output_tokens += response.usage.output_tokens or 0
            cached_tokens += response.usage.cached_input_tokens or 0
            provider_state = response.provider_state

            response_message = response.message
            message_calls = response_message.tool_calls if response_message is not None else ()
            if response.tool_calls and message_calls and response.tool_calls != message_calls:
                return self._result(
                    AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                    model_calls, tool_calls_count, input_tokens, output_tokens,
                    cached_tokens, error_kind="conflicting_tool_call_payloads",
                    provider_state=provider_state,
                )
            calls = response.tool_calls or message_calls
            if response.finish_reason is FinishReason.TOOL_CALLS and not calls:
                return self._result(
                    AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                    model_calls, tool_calls_count, input_tokens, output_tokens,
                    cached_tokens, error_kind="missing_tool_calls",
                    provider_state=provider_state,
                )
            if calls:
                if tool_calls_count + len(calls) > self._max_tool_calls:
                    return self._result(
                        AgentRunStatus.TOOL_LIMIT_REACHED, history, results,
                        model_calls, tool_calls_count, input_tokens, output_tokens,
                        cached_tokens,
                        provider_state=provider_state,
                    )
                call_ids = [call.call_id for call in calls]
                if len(call_ids) != len(set(call_ids)):
                    return self._result(
                        AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                        model_calls, tool_calls_count, input_tokens, output_tokens,
                        cached_tokens, error_kind="duplicate_tool_call_id",
                        provider_state=provider_state,
                    )
                if seen_call_ids.intersection(call_ids):
                    return self._result(
                        AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                        model_calls, tool_calls_count, input_tokens, output_tokens,
                        cached_tokens, error_kind="reused_tool_call_id",
                        provider_state=provider_state,
                    )
                if response_message is not None and response_message.role is not MessageRole.ASSISTANT:
                    return self._result(
                        AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                        model_calls, tool_calls_count, input_tokens, output_tokens,
                        cached_tokens, error_kind="assistant_tool_call_role_invalid",
                        provider_state=provider_state,
                    )
                assistant_content = response_message.content if response_message else ()
                assistant_tool_message = ModelMessage(
                    role=MessageRole.ASSISTANT,
                    content=assistant_content,
                    tool_calls=tuple(calls),
                )
                try:
                    validate_request_shape(ModelRequest(
                        model=self._model,
                        messages=(assistant_tool_message,),
                    ))
                except (TypeError, ValueError):
                    return self._result(
                        AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                        model_calls, tool_calls_count, input_tokens, output_tokens,
                        cached_tokens, error_kind="malformed_tool_call",
                        provider_state=provider_state,
                    )
                history.append(assistant_tool_message)
                seen_call_ids.update(call_ids)
                for call_index, call in enumerate(calls):
                    if checkpoint_callback is not None:
                        await checkpoint_callback(tuple(history), provider_state, call.call_id)
                    if tool_calls_count >= self._max_tool_calls:
                        return self._result(
                            AgentRunStatus.TOOL_LIMIT_REACHED, history, results,
                            model_calls, tool_calls_count, input_tokens, output_tokens,
                            cached_tokens,
                            provider_state=provider_state,
                        )
                    tool_calls_count += 1
                    call_authorization = replace(
                        authorization,
                        approved_tool_calls=frozenset(available_approvals),
                    )
                    result = await self._tools.execute(
                        call,
                        authorization=call_authorization,
                        approval_repository=self._approval_repository,
                        task_id=task_id,
                        owner_id=owner_id,
                        data_class=request_data_class,
                        operation_repository=self._operation_repository,
                    )
                    # A call-bound approval is single-use within this run.
                    available_approvals.discard((call.name, call.call_id))
                    results.append(result)
                    if result.status is ModelToolExecutionStatus.RECONCILIATION_REQUIRED:
                        return self._result(
                            AgentRunStatus.RECONCILIATION_REQUIRED, history, results,
                            model_calls, tool_calls_count, input_tokens, output_tokens,
                            cached_tokens, pending_tool=result,
                            provider_state=provider_state,
                        )
                    if result.status is ModelToolExecutionStatus.APPROVAL_REQUIRED:
                        approval_id = None
                        if self._approval_repository is not None:
                            approval = self._approval_repository.request(
                                task_id,
                                owner_id=owner_id,
                                tool_name=call.name,
                                call_id=call.call_id,
                                arguments=dict(call.arguments),
                            )
                            approval_id = approval.approval_id
                        return self._result(
                            AgentRunStatus.APPROVAL_REQUIRED, history, results,
                            model_calls, tool_calls_count, input_tokens, output_tokens,
                            cached_tokens, pending_tool=result, approval_id=approval_id,
                            provider_state=provider_state,
                        )
                    clipped = result.content[:self._max_tool_result_chars]
                    if len(result.content) > self._max_tool_result_chars:
                        clipped += "\n[tool output truncated]"
                    history.append(ModelMessage(
                        role=MessageRole.TOOL,
                        content=(TextPart(clipped),),
                        name=call.name,
                        tool_call_id=call.call_id,
                    ))
                    if checkpoint_callback is not None:
                        next_pending = (
                            calls[call_index + 1].call_id
                            if call_index + 1 < len(calls) else None
                        )
                        await checkpoint_callback(
                            tuple(history), provider_state, next_pending
                        )
                    if result.status is ModelToolExecutionStatus.FAILED:
                        return self._result(
                            AgentRunStatus.TOOL_FAILED, history, results,
                            model_calls, tool_calls_count, input_tokens, output_tokens,
                            cached_tokens,
                            provider_state=provider_state,
                        )
                continue

            if response_message is None or response_message.role is not MessageRole.ASSISTANT:
                return self._result(
                    AgentRunStatus.INVALID_PROVIDER_RESPONSE, history, results,
                    model_calls, tool_calls_count, input_tokens, output_tokens,
                    cached_tokens, error_kind="missing_assistant_message",
                    provider_state=provider_state,
                )
            history.append(response_message)
            if checkpoint_callback is not None:
                await checkpoint_callback(tuple(history), provider_state, None)
            final_text = "".join(
                part.text for part in response_message.content
                if isinstance(part, TextPart)
            )
            return self._result(
                AgentRunStatus.COMPLETED, history, results, model_calls,
                tool_calls_count, input_tokens, output_tokens, cached_tokens,
                final_text=final_text,
                provider_state=provider_state,
            )

        return self._result(
            AgentRunStatus.TURN_LIMIT_REACHED, history, results, model_calls,
            tool_calls_count, input_tokens, output_tokens, cached_tokens,
            provider_state=provider_state,
        )

    async def resume_after_approval(
        self,
        messages: Sequence[ModelMessage],
        *,
        pending_tool_call_id: str,
        authorization: AuthorizationContext,
        task_id: str | None = None,
        owner_id: str | None = None,
        data_class: str | None = None,
        provider_state: Mapping[str, object] | None = None,
        checkpoint_callback: CheckpointCallback | None = None,
    ) -> AgentRunResult:
        """Execute one previously paused call under a fresh exact-call grant."""
        request_data_class = self._data_class if data_class is None else data_class
        if request_data_class not in {"public", "internal", "confidential"}:
            raise ValueError("model request data_class must be public, internal, or confidential")
        if not pending_tool_call_id.strip():
            raise ValueError("pending_tool_call_id must not be empty")
        history = list(messages)
        matches = [
            call
            for message in history
            for call in message.tool_calls
            if call.call_id == pending_tool_call_id
        ]
        already_answered = any(
            message.tool_call_id == pending_tool_call_id for message in history
        )
        if len(matches) != 1 or already_answered:
            raise ValueError("pending tool call is missing, duplicated, or already answered")
        if self._approval_repository is not None and (
            not task_id or not owner_id
        ):
            raise ValueError("task_id and owner_id are required when persistent approvals are enabled")

        all_calls = [
            tool_call for message in history for tool_call in message.tool_calls
        ]
        answered_ids = {
            message.tool_call_id for message in history
            if message.tool_call_id is not None
        }
        unanswered = [
            tool_call for tool_call in all_calls
            if tool_call.call_id not in answered_ids
        ]
        if not unanswered or unanswered[0].call_id != pending_tool_call_id:
            raise ValueError("pending tool call is not the next unanswered call")

        results: list[ModelToolExecutionResult] = []
        for index, call in enumerate(unanswered):
            result = await self._tools.execute(
                call,
                authorization=authorization,
                approval_repository=self._approval_repository,
                task_id=task_id,
                owner_id=owner_id,
                operation_repository=self._operation_repository,
            )
            results.append(result)
            if result.status is ModelToolExecutionStatus.RECONCILIATION_REQUIRED:
                return self._result(
                    AgentRunStatus.RECONCILIATION_REQUIRED, history, results, 0,
                    len(results), 0, 0, 0,
                    pending_tool=result, provider_state=provider_state,
                )
            if result.status is ModelToolExecutionStatus.APPROVAL_REQUIRED:
                approval_id = None
                if self._approval_repository is not None:
                    approval = self._approval_repository.request(
                        task_id,
                        owner_id=owner_id,
                        tool_name=call.name,
                        call_id=call.call_id,
                        arguments=dict(call.arguments),
                    )
                    approval_id = approval.approval_id
                if checkpoint_callback is not None:
                    await checkpoint_callback(
                        tuple(history), provider_state, call.call_id
                    )
                return self._result(
                    AgentRunStatus.APPROVAL_REQUIRED, history, results, 0,
                    len(results), 0, 0, 0,
                    pending_tool=result, approval_id=approval_id,
                    provider_state=provider_state,
                )
            if result.status is ModelToolExecutionStatus.FAILED:
                return self._result(
                    AgentRunStatus.TOOL_FAILED, history, results, 0,
                    len(results), 0, 0, 0,
                    provider_state=provider_state,
                )

            content = result.content[:self._max_tool_result_chars]
            if len(result.content) > self._max_tool_result_chars:
                content += "\n[tool output truncated]"
            history.append(ModelMessage(
                role=MessageRole.TOOL,
                content=(TextPart(content),),
                name=call.name,
                tool_call_id=call.call_id,
            ))
            next_pending = (
                unanswered[index + 1].call_id
                if index + 1 < len(unanswered) else None
            )
            if checkpoint_callback is not None:
                await checkpoint_callback(
                    tuple(history), provider_state, next_pending
                )

        return await self.run(
            history, authorization=authorization, task_id=task_id, owner_id=owner_id,
            data_class=request_data_class, provider_state=provider_state,
            checkpoint_callback=checkpoint_callback,
        )

    @staticmethod
    def _result(
        status: AgentRunStatus,
        messages: list[ModelMessage],
        tool_results: list[ModelToolExecutionResult],
        model_calls: int,
        tool_calls: int,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        *,
        final_text: str | None = None,
        pending_tool: ModelToolExecutionResult | None = None,
        error_kind: str | None = None,
        approval_id: str | None = None,
        provider_state: Mapping[str, object] | None = None,
    ) -> AgentRunResult:
        return AgentRunResult(
            status=status,
            messages=tuple(messages),
            final_text=final_text,
            pending_tool=pending_tool,
            tool_results=tuple(tool_results),
            model_calls=model_calls,
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_tokens,
            ),
            error_kind=error_kind,
            approval_id=approval_id,
            provider_state=provider_state,
        )
