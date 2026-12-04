# Eval battery and gate

Not started.

## Cases to cover

Mistakes the local model (Gemma 4 E4B) made in live chats during step 2. Step 4 fixes them.

- «who am i and what my services are?»: the planner returned steps and a question together. Its prompt allows a question only with empty steps. `app/orchestrator.py` shows the question only when there are no steps, so the client never saw it, but it stays in the planner's history for the next turn.
- Same message: the planner wrote a tool name (`get_my_overview`) as the task instead of a sentence.
- «почему списали 590 за обслуживание?»: the model asked for the month instead of finding the operation. Gemini answered correctly.
- «заблокируй мою карту» from boris: the model made up card •4417, which is not his.
- An empty answer after a tool result, see the known issues of [step 2](02-providers.md).
