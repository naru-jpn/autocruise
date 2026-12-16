"""Resolve named routes and share clients for one device session."""

import os

from autocruise.ai.config import Provider
from autocruise.ai.privacy import is_remote
from autocruise.ai.usage import Meter
from autocruise.core.models import Category
from autocruise.execution.failures import StopExecution


def credentials(provider):
    name = provider.key_name
    if name and not os.environ.get(name):
        raise ValueError(f"Set {name} to use {provider.type}.")
    return os.environ[name] if name else None


def route(project, connection, role, mode):
    """Resolve a CLI mode against the providers assigned to this role."""
    config = project.ai
    if mode == "none":
        return []
    if not config.enabled:
        raise ValueError("AI is disabled in this profile.")
    named = [(name, config.providers[name]) for name in config.names(role)]
    result = []
    if mode in ("s1", "hybrid"):
        candidate = next((pair for pair in named if pair[1].type == "weigh"), None)
        if candidate:
            name, p = candidate
            if connection.weigh_url or connection.weigh_model:
                if connection.weigh_url and connection.weigh_url != p.url and p.api_key_env:
                    raise ValueError("Cannot redirect a named provider credential to another endpoint.")
                p = Provider(
                    type="weigh",
                    model=connection.weigh_model or p.model,
                    base_url=connection.weigh_url or p.url,
                    api_key_env=p.api_key_env,
                )
            result.append((name, p))
        else:
            result.append(
                (
                    "_weigh",
                    Provider(
                        type="weigh",
                        model=connection.weigh_model or project.weigh_model,
                        base_url=connection.weigh_url or project.weigh_url,
                    ),
                )
            )
    if mode in ("s2", "hybrid"):
        candidate = next((pair for pair in named if pair[1].type != "weigh"), None)
        if candidate and not (connection.s2_provider or connection.s2_model or connection.s2_base_url):
            result.append(candidate)
        else:
            kind = connection.s2_provider or (candidate[1].type if candidate else "openai")
            if candidate and kind == candidate[1].type and not connection.s2_base_url:
                result.append(
                    (
                        "_override_" + role,
                        Provider.model_validate(
                            {**candidate[1].model_dump(), "model": connection.s2_model or candidate[1].model}
                        ),
                    )
                )
            else:
                if not connection.s2_model:
                    raise ValueError(f"Specify --model or configure ai.{role}.")
                result.append(
                    (
                        "_action_" + role,
                        Provider(type=kind, model=connection.s2_model, base_url=connection.s2_base_url),
                    )
                )
    for _, provider in result:
        config.privacy.authorize(provider.url, vision=role == "verification")
    return result


class Registry:
    def __init__(self, config, stack, weigh_factory, chat_factory):
        self.config = config
        self.stack = stack
        self.weigh_factory = weigh_factory
        self.chat_factory = chat_factory
        self.clients = {}
        self.meter = Meter(config)

    def bind(self, role, name, provider):
        if not self.config.enabled:
            raise ValueError("AI is disabled in this profile.")
        self.config.privacy.authorize(provider.url, vision=role == "verification")
        if name not in self.clients:
            key = credentials(provider)
            if provider.type == "weigh":
                client = self.weigh_factory(model=provider.model, base_url=provider.url, api_key=key)
            else:
                client = self.chat_factory(
                    provider.type, model=provider.model, base_url=provider.url, api_key=key
                )
            self.stack.callback(client.close)
            self.clients[name] = client
        return BoundProvider(self.meter, self.clients[name], role, name, provider)


class BoundProvider:
    """Enforce the same privacy and usage checks across every capability."""

    def __init__(self, meter, client, role, name, provider):
        self.meter = meter
        self.client = client
        self.role = role
        self.name = name
        self.provider = provider

    def _call(self, method, *args, timeout=None, **kwargs):
        return self.meter.invoke(
            self.name, self.provider, self.role, self.client, method, args, kwargs, timeout
        )

    def _obs(self, obs):
        return self.meter.config.privacy.observation(
            obs, remote=is_remote(self.provider.url), inputs=self.meter.inputs
        )

    def _redact(self, text):
        if self.meter.config.privacy.redact_inputs:
            for value in sorted(self.meter.inputs, key=len, reverse=True):
                text = text.replace(value, "[redacted]")
        return text

    def _history(self, history):
        if not self.meter.config.privacy.redact_inputs:
            return history
        return ["type([redacted])" if item.startswith(("type[", "type(")) else item for item in history or []]

    def predict(self, goal, obs, history=None, **kwargs):
        return self._call("predict", self._redact(goal), self._obs(obs), self._history(history), **kwargs)

    def decide(self, goal, obs, history, **kwargs):
        action = self._call("decide", self._redact(goal), self._obs(obs), self._history(history), **kwargs)
        if action.kind == "type" and action.text:
            self.meter.inputs.add(action.text)
        return action

    def verify_visual(self, prompt, obs):
        clean = self._obs(obs)
        if not clean.screenshot_bytes:
            raise StopExecution(Category.VERIFICATION, "missing_screenshot")
        return self._call("verify_visual", self._redact(prompt), clean)

    def triage_failure(self, goal, stop_reason):
        return self._call("triage_failure", self._redact(goal), stop_reason)
