"""Guardrail providers (spec §16.4). Only ``local`` exists until the AWS phase."""

from app.core.settings import Settings
from app.guardrails import GuardrailProvider
from app.guardrails.providers.local import LocalGuardrailProvider, Thresholds
from app.tools.ml_client import MlServiceClient


class GuardrailConfigError(ValueError):
    pass


def get_guardrail_provider(settings: Settings, ml: MlServiceClient) -> GuardrailProvider:
    if settings.GUARDRAILS_PROVIDER != "local":
        raise GuardrailConfigError(
            f"GUARDRAILS_PROVIDER={settings.GUARDRAILS_PROVIDER} is not available in this build "
            "(Bedrock Guardrails arrive with the AWS phase); use local"
        )
    thresholds = Thresholds(
        block=settings.INJECTION_BLOCK_THRESHOLD,
        flag=settings.INJECTION_FLAG_THRESHOLD,
        quarantine=settings.RETRIEVED_QUARANTINE_THRESHOLD,
        retrieved_flag=settings.RETRIEVED_FLAG_THRESHOLD,
    )
    if thresholds.flag > thresholds.block or thresholds.retrieved_flag > thresholds.quarantine:
        raise GuardrailConfigError("a flag threshold is above its block/quarantine threshold")
    return LocalGuardrailProvider(ml, thresholds, settings.PII_ACTION)


__all__ = ["GuardrailConfigError", "LocalGuardrailProvider", "Thresholds", "get_guardrail_provider"]
