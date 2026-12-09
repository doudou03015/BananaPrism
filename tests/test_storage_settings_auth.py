from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path

import pytest

from banana_prism.constants import DEFAULT_MODEL_KEY, OPENAI_MODELS
from banana_prism.services.auth_service import (
    LEGACY_PBKDF2_ITERATIONS,
    PBKDF2_ITERATIONS,
    AuthService,
    legacy_hash_to_record,
    make_password_record,
    verify_legacy_hash,
)
from banana_prism.services.log_service import LogService
from banana_prism.services.secret_store import (
    SecretProtectionError,
    SecretStore,
    SecretStoreCorrupt,
)
from banana_prism.services.settings_service import (
    SettingsService,
    SettingsSecretBindingError,
    SettingsValidationError,
)


class AuthenticatedTestBackend:
    """Injectable test backend with confidentiality and tamper detection."""

    def __init__(self, key: bytes = b"storage-test-key") -> None:
        self.key = hashlib.sha256(key).digest()

    def protect(self, plaintext: bytes, *, description: str, entropy: bytes) -> bytes:
        stream = hashlib.sha256(self.key + entropy + description.encode()).digest()
        encrypted = bytes(byte ^ stream[index % len(stream)] for index, byte in enumerate(plaintext))
        return hmac.digest(self.key, entropy + encrypted, "sha256") + encrypted

    def unprotect(self, ciphertext: bytes, *, entropy: bytes) -> bytes:
        if len(ciphertext) < 32:
            raise SecretStoreCorrupt("test ciphertext is truncated")
        mac, encrypted = ciphertext[:32], ciphertext[32:]
        if not hmac.compare_digest(mac, hmac.digest(self.key, entropy + encrypted, "sha256")):
            raise SecretStoreCorrupt("test ciphertext authentication failed")
        stream = hashlib.sha256(
            self.key + entropy + b"BananaPrism credential store v1"
        ).digest()
        return bytes(byte ^ stream[index % len(stream)] for index, byte in enumerate(encrypted))


def make_services(tmp_path: Path) -> tuple[SecretStore, SettingsService]:
    store = SecretStore(tmp_path, backend=AuthenticatedTestBackend())
    settings = SettingsService(
        tmp_path,
        secret_store=store,
        auto_migrate=False,
    )
    return store, settings


def test_secret_store_is_encrypted_validated_and_tamper_evident(tmp_path: Path) -> None:
    store = SecretStore(tmp_path, backend=AuthenticatedTestBackend())
    generation = store.set_credential("api:preset_0", "openrouter", "opaque-value-123")

    raw = store.path.read_bytes()
    assert b"opaque-value-123" not in raw
    assert store.load()["generation"] == generation
    assert store.get_credential("api:preset_0") == "opaque-value-123"

    raw = bytearray(raw)
    raw[-1] ^= 1
    store.path.write_bytes(raw)
    with pytest.raises(SecretStoreCorrupt):
        store.load()


def test_settings_reject_secret_fields_and_preserve_last_good_file(tmp_path: Path) -> None:
    _, settings = make_services(tmp_path)
    before = settings.path.read_bytes()

    with pytest.raises(SettingsValidationError):
        settings.set("api_key", "must-not-be-written")
    with pytest.raises(SettingsValidationError):
        settings.active_preset_id = "missing"

    assert settings.path.read_bytes() == before
    assert b"must-not-be-written" not in before


@pytest.mark.parametrize("provider", ["openrouter", "openai"])
def test_ui_preset_metadata_is_nonsecret_and_key_resolution_is_explicit(
    tmp_path: Path, provider: str,
) -> None:
    _, settings = make_services(tmp_path)
    preset = settings.upsert_preset(
        "Primary",
        provider,
        "opaque-provider-key",
        make_active=True,
    )

    store, settings = make_services(tmp_path)
    assert set(preset) == {"id", "name", "provider", "credential_ref"}
    assert preset["provider"] == provider
    assert settings.active_preset == preset
    assert settings.get_api_key(preset["id"]) == "opaque-provider-key"
    assert store.load()["credentials"][preset["credential_ref"]] == {
        "kind": "api_key",
        "provider": provider,
        "value": "opaque-provider-key",
    }
    assert b"opaque-provider-key" not in settings.path.read_bytes()
    assert b"opaque-provider-key" not in store.path.read_bytes()

    logs = LogService(logs_dir=tmp_path / "logs")
    logs.error("provider echoed opaque-provider-key in a 401 response")
    log_text = next((tmp_path / "logs").glob("*.log")).read_text(encoding="utf-8")
    assert "opaque-provider-key" not in log_text

    settings.delete_preset(preset["id"])
    assert settings.api_presets == []
    assert settings.active_preset is None
    assert settings.get_api_key(preset["id"]) is None


def test_preset_provider_change_requires_new_key_and_failed_settings_commit_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, settings = make_services(tmp_path)
    settings.upsert_api_preset(
        preset_id="preset_0",
        name="Primary",
        provider="openrouter",
        api_key="original-key",
        make_active=True,
    )
    with pytest.raises(SettingsValidationError):
        settings.upsert_api_preset(
            preset_id="preset_0",
            name="Primary",
            provider="aihubmix",
            api_key=None,
        )
    assert settings.get_api_key("preset_0") == "original-key"

    def fail_commit(candidate: object) -> None:
        raise OSError("injected settings failure")

    monkeypatch.setattr(settings, "_commit", fail_commit)
    with pytest.raises(OSError):
        settings.upsert_api_preset(
            preset_id="preset_0",
            name="Primary",
            provider="openrouter",
            api_key="replacement-key",
        )
    assert settings.get_api_key("preset_0") == "original-key"


@pytest.mark.parametrize(
    ("old_provider", "new_provider"),
    [("openrouter", "openai"), ("openai", "openrouter")],
    ids=("to-openai", "from-openai"),
)
def test_openai_preset_provider_change_cannot_reuse_a_blank_key(
    tmp_path: Path, old_provider: str, new_provider: str,
) -> None:
    store, settings = make_services(tmp_path)
    key = "offline-credential-for-original-provider"
    preset_id = "primary"
    settings.upsert_preset("Primary", old_provider, key, preset_id=preset_id, make_active=True)

    # A blank edit retains the credential only while the provider is unchanged.
    renamed = settings.upsert_preset("Renamed", old_provider, preset_id=preset_id)
    assert renamed["name"] == "Renamed"
    assert settings.get_api_key(preset_id) == key
    before_settings = settings.path.read_bytes()
    before_secrets = store.path.read_bytes()

    with pytest.raises(SettingsValidationError, match="changing provider requires a new API key"):
        settings.upsert_preset("Renamed", new_provider, preset_id=preset_id)

    settings.reload()
    assert settings.active_preset == renamed
    assert settings.get_api_key(preset_id) == key
    assert settings.path.read_bytes() == before_settings
    assert store.path.read_bytes() == before_secrets


def test_dispatch_key_requires_current_provider_and_matching_credential(tmp_path: Path) -> None:
    store, settings = make_services(tmp_path)
    settings.upsert_preset("Primary", "openai", "original-openai-test-key", preset_id="primary")
    assert settings.resolve_api_key_for_provider("primary", "openai") == "original-openai-test-key"
    settings.upsert_preset("Primary", "openai", "rotated-openai-test-key", preset_id="primary")
    assert settings.resolve_api_key_for_provider("primary", "openai") == "rotated-openai-test-key"

    settings.upsert_preset("Primary", "aihubmix", "new-aihubmix-test-key", preset_id="primary")
    assert settings.resolve_api_key_for_provider("primary", "openai") is None
    assert settings.resolve_api_key_for_provider("primary", "aihubmix") == "new-aihubmix-test-key"

    # Fail closed if persisted credential metadata no longer agrees with the
    # live settings, even if the requested provider still matches the preset.
    store.set_credential("api:primary", "openai", "not-an-aihubmix-key")
    assert settings.resolve_api_key_for_provider("primary", "aihubmix") is None
    assert settings.get_api_key("primary") is None


@pytest.mark.parametrize(
    ("legacy_index", "expected_key"),
    [
        (0, DEFAULT_MODEL_KEY),
        (1, DEFAULT_MODEL_KEY),
        (2, DEFAULT_MODEL_KEY),
        (3, "gemini-nano-banana-2.1"),
    ],
)
def test_v1_model_index_upgrade_keeps_presets_and_encrypted_store(
    tmp_path: Path, legacy_index: int, expected_key: str,
) -> None:
    store, settings = make_services(tmp_path)
    preset = settings.upsert_preset("Primary", "aihubmix", "existing-key", make_active=True)
    settings.last_output_format = "jpeg"
    settings.last_output_dpi = 150
    previous_secrets = store.path.read_bytes()
    previous = json.loads(settings.path.read_text(encoding="utf-8"))
    previous["last_model_key"] = expected_key
    old = {name: value for name, value in previous.items() if name != "last_model_key"}
    old["last_model_index"] = legacy_index
    # Older profiles may not yet have persisted this optional preference.
    assert old.pop("last_annotation_color") == "red"
    settings.path.write_text(json.dumps(old), encoding="utf-8")

    reloaded = SettingsService(tmp_path, secret_store=store, auto_migrate=False)
    assert reloaded.last_model_key == expected_key
    assert reloaded.get_api_key(preset["id"]) == "existing-key"
    assert reloaded.active_preset == preset
    assert store.path.read_bytes() == previous_secrets
    assert json.loads(reloaded.path.read_text(encoding="utf-8")) == previous


@pytest.mark.parametrize(
    ("provider", "tampered_provider"),
    [("openrouter", "aihubmix"), ("openai", "openrouter")],
)
def test_v1_model_upgrade_does_not_rewrite_a_profile_with_broken_secret_binding(
    tmp_path: Path, provider: str, tampered_provider: str,
) -> None:
    store, settings = make_services(tmp_path)
    settings.upsert_preset("Primary", provider, "unchanged-key", make_active=True)
    old = settings.as_dict()
    del old["last_model_key"]
    old["last_model_index"] = 2
    old["api_presets"][0]["provider"] = tampered_provider
    before = json.dumps(old).encode("utf-8")
    settings.path.write_bytes(before)
    before_secrets = store.path.read_bytes()

    with pytest.raises(SettingsSecretBindingError):
        SettingsService(tmp_path, secret_store=store, auto_migrate=False)
    assert settings.path.read_bytes() == before
    assert store.path.read_bytes() == before_secrets


@pytest.mark.parametrize(
    "backend",
    [
        pytest.param(AuthenticatedTestBackend(), id="test-backend"),
        pytest.param(
            None, marks=pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI integration"),
            id="windows-dpapi",
        ),
    ],
)
def test_pre_openai_profile_loads_with_independent_provider_preferences(
    tmp_path: Path, backend: AuthenticatedTestBackend | None,
) -> None:
    store = SecretStore(tmp_path, backend=backend)
    settings = SettingsService(tmp_path, secret_store=store, auto_migrate=False)
    preset = settings.upsert_preset("Gemini", "aihubmix", "existing-key", make_active=True)
    openai_prefs = {
        "last_openai_model_key": OPENAI_MODELS[1].key,
        "last_openai_size": "custom",
        "last_openai_ratio": "9:21",
        "last_openai_quality": "xhigh",
        "last_openai_complexity": "low",
        "last_openai_custom_dimensions": [3840, 2160],
    }
    old_profile = settings.as_dict()
    assert openai_prefs.keys().isdisjoint(old_profile)
    old_profile.update(last_model_key="gemini-nano-banana-2.1", last_size_index=2, last_ratio="16:9")
    old_bytes = json.dumps(old_profile).encode("utf-8")
    settings.path.write_bytes(old_bytes)
    old_secrets = store.path.read_bytes()

    reloaded = SettingsService(tmp_path, secret_store=store, auto_migrate=False)
    assert reloaded.as_dict() == old_profile
    assert reloaded.active_preset == preset
    assert reloaded.get_api_key(preset["id"]) == "existing-key"
    assert reloaded.path.read_bytes() == old_bytes

    reloaded.set_many(openai_prefs)
    reloaded.reload()
    assert reloaded.as_dict() == (old_profile | openai_prefs)

    gemini_updates = {"last_model_key": DEFAULT_MODEL_KEY, "last_size_index": 1, "last_ratio": "4:3"}
    reloaded.set_many(gemini_updates)
    reloaded.reload()
    assert reloaded.as_dict() == (old_profile | openai_prefs | gemini_updates)
    assert reloaded.get_api_key(preset["id"]) == "existing-key"
    assert store.path.read_bytes() == old_secrets


def test_invalid_openai_choices_fall_back_without_disturbing_other_preferences(tmp_path: Path) -> None:
    _, settings = make_services(tmp_path)
    valid_profile = settings.as_dict() | {
        "last_model_key": "gemini-nano-banana-2.1",
        "last_size_index": 1,
        "last_ratio": "4:3",
        "last_openai_custom_dimensions": [1792, 768],
    }
    invalid = {
        "last_openai_model_key": "gemini-3.1-flash-image",
        "last_openai_size": ["4K"],
        "last_openai_ratio": "7:3",  # A valid custom aspect, not a saved preset ratio.
        "last_openai_quality": "MAX",
        "last_openai_complexity": "auto",
    }
    settings.path.write_text(json.dumps(valid_profile | invalid), encoding="utf-8")

    settings.reload()

    assert settings.as_dict() == valid_profile | {
        "last_openai_model_key": "gpt-image-2.6-flare",
        "last_openai_size": "1K",
        "last_openai_ratio": "1:1",
        "last_openai_quality": "auto",
        "last_openai_complexity": "high",
    }


@pytest.mark.parametrize(
    "dimensions",
    [
        pytest.param(None, id="null"),
        pytest.param({"width": 1024, "height": 1024}, id="not-a-pair"),
        pytest.param([1024], id="missing-height"),
        pytest.param([1024.0, 1024], id="float"),
        pytest.param([1024, "1024"], id="string"),
        pytest.param([True, 1024], id="bool"),
        pytest.param([1025, 1024], id="off-grid"),
        pytest.param([3856, 1936], id="oversize-edge"),
        pytest.param([1008, 640], id="below-minimum-area"),
        pytest.param([2880, 2896], id="above-maximum-area"),
        pytest.param([1552, 512], id="too-wide"),
    ],
)
def test_invalid_stored_openai_custom_dimensions_fall_back(tmp_path: Path, dimensions: object) -> None:
    _, settings = make_services(tmp_path)
    profile = settings.as_dict() | {"last_openai_size": "custom", "last_openai_quality": "max"}
    settings.path.write_text(
        json.dumps(profile | {"last_openai_custom_dimensions": dimensions}), encoding="utf-8",
    )

    settings.reload()

    assert settings.as_dict() == profile | {"last_openai_custom_dimensions": [1536, 1024]}


@pytest.mark.parametrize(
    "unsupported_key",
    ["gemini-2.5-flash-image", OPENAI_MODELS[0].key],
    ids=("retired", "openai"),
)
def test_model_key_roundtrips_and_unknown_preference_falls_back(
    tmp_path: Path, unsupported_key: str,
) -> None:
    _, settings = make_services(tmp_path)
    settings.last_model_key = "gemini-nano-banana-2.1"
    settings.reload()
    assert settings.last_model_key == "gemini-nano-banana-2.1"
    assert "last_model_index" not in settings.as_dict()
    settings.last_model_key = unsupported_key
    settings.reload()
    assert settings.last_model_key == DEFAULT_MODEL_KEY


def test_settings_defaults_validation_and_today_rollover(tmp_path: Path) -> None:
    _, settings = make_services(tmp_path)
    assert settings.last_model_key == "gemini-3.1-flash-image"
    assert settings.last_size_index == 0
    assert settings.last_ratio == "1:1"
    assert settings.last_output_format == "png"
    assert settings.last_output_dpi == 300
    assert settings.last_annotation_color == "red"
    assert settings.prompt_save_length == 30
    assert settings.today_count == 0

    settings.prompt_save_length = 500
    assert settings.prompt_save_length == 100
    assert settings.increment_generation_count(on_date=__import__("datetime").date(2026, 8, 26)) == 1
    assert settings.get_today_generation_count(on_date=__import__("datetime").date(2026, 8, 27)) == 0

    settings.set_many(
        {
            "last_output_format": "jpeg",
            "last_output_dpi": 150,
            "last_annotation_color": "green",
        }
    )
    settings.reload()
    assert settings.last_output_format == "jpeg"
    assert settings.last_output_dpi == 150
    assert settings.last_annotation_color == "green"

    document = json.loads(settings.path.read_text(encoding="utf-8"))
    document.update(
        {
            "last_output_format": "gif",
            "last_output_dpi": -1,
            "last_annotation_color": "transparent",
        }
    )
    settings.path.write_text(json.dumps(document), encoding="utf-8")
    settings.reload()
    assert settings.last_output_format == "png"
    assert settings.last_output_dpi == 300
    assert settings.last_annotation_color == "red"

    document = json.loads(settings.path.read_text(encoding="utf-8"))
    document["last_ratio"] = "99:1"
    settings.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsValidationError):
        settings.reload()


def test_grouped_settings_update_is_atomic_on_validation_failure(tmp_path: Path) -> None:
    _, settings = make_services(tmp_path)
    before = settings.path.read_bytes()

    with pytest.raises(SettingsValidationError):
        settings.set_many({"save_dir": str(tmp_path / "images"), "prompt_save_length": 999})

    assert settings.path.read_bytes() == before
    assert settings.save_dir != str(tmp_path / "images")


def test_legacy_password_verifies_then_upgrades_to_600k(tmp_path: Path) -> None:
    store, settings = make_services(tmp_path)
    password = "banana-secret"
    salt = bytes(range(32))
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        salt,
        LEGACY_PBKDF2_ITERATIONS,
    )
    encoded = f"{salt.hex()}:{digest.hex()}"
    assert verify_legacy_hash(password, encoded)
    assert not verify_legacy_hash("wrong-value", encoded)

    generation = store.set_console_auth(legacy_hash_to_record(encoded))
    settings.record_secret_generation(generation, password_configured=True)
    auth = AuthService(store, settings)

    assert not auth.verify_password("wrong-value")
    assert store.get_console_auth()["iterations"] == LEGACY_PBKDF2_ITERATIONS
    assert auth.verify_password(password)
    upgraded = store.get_console_auth()
    assert upgraded is not None
    assert upgraded["iterations"] == PBKDF2_ITERATIONS
    assert settings.console_password_configured is True
    assert b"banana-secret" not in store.path.read_bytes()


def test_failed_secret_backend_never_falls_back_to_plaintext(tmp_path: Path) -> None:
    class FailingBackend:
        def protect(self, plaintext: bytes, *, description: str, entropy: bytes) -> bytes:
            raise SecretProtectionError("expected failure")

        def unprotect(self, ciphertext: bytes, *, entropy: bytes) -> bytes:
            raise SecretProtectionError("expected failure")

    store = SecretStore(tmp_path, backend=FailingBackend())
    with pytest.raises(SecretProtectionError):
        store.set_credential("api:preset_0", "openrouter", "never-plaintext")
    assert not store.path.exists()
    assert not any(tmp_path.glob("*.json"))


def test_settings_generation_binding_rejects_secret_rollback_and_missing_store(
    tmp_path: Path,
) -> None:
    store, settings = make_services(tmp_path)
    generation_a = store.set_console_auth(
        make_password_record("password-a", iterations=1, salt=b"a" * 32)
    )
    settings.record_secret_generation(generation_a, password_configured=True)
    ciphertext_a = store.path.read_bytes()

    generation_b = store.set_console_auth(
        make_password_record("password-b", iterations=1, salt=b"b" * 32)
    )
    settings.record_secret_generation(generation_b, password_configured=True)
    store.path.write_bytes(ciphertext_a)

    with pytest.raises(SettingsSecretBindingError):
        settings.verify_secret_binding()
    with pytest.raises(SettingsSecretBindingError):
        AuthService(store, settings).verify_password("password-a")
    with pytest.raises(SettingsSecretBindingError):
        SettingsService(tmp_path, secret_store=store, auto_migrate=False)

    store.path.unlink()
    with pytest.raises(SettingsSecretBindingError):
        settings.verify_secret_binding()


def test_sensitive_store_without_settings_metadata_fails_closed(tmp_path: Path) -> None:
    store = SecretStore(tmp_path, backend=AuthenticatedTestBackend())
    store.set_console_auth(
        make_password_record("password-a", iterations=1, salt=b"a" * 32)
    )

    with pytest.raises(SettingsSecretBindingError):
        SettingsService(tmp_path, secret_store=store, auto_migrate=False)
    assert not (tmp_path / "settings.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI integration")
def test_windows_dpapi_current_user_round_trip_uses_injected_temp_dir(
    tmp_path: Path,
) -> None:
    store = SecretStore(tmp_path)
    store.set_credential("api:windows", "openrouter", "dpapi-round-trip-value")

    assert store.get_credential("api:windows") == "dpapi-round-trip-value"
    assert b"dpapi-round-trip-value" not in store.path.read_bytes()
