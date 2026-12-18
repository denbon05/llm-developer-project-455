"""Проверка «та ли версия отвечает»: чексумма, alias, smoke-батарея.

    python -m scripts.check_version

Четыре вопроса после подъёма:
  1. файл модели тот же?     sha256 GGUF == versions.json
  2. сервер крутит её?       /v1/models содержит ожидаемую модель
  3. поведение то же?        smoke-батарея зелёная
  4. отвечает выпущенная?    llm_calls.model_version последнего вызова == current
Расхождение llm_calls.model_version с current — инцидент конфигурации.

Ещё одна проверка (наша): настройки сервера (сборка llama.cpp, файл, контекст,
шаблон, отрисованный промпт, LoRA, умолчания сэмплинга) == прогон версии.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import httpx2 as httpx

from core import config  # noqa: F401  — загружает .env, как у бэкенда
from evals.run_evals import read_llama_server_settings
from scripts.release import compute_file_sha256, resolve_from_root

VERSIONS_FILE = ROOT / "versions.json"
FAILED_CHECK_NAMES: list[str] = []


def report_check_result(name: str, *, passed: bool, detail: str = "") -> None:
    """Print one line with the check's result, and remember the check if it failed."""
    print(f"[{'ok ' if passed else 'FAIL'}] {name} {detail}")
    if not passed:
        FAILED_CHECK_NAMES.append(name)


def is_same_server_setting(*, name: str, proven_value: object, live_value: object) -> bool:
    """Return whether a server setting is the one the release's run had."""
    if name == "server_model_file" and proven_value and live_value:
        # One file may be given to the server by a relative or an absolute path.
        return resolve_from_root(str(proven_value)) == resolve_from_root(str(live_value))
    return proven_value == live_value


# I18N: the details of the check.
def check_server_settings_match_release_run(*, server_url: str, release: dict) -> None:
    """Check that the server runs with the settings the release's run had.

    A flag that changes nothing the server reports, such as the thread count,
    passes unseen; the smoke evals check behavior.
    """
    # The release's run is its proof: the run's manifest holds the settings of
    # the server that passed the gate, as that server reported them.
    run_manifest_path = ROOT / release.get("run", "") / "manifest.json"
    try:
        run_manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        report_check_result("server_settings_match_run", passed=False,
                            detail=f"манифест прогона версии {run_manifest_path} не читается: {error!r}")
        return
    proven_settings = run_manifest.get("inference", {})

    # The same reader the runner used, asked now: what the running server
    # reports about its build, model file, context, templates, LoRA adapters
    # and sampling defaults.
    try:
        live_settings = asyncio.run(read_llama_server_settings(server_url))
    except (httpx.HTTPError, ValueError) as error:
        report_check_result("server_settings_match_run", passed=False,
                            detail=f"{server_url} не отдаёт настройки "
                                   f"(сервер не поднят или не llama.cpp): {error!r}")
        return

    # Every setting that differs, with both values, so the line says what
    # changed: another llama.cpp build, another file, other flags.
    mismatches = [
        f"{name}: в прогоне {proven_settings.get(name)}, у сервера {live_value}"
        for name, live_value in live_settings.items()
        if not is_same_server_setting(
            name=name, proven_value=proven_settings.get(name), live_value=live_value)
    ]
    report_check_result("server_settings_match_run", passed=not mismatches,
                        detail="; ".join(mismatches) or f"как в {release['run']}")

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-battery", action="store_true", help="без smoke-батареи (быстрая проверка)")
    args = parser.parse_args()

    data = json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))
    current = data.get("current", "")
    if not current:
        print("versions.json пуст: выпустите версию (scripts/release.py)")
        raise SystemExit(1)
    release = data["releases"][current]
    print(f"current: {current} ({release.get('model')}, rev {release.get('git_rev')})\n")

    if release.get("model") == "cloud-baseline":
        print("облачная версия: чексумма файла не применима;")
        print("проверка — гейт на выпущенном прогоне и llm_calls.provider = cloud")
    else:
        # 1. чексумма файла
        model_key = release["model"]
        model = data.get("models", {}).get(model_key, {})
        path_str = model.get("path") or os.environ.get("LLM_LOCAL_MODEL_PATH", "")
        path = Path(path_str)
        if not path.exists():
            report_check_result("model_file_exists", passed=False, detail=str(path))
        else:
            report_check_result("sha256_matches", passed=compute_file_sha256(path) == model.get("sha256"),
                                detail=path.name)

        # 2. сервер крутит ожидаемую модель
        base_url = os.environ.get("LLM_LOCAL_BASE_URL", "").rstrip("/")
        try:
            with httpx.Client(trust_env=False, timeout=10) as client:
                r = client.get(f"{base_url}/models")
                ids = [m.get("id", "") for m in r.json().get("data", [])]
            report_check_result(
                "server_serves_model",
                passed=any(model_key in i or release["provider"]["model"] in i for i in ids),
                detail=f"{base_url} → {ids[:4]}")
        except Exception as error:  # noqa: BLE001 — сервер недоступен тоже результат
            report_check_result("server_serves_model", passed=False, detail=repr(error)[:80])

        # Our check: the server's settings, the flags that change them included.
        check_server_settings_match_release_run(
            server_url=base_url.removesuffix("/v1"), release=release)

    # 3. поведение: smoke-батарея
    # POST-QA: when a check above failed, print the two below as skipped and
    # stop: the version is already unconfirmed, and the smoke evals take half
    # a minute. Keep the checks above together, they explain each other.
    if not args.skip_battery:

        battery_failed = asyncio_run_battery()
        report_check_result("smoke_battery", passed=battery_failed == 0)

    # 4. ответы подписаны выпущенной версией: последний вызов модели в llm_calls
    from core import db

    last = db.fetchone("select model_version, provider from llm_calls order by id desc limit 1")
    if last is None:
        report_check_result("llm_calls_model_version", passed=False,
                            detail="в llm_calls нет вызовов: прогоните smoke-батарею")
    else:
        report_check_result(
            "llm_calls_model_version", passed=last["model_version"] == current,
            detail=f"llm_calls: {last['model_version'] or '(пусто)'} через {last['provider']}, current {current}")

    print()
    if FAILED_CHECK_NAMES:
        print(f"check_version: {len(FAILED_CHECK_NAMES)} падений — версия не подтверждена")
        raise SystemExit(1)
    print(f"check_version: выпущено {current} = крутится {current}")
    raise SystemExit(0)


def asyncio_run_battery() -> int:
    import asyncio

    from evals.smoke_battery import main_async

    return asyncio.run(main_async())


if __name__ == "__main__":
    main()
