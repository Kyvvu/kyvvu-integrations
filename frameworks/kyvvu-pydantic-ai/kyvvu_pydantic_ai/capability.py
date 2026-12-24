"""Pydantic AI capability enforcing decisions around native host execution."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import asdict
from importlib.resources import files
import logging
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from kyvvu_templates.limits import require_policy_payload

from kyvvu_engine import (
    Behavior, EvalContext, KyvvuBlockedError, KyvvuRunner, KyvvuSettings, harness_decision,
)
from pydantic_ai import RunContext, ToolDefinition
from pydantic_ai.capabilities import (
    AbstractCapability, CapabilityOrdering, CombinedCapability, ValidatedToolArgs,
    WrapModelRequestHandler, WrapRunHandler, WrapToolExecuteHandler,
)
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.run import AgentRunResult

from .config import Config
from .dispatch import DispatchBoundary
from .mapper import Mapper

logger = logging.getLogger(__name__)


def _local_manifest() -> str:
    """The manifest in KV_POLICY_FILE, or else the packaged example."""
    configured = KyvvuSettings().policy_file.strip()
    if configured:
        return configured
    logger.warning(
        'No manifest is set, so the example of kyvvu_pydantic_ai is used. '
        'Set policy_file= or KV_POLICY_FILE to use your own.'
    )
    return str(files('kyvvu_pydantic_ai') / 'manifests' / 'example.yaml')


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
        if runner is None and not policy_file and not self.config.api_key:
            policy_file = _local_manifest()
        self.runner = runner or KyvvuRunner(
            policy_file=policy_file or '', api_key=self.config.api_key, api_url=self.config.api_url,
            agent_key=self.config.agent_key,
        )
        self.task_id = ''
        self.agent_id = self.config.agent_key
        self._denial: BaseException | None = None
        self._tool_context: ContextVar[dict[str, Any]] = ContextVar('kyvvu_tool_context')

    def close(self) -> None:
        if self._owns_runner:
            self.runner.stop()

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position='outermost')

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        bound = KyvvuCapability(config=self.config, runner=self.runner)
        bound.mapper = self.mapper
        bound.task_id = str(uuid4())
        return CombinedCapability([bound, DispatchBoundary(bound)])

    def _capture(self, context: dict[str, Any], action_id: str | None = None) -> Behavior:
        action = self.mapper.capture(
            context, agent_id=self.agent_id, task_id=self.task_id,
            action_id=action_id or str(uuid4()),
        )
        if action.kind.value.startswith("step."):
            action = action.model_copy(update={"properties": {
                "call_id": action.action_id, **action.properties,
            }})
        return action

    def _fail_closed(self, reason: str) -> NoReturn:
        self._denial = RuntimeError(f'Kyvvu dispatch blocked: {reason}')
        raise self._denial

    def _capture_intent(self, context: dict[str, Any]) -> Behavior:
        try:
            action = self._capture(context)
            # An explicitly mapped unknown kind is a supported template choice;
            # the template's unmatched/budget fallback is not authorization.
            mapped = action.kind.value != 'step.unknown' or (
                self.mapper.template.match(context) or {}
            ).get('kind') == 'step.unknown'
        except Exception as error:
            self._fail_closed(f'capture failed ({type(error).__name__})')
        if not mapped:
            self._fail_closed('template did not map the action')
        return action

    def _evaluate(self, context: dict[str, Any], *, can_defer: bool = False) -> Behavior:
        self._raise_denial()
        action = self._capture_intent(context)
        self._submit(action, can_defer=can_defer)
        return action

    def _submit(self, action: Behavior, *, can_defer: bool = False) -> None:
        try:
            require_policy_payload(action.input, action.properties)
            self.runner.evaluate(action, EvalContext(agent_id=action.agent_id, task_id=action.task_id))
        except KyvvuBlockedError as error:
            if can_defer and harness_decision(
                error.result.action, error.result.policies, can_show_warning=True,
            ) == 'ask':
                raise ApprovalRequired() from error
            self._denial = error
            raise
        except BaseException as error:
            self._denial = error
            raise

    def _settle(self, action: Behavior, context: dict[str, Any], **completion: Any) -> None:
        try:
            captured = self._capture({**context, **completion}, action.action_id)
            output = captured.output
            properties = {**action.properties, **captured.properties}
        except Exception:
            output = None
            properties = dict(action.properties)
        if output is None:
            # Completion mapping must never erase the authorized kind/identity
            # or send an output-less step to record after the body has run.
            output = {'capture_failed': True}
            properties['output_truncated'] = True
        completed = action.model_copy(update={'output': output, 'properties': properties})
        self.runner.record(completed)

    async def wrap_run(self, ctx: RunContext[Any], *, handler: WrapRunHandler) -> AgentRunResult[Any]:
        status = self.runner.ensure_policies()
        self.agent_id = status.agent_id or self.config.agent_key
        started = False
        try:
            start = self._capture_intent({'event': 'wrap_run', 'prompt': ctx.prompt})
            try:
                self._submit(start)
            except BaseException:
                # The engine does not record rejected task boundaries. Record
                # the attempt, not permission to run, before its terminal error.
                self.runner.record(start.model_copy(update={
                    # Reserved caller keys can be the evaluation failure.
                    'meta': {k: v for k, v in (start.meta or {}).items() if not k.startswith('kyvvu.')},
                    'properties': {**start.properties, 'start_rejected': True},
                }))
                started = True
                raise
            self.runner.record(start)
            started = True
            result = await handler()
            self._raise_denial()
            self.runner.record(self._capture({'event': 'run_finished', 'result': result.output}))
            return result
        except BaseException as error:
            error = self._denial or error
            if started:
                self.runner.record(self._capture({
                    'event': 'run_failed', 'error': str(error), 'error_type': type(error).__name__,
                }))
            self._raise_denial()
            raise
        finally:
            if started:
                self.runner.end_task(self.task_id, self.agent_id)

    def _raise_denial(self) -> None:
        if self._denial is not None:
            raise self._denial

    async def wrap_model_request(
        self, ctx: RunContext[Any], *, request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        result = await handler(request_context)
        self._raise_denial()
        return result

    async def wrap_tool_execute(
        self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: ToolDefinition,
        args: ValidatedToolArgs, handler: WrapToolExecuteHandler,
    ) -> Any:
        context = {
            'event': 'wrap_tool_execute', 'call': asdict(call),
            'tool_def': asdict(tool_def), 'args': args,
        }
        token = self._tool_context.set(context)
        try:
            result = await handler(args)
            self._raise_denial()
            return result
        finally:
            self._tool_context.reset(token)

    def _authorize_tool(self, ctx: RunContext[Any], context: dict[str, Any]) -> Behavior:
        if ctx.tool_call_approved is True:
            approval = {'event': 'tool_approval', 'call': context['call'], 'approved': True}
            gate = self._evaluate(approval)
            self._settle(gate, approval, completed=True)
        # No await or other action between this call's gate and its evaluation.
        return self._evaluate(context, can_defer=True)
