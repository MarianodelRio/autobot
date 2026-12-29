"""`Pack.templates_for`: which declared templates a tenant's config actually needs."""

from pydantic import BaseModel

from core.pack import Pack
from core.proactive import TemplateSpec

TEMPLATE_A = TemplateSpec("a", "es_ES", "Hola {1}", [])
TEMPLATE_B = TemplateSpec("b", "es_ES", "Adiós {1}", [])


class Config(BaseModel):
    wants_b: bool = False


def _pack(required_templates: object | None) -> Pack:
    return Pack(
        name="toy",
        config_schema=Config,
        state_version=1,
        handle_message=lambda ctx, msg: None,  # type: ignore[arg-type,return-value]
        templates=[TEMPLATE_A, TEMPLATE_B],
        required_templates=required_templates,  # type: ignore[arg-type]
    )


def test_pack_without_the_hook_needs_every_declared_template() -> None:
    pack = _pack(None)
    assert pack.templates_for(Config()) == [TEMPLATE_A, TEMPLATE_B]


def test_unknown_config_needs_every_declared_template() -> None:
    """A degraded tenant has no validated config; `templates_for(None)` must not
    under-report what a pack might need."""

    def required(config: Config) -> list[TemplateSpec]:
        raise AssertionError("must not be called with no config")

    pack = _pack(required)
    assert pack.templates_for(None) == [TEMPLATE_A, TEMPLATE_B]


def test_pack_with_the_hook_asks_only_what_the_config_needs() -> None:
    def required(config: BaseModel) -> list[TemplateSpec]:
        assert isinstance(config, Config)
        return [TEMPLATE_B] if config.wants_b else []

    pack = _pack(required)
    assert pack.templates_for(Config(wants_b=False)) == []
    assert pack.templates_for(Config(wants_b=True)) == [TEMPLATE_B]
