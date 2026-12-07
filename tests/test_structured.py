import litellm
import pytest
from pydantic import BaseModel

from app.brain.router import AllProvidersFailed, Candidate, ModelRouter


class Reminder(BaseModel):
    task: str
    when: str


def router_with(outputs: dict):
    async def comp(model, messages, **kw):
        out = outputs[model]
        if isinstance(out, Exception):
            raise out
        return await litellm.acompletion(model="gpt-4o", messages=messages, mock_response=out)

    return ModelRouter({"fast": [Candidate("p", m) for m in outputs]}, completion=comp)


async def test_structured_ok():
    r = router_with({"a": '{"task": "دفع الفاتورة", "when": "بكرا 9"}'})
    out = await r.complete_structured([{"role": "user", "content": "x"}], Reminder)
    assert out.task == "دفع الفاتورة"


async def test_structured_falls_back_when_primary_fails():
    r = router_with({"a": RuntimeError("429"), "b": '{"task": "t", "when": "w"}'})
    out = await r.complete_structured([{"role": "user", "content": "x"}], Reminder)
    assert out.when == "w" and r.failures["p:a"] == 1


async def test_structured_invalid_json_all_fail():
    r = router_with({"a": "not json at all"})
    with pytest.raises(AllProvidersFailed):
        await r.complete_structured([{"role": "user", "content": "x"}], Reminder)
