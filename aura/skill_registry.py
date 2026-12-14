"""Manifest-based skill discovery, strict plan validation, and safe execution."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import logging
import math
import re
import threading
import time
import string
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

from aura import events as events_mod

log = logging.getLogger("aura.skills")


_SKILL_ID = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_SECRET_KEY = re.compile(
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|"
    r"authorization|credential|script)", re.IGNORECASE
)
_SECRET_VALUE = re.compile(
    r"(?i)\b(?:tvly-[A-Za-z0-9_-]*|gsk_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{12,}|"
    r"gh[pousr]_[A-Za-z0-9_]{12,})\b"
)
_YES = {"si", "sí", "confirmo", "confirmar", "yes"}
_NO = {"no", "cancelar", "cancela"}
_AUTOMATION_CATEGORIES = frozenset({
    "browser", "coding", "communications", "desktop", "files",
    "knowledge", "research", "windows",
})
_AUTOMATION_EFFECTS = frozenset({
    "external_write", "local_write", "read", "system_change",
})


class SkillValidationError(ValueError):
    """Raised when a manifest, plan, or skill argument violates its contract."""


@dataclass(frozen=True)
class AutomationMetadata:
    """Explicit automation semantics; absent metadata means not cataloged."""

    category: str
    effect: str
    idempotent: bool
    preview_required: bool
    undo_supported: bool
    unattended_allowed: bool

    def public_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "effect": self.effect,
            "idempotent": self.idempotent,
            "preview_required": self.preview_required,
            "undo_supported": self.undo_supported,
            "unattended_allowed": self.unattended_allowed,
        }


@dataclass(frozen=True)
class SkillManifest:
    skill_id: str
    name: str
    description: str
    aliases: dict[str, tuple[str, ...]]
    parameters: dict[str, Any]
    risk_level: int
    required_permissions: tuple[str, ...]
    confirmation_required: bool
    confirmation_locked: bool
    timeout_seconds: float
    network_domains: tuple[str, ...]
    manifest_path: Path
    module_path: Path
    confirmation_phrase_template: str | None = None
    automation: AutomationMetadata | None = None

    def public_dict(self) -> dict[str, Any]:
        """Return the model-safe manifest data, excluding local paths."""
        result = {
            "skill": self.skill_id,
            "name": self.name,
            "description": self.description,
            "aliases": {key: list(value) for key, value in self.aliases.items()},
            "parameters": deepcopy(self.parameters),
            "risk_level": self.risk_level,
            "required_permissions": list(self.required_permissions),
            "confirmation_required": self.confirmation_required,
            "confirmation_locked": self.confirmation_locked,
            "confirmation_phrase_template": self.confirmation_phrase_template,
            "timeout_seconds": self.timeout_seconds,
            "network_domains": list(self.network_domains),
        }
        if self.automation is not None:
            result["automation"] = self.automation.public_dict()
        return result


@dataclass
class SkillResult:
    success: bool
    evidence: list[str]
    summary: str
    error: str | None = None
    verified: bool = False
    undo_token: Any = None
    # La tarea se hizo (por ejemplo, el borrador se escribió) pero necesita
    # que el usuario decida algo antes de darla por cerrada: no es un fallo.
    requires_approval: bool = False


@dataclass
class SkillContext:
    permissions: frozenset[str] = frozenset()
    network_domains: frozenset[str] = frozenset()
    cancel_event: threading.Event = field(default_factory=threading.Event)
    untrusted_content: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    # Progress narration hook (aura.events): skills call ``progress()`` at
    # meaningful milestones and get live narration for free.
    progress_callback: Callable[..., None] | None = None

    def may_contact(self, domain: str) -> bool:
        domain = domain.lower().rstrip(".")
        return any(domain == allowed or domain.endswith("." + allowed)
                   for allowed in self.network_domains)

    def progress(self, kind: str = events_mod.MILESTONE, detail: str = "",
                 *, verified: bool = False, untrusted: bool = False,
                 facts: dict[str, Any] | None = None) -> None:
        """Report a factual milestone to the narrator (never blocks).

        ``verified=True`` is reserved for steps whose result was actually
        checked; the narrator only claims success after such an event.
        """
        callback = self.progress_callback
        if callback is None:
            return
        try:
            callback(kind, detail, {
                "verified": bool(verified),
                "untrusted": bool(untrusted),
                "facts": dict(facts or {}),
            })
        except Exception:                  # narration never breaks the skill
            log.warning("skill progress callback failed", exc_info=True)


@dataclass(frozen=True)
class PlanStep:
    skill_id: str
    arguments: dict[str, Any]


@dataclass
class SkillExecution:
    status: str
    skill_id: str
    summary: str
    result: SkillResult | None = None
    pending_id: str | None = None
    confirmation_phrase: str | None = None
    arguments: dict[str, Any] | None = None
    risk_level: int = 0
    call_hash: str | None = None


@dataclass
class _PendingAction:
    pending_id: str
    skill_id: str
    arguments: dict[str, Any]
    expires_at: float
    tier: int
    phrase: str
    waiting_for_phrase: bool = False
    untrusted_content: bool = False
    plan_deadline: float | None = None
    request_text: str = ""
    call_hash: str = ""


def _require_exact_keys(value: dict, required: set[str], optional: set[str],
                        where: str) -> None:
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing or extra:
        raise SkillValidationError(
            f"{where}: missing keys {sorted(missing)}, unknown keys {sorted(extra)}"
        )


def _load_automation_metadata(
    raw: Any,
    *,
    skill_id: str,
    risk_level: int,
    confirmation_required: bool,
    confirmation_locked: bool,
) -> AutomationMetadata | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SkillValidationError(
            f"{skill_id}: automation metadata must be an object")
    required = {
        "category", "effect", "idempotent", "preview_required",
        "undo_supported", "unattended_allowed",
    }
    _require_exact_keys(raw, required, set(), f"{skill_id}.automation")
    category, effect = raw["category"], raw["effect"]
    if not isinstance(category, str) or category not in _AUTOMATION_CATEGORIES:
        raise SkillValidationError(
            f"{skill_id}.automation.category is not supported")
    if not isinstance(effect, str) or effect not in _AUTOMATION_EFFECTS:
        raise SkillValidationError(
            f"{skill_id}.automation.effect is not supported")
    for key in ("idempotent", "preview_required", "undo_supported",
                "unattended_allowed"):
        if type(raw[key]) is not bool:
            raise SkillValidationError(
                f"{skill_id}.automation.{key} must be boolean")
    if effect != "read" and not raw["preview_required"]:
        raise SkillValidationError(
            f"{skill_id}.automation writes require a preview")
    if (effect != "read"
            and risk_level < 2
            and not confirmation_locked):
        raise SkillValidationError(
            f"{skill_id}.automation writes require risk 2+ or locked confirmation")
    if raw["unattended_allowed"] and (
            effect != "read"
            or not raw["idempotent"]
            or risk_level != 0
            or confirmation_required
            or confirmation_locked):
        raise SkillValidationError(
            f"{skill_id}.automation unattended work must be read-only, "
            "idempotent, and risk 0")
    return AutomationMetadata(
        category=category,
        effect=effect,
        idempotent=raw["idempotent"],
        preview_required=raw["preview_required"],
        undo_supported=raw["undo_supported"],
        unattended_allowed=raw["unattended_allowed"],
    )


def _validate_schema_definition(schema: Any, location: str = "parameters") -> None:
    allowed_types = {"object", "string", "integer", "number", "boolean", "array"}
    if not isinstance(schema, dict) or schema.get("type") not in allowed_types:
        raise SkillValidationError(f"{location}: unsupported or missing schema type")
    if "description" in schema and not isinstance(schema["description"], str):
        raise SkillValidationError(f"{location}: description must be a string")
    kind = schema["type"]
    common = {"type", "description"}
    if kind == "object":
        _require_exact_keys(
            schema, {"type", "properties", "required", "additionalProperties"},
            {"description", "default"}, location
        )
        props, required = schema["properties"], schema["required"]
        if not isinstance(props, dict) or not isinstance(required, list):
            raise SkillValidationError(f"{location}: invalid object definition")
        if schema["additionalProperties"] is not False:
            raise SkillValidationError(f"{location}: additionalProperties must be false")
        if any(not isinstance(key, str) or not key for key in props):
            raise SkillValidationError(f"{location}: invalid property name")
        if any(not isinstance(key, str) for key in required):
            raise SkillValidationError(f"{location}: required must contain property names")
        if any(key not in props for key in required) or len(required) != len(set(required)):
            raise SkillValidationError(f"{location}: required must name unique properties")
        for key, child in props.items():
            _validate_schema_definition(child, f"{location}.{key}")
        return
    if kind == "array":
        _require_exact_keys(
            schema, {"type", "items"}, {"description", "minItems", "maxItems", "default"},
            location
        )
        _validate_schema_definition(schema["items"], location + "[]")
        for bound in ("minItems", "maxItems"):
            if bound in schema and (type(schema[bound]) is not int or schema[bound] < 0):
                raise SkillValidationError(f"{location}: {bound} must be a non-negative integer")
        if schema.get("minItems", 0) > schema.get("maxItems", float("inf")):
            raise SkillValidationError(f"{location}: minItems exceeds maxItems")
        return
    allowed = common | {"enum", "default"}
    if kind in {"integer", "number"}:
        allowed |= {"minimum", "maximum"}
    if kind == "string":
        allowed |= {"minLength", "maxLength", "pattern"}
    if "default" in schema:
        default = schema["default"]
        try:
            _validate_value(default, {k: v for k, v in schema.items() if k != "default"}, location + ".default")
        except SkillValidationError as exc:
            raise SkillValidationError(f"{location}: invalid default value") from exc
    extra = schema.keys() - allowed
    if extra:
        raise SkillValidationError(f"{location}: unsupported constraints {sorted(extra)}")
    if "enum" in schema and (not isinstance(schema["enum"], list)
                             or not schema["enum"]):
        raise SkillValidationError(f"{location}: enum must be a non-empty list")
    if "enum" in schema:
        expected_type = {
            "string": lambda item: isinstance(item, str),
            "integer": lambda item: type(item) is int,
            "number": lambda item: isinstance(item, (int, float))
            and not isinstance(item, bool),
            "boolean": lambda item: isinstance(item, bool),
        }[kind]
        if any(not expected_type(item) for item in schema["enum"]):
            raise SkillValidationError(f"{location}: enum values must match the schema type")
    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except (TypeError, re.error) as exc:
            raise SkillValidationError(f"{location}: invalid pattern") from exc
    if kind == "string":
        for bound in ("minLength", "maxLength"):
            if bound in schema and (type(schema[bound]) is not int or schema[bound] < 0):
                raise SkillValidationError(f"{location}: {bound} must be a non-negative integer")
        if schema.get("minLength", 0) > schema.get("maxLength", float("inf")):
            raise SkillValidationError(f"{location}: minLength exceeds maxLength")
    if kind in {"integer", "number"}:
        for bound in ("minimum", "maximum"):
            if bound in schema and (
                isinstance(schema[bound], bool)
                or not isinstance(schema[bound], (int, float))
                or not math.isfinite(schema[bound])
            ):
                raise SkillValidationError(f"{location}: {bound} must be numeric")
        if schema.get("minimum", float("-inf")) > schema.get("maximum", float("inf")):
            raise SkillValidationError(f"{location}: minimum exceeds maximum")


def _validate_value(value: Any, schema: dict[str, Any], location: str) -> None:
    kind = schema["type"]
    valid = {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
    }[kind]
    if not valid:
        raise SkillValidationError(f"{location} must be {kind}")

    if kind == "object":
        properties = schema["properties"]
        if any(not isinstance(key, str) for key in value):
            raise SkillValidationError(f"{location}: object keys must be strings")
        missing = set(schema["required"]) - value.keys()
        unknown = value.keys() - properties.keys()
        if missing or unknown:
            raise SkillValidationError(
                f"{location}: missing keys {sorted(missing)}, "
                f"unknown keys {sorted(unknown)}"
            )
        for key, item in value.items():
            _validate_value(item, properties[key], f"{location}.{key}")
    elif kind == "array":
        if len(value) < schema.get("minItems", 0) \
                or len(value) > schema.get("maxItems", float("inf")):
            raise SkillValidationError(f"{location} has invalid length")
        for index, item in enumerate(value):
            _validate_value(item, schema["items"], f"{location}[{index}]")
    else:
        if "enum" in schema and value not in schema["enum"]:
            raise SkillValidationError(f"{location} is not an allowed value")
        if kind == "string":
            if len(value) < schema.get("minLength", 0) \
                    or len(value) > schema.get("maxLength", float("inf")):
                raise SkillValidationError(f"{location} has invalid length")
            if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
                raise SkillValidationError(f"{location} has invalid format")
        if kind in {"integer", "number"}:
            if isinstance(value, float) and not math.isfinite(value):
                raise SkillValidationError(f"{location} must be finite")
            if value < schema.get("minimum", float("-inf")) \
                    or value > schema.get("maximum", float("inf")):
                raise SkillValidationError(f"{location} is out of range")


class SkillRegistry:
    """Caches manifests at discovery time and imports each implementation lazily."""

    def __init__(self, folders: list[Path] | tuple[Path, ...] | None = None):
        self._folders = tuple(Path(folder) for folder in (
            folders if folders is not None else [Path(__file__).parent / "skills"]
        ))
        self._manifests: dict[str, SkillManifest] = {}
        self._modules: dict[str, ModuleType] = {}
        self._discovered = False

    def discover(self) -> dict[str, SkillManifest]:
        manifests: dict[str, SkillManifest] = {}
        for folder in self._folders:
            if not folder.is_dir():
                continue
            for manifest_path in sorted(folder.glob("*.skill.json")):
                manifest = self._load_manifest(manifest_path)
                if manifest.skill_id in manifests:
                    raise SkillValidationError(
                        f"duplicate skill id: {manifest.skill_id}"
                    )
                manifests[manifest.skill_id] = manifest
        self._manifests = manifests
        self._modules.clear()
        self._discovered = True
        return dict(manifests)

    @property
    def manifests(self) -> dict[str, SkillManifest]:
        if not self._discovered:
            return self.discover()
        return dict(self._manifests)

    def get(self, skill_id: str) -> SkillManifest:
        try:
            return self.manifests[skill_id]
        except KeyError as exc:
            raise SkillValidationError(f"unregistered skill: {skill_id}") from exc

    def planning_manifests(self, skill_ids: list[str]) -> list[dict[str, Any]]:
        """Expose only explicitly selected manifests to a planner."""
        if (not isinstance(skill_ids, list) or not skill_ids
                or any(not isinstance(skill_id, str) for skill_id in skill_ids)):
            raise SkillValidationError("planner context needs a non-empty skill id list")
        if len(skill_ids) != len(set(skill_ids)):
            raise SkillValidationError("planner context contains duplicate skills")
        return [self.get(skill_id).public_dict() for skill_id in skill_ids]

    def automation_catalog(
        self,
        *,
        category: str | None = None,
        unattended_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Return only skills with explicit automation metadata."""
        if category is not None and category not in _AUTOMATION_CATEGORIES:
            raise SkillValidationError("automation category is not supported")
        if type(unattended_only) is not bool:
            raise TypeError("unattended_only must be boolean")
        catalog = []
        for manifest in sorted(self.manifests.values(),
                               key=lambda item: item.skill_id):
            metadata = manifest.automation
            if metadata is None:
                continue
            if category is not None and metadata.category != category:
                continue
            if unattended_only and not metadata.unattended_allowed:
                continue
            catalog.append(manifest.public_dict())
        return catalog

    def validate_arguments(self, skill_id: str, arguments: Any) -> dict[str, Any]:
        manifest = self.get(skill_id)
        _validate_value(arguments, manifest.parameters, f"{skill_id}.arguments")
        return arguments

    def load_implementation(self, skill_id: str) -> ModuleType:
        manifest = self.get(skill_id)
        if skill_id not in self._modules:
            module_key = f"_aura_skill_{skill_id}"
            spec = importlib.util.spec_from_file_location(
                module_key, manifest.module_path
            )
            if spec is None or spec.loader is None:
                raise SkillValidationError(f"cannot load skill implementation: {skill_id}")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if not callable(getattr(module, "execute", None)):
                raise SkillValidationError(f"skill has no execute() function: {skill_id}")
            self._modules[skill_id] = module
        return self._modules[skill_id]

    @staticmethod
    def _load_manifest(path: Path) -> SkillManifest:
        skill_id = path.name.removesuffix(".skill.json")
        if not _SKILL_ID.fullmatch(skill_id):
            raise SkillValidationError(f"invalid skill id: {skill_id}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SkillValidationError(f"invalid manifest file: {path.name}") from exc
        if not isinstance(raw, dict):
            raise SkillValidationError(f"{path.name}: manifest must be an object")
        required = {
            "name", "description", "aliases", "parameters", "risk_level",
            "required_permissions", "confirmation_required", "timeout_seconds",
            "network_domains",
        }
        _require_exact_keys(
            raw, required,
            {"confirmation_locked", "confirmation_phrase_template",
             "automation"},
            path.name)
        if not isinstance(raw["name"], str) or not raw["name"].strip():
            raise SkillValidationError(f"{path.name}: name is required")
        if not isinstance(raw["description"], str) or not raw["description"].strip():
            raise SkillValidationError(f"{path.name}: description is required")
        aliases = raw["aliases"]
        if not isinstance(aliases, dict) or set(aliases) != {"es", "en"}:
            raise SkillValidationError(f"{path.name}: aliases must contain es and en")
        if any(not isinstance(values, list)
               or any(not isinstance(item, str) or not item.strip() for item in values)
               for values in aliases.values()):
            raise SkillValidationError(f"{path.name}: aliases must be string lists")
        if type(raw["risk_level"]) is not int or raw["risk_level"] not in range(4):
            raise SkillValidationError(f"{path.name}: risk_level must be 0..3")
        if type(raw["confirmation_required"]) is not bool:
            raise SkillValidationError(f"{path.name}: confirmation_required must be boolean")
        confirmation_locked = raw.get("confirmation_locked", False)
        if type(confirmation_locked) is not bool:
            raise SkillValidationError(
                f"{path.name}: confirmation_locked must be boolean")
        automation = _load_automation_metadata(
            raw.get("automation"),
            skill_id=skill_id,
            risk_level=raw["risk_level"],
            confirmation_required=raw["confirmation_required"],
            confirmation_locked=confirmation_locked,
        )
        _validate_schema_definition(raw["parameters"])
        phrase_template = raw.get("confirmation_phrase_template")
        if phrase_template is not None:
            if (not isinstance(phrase_template, str)
                    or not phrase_template.startswith("CONFIRMO ")
                    or len(phrase_template) > 200):
                raise SkillValidationError(
                    f"{path.name}: invalid confirmation phrase template")
            try:
                parts = list(string.Formatter().parse(phrase_template))
            except ValueError as exc:
                raise SkillValidationError(
                    f"{path.name}: malformed confirmation phrase template") from exc
            fields = {field_name for _literal, field_name, _spec, _conversion
                      in parts if field_name is not None}
            if (not fields
                    or not fields <= raw["parameters"]["properties"].keys()
                    or any(not field_name.isidentifier() for field_name in fields)
                    or any(spec or conversion for _literal, field_name, spec,
                           conversion in parts if field_name is not None)):
                raise SkillValidationError(
                    f"{path.name}: confirmation phrase fields must be "
                    "argument names")
        timeout = raw["timeout_seconds"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
                or not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise SkillValidationError(f"{path.name}: timeout_seconds must be in (0, 300]")
        for field_name in ("required_permissions", "network_domains"):
            if not isinstance(raw[field_name], list) or any(
                    not isinstance(item, str) or not item.strip()
                    for item in raw[field_name]):
                raise SkillValidationError(f"{path.name}: {field_name} must be string lists")
        if len(raw["required_permissions"]) != len(set(raw["required_permissions"])):
            raise SkillValidationError(f"{path.name}: duplicate required permission")
        for domain in raw["network_domains"]:
            labels = domain.rstrip(".").split(".")
            if (domain.endswith(".") or len(labels) < 2 or any(
                    not label or len(label) > 63
                    or re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?",
                                    label) is None
                    for label in labels)):
                raise SkillValidationError(f"{path.name}: invalid network domain")
        module_path = path.with_name(skill_id + ".py")
        if not module_path.is_file():
            raise SkillValidationError(f"{path.name}: implementation file is missing")
        return SkillManifest(
            skill_id=skill_id,
            name=raw["name"].strip(),
            description=raw["description"].strip(),
            aliases={key: tuple(values) for key, values in aliases.items()},
            parameters=raw["parameters"],
            risk_level=raw["risk_level"],
            required_permissions=tuple(raw["required_permissions"]),
            confirmation_required=raw["confirmation_required"],
            confirmation_locked=confirmation_locked,
            timeout_seconds=float(timeout),
            network_domains=tuple(domain.lower() for domain in raw["network_domains"]),
            manifest_path=path,
            module_path=module_path,
            confirmation_phrase_template=phrase_template,
            automation=automation,
        )


def validate_plan(plan: Any, registry: SkillRegistry,
                  max_steps: int = 6) -> list[PlanStep]:
    """Validate a planner response; unknown skills and extra fields are rejected."""
    if not isinstance(plan, dict) or set(plan) != {"steps"}:
        raise SkillValidationError("plan must contain only a steps array")
    steps = plan["steps"]
    if not isinstance(steps, list) or not steps or len(steps) > max_steps:
        raise SkillValidationError(f"plan must contain 1..{max_steps} steps")
    validated: list[PlanStep] = []
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or set(step) != {"skill", "arguments"}:
            raise SkillValidationError(f"step {index + 1} has an invalid shape")
        skill_id, arguments = step["skill"], step["arguments"]
        if not isinstance(skill_id, str):
            raise SkillValidationError(f"step {index + 1} skill must be a string")
        registry.validate_arguments(skill_id, arguments)
        validated.append(PlanStep(skill_id, arguments))
    return validated


def redact(value: Any, key: str = "") -> Any:
    """Redact sensitive fields and recognizable provider tokens recursively."""
    if _SECRET_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {item_key: redact(item, str(item_key))
                for item_key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _SECRET_VALUE.sub("[REDACTED]", value)
    return value


def _call_hash(manifest: SkillManifest, arguments: dict[str, Any], tier: int,
               untrusted: bool, request_text: str,
               permissions: set[str] | frozenset[str],
               context_data: dict[str, Any] | None = None) -> str:
    """Bind approval to the exact validated call and its security context.

    The raw canonical payload is hashed locally and is never written to the
    audit log. This makes a changed argument, permission, manifest, or
    contextual observation invalidate a pending approval without persisting
    secrets.
    """
    payload = {
        "skill": manifest.skill_id,
        "manifest": manifest.public_dict(),
        "arguments": arguments,
        "tier": tier,
        "permissions": sorted(permissions),
        "network_domains": sorted(manifest.network_domains),
        "untrusted_content": bool(untrusted),
        "request_text": request_text,
        "context": context_data or {},
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SkillExecutor:
    """Enforces permissions, risk confirmations, timeouts, audit, and undo."""

    def __init__(
        self,
        registry: SkillRegistry,
        *,
        audit: Callable[[str, str], None] | None = None,
        enabled: Callable[[str], bool] | None = None,
        permissions: Callable[[], set[str] | frozenset[str]] | None = None,
        tier_overrides: Callable[[], dict[str, int]] | None = None,
        confirmation_enabled: Callable[[str], bool] | None = None,
        confirmation_timeout: float = 45.0,
        max_plan_steps: int = 6,
        max_plan_seconds: float = 60.0,
        event_bus: events_mod.EventBus | None = None,
    ):
        self.registry = registry
        self._events = event_bus
        self._audit_callback = audit
        self._enabled = enabled or (lambda _skill: True)
        self._permissions = permissions or (lambda: set())
        self._tier_overrides = tier_overrides or (lambda: {})
        self._confirmation_enabled = confirmation_enabled or (lambda _skill: True)
        self.confirmation_timeout = max(1.0, confirmation_timeout)
        self.max_plan_steps = max(1, max_plan_steps)
        self.max_plan_seconds = max(1.0, max_plan_seconds)
        self._lock = threading.RLock()
        self._pending: _PendingAction | None = None
        self._stop_event = threading.Event()
        self._last_undo: tuple[str, Any] | None = None

    def emergency_stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._pending = None
        self._audit("emergency_stop", "", 0, "cancelled", "stopped")

    def reset_stop(self) -> None:
        self._stop_event.clear()

    def cancel_pending(self) -> bool:
        """Cancel only the confirmation waiting for the user."""
        with self._lock:
            pending = self._pending
            self._pending = None
        if pending is None:
            return False
        self._audit(pending.skill_id, pending.arguments, pending.tier,
                    "cancelled", "not_run",
                    request_text=pending.request_text)
        return True

    def pending_status(self) -> dict[str, Any] | None:
        """Return safe metadata for the action waiting on user confirmation."""
        with self._lock:
            pending = self._pending
            if pending is None:
                return None
            skill_id = pending.skill_id
            tier = pending.tier
            expires_at = pending.expires_at
        remaining = expires_at - time.monotonic()
        if remaining <= 0:
            return None
        manifest = self.registry.get(skill_id)
        return {
            "skill_id": skill_id,
            "skill_name": manifest.name,
            "risk_level": tier,
            "seconds_remaining": remaining,
            "pending_id": pending.pending_id,
            "call_hash": pending.call_hash,
        }

    def request(self, skill_id: str, arguments: dict[str, Any], *,
                untrusted_content: bool = False,
                context_data: dict[str, Any] | None = None,
                request_text: str = "",
                _plan_deadline: float | None = None,
                _events_task: str | None = None,
                cancel_event: threading.Event | None = None) -> SkillExecution:
        manifest = self.registry.get(skill_id)
        self.registry.validate_arguments(skill_id, arguments)
        if self._stop_event.is_set():
            return SkillExecution("cancelled", skill_id, "Acción cancelada.")
        if _plan_deadline is not None and time.monotonic() >= _plan_deadline:
            return SkillExecution("timeout", skill_id,
                                  "Se agotó el tiempo máximo del plan.")
        if not self._enabled(skill_id):
            self._audit(skill_id, arguments, manifest.risk_level,
                        "not_required", "disabled",
                        request_text=request_text)
            return SkillExecution("disabled", skill_id, "La habilidad está desactivada.")
        missing = set(manifest.required_permissions) - set(self._permissions())
        if missing:
            self._audit(skill_id, arguments, manifest.risk_level,
                        "not_required", "denied",
                        request_text=request_text)
            return SkillExecution("denied", skill_id, "Faltan permisos: "
                                  + ", ".join(sorted(missing)))
        tier = max(manifest.risk_level,
                   int(self._tier_overrides().get(skill_id, manifest.risk_level)))
        if tier >= 3 and (
                not manifest.confirmation_locked
                or not manifest.confirmation_phrase_template):
            self._audit(skill_id, arguments, tier, "not_required", "blocked",
                        request_text=request_text)
            return SkillExecution(
                "blocked", skill_id,
                "La acción de riesgo 3 no tiene una confirmación segura "
                "configurada y quedó bloqueada.")
        if skill_id == "powershell_run":
            from aura import powershell_guard

            policy_reason = powershell_guard.validate_script(
                arguments.get("script"))
            if policy_reason is None and untrusted_content:
                policy_reason = (
                    "No ejecutaré scripts generados a partir de contenido "
                    "externo.")
            if policy_reason:
                self._audit(skill_id, arguments, tier, "not_required",
                            "blocked", request_text=request_text)
                return SkillExecution("blocked", skill_id, policy_reason)
        needs_confirmation = (
            tier >= 2 or untrusted_content or manifest.confirmation_locked or (
                (tier >= 1 or manifest.confirmation_required)
                and self._confirmation_enabled(skill_id))
        )
        if needs_confirmation:
            outcome = self._queue_confirmation(
                manifest, arguments, tier, untrusted_content, _plan_deadline,
                request_text=request_text,
                context_data=context_data,
                events_task=_events_task,
            )
            outcome.risk_level = tier
            return outcome
        return self._execute(manifest, arguments, tier, untrusted_content,
                             context_data, _plan_deadline, request_text,
                             events_task=_events_task,
                             cancel_event=cancel_event)

    def confirm_latest(self, text: str,
                       context_data: dict[str, Any] | None = None) -> SkillExecution:
        normalized = " ".join(text.casefold().split()).strip(" .!?¡¿")
        with self._lock:
            pending = self._pending
            if pending is None:
                return SkillExecution("no_pending", "", "No hay ninguna acción pendiente.")
            current_hash = _call_hash(
                self.registry.get(pending.skill_id), pending.arguments,
                pending.tier, pending.untrusted_content, pending.request_text,
                self._permissions(), context_data,
            )
            if current_hash != pending.call_hash:
                self._pending = None
                self._audit(pending.skill_id, pending.arguments, pending.tier,
                            "rejected", "context_changed",
                            request_text=pending.request_text,
                            call_hash=pending.call_hash)
                return SkillExecution(
                    "rejected", pending.skill_id,
                    "El contexto de seguridad cambió; la confirmación fue invalidada.",
                    call_hash=pending.call_hash,
                )
            if time.monotonic() >= pending.expires_at:
                self._pending = None
                self._audit(pending.skill_id, pending.arguments, pending.tier,
                            "expired", "not_run",
                            request_text=pending.request_text,
                            call_hash=pending.call_hash)
                return SkillExecution("expired", pending.skill_id,
                                      "La confirmación venció; no ejecuté nada.")
            if pending.waiting_for_phrase:
                if normalized != pending.phrase.casefold():
                    self._pending = None
                    self._audit(pending.skill_id, pending.arguments, pending.tier,
                                "rejected", "not_run",
                                request_text=pending.request_text,
                                call_hash=pending.call_hash)
                    return SkillExecution("rejected", pending.skill_id,
                                          "La frase no coincide; no ejecuté nada.")
                self._pending = None
            elif normalized in _NO:
                self._pending = None
                self._audit(pending.skill_id, pending.arguments, pending.tier,
                            "declined", "not_run",
                            request_text=pending.request_text,
                            call_hash=pending.call_hash)
                return SkillExecution("declined", pending.skill_id,
                                      "Entendido; no hice cambios.")
            elif normalized not in _YES:
                self._pending = None
                self._audit(pending.skill_id, pending.arguments, pending.tier,
                            "rejected", "not_run",
                            request_text=pending.request_text,
                            call_hash=pending.call_hash)
                return SkillExecution("rejected", pending.skill_id,
                                      "La confirmación no coincide; no ejecuté nada.")
            elif pending.tier >= 3:
                pending.waiting_for_phrase = True
                pending.expires_at = time.monotonic() + self.confirmation_timeout
                phrase = pending.phrase
                return SkillExecution(
                    "confirmation_required", pending.skill_id,
                    f"Escribe exactamente: {phrase}", pending_id=pending.pending_id,
                    confirmation_phrase=phrase, call_hash=pending.call_hash,
                )

        return self._execute(
            self.registry.get(pending.skill_id), pending.arguments, pending.tier,
            pending.untrusted_content, context_data, pending.plan_deadline,
            pending.request_text, confirmed=True,
            call_hash=pending.call_hash,
        )

    def execute_plan(self, plan: Any, *,
                     untrusted_content: bool = False,
                     expected_seconds: float = 0.0) -> list[SkillExecution]:
        steps = validate_plan(plan, self.registry, self.max_plan_steps)
        started = time.monotonic()
        task_id = self._new_event_task("plan")
        self._emit_event(events_mod.TASK_STARTED, task_id, "plan",
                         detail=f"plan de {len(steps)} pasos",
                         expected_seconds=expected_seconds)
        outcomes: list[SkillExecution] = []
        failed = False
        for index, step in enumerate(steps, start=1):
            if self._stop_event.is_set():
                outcomes.append(SkillExecution(
                    "cancelled", step.skill_id, "Plan cancelado."
                ))
                failed = True
                break
            deadline = started + self.max_plan_seconds
            if time.monotonic() >= deadline:
                outcomes.append(SkillExecution(
                    "timeout", step.skill_id, "Se agotó el tiempo máximo del plan."
                ))
                failed = True
                break
            outcome = self.request(
                step.skill_id, step.arguments,
                untrusted_content=untrusted_content,
                _plan_deadline=deadline,
                _events_task=task_id,
            )
            outcomes.append(outcome)
            if outcome.status == "confirmation_required":
                # _queue_confirmation already emitted WAITING. The plan is not
                # failed: it is parked until the user confirms. Emitting a
                # STEP_FAILED/TASK_FAILED here would make Aura say it broke.
                return outcomes
            self._emit_event(
                events_mod.STEP_DONE if outcome.status == "completed"
                else events_mod.STEP_FAILED,
                task_id, step.skill_id,
                detail=f"paso {index} de {len(steps)}",
                verified=bool(outcome.result and outcome.result.verified),
                ok=outcome.status == "completed",
            )
            if outcome.status != "completed":
                failed = True
                break
            if outcome.result is None or not outcome.result.success:
                failed = True
                break
        verified = bool(
            not failed and outcomes
            and all(outcome.result is not None and outcome.result.success
                    and outcome.result.verified for outcome in outcomes)
        )
        self._emit_event(
            events_mod.TASK_FAILED if failed else events_mod.TASK_DONE,
            task_id, "plan",
            detail="" if failed else f"plan de {len(outcomes)} pasos",
            verified=verified,
            duration_seconds=time.monotonic() - started,
        )
        return outcomes

    def undo_last(self) -> SkillExecution:
        if self._last_undo is None:
            return SkillExecution("", "", "No hay ninguna acción reversible reciente.")
        skill_id, undo_token = self._last_undo
        self._last_undo = None
        module = self.registry.load_implementation(skill_id)
        undo = getattr(module, "undo", None)
        if not callable(undo):
            return SkillExecution("not_supported", skill_id,
                                  "La última habilidad no ofrece deshacer.")
        context = self._context(self.registry.get(skill_id), False, None)
        result = undo(undo_token, context)
        if not isinstance(result, SkillResult):
            raise TypeError(f"{skill_id}.undo() must return SkillResult")
        self._audit(skill_id, {}, self.registry.get(skill_id).risk_level,
                    "not_required", "undone" if result.success else "undo_failed",
                    result.evidence)
        return SkillExecution("completed" if result.success else "failed",
                              skill_id, result.summary, result)

    def _queue_confirmation(self, manifest: SkillManifest,
                            arguments: dict[str, Any], tier: int,
                            untrusted: bool,
                            plan_deadline: float | None,
                            request_text: str = "",
                            context_data: dict[str, Any] | None = None,
                            events_task: str | None = None) -> SkillExecution:
        pending_id = f"{manifest.skill_id}-{time.monotonic_ns()}"
        call_hash = _call_hash(
            manifest, arguments, tier, untrusted, request_text,
            self._permissions(), context_data,
        )
        phrase = (
            manifest.confirmation_phrase_template.format(**arguments)
            if tier >= 3 and manifest.confirmation_phrase_template
            else f"CONFIRMO {manifest.skill_id}"
        )
        expires_at = time.monotonic() + self.confirmation_timeout
        if plan_deadline is not None:
            expires_at = min(expires_at, plan_deadline)
        with self._lock:
            self._pending = _PendingAction(
                pending_id, manifest.skill_id, dict(arguments),
                expires_at, tier, phrase, untrusted_content=untrusted,
                plan_deadline=plan_deadline, request_text=request_text,
                call_hash=call_hash,
            )
        self._audit(manifest.skill_id, arguments, tier, "pending", "not_run",
                    request_text=request_text, call_hash=call_hash,
                    pending_id=pending_id)
        self._emit_event(events_mod.WAITING, events_task or "",
                         manifest.skill_id,
                         detail="necesito tu confirmación")
        exact = json.dumps(redact(arguments), ensure_ascii=False, sort_keys=True)
        explanation = (f"Confirma riesgo {tier}: {manifest.name} con "
                       f"argumentos {exact}. Huella: {call_hash[:12]}.")
        return SkillExecution(
            "confirmation_required", manifest.skill_id, explanation,
            pending_id=pending_id,
            confirmation_phrase=phrase if tier >= 3 else None,
            arguments=dict(arguments),
            risk_level=tier,
            call_hash=call_hash,
        )

    def _execute(self, manifest: SkillManifest, arguments: dict[str, Any],
                 tier: int, untrusted: bool,
                 context_data: dict[str, Any] | None,
                 plan_deadline: float | None = None,
                 request_text: str = "",
                 confirmed: bool = False,
                 events_task: str | None = None,
                 cancel_event: threading.Event | None = None,
                 call_hash: str | None = None) -> SkillExecution:
        if self._stop_event.is_set() or (
                cancel_event is not None and cancel_event.is_set()):
            return SkillExecution("cancelled", manifest.skill_id, "Acción cancelada.")
        cancel_event = cancel_event or threading.Event()
        owns_events = events_task is None
        task_id = self._new_event_task(manifest.skill_id) \
            if owns_events else events_task
        if owns_events:
            self._emit_event(events_mod.TASK_STARTED, task_id,
                             manifest.skill_id, detail=manifest.name)
        started = time.monotonic()
        context = SkillContext(
            permissions=frozenset(self._permissions()),
            network_domains=frozenset(manifest.network_domains),
            cancel_event=cancel_event,
            untrusted_content=untrusted,
            data=dict(context_data or {}),
            progress_callback=(
                lambda kind, detail, extra, _task=task_id,
                _skill=manifest.skill_id:
                self._emit_event(kind, _task, _skill, detail=detail, **extra)
            ),
        )
        result_box: list[Any] = []
        done = threading.Event()
        timeout = manifest.timeout_seconds
        if plan_deadline is not None:
            timeout = min(timeout, plan_deadline - time.monotonic())
        if timeout <= 0:
            self._finish_events(owns_events, task_id, manifest.skill_id,
                                False, started, "timeout")
            return SkillExecution("timeout", manifest.skill_id,
                                  "Se agotó el tiempo máximo del plan.")

        def run() -> None:
            try:
                module = self.registry.load_implementation(manifest.skill_id)
                result_box.append(module.execute(dict(arguments), context))
            except Exception as exc:
                result_box.append(exc)
            finally:
                done.set()

        worker = threading.Thread(target=run, name=f"aura-skill-{manifest.skill_id}",
                                  daemon=True)
        worker.start()
        deadline = time.monotonic() + timeout
        while not done.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
            if self._stop_event.is_set() or cancel_event.is_set():
                cancel_event.set()
                self._finish_events(owns_events, task_id, manifest.skill_id,
                                    False, started, "cancelado")
                return SkillExecution("cancelled", manifest.skill_id, "Acción cancelada.")
            if time.monotonic() >= deadline:
                cancel_event.set()
                result = SkillResult(False, [], "La habilidad excedió el tiempo límite.",
                                     "timeout")
                self._audit(manifest.skill_id, arguments, tier,
                            "confirmed" if confirmed else "not_required",
                            "timeout", request_text=request_text,
                            call_hash=call_hash)
                self._finish_events(owns_events, task_id, manifest.skill_id,
                                    False, started, "timeout")
                return SkillExecution("timeout", manifest.skill_id, result.summary, result)
        if self._stop_event.is_set() or cancel_event.is_set():
            self._finish_events(owns_events, task_id, manifest.skill_id,
                                False, started, "cancelado")
            return SkillExecution(
                "cancelled", manifest.skill_id, "Acción cancelada.")
        result = result_box[0]
        if isinstance(result, Exception):
            error = "Error interno de la habilidad."
            failed = SkillResult(False, [], error, error="execution_error")
            self._audit(manifest.skill_id, arguments, tier,
                        "confirmed" if confirmed else "not_required",
                        "failed", request_text=request_text,
                        call_hash=call_hash)
            self._finish_events(owns_events, task_id, manifest.skill_id,
                                False, started, error)
            return SkillExecution("failed", manifest.skill_id, error, failed)
        if not isinstance(result, SkillResult):
            raise TypeError(f"{manifest.skill_id}.execute() must return SkillResult")
        if result.success and not result.evidence:
            result.success = False
            result.error = "missing_evidence"
            result.summary = "La habilidad no aportó evidencia verificable."
        if (result.success and result.verified and tier == 1
                and result.undo_token is not None):
            self._last_undo = (manifest.skill_id, result.undo_token)
        audit_result = "success" if result.success else "failed"
        self._audit(
            manifest.skill_id, arguments, tier,
            "confirmed" if confirmed else "not_required",
            audit_result, result.evidence, request_text=request_text,
            call_hash=call_hash,
        )
        if result.success and result.requires_approval:
            status = "awaiting_approval"
        elif result.success and result.verified:
            status = "completed"
        elif result.success:
            status = "unverified"
        else:
            status = "failed"
        self._finish_events(owns_events, task_id, manifest.skill_id,
                            bool(result.success), started,
                            result.summary if not result.success else "",
                            verified=bool(result.verified))
        return SkillExecution(status,
                              manifest.skill_id, result.summary, result,
                              call_hash=call_hash)

    # -- progress events ----------------------------------------------------
    def _new_event_task(self, label: str) -> str:
        if self._events is None:
            return ""
        return f"{label}-{time.monotonic_ns()}"

    def _emit_event(self, kind: str, task_id: str, skill: str, **kwargs: Any) -> None:
        if self._events is None or not task_id:
            return
        try:
            self._events.emit(events_mod.WorkEvent(
                kind=kind, task_id=task_id, skill=skill, **kwargs))
        except Exception:                     # pragma: no cover - safety net
            log.warning("skill event emit failed", exc_info=True)

    def _finish_events(self, owns_events: bool, task_id: str, skill: str,
                       ok: bool, started: float, detail: str = "",
                       verified: bool = False) -> None:
        if not owns_events:
            return
        self._emit_event(
            events_mod.TASK_DONE if ok else events_mod.TASK_FAILED,
            task_id, skill, detail=(detail or "")[:120],
            verified=bool(ok and verified), ok=ok,
            duration_seconds=time.monotonic() - started,
        )

    def _context(self, manifest: SkillManifest, untrusted: bool,
                 context_data: dict[str, Any] | None) -> SkillContext:
        return SkillContext(
            permissions=frozenset(self._permissions()),
            network_domains=frozenset(manifest.network_domains),
            untrusted_content=untrusted,
            data=dict(context_data or {}),
        )

    def _audit(self, skill_id: str, arguments: Any, tier: int,
               confirmation: str, result: str,
               evidence: list[str] | None = None,
               *, request_text: str = "", call_hash: str | None = None,
               pending_id: str | None = None) -> None:
        if self._audit_callback is None:
            return
        payload = json.dumps({
            "skill": skill_id,
            "request": redact(str(request_text)[:200]),
            "arguments": redact(arguments),
            "tier": tier,
            "confirmation": confirmation,
            "result": result,
            "evidence": redact(evidence or []),
            "call_hash": call_hash or "",
            "pending_id": pending_id or "",
        }, ensure_ascii=False, sort_keys=True)
        self._audit_callback("skill_execution", payload)
