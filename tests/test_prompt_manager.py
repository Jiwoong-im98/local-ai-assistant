from llm.ollama_client import ChatMessage as M
from llm.prompt_manager import build_messages, trim_history


def convo(n):
    out = []
    for i in range(n):
        out += [M("user", f"q{i}"), M("assistant", f"a{i}")]
    return out


def test_trim_keeps_last_turns():
    kept = trim_history(convo(5), 2)
    assert [m.content for m in kept] == ["q3", "a3", "q4", "a4"]


def test_trim_zero_and_short():
    assert trim_history(convo(3), 0) == []
    assert len(trim_history(convo(2), 10)) == 4


def test_build_messages_counts_new_turn():
    msgs = build_messages(convo(5), "new", max_turns=3)
    assert msgs[0].role == "system"
    assert [m.content for m in msgs[1:]] == ["q3", "a3", "q4", "a4", "new"]
    assert msgs[1].role == "user"
