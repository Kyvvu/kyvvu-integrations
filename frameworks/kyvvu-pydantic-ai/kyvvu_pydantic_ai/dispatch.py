"""Authorize final host dispatch, after capability mutation hooks."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from kyvvu_engine import to_ijson_capture
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

if TYPE_CHECKING:
    from .capability import KyvvuCapability


@dataclass
class DispatchBoundary(AbstractCapability[Any]):
    owner: KyvvuCapability

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position='innermost')

    def get_wrapper_toolset(self, toolset: AbstractToolset[Any]) -> AbstractToolset[Any]:
        return GovernedToolset(toolset, self.owner)

    def get_wrapper_model(self, model: Model) -> Model:
        return GovernedModel(model, self.owner)


@dataclass
class GovernedToolset(WrapperToolset[Any]):
    owner: KyvvuCapability

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any],
    ) -> Any:
        final_args = deepcopy(tool_args)
        # Validated arguments can be any Python object, and the template reads JSON values.
        context = deepcopy({**self.owner._tool_context.get(), 'args': to_ijson_capture(final_args)})
        call = context['call']
        if (name != call['tool_name'] or tool.tool_def.name != name
                or context['tool_def']['name'] != name or ctx.tool_call_id != call['tool_call_id']):
            self.owner._fail_closed('tool identity changed before dispatch')
        action = self.owner._authorize_tool(ctx, context)
        try:
            result = await self.wrapped.call_tool(name, final_args, ctx, tool)
        except BaseException as error:
            self.owner._settle(action, context, error=str(error))
            raise
        self.owner._settle(action, context, result=result)
        return result


class GovernedModel(WrapperModel):
    def __init__(self, wrapped: Model, owner: KyvvuCapability) -> None:
        super().__init__(wrapped)
        self.owner = owner

    def _context(
        self, messages: list[ModelMessage], settings: ModelSettings | None,
        parameters: ModelRequestParameters, *, streaming: bool,
    ) -> dict[str, Any]:
        model = self.wrapped
        while isinstance(model, WrapperModel):
            model = model.wrapped
        if isinstance(model, FallbackModel):
            self.owner._fail_closed('FallbackModel per-attempt dispatch is not visible')
        return deepcopy({
            'event': 'wrap_model_request', 'model_name': self.wrapped.model_name,
            'model_settings': settings, 'streaming': streaming,
            'messages': [asdict(message) for message in messages],
            'model_request_parameters': asdict(parameters),
        })

    async def request(
        self, messages: list[ModelMessage], model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        context = self._context(messages, model_settings, model_request_parameters, streaming=False)
        action = self.owner._evaluate(context)
        try:
            result = await self.wrapped.request(messages, model_settings, model_request_parameters)
        except BaseException as error:
            self.owner._settle(action, context, error=str(error))
            raise
        self.owner._settle(action, context, result=asdict(result))
        return result

    @asynccontextmanager
    async def request_stream(
        self, messages: list[ModelMessage], model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters, run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        context = self._context(messages, model_settings, model_request_parameters, streaming=True)
        action = self.owner._evaluate(context)
        try:
            async with self.wrapped.request_stream(
                messages, model_settings, model_request_parameters, run_context,
            ) as response:
                yield response
                result = response.get()
        except BaseException as error:
            self.owner._settle(action, context, error=str(error))
            raise
        self.owner._settle(action, context, result=asdict(result))
