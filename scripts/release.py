"""Выпуск версии модельного слоя: тег ставится только на зелёном прогоне.

    python -m scripts.release v0.1 --notes "облачный baseline"
    python -m scripts.release v0.2 --local --launch-args="--threads 8" --notes "Qwen3-8B Q4_K_M, iter 3"

Required check без CI: release проверяет чистый git (кроме runs/) и зелёный
runs/last на текущем rev — красный прогон блокирует выпуск. Каталог прогона
runs/<дата_метка> уходит в коммит выпуска вместе с versions.json, поэтому
выпуск сдвигает HEAD и следующей версии нужен новый прогон. Локальную версию
подтверждает только прогон, в котором отвечала локаль: она голова пула или
её выбирает router. Для локальных версий
считается sha256 GGUF (путь — LLM_LOCAL_MODEL_PATH) и запоминается
команда запуска. Локальные версии прогоняют smoke-батарею после подъёма
(check_version.py), облачные — включаются в пул как baseline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config  # noqa: F401  — загружает .env, как у бэкенда
from evals.gate import check_thresholds

VERSIONS_FILE = ROOT / "versions.json"
RUNS_LAST = ROOT / "runs" / "last"


def git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, cwd=ROOT, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return "nogit"  # в контейнере проверки git нет
    return out.stdout.strip() or "nogit"


def git_dirty() -> bool:
    """Незакоммиченные изменения вне runs/: прогоны коммитятся вместе с выпуском."""
    out = subprocess.run(["git", "status", "--porcelain", "--", ".", ":(exclude)runs"],
                         capture_output=True, text=True, cwd=ROOT, check=False)
    return bool(out.stdout.strip())


def run_of_last() -> str:
    """Каталог прогона, копией которого служит runs/last: runs/<дата_метка>."""
    try:
        name = json.loads((RUNS_LAST / "manifest.json").read_text(encoding="utf-8")).get("run", "")
    except (OSError, ValueError):
        return ""
    return f"runs/{name}" if name and (ROOT / "runs" / name).is_dir() else ""


def is_ignored_by_git(path: str) -> bool:
    """Return whether git ignores the path."""
    # Exit code 0: ignored, 1: not ignored, 128: no git at all.
    check_ignore = subprocess.run(["git", "check-ignore", "--quiet", path], cwd=ROOT, check=False)
    return check_ignore.returncode == 0


# I18N: the reasons below are printed to the person releasing, in Russian like the rest.
def check_last_run_for_release(*, run_dir: Path | None = None,
                               head_rev: str | None = None) -> tuple[bool, str]:
    """Return whether the run may prove a release, and a line that says why.

    The run must pass the gate and be taken on the commit being released.
    Without arguments it checks runs/last against HEAD.
    """
    # Looked up on each call, not bound as defaults: smoke 9 swaps RUNS_LAST and git_rev.
    run_dir = run_dir or RUNS_LAST
    head_rev = head_rev or git_rev()
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    except (OSError, ValueError, KeyError, TypeError):
        return False, "runs/last не читается: прогоните батарею — make eval LABEL=<метка>"
    # A run on uncommitted code carries "<rev>-dirty", so it fails here too.
    run_rev = manifest.get("git_rev", "")
    if run_rev != head_rev:
        return False, (f"прогон снят на {run_rev or '?'}, а HEAD — {head_rev}: "
                       "прогоните батарею заново — make eval LABEL=<метка>")
    if "outcome_pass" not in metrics:
        return False, "в metrics.json нет outcome_pass: прогоните батарею заново — make eval LABEL=<метка>"
    gate_result = check_thresholds(run_dir)
    if gate_result["verdict"] != "pass":
        failed_lines = [line for line in gate_result["lines"] if line.startswith("FAIL")]
        return False, f"прогон не прошёл гейт: {'; '.join(failed_lines)} — смотрите report.md прогона"
    return True, f"прогон {manifest.get('run', '?')} зелёный на {head_rev}: outcome_pass {metrics['outcome_pass']}"


def resolve_from_root(path: str | Path) -> Path:
    """Return the absolute path; a relative one counts from the repository root."""
    return (ROOT / path).resolve()


def describe_local_run_problem(*, model_path: Path, run_dir: Path | None = None) -> str:
    """Return why the run (runs/last without an argument) can't prove a release
    of the local model file, or ''."""
    try:
        manifest = json.loads(((run_dir or RUNS_LAST) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "runs/last/manifest.json не читается — перезапустите батарею: make eval LABEL=<метка>"
    head = (manifest.get("provider") or {}).get("name", "")
    routing = (manifest.get("inference") or {}).get("routing_mode", "off")
    if head != "local" and routing not in ("rule", "prompt"):
        return (f"прогон снят с головой пула «{head or '?'}» без router: локальную версию подтверждает "
                "прогон локальной модели — export LLM_PROVIDER_ORDER=local, перезапуск api, "
                "make eval LABEL=<метка>")
    # The run proves the file its server had loaded: a release of another file
    # would borrow a proof that was never made for it.
    served_file = (manifest.get("inference") or {}).get("server_model_file") or ""
    if not served_file:
        return ("в манифесте прогона нет файла модели (его сообщает только llama-server): "
                "прогоните батарею на llama-server")
    if resolve_from_root(served_file) != resolve_from_root(model_path):
        return (f"прогон снят на {served_file}, а выпускается {model_path}: "
                "прогоните батарею на выпускаемом файле")
    return ""


def compute_file_sha256(path: Path) -> str:
    """Return the file's sha256 in hex."""
    with path.open("rb") as model_file:
        # file_digest reads the file in chunks: a GGUF weighs gigabytes.
        return hashlib.file_digest(model_file, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("version", help="например v0.2")
    parser.add_argument("--local", action="store_true", help="локальная модель (GGUF + launch)")
    parser.add_argument("--status", default="candidate", help="baseline | candidate | stable")
    parser.add_argument("--notes", default="")
    parser.add_argument("--launch-args", default="",
                        help='флаги стека сверх базовых, одной строкой: --launch-args="--threads 8"')
    # I18N: the help text.
    parser.add_argument("--model-source", default="",
                        help="откуда файл модели: hf://<репозиторий>@<тег или коммит>")
    args = parser.parse_args()

    ok, why = check_last_run_for_release()
    print(why)
    if not ok:
        print("выпуск блокирован гейтом: тег не ставится")
        raise SystemExit(1)
    if git_dirty():
        print("git dirty: закоммитьте изменения — версия фиксирует rev")
        raise SystemExit(1)
    run = run_of_last()
    if not run:
        print("в runs/last/manifest.json нет каталога прогона — перезапустите батарею: make eval")
        raise SystemExit(1)
    # A run without a label is a draft that git ignores: the release commit
    # couldn't include it, and the release would name a run nobody else has.
    if is_ignored_by_git(run):
        # I18N: the refusal.
        print(f"{run} — черновик: прогон без метки git игнорирует, в коммит выпуска он не попадёт; "
              "прогоните батарею с меткой — make eval LABEL=<метка>")
        raise SystemExit(1)
    model_path_setting = os.environ.get("LLM_LOCAL_MODEL_PATH", "")
    if args.local:
        if not model_path_setting or not Path(model_path_setting).exists():
            print("LLM_LOCAL_MODEL_PATH не задан или файла нет — sha256 не посчитать")
            raise SystemExit(1)
        if problem := describe_local_run_problem(model_path=Path(model_path_setting)):
            print(problem)
            raise SystemExit(1)

    data = json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))
    # POST-QA: record ROUTING_MODE and LLM_PROVIDER_ORDER, so that verify and
    # rollback restore how turns are routed; now only --notes names them.
    release: dict = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "git_rev": git_rev(),
        "run": run,
        "status": args.status,
        "notes": args.notes,
    }

    if args.local:
        path = Path(model_path_setting)
        digest = compute_file_sha256(path)
        key = os.environ.get("LLM_LOCAL_MODEL", "local")
        # Releases share the record of their model: overwriting it with another
        # file would leave the earlier release with a checksum it can't pass.
        released_model = data.get("models", {}).get(key)
        if released_model and released_model.get("sha256") != digest:
            # I18N: the refusal.
            print(f"модель «{key}» уже выпущена с другим файлом ({released_model.get('file')}): "
                  "дайте этому файлу своё имя — LLM_LOCAL_MODEL")
            raise SystemExit(1)
        data.setdefault("models", {})[key] = {
            "file": path.name,
            "sha256": digest,
            "bytes": path.stat().st_size,
            "path": str(path),
            "source": args.model_source,
        }
        release["model"] = key
        release["launch"] = {
            "cmd": "llama-server",
            "args": shlex.split(args.launch_args),
            "note": "args — флаги стека сверх базовых из scripts/launch_local.py (--launch-args)",
        }
        release["provider"] = {"name": "local", "model": os.environ.get("LLM_LOCAL_MODEL", "")}
    else:
        release["model"] = "cloud-baseline"
        release["provider"] = {
            "name": "cloud",
            "model": os.environ.get("LLM_CLOUD_MODEL", ""),
        }

    data["releases"][args.version] = release
    # POST-QA: make only a stable release current; a candidate becomes current by its own command.
    data["current"] = args.version
    VERSIONS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Прогон-доказательство входит в коммит выпуска вместе с versions.json.
    subprocess.run(["git", "add", str(VERSIONS_FILE.relative_to(ROOT)), run], cwd=ROOT, check=False)
    commit = subprocess.run(
        ["git", "commit", "-m", f"release {args.version}: {args.notes or release['model']}"],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    if commit.returncode == 0:
        subprocess.run(["git", "tag", args.version], cwd=ROOT, check=False)
        print(f"выпущено {args.version}: тег поставлен, current обновлён")
    else:
        print(f"versions.json записан, но коммит не создан: {commit.stderr.strip()[:120]}")
        print(f"тег поставьте вручную: git tag {args.version}")
    raise SystemExit(0)


# POST-QA: drop the old names; Hexlet's smoke tests import them.
run_is_green_and_current = check_last_run_for_release
sha256_of = compute_file_sha256


if __name__ == "__main__":
    main()
