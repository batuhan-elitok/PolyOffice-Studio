"""Observe an existing App Server event stream without initiating inference."""
from dataclasses import dataclass, field


@dataclass
class TurnEvidence:
    thread: str
    turn: str
    saw_text_delta: bool = False
    terminal_status: str | None = None
    usage: dict[str, int | None] = field(default_factory=dict)

    def observe(self, event: dict) -> None:
        params = event.get("params") or {}
        if params.get("threadId") != self.thread:
            return
        method = event.get("method")
        if method == "turn/completed":
            turn = params.get("turn") or {}
            if turn.get("id") == self.turn and turn.get("status") in {
                "completed", "interrupted", "failed"
            }:
                self.terminal_status = turn["status"]
            return
        if params.get("turnId") != self.turn:
            return
        if method == "item/agentMessage/delta" and isinstance(params.get("delta"), str):
            self.saw_text_delta |= bool(params["delta"])
        if method == "thread/tokenUsage/updated":
            # 'last' is a reported snapshot. Repeated notifications are not additive.
            last = (params.get("tokenUsage") or {}).get("last") or {}
            self.usage = {key: last.get(key) if type(last.get(key)) is int and last[key] >= 0
                          else None for key in ("inputTokens", "outputTokens", "cachedInputTokens",
                                                "reasoningOutputTokens", "totalTokens")}
