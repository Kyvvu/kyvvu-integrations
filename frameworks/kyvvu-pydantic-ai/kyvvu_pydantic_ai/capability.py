"""Pydantic AI capability enforcing decisions around native host execution."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from kyvvu_engine import (
    Behavior, EvalContext, KyvvuBlockedError, KyvvuRunner, agent_decision,
)
from pydantic_ai import RunContext, ToolDefinition
from pydantic_ai.capabilities import (
    AbstractCapability, CapabilityOrdering, ValidatedToolArgs,
    WrapModelRequestHandler, WrapRunHandler, WrapToolExecuteHandler,
)
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.run import AgentRunResult

from .config import Config
from .mapper import Mapper


class KyvvuCapability(AbstractCapability[Any]):
    """Add once to ``Agent(capabilities=[...])``; no global patches or host settings.

    The application owns this capability and must call close() after its runs.
    A supplied runner remains owned by the application.
    """

    def __init__(
        self, *, policy_file: str | None = None, config: Config | None = None,
        template_path: str | Path | None = None, runner: KyvvuRunner | None = None,
    ) -> None:
        self.config = config or Config()
        self.mapper = Mapper(template_path)
        self._owns_runner = runner is None
        self.runner = runner or KyvvuRunner(
            policy_file=policy_file, api_key=self.config.api_key, api_url=self.config.api_url,
            agent_key=self.config.agent_key,
        )
        self.task_id = ''

    def close(self) -> None:
        if self._owns_runner:
            self.runner.stop()

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position='outermost')

    async def for_run(self, ctx: RunContext[Any]) -> KyvvuCapability:
        bound = KyvvuCapability(config=self.config, runner=self.runner)
        bound.mapper = self.mapper
        bound.task_id = str(uuid4())
        return bound

    def _capture(self, context: dict[str, Any], action_id: str | None = None) -> Behavior:
        return self.mapper.capture(
            context, agent_id=self.config.agent_key, task_id=self.task_id,
            action_id=action_id or str(uuid4()),
        )

    def _evaluate(self, context: dict[str, Any]) -> Behavior:
        action = self._capture(context)
        self.runner.evaluate(action, EvalContext(agent_id=action.agent_id, task_id=action.task_id))
        return action

    def _settle(self, action: Behavior, context: dict[str, Any], **completion: Any) -> None:
        completed = self._capture({**context, **completion}, action.action_id)
        self.runner.record(completed)

    async def wrap_run(self, ctx: RunContext[Any], *, handler: WrapRunHandler) -> AgentRunResult[Any]:
        start = {'event': 'wrap_run', 'prompt': ctx.prompt}
        try:
            self.runner.record(self._evaluate(start))
            try:
                result = await handler()
            except BaseException as error:
                self.runner.record(self._capture({
                    'event': 'run_failed', 'error': str(error), 'error_type': type(error).__name__,
                }))
                raise
            self.runner.record(self._capture({'event': 'run_finished', 'result': result.output}))
            return result
        finally:
            self.runner.end_task(self.task_id, self.config.agent_key)

    async def wrap_model_request(
        self, ctx: RunContext[Any], *, request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        context = {
            'event': 'wrap_model_request', 'model_name': request_context.model.model_name,
            'model_settings': request_context.model_settings, 'streaming': request_context.streaming,
        }
        action = self._evaluate(context)
        try:
            result = await handler(request_context)
        except BaseException as error:
            self._settle(action, context, error=str(error))
            raise
        self._settle(action, context, result=asdict(result))
        return result

    async def wrap_tool_execute(
        self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: ToolDefinition,
        args: ValidatedToolArgs, handler: WrapToolExecuteHandler,
    ) -> Any:
        context = {
            'event': 'wrap_tool_execute', 'call': asdict(call),
            'tool_def': asdict(tool_def), 'args': args,
        }
        if ctx.tool_call_approved is True:
            approval = {'event': 'tool_approval', 'call': asdict(call), 'approved': True}
            gate = self._evaluate(approval)
            self._settle(gate, approval, completed=True)
        try:
            action = self._evaluate(context)
        except KyvvuBlockedError as error:
            if agent_decision(error.result.action, error.result.policies, can_show_warning=True) == 'ask':
                raise ApprovalRequired() from error
            raise
        try:
            result = await handler(args)
        except BaseException as error:
            self._settle(action, context, error=str(error))
            raise
        self._settle(action, context, result=result)
        return result
