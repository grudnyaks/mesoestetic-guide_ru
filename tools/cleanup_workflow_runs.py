#!/usr/bin/env python3
"""Оставляет текущий и предыдущий запуск одного GitHub Actions workflow.

Старые завершённые запуски удаляются вместе с временными artifacts. Активные
запуски и GitHub Releases не затрагиваются. Для проверки без удаления: DRY_RUN=1.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
WORKFLOW = os.environ["WORKFLOW_FILE"]
CURRENT_RUN_ID = int(os.environ["CURRENT_RUN_ID"])
KEEP = max(2, int(os.environ.get("CLEANUP_KEEP", "2")))
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def request(method: str, path: str, params: dict | None = None, allow_missing: bool = False):
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method=method, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "mesoestetic-workflow-cleanup",
    })
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            if response.status == 204:
                return None
            return json.load(response)
    except urllib.error.HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        body = error.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{method} {url}: HTTP {error.code}: {body}") from error


def paginate(path: str, key: str):
    page = 1
    while True:
        data = request("GET", path, {"per_page": 100, "page": page})
        items = data[key]
        yield from items
        if len(items) < 100:
            return
        page += 1


def remove_run(run_id: int):
    artifacts = list(paginate(f"/repos/{REPO}/actions/runs/{run_id}/artifacts", "artifacts"))
    for artifact in artifacts:
        if DRY_RUN:
            print(f"[dry-run] artifact {artifact['id']} {artifact['name']}")
        else:
            request("DELETE", f"/repos/{REPO}/actions/artifacts/{artifact['id']}", allow_missing=True)
    if DRY_RUN:
        print(f"[dry-run] workflow run {run_id}")
    else:
        request("DELETE", f"/repos/{REPO}/actions/runs/{run_id}", allow_missing=True)
        print(f"Удалён запуск {run_id}; artifacts: {len(artifacts)}")


def main():
    runs = list(paginate(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs", "workflow_runs"))
    previous_to_keep = KEEP - 1  # текущий запуск сохраняем отдельно
    kept_previous = 0
    candidates = []

    for run in runs:
        run_id = run["id"]
        if run_id == CURRENT_RUN_ID or run["status"] != "completed":
            continue  # текущий и параллельные активные запуски не трогаем
        if kept_previous < previous_to_keep:
            kept_previous += 1
            continue
        candidates.append(run_id)

    print(f"{WORKFLOW}: запусков {len(runs)}; к удалению {len(candidates)}; dry-run={DRY_RUN}")
    failures = 0
    for run_id in candidates:
        try:
            remove_run(run_id)
            if not DRY_RUN:
                time.sleep(0.15)  # не создаём всплеск GitHub API-запросов
        except Exception as error:
            failures += 1
            print(f"::warning::Не удалось очистить запуск {run_id}: {error}")
    if failures:
        print(f"::warning::Очистка частичная: ошибок {failures}. Следующий запуск повторит её.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"::warning::Очистка пропущена: {error}")
        # Очистка не должна превращать успешную сборку приложения в неуспешную.
        sys.exit(0)
