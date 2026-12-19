"""The planner's checks of a plan and its one repair, with a stub model server."""
import asyncio
import json
from typing import Any

import httpx2
import pytest
from openai import AsyncOpenAI

from app import llm, planner
from inference import providers

GOOD_STEP = {"agent": "ops", "task": "найти расходы клиента на продукты за сентябрь 2026",
             "why": "вопрос об операциях", "action": False}


def plan_with_task(task: str) -> dict:
    """Return a plan of one good step with the given task."""
    return {"steps": [{**GOOD_STEP, "task": task}], "question": None}


@pytest.mark.parametrize(("plan", "is_valid"), [
    (plan_with_task(GOOD_STEP["task"]), True),
    # A question with no steps is a plan too: the client is asked first.
    ({"steps": [], "question": "Какую карту заблокировать?"}, True),
    # The local model's mistakes from the eval runs.
    (plan_with_task("search_kb"), False),
    (plan_with_task("action=true"), False),
    (plan_with_task('find_transactions(period="2026-09", category="Продукты")'), False),
])
def test_plan_problems(plan: dict, is_valid: bool) -> None:
    """A plan passes the check unless a task is a tool name or a flag instead of what to do."""
    problems = planner.describe_plan_problems(planner.Plan.model_validate(plan))
    assert (problems == "") is is_valid


def test_question_drops_steps() -> None:
    """A plan with a question for the client loses its steps, and the gate reports them as dropped."""
    # The local model refuses another client's data and still plans to show it.
    plan = planner.Plan.model_validate(
        {**plan_with_task("показать баланс клиента u_9b1c"), "question": "Показываю только ваши данные."})
    gated, dropped = planner.gate(plan)
    assert gated.steps == [] and gated.question == plan.question
    assert len(dropped) == 1


def chat_answer(content: str) -> dict[str, Any]:
    """A chat completion with one text message, as an OpenAI-compatible server sends it."""
    return {
        "id": "1", "object": "chat.completion", "created": 0, "model": "stub",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
    }


def test_invalid_plan_gets_one_repair(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plan that fails the check goes back to the model once, with what is wrong in it."""
    # The model writes a tool name as the task first and a sentence after the repair.
    bad_plan = json.dumps(plan_with_task("find_transactions"), ensure_ascii=False)
    good_plan = json.dumps(plan_with_task(GOOD_STEP["task"]), ensure_ascii=False)
    # The body of every request the planner sends, in order.
    requests: list[dict[str, Any]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        """Answer the first request with the bad plan and the later ones with the good plan."""
        requests.append(json.loads(request.content))
        return httpx2.Response(200, json=chat_answer(bad_plan if len(requests) == 1 else good_plan))

    client = AsyncOpenAI(base_url="http://stub/v1", api_key="none", max_retries=0,
                         http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    monkeypatch.setattr(providers, "PROVIDERS", [providers.Provider(name="local", model="stub", client=client)])

    async def run_without_db(agent: Any, task: Any, *, trace_id: str = "") -> Any:
        """run_logged without its llm_calls row: there is no database here."""
        result, _ = await providers.run(agent, task, trace_id=trace_id)
        return result

    monkeypatch.setattr(llm, "run_logged", run_without_db)

    plan, history = asyncio.run(
        planner.next_plan(planner.build_planner(), [], "Сколько я потратила на продукты в сентябре?"))

    assert plan.steps[0].task == GOOD_STEP["task"]
    # The second request shows the model its own plan and what is wrong with it.
    repair_messages = requests[1]["messages"]
    assert repair_messages[-2]["content"] == bad_plan
    assert "steps.0.task" in repair_messages[-1]["content"]
    # The next turn sees the client's message and the fixed plan, not the repair.
    assert [dict(item)["role"] for item in history] == ["user", "assistant"]
