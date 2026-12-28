"""One-task-per-invocation Cloudflare D1 worker.

This runner produces encrypted text artifacts only. It cannot access arbitrary
files, execute shell/code, send messages, purchase items, or perform external
side effects. Those capabilities remain behind explicit plugin approvals.
"""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from enum import StrEnum
from typing import Any

try:
    from .task_repository import D1TaskRepository, TaskLeaseClaim
    from .task_state import TaskStatus
    from .builtin_plugins import build_builtin_registry, calculator_context
except ImportError:
    from task_repository import D1TaskRepository, TaskLeaseClaim
    from task_state import TaskStatus
    from builtin_plugins import build_builtin_registry, calculator_context


MODEL_ID_GENERAL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
MODEL_ID_CODING = "@cf/qwen/qwen2.5-coder-32b-instruct"
# Backward-compatible name for existing tests/integrations; general tasks use Llama.
MODEL_ID = MODEL_ID_GENERAL
LEASE_TTL = timedelta(minutes=2)
HEARTBEAT_INTERVAL_SECONDS = 30.0
MAX_OUTPUT_TOKENS = 1024
MAX_TASKS_PER_UTC_DAY = 5


class TaskRunOutcome(StrEnum):
    IDLE = "idle"
    SUCCEEDED = "succeeded"
    WAITING_FOR_RESOURCE = "waiting_for_resource"
    LEASE_LOST = "lease_lost"


def _task_model_for_instruction(instruction: str) -> str:
    """Select only the Cloudflare-native model appropriate for the queued task."""
    import re
    coding = re.search(
        r"\b(code|coding|program|debug|python|javascript|typescript|sql|html|css|api|repository|function|script|terminal|compile|stack trace)\b",
        instruction or "", re.I,
    )
    return MODEL_ID_CODING if coding else MODEL_ID_GENERAL


class D1TaskRunner:
    """Bounded task consumer using D1 leases and Workers AI only."""

    def __init__(
        self,
        repository: D1TaskRepository,
        ai_binding: Any,
        encryption_key: str,
        *,
        worker_id: str = "aether-cron-worker",
    ) -> None:
        if not worker_id.strip():
            raise ValueError("worker_id must not be empty")
        self._repository = repository
        self._ai = ai_binding
        self._key = encryption_key
        self._worker_id = worker_id

    async def run_once(self) -> TaskRunOutcome:
        """Claim at most one task and process it under a renewable lease."""
        if self._ai is None or not self._key:
            return TaskRunOutcome.WAITING_FOR_RESOURCE
        claim = await self._repository.claim_next(
            self._worker_id, lease_ttl=LEASE_TTL
        )
        if claim is None:
            return TaskRunOutcome.IDLE
        try:
            budget_available = await self._repository.reserve_scheduled_slot(
                max_per_day=MAX_TASKS_PER_UTC_DAY
            )
        except Exception:
            budget_available = False
        if not budget_available:
            try:
                await self._repository.release_claim(
                    claim.task.task_id, claim.worker_id, claim.token
                )
            except Exception:
                pass
            return TaskRunOutcome.WAITING_FOR_RESOURCE

        work = asyncio.create_task(self._execute_claim(claim))
        heartbeat = asyncio.create_task(self._watch_lease(claim))
        try:
            done, _ = await asyncio.wait(
                {work, heartbeat}, return_when=asyncio.FIRST_COMPLETED
            )
            if heartbeat in done:
                lease_valid = heartbeat.result()
                if not lease_valid:
                    work.cancel()
                    await asyncio.gather(work, return_exceptions=True)
                    return TaskRunOutcome.LEASE_LOST
            return work.result()
        except asyncio.CancelledError:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            raise
        finally:
            if not heartbeat.done():
                heartbeat.cancel()
            if not work.done():
                work.cancel()
            await asyncio.gather(heartbeat, work, return_exceptions=True)
            try:
                await self._repository.release_claim(
                    claim.task.task_id, claim.worker_id, claim.token
                )
            except Exception:
                pass

    async def _execute_claim(self, claim: TaskLeaseClaim) -> TaskRunOutcome:
        try:
            running = await self._repository.transition_claimed(
                claim.task.task_id,
                TaskStatus.RUNNING,
                owner_id=claim.owner_id,
                worker_id=claim.worker_id,
                token=claim.token,
                expected_version=claim.task.version,
                reason="scheduled worker started one bounded task",
            )
            if running is None:
                return TaskRunOutcome.LEASE_LOST

            instruction = await self._repository.get_input(
                running.task_id,
                owner_id=claim.owner_id,
                encryption_key=self._key,
            )
            if not isinstance(instruction, str) or not instruction.strip():
                instruction = running.title

            result = await self._generate_text_artifact(
                running.title, instruction, running.data_class, claim.owner_id
            )
            await self._repository.save_result(
                running.task_id,
                result,
                owner_id=claim.owner_id,
                encryption_key=self._key,
            )
            completed = await self._repository.transition_claimed(
                running.task_id,
                TaskStatus.SUCCEEDED,
                owner_id=claim.owner_id,
                worker_id=claim.worker_id,
                token=claim.token,
                expected_version=running.version,
                reason="bounded text artifact generated and encrypted",
            )
            return (
                TaskRunOutcome.SUCCEEDED
                if completed is not None
                else TaskRunOutcome.LEASE_LOST
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            try:
                current = await self._repository.get(
                    claim.task.task_id, owner_id=claim.owner_id
                )
                if current is not None and current.status is TaskStatus.RUNNING:
                    await self._repository.transition_claimed(
                        current.task_id,
                        TaskStatus.WAITING_FOR_RESOURCE,
                        owner_id=claim.owner_id,
                        worker_id=claim.worker_id,
                        token=claim.token,
                        expected_version=current.version,
                        reason="task deferred because its execution resource was unavailable",
                    )
            except Exception:
                return TaskRunOutcome.LEASE_LOST
            return TaskRunOutcome.WAITING_FOR_RESOURCE

    async def _generate_text_artifact(
        self, title: str, instruction: str, data_class: str, owner_id: str
    ) -> str:
        """Generate a text artifact with at most one safe calculator tool call."""
        prompt = (
            "You are AETHER's bounded background task worker. Produce the requested "
            "analysis, explanation, plan, calculation, or draft as a useful text artifact. "
            "You do not have access to external websites, private files, other apps, shell "
            "commands, email, messaging, purchases, or deployment controls. Never claim "
            "that you performed an external action. If the instruction requests such an "
            "action, state clearly that you cannot execute it in this worker and provide "
            "a safe draft or actionable preparation instead. You may use the registered "
            "basic calculator for arithmetic. Do not invent completed work, test results, "
            "files, or external changes. Preserve the user's stated constraints. Return "
            "only the artifact, without status JSON or markdown fences."
        )
        messages = [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": (
                    f"Task title: {title[:200]}\n"
                    f"Data classification: {data_class}\n"
                    f"Instruction:\n{instruction[:16000]}"
                ),
            },
        ]
        tools = [{
            "type": "function",
            "function": {
                "name": "calculator_calculate",
                "description": "Accurately evaluate basic arithmetic.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expression": {"type": "string", "minLength": 1, "maxLength": 200},
                    },
                    "required": ["expression"],
                    "additionalProperties": False,
                },
            },
        }]
        model_id = _task_model_for_instruction(instruction)
        response = self._plain_value(await self._ai.run(
            model_id,
            {
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "parallel_tool_calls": False,
                "max_tokens": MAX_OUTPUT_TOKENS,
                "temperature": 0.3,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        ))
        if not isinstance(response, dict):
            raise ValueError("task model returned an unreadable response")
        choices = response.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ValueError("task model returned no valid completion")
        message = choices[0].get("message") or {}
        if not isinstance(message, dict):
            raise ValueError("task model returned an invalid message")

        tool_calls = message.get("tool_calls") or []
        if isinstance(tool_calls, list) and tool_calls:
            call = tool_calls[0]
            if not isinstance(call, dict):
                raise ValueError("task model returned an invalid tool call")
            function = call.get("function") or {}
            tool_id = call.get("id")
            if not isinstance(tool_id, str) or not tool_id:
                raise ValueError("task model returned a tool call without an identifier")
            tool_name = function.get("name") if isinstance(function, dict) else None
            tool_result: dict[str, Any] = {"error": "That tool is not available."}
            if tool_name == "calculator_calculate" and isinstance(tool_id, str):
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                    if not isinstance(arguments, dict):
                        raise ValueError("calculator arguments must be an object")
                    tool_result = await build_builtin_registry().execute(
                        "calculator",
                        "calculate",
                        arguments,
                        calculator_context(owner_id),
                    )
                except Exception:
                    tool_result = {"error": "The calculation could not be completed."}
            messages.append({
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": [call],
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tool_id,
                "content": json.dumps(tool_result, ensure_ascii=False),
            })
            response = self._plain_value(await self._ai.run(
                model_id,
                {
                    "messages": messages,
                    "tool_choice": "none",
                    "max_tokens": MAX_OUTPUT_TOKENS,
                    "temperature": 0.3,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            ))
            if not isinstance(response, dict):
                raise ValueError("task model returned an unreadable tool response")
            choices = response.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                raise ValueError("task model returned no final answer")
            message = choices[0].get("message") or {}
            if not isinstance(message, dict):
                raise ValueError("task model returned an invalid final message")

        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("task model returned an empty artifact")
        return content.strip()[:16000]

    @staticmethod
    def _plain_value(value: Any) -> Any:
        try:
            from pyodide.ffi import to_py
            return to_py(value)
        except (ImportError, TypeError, ValueError):
            return value

    async def _watch_lease(self, claim: TaskLeaseClaim) -> bool:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
            renewed = await self._repository.heartbeat(
                claim.task.task_id,
                claim.worker_id,
                claim.token,
                lease_ttl=LEASE_TTL,
            )
            if renewed is None:
                return False
