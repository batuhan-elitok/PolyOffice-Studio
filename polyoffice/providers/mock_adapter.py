"""Deterministic offline streaming mock adapter for tests and local simulation."""
import json
import threading
import time
from uuid import uuid4

from ..budget_guard import AccountProfile, ProviderKind
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderCancelledError,
    TurnEvent,
    TurnRequest,
    TurnResult,
    check_output_safety,
    normalize_usage,
    safe_emit,
    validate_turn_request,
)


class MockProviderAdapter:
    kind = ProviderKind.MOCK

    def __init__(self, *, responder=None, chunk_delay: float = 0.0):
        self._responder = responder
        self._chunk_delay = chunk_delay
        self._lock = threading.Lock()
        self.calls: list[dict] = []

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        return HealthStatus(
            True,
            self.kind,
            "Çevrimdışı deterministik simülasyon hazır (gerçek yapay zekâ çağrısı yok).",
            version="mock-v2",
            authenticated=True,
            models_count=3,
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        return [
            ModelSpec("mock-manager", self.kind, "Mock Yönetici (Simülasyon)", ("default", "low", "medium", "high"), True, True, True, 64000, "mock"),
            ModelSpec("mock-coder", self.kind, "Mock Geliştirici (Simülasyon)", ("default", "low", "medium", "high"), True, True, True, 64000, "mock"),
            ModelSpec("mock-qa", self.kind, "Mock QA / Eleştirmen (Simülasyon)", ("default", "low", "medium", "high"), True, True, True, 64000, "mock"),
        ]

    def run_turn(
        self,
        profile: AccountProfile,
        request: TurnRequest,
        *,
        secret: str | None = None,
        on_event: EventCallback | None = None,
        cancel_event=None,
    ) -> TurnResult:
        validate_turn_request(request)
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("Simülasyon turu iptal edildi.", reason="user_cancelled")
        with self._lock:
            self.calls.append(
                {
                    "account_id": profile.id,
                    "model": request.model,
                    "effort": request.effort,
                    "session_id": request.session_id,
                    "metadata": dict(request.metadata),
                }
            )
        if self._responder is not None:
            response = self._responder(profile, request)
            if isinstance(response, Exception):
                raise response
            if isinstance(response, TurnResult):
                for idx in range(0, len(response.text), 32):
                    if cancel_event is not None and cancel_event.is_set():
                        raise ProviderCancelledError("Simülasyon turu durduruldu.", reason="user_cancelled")
                    safe_emit(on_event, TurnEvent("text_delta", text=response.text[idx : idx + 32]))
                    if self._chunk_delay:
                        time.sleep(self._chunk_delay)
                safe_emit(on_event, TurnEvent("completed", text=response.text, session_id=response.session_id, usage=response.usage, model=response.model))
                return response
            text = str(response)
        else:
            meta_kind = (request.metadata or {}).get("kind")
            if (request.metadata or {}).get("role") in ("QA", "Critic"):
                text = json.dumps(
                    {
                        "decision": "approve",
                        "summary": f"[SİMÜLASYON · {request.model}/{request.effort}] Çevrimdışı QA incelemesi onaylandı.",
                        "findings": [],
                    },
                    ensure_ascii=False,
                )
            elif meta_kind == "auto_plan":
                text = json.dumps(
                    {
                        "rationale": f"[SİMÜLASYON · {request.model}] Çevrimdışı paralel araştırma, geliştirme ve QA ekip planı üretildi.",
                        "team": [
                            {
                                "id": "m1",
                                "name": "Mimari Araştırmacı",
                                "role": "Researcher",
                                "account_id": profile.id,
                                "model": "mock-research",
                                "effort": "medium",
                                "skills": [],
                            },
                            {
                                "id": "m2",
                                "name": "Uygulama Geliştirici",
                                "role": "Developer",
                                "account_id": profile.id,
                                "model": "mock-coder",
                                "effort": "medium",
                                "skills": [],
                            },
                            {
                                "id": "m3",
                                "name": "QA Denetçisi",
                                "role": "QA",
                                "account_id": profile.id,
                                "model": "mock-qa",
                                "effort": "medium",
                                "skills": [],
                            },
                        ],
                        "tasks": [
                            {"id": "t1", "member": "m1", "task": "Hedef gereksinimleri ve dosya yapısını analiz et.", "depends_on": []},
                            {"id": "t2", "member": "m2", "task": "Temiz ve test edilebilir çözümü üret.", "depends_on": ["t1"]},
                            {"id": "t3", "member": "m3", "task": "Çıktıyı doğruluk ve kenar durumlar açısından denetle.", "depends_on": ["t2"]},
                        ],
                    },
                    ensure_ascii=False,
                )
            else:
                text = f"[SİMÜLASYON · {request.model}/{request.effort}] Görev alındı: {request.prompt[:240]}"

        text = check_output_safety(text)
        for idx in range(0, len(text), 40):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("Simülasyon turu durduruldu.", reason="user_cancelled")
            safe_emit(on_event, TurnEvent("text_delta", text=text[idx : idx + 40]))
            if self._chunk_delay:
                time.sleep(self._chunk_delay)
        inp = max(1, len((request.instruction + request.prompt).encode("utf-8")) // 4)
        out = max(1, len(text.encode("utf-8")) // 4)
        usage = normalize_usage({"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out})
        sid = request.session_id or ("mock-" + str(uuid4()))
        safe_emit(on_event, TurnEvent("usage", usage=usage))
        safe_emit(on_event, TurnEvent("completed", text=text, session_id=sid, usage=usage, model=request.model))
        return TurnResult(
            text=text,
            usage=usage,
            session_id=sid,
            model=request.model,
            provider_kind=self.kind,
            stop_reason="completed",
            estimated_usd=0.0,
            diagnostics={"engine": "mock"},
        )
