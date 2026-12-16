"""One inference budget per logical run, including retries and failure analysis."""

from time import perf_counter

from autocruise.ai.privacy import is_remote
from autocruise.core.models import AIUsage, Category, ProviderUsage
from autocruise.execution.failures import StopExecution, provider_error
from autocruise.scenarios.spec import seconds


class Meter:
    def __init__(self, config):
        self.config = config
        self.reset()

    def reset(self):
        self.usage = AIUsage()
        self.inputs = set()
        self.weigh_calls = 0
        self.recovery_calls = 0

    def invoke(self, name, provider, role, client, method, args, kwargs, timeout):
        limits = self.config.limits
        remote = is_remote(provider.url)
        if self.usage.calls >= limits.max_calls or (
            remote and self.usage.remote_calls >= limits.max_remote_calls
        ):
            raise StopExecution(Category.POLICY, "ai_call_limit", "AI request limit reached.")
        duration = seconds(limits.request_timeout)
        if timeout is not None:
            duration = min(duration, timeout)
        if duration <= 0:
            raise StopExecution(Category.PROVIDER, "ai_timeout")
        self.weigh_calls += int(provider.type == "weigh")
        self.recovery_calls += int(role == "recovery")
        self.usage.calls += 1
        self.usage.remote_calls += int(remote)
        entry = self.usage.providers.setdefault(name, ProviderUsage(model=provider.model))
        entry.calls += 1
        entry.roles[role] = entry.roles.get(role, 0) + 1
        client.last_usage = {}
        start = perf_counter()
        try:
            result = getattr(client, method)(*args, timeout=duration, **kwargs)
            if perf_counter() - start > duration:
                raise StopExecution(Category.PROVIDER, "ai_timeout")
            return result
        except StopExecution:
            raise
        except Exception as exc:
            raise provider_error(exc) from exc
        finally:
            entry.duration_ms += (perf_counter() - start) * 1000
            usage = client.last_usage
            for field, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                n = usage.get(field, usage.get(alias)) if isinstance(usage, dict) else None
                previous = getattr(entry, field)
                # Partial totals would underreport consumption.
                if type(n) is int and n >= 0 and (previous is not None or entry.calls == 1):
                    setattr(entry, field, (previous or 0) + n)
                else:
                    setattr(entry, field, None)
