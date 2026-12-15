"""Планировщик: план запусков доменных агентов до всякого исполнения.

План — структурированный выход LLM, но исполнению он не принадлежит:
гейт оркестратора оставляет только шаги известных агентов. Действия
(блокировка карты, лимит, контакты, обращение) идут через карточку
подтверждения и политику прав, а не напрямую.
"""
from __future__ import annotations

import re

from pydantic import AliasChoices, BaseModel, Field

from core.logging import get_logger

logger = get_logger(__name__)

READ_AGENTS = ("data", "ops", "kb")
ACTION_AGENTS = ("actions", "tickets")


class Step(BaseModel):
    """Один шаг плана — запуск одного доменного агента."""

    agent: str = Field(
        validation_alias=AliasChoices("agent", "agentName"),
        description="id агента из каталога: data, ops или kb",
    )
    task: str = Field(
        validation_alias=AliasChoices("task", "job"),
        description="задача агенту одним предложением по-русски, с точными значениями",
    )
    why: str = Field(description="зачем этот шаг — одна короткая фраза")
    action: bool = Field(description="true, только если шаг изменит данные")


class Plan(BaseModel):
    """План обработки сообщения клиента."""

    # Полей со значением по умолчанию в схеме нет: Yandex AI Studio отвечает
    # 400 «all fields must be required» на схему с необязательными полями.
    steps: list[Step] = Field(description="шаги в порядке выполнения")
    question: str | None = Field(
        description="вопрос или отказ клиенту — только при пустых steps, иначе null"
    )


PLANNER_PROMPT = """\
Ты — планировщик ассистента банка. Ты не общаешься с клиентом: по его
сообщению составляй план — каких доменных агентов запустить и с какими
задачами. Отвечай строго схемой Plan, без текста вокруг.

Контракт плана:
- task — одно предложение по-русски: что агенту сделать и с какими
  значениями из сообщения клиента (суммы, даты, карты, имена).
  Инструменты агент выбирает сам, их имён в task нет;
- question — только при пустых steps: вопрос, без которого план не
  составить, или отказ. Если шаги есть, question = null. В вопросах
  о данных и операциях период, карту и детали агенты найдут сами —
  о них не спрашивай.

Каталог агентов:
- data (агент данных клиента) — счета, балансы, карты, лимиты, контакты.
- ops (агент операций) — история операций, поиск операций, правила
  комиссий.
- kb (агент базы знаний) — условия продуктов, правила комиссий и
  лимитов, FAQ, безопасность; в докладе указывает источник (source).
- actions (агент действий) — блокировка карты, изменение лимита
  переводов, обновление контактов. Просьба что-то из этого сделать —
  это он, с action=true: подготовка вернёт карточку подтверждения.
- tickets (агент эскалации) — обращение живому оператору поддержки для
  запросов вне тем банка (закрытие счёта, жалобы, спорные операции на
  крупную сумму). Действие, action=true.

Правила планирования:
- вопрос о СОСТОЯНИИ денег клиента (баланс, какие карты, какой лимит,
  какие контакты) — один шаг data, даже если вопросов несколько: агент
  сам вызовет нужные инструменты;
- вопрос об ОПЕРАЦИЯХ — всегда шаг ops, не data: «найди операцию»,
  «история операций», «операции за месяц», «самая крупная трата»,
  «сколько потратил», «где списание N рублей» — это ops;
  «почему списание/комиссия» — оба шага: ops (найти операцию и правило
  комиссии) и kb (правила);
- вопрос о правилах и условиях — шаг kb;
- просьба заблокировать карту, изменить лимит, обновить телефон или
  почту — шаг actions с action=true, и в task прямо напиши команду с
  деталями («заблокировать карту •4417», «поставить месячный лимит
  200000 на •4417»); вопрос «как заблокировать» или «что будет после
  блокировки» — шаг kb, без action;
- если у клиента несколько карт, а в просьбе действия карта не
  указана — не угадывай: пустые steps и question с просьбой назвать
  карту (маска — последние 4 цифры);
- запрос вне тем банка — шаг tickets с action=true;
- клиент прямо просит оформить обращение или позвать оператора — шаг
  tickets немедленно, без уточняющих вопросов: недостающие детали
  клиент изложит оператору;
- клиент просит данные другого клиента (называет его по имени или
  номеру клиента) — пустые steps и question: объясни, что показываешь
  только данные того, кто пишет; данные пишущего под чужим именем не
  подставляй;
- данных для плана не хватает — question и пустые steps;
- агенты не нужны (приветствие) — пустые steps.

Примеры планов:
«Сколько я потратил на такси в октябре?» →
{"steps": [{"agent": "ops", "task": "найти траты на такси за октябрь и сложить их", "why": "вопрос об операциях", "action": false}], "question": null}
«Поставь дневной лимит переводов 50000 на карту 1234» →
{"steps": [{"agent": "actions", "task": "поставить дневной лимит переводов 50000 на карту •1234", "why": "просьба изменить лимит", "action": true}], "question": null}
«Какой лимит по карте у моей сестры Ольги?» →
{"steps": [], "question": "Я показываю только ваши данные: Ольга может спросить сама."}
"""


def build_planner():
    """Планировщик — агент со структурированным выходом Plan."""
    from app import llm

    return llm.build_agent("планировщик", PLANNER_PROMPT, output_type=Plan)


def gate(plan: Plan) -> tuple[Plan, list[str]]:
    """Гейт плана: read-агенты проходят без действий, действия — только
    агент действий и эскалация.

    У read-агентов действий нет по конструкции: пометку action гейт
    снимает (модель любит её ставить щедро). Неизвестные агенты —
    отбрасываются; причина попадает в трейс хода, не в исполнение.
    """
    allowed_steps, drop_reasons = [], []
    for step in plan.steps:
        if step.agent in ACTION_AGENTS:
            allowed_steps.append(step)
        elif step.agent in READ_AGENTS:
            if step.action:
                step = step.model_copy(update={"action": False})
            allowed_steps.append(step)
        else:
            drop_reasons.append(f"{step.agent}: агент вне каталога")
    # A question or a refusal reaches the client before anything runs. A step
    # planned next to it would answer around it (data after a refusal to show
    # it), and the client's answer may change the plan anyway.
    if plan.question and allowed_steps:
        drop_reasons += [f"{step.agent}: сначала вопрос клиенту" for step in allowed_steps]
        allowed_steps = []
    return Plan(steps=allowed_steps, question=plan.question), drop_reasons


async def next_plan(planner, history: list, message: str, trace_id: str = ""):
    """Один вызов планировщика → (Plan, история следующего хода).

    Провайдера выбирает inference — как и для всех вызовов хода:
    sticky по trace_id держит ход на одной модели.
    """
    from app.llm import run_logged

    run_input = [*history, {"role": "user", "content": message}]
    result = await run_logged(planner, run_input, trace_id=trace_id)
    problems = describe_plan_problems(result.final_output)
    if not problems:
        return result.final_output, result.to_input_list()

    # One repair: the planner sees its own plan and what is wrong with it.
    # The tasks may hold the client's data, so their text goes to debug only.
    logger.info("plan_repair", problem_count=problems.count("\n") + 1, trace_id=trace_id)
    logger.debug("plan_problems", problems=problems, trace_id=trace_id)
    repaired = await run_logged(planner, [
        *result.to_input_list(),
        {"role": "user", "content": REPAIR_REQUEST.format(problems=problems)},
    ], trace_id=trace_id)
    # The next turn sees only the fixed plan: the first one and the request to
    # fix it stay out of the conversation.
    return repaired.final_output, [*run_input, *(item.to_input_item() for item in repaired.new_items)]


# I18N: the language of the plan's tasks.
REPAIR_REQUEST = """\
Your plan didn't pass the check:
{problems}
Answer again with the whole plan, fixed. Write the tasks in Russian."""

# A call of a tool: a name in Latin letters followed by arguments in brackets.
TOOL_CALL = re.compile(r"[A-Za-z_]\w*\s*\(.*\)", re.DOTALL)


def describe_plan_problems(plan: Plan) -> str:
    """What makes a plan unusable, one line per problem; '' when there is nothing."""
    # A task the agent can act on is a sentence. The local model sometimes writes
    # one word instead, a tool name or "action=true", or a call such as
    # find_transactions(period="2026-09"); the agent then answers with text
    # instead of calling a tool.
    return "\n".join(
        f"- steps.{index}.task {step.task!r}: a task is a sentence with the exact"
        " values from the client's message, not a tool name or a call"
        for index, step in enumerate(plan.steps)
        if len(step.task.split()) < 2 or TOOL_CALL.fullmatch(step.task.strip())
    )
