"""Asking a model to divide a lesson."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import litellm
from pydantic import ValidationError

from data_pipelines.splitting.items import Item, Reply, problems, tidy
from data_pipelines.splitting.programs import Program
from data_pipelines.splitting.prompt import Transcripts, instructions_id, system_prompt, user_prompt
from data_pipelines.splitting.settings import ModelSetting
from data_pipelines.splitting.store import Attempt, Run, WindowRun
from data_pipelines.splitting.text import LessonText
from data_pipelines.splitting.windows import cut, merge

# An unusable reply is asked for once more.
ATTEMPTS = 2
# A local model thinking about a whole lesson can take many minutes.
TIMEOUT_S = 7200
# A local model can think in circles without end. The longest usable reply so far is 23,000 tokens.
LOCAL_MAX_TOKENS = 32_000


def ask(setting: ModelSetting, api_key: str, system: str, user: str) -> tuple[str, Attempt]:
    """The reply's text, and the record of the call."""
    # Passed through to the provider, whose parameters differ.
    options: dict[str, Any] = {}
    if setting.temperature is not None:
        options["temperature"] = setting.temperature
    if setting.api_base is not None:
        options["api_base"] = setting.api_base
        options["max_tokens"] = LOCAL_MAX_TOKENS
        if setting.reasoning_effort is not None:
            # llama.cpp takes it as an argument of the model's chat template.
            options["extra_body"] = {"chat_template_kwargs": {"reasoning_effort": setting.reasoning_effort}}
    elif setting.reasoning_effort is not None:
        options["reasoning_effort"] = setting.reasoning_effort
    began = time.monotonic()
    response = litellm.completion(
        model=setting.model,
        api_key=api_key,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "division", "strict": True, "schema": Reply.model_json_schema()},
        },
        timeout=TIMEOUT_S,
        # Otherwise a call that timed out is made again without a word.
        max_retries=0,
        **options,
    )
    if not isinstance(response, litellm.ModelResponse):
        raise TypeError(f"expected a whole reply, got {type(response).__name__}")
    raw: dict[str, Any] = response.model_dump(mode="json")
    usage = raw["usage"]
    cost = 0.0 if setting.api_base is not None else litellm.completion_cost(completion_response=response)
    attempt = Attempt(
        problems=[],
        elapsed_s=time.monotonic() - began,
        input_tokens=usage["prompt_tokens"],
        # Includes thinking, for OpenAI and for llama.cpp.
        output_tokens=usage["completion_tokens"],
        cost_usd=cost,
        raw=raw,
    )
    return raw["choices"][0]["message"]["content"] or "", attempt


def split_lesson(
    text: LessonText,
    program: Program,
    setting_name: str,
    setting: ModelSetting,
    api_key: str,
    transcripts: Transcripts | None = None,
    progress: Callable[[str], None] = print,
) -> Run:
    windows = cut(text.lines, program, setting.window_minutes * 60_000 if setting.window_minutes else None)
    system, instructions = system_prompt(program), instructions_id()

    def one(index: int) -> WindowRun:
        window, attempts = windows[index], []
        user = user_prompt(text, window, setting.form, transcripts)
        items: list[Item] | None = None
        while items is None and len(attempts) < ATTEMPTS:
            content, attempt = ask(setting, api_key, system, user)
            try:
                reply = Reply.model_validate_json(content)
                attempt.problems = problems(reply, window.first, window.last)
            except ValidationError as error:
                attempt.problems = [f"not the shape asked for: {error.errors()[0]['msg']}"]
            else:
                items = [tidy(item) for item in reply.items] if not attempt.problems else None
            attempts.append(attempt)
        progress(
            f"  window {index + 1}/{len(windows)}: "
            + (f"{len(items)} items" if items is not None else f"unusable ({attempts[-1].problems[0]})")
            + f", {sum(a.elapsed_s for a in attempts):.0f} s, {attempts[-1].output_tokens} tokens out"
        )
        return WindowRun(window=window, attempts=attempts, items=items)

    with ThreadPoolExecutor(setting.parallel) as pool:
        done = list(pool.map(one, range(len(windows))))
    now = datetime.now(UTC)
    return Run(
        run_id=f"{setting_name}-{now:%Y%m%d-%H%M%S}",
        lesson_id=text.lesson_id,
        text_id=text.text_id,
        setting_name=setting_name,
        setting=setting,
        instructions=instructions,
        created_at=now,
        windows=done,
        items=merge(windows, [w.items or [] for w in done]),
    )
