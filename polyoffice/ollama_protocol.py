"""Bounded Ollama wire preview, NOT an authorized production runtime.

No automatic discovery, downloads, API keys, shell or cloud fallback. The private
loopback transport is used only by synthetic contract tests in this release.
A loopback address and a model digest are not proof of process/egress isolation.
"""
import http.client
import json
import re
import socket
import time
from contextlib import contextmanager
from threading import Timer
from dataclasses import dataclass
from uuid import uuid4

from .agent_tools import unique_pairs
from .live_runtime import LiveBlocked, LiveUncertain, Reply, payload
from .data_guard import reject_credentials

MAX_CATALOG = 256 * 1024
MAX_LINE = 128 * 1024
MAX_STREAM = 2 * 1024 * 1024
MAX_TEXT = 64 * 1024
MAX_EVENTS = 8192
MAX_COUNT = 2**31 - 1
MAX_THINKING = 256 * 1024
CATALOG_SECONDS = 5
CONNECT_SECONDS = 5
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


def _invalid_constant(_):
    raise ValueError('nonfinite_json')


def _json(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs,
                      parse_constant=_invalid_constant)


def _local_name(name):
    return (isinstance(name, str) and MODEL.fullmatch(name) is not None
            and 'cloud' not in re.split(r'[:._-]', name.lower()))


@dataclass(frozen=True)
class LocalModel:
    name: str
    digest: str
    size: int


def parse_catalog(raw):
    try:
        if not isinstance(raw, bytes) or len(raw) > MAX_CATALOG:
            raise ValueError('size')
        models = _json(raw)['models']
        if not isinstance(models, list) or len(models) > 1024:
            raise ValueError('shape')
        result = {}
        seen = set()
        for item in models:
            if not isinstance(item, dict):
                raise ValueError('shape')
            name = item.get('name')
            if not isinstance(name, str) or name in seen:
                raise ValueError('duplicate_name')
            seen.add(name)
            digest = item.get('digest')
            size = item.get('size')
            details = item.get('details')
            # Deliberately conservative preview; no cloud/remote placeholders,
            # model aliases or unrecognized weights are admitted.
            if (not _local_name(name) or item.get('model', name) != name
                    or item.get('remote_model') or item.get('remote_host')
                    or not isinstance(details, dict) or details.get('format') != 'gguf'
                    or not isinstance(digest, str) or DIGEST.fullmatch(digest) is None
                    or type(size) is not int or not 0 < size <= 2**50):
                continue
            result[name] = LocalModel(name, digest, size)
        return result
    except (ValueError, UnicodeError, TypeError, KeyError, RecursionError):
        raise LiveBlocked('Yerel model kataloğu doğrulanamadı.', reason='local_catalog_invalid') from None


@dataclass(frozen=True)
class TurnProfile:
    # Requested server options, not a proof of token/compute limits.
    seconds: int = 120
    num_predict: int = 2048
    num_ctx: int = 8192
    keep_alive_seconds: int = 0
    think: bool | None = False

    def __post_init__(self):
        for value, low, high in ((self.seconds, 1, 600), (self.num_predict, 256, 8192),
                                 (self.num_ctx, 2048, 32768), (self.keep_alive_seconds, 0, 300)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError('invalid_local_profile')
        if self.num_predict >= self.num_ctx or (self.think is not None and type(self.think) is not bool):
            raise ValueError('invalid_local_profile')


DEFAULT_PROFILE = TurnProfile()


def request_body(model, effort, instruction, prompt, *, profile=DEFAULT_PROFILE):
    if not _local_name(model) or effort != 'default':
        raise LiveBlocked('Yerel prototip yalnız doğrulanmış model ve varsayılan eforu destekler.', reason='local_model_or_effort')
    if type(profile) is not TurnProfile:
        raise LiveBlocked('Yerel tur profili geçersiz.', reason='local_profile_invalid')
    payload(model, effort, instruction, prompt)  # shared input/credential bounds
    return {'model': model, 'messages': [{'role': 'system', 'content': instruction},
            {'role': 'user', 'content': prompt}], 'stream': True,
            'keep_alive': profile.keep_alive_seconds, 'think': profile.think,
            'options': {'num_predict': profile.num_predict, 'num_ctx': profile.num_ctx}}


def collect_ndjson(stream, model, *, stop=lambda: False, deadline=None):
    deadline = time.monotonic() + 120 if deadline is None else deadline
    parts = []
    size = wire = thinking_size = 0
    try:
        for _ in range(MAX_EVENTS):
            if stop() or time.monotonic() >= deadline:
                raise LiveUncertain('Yerel tur kesildi; otomatik tekrar yok.', reason='local_interrupted')
            raw = stream.readline(MAX_LINE + 1)
            if stop() or time.monotonic() >= deadline:
                raise LiveUncertain('Yerel tur kesildi; otomatik tekrar yok.', reason='local_interrupted')
            if not raw:
                break
            wire += len(raw)
            if len(raw) > MAX_LINE or wire > MAX_STREAM or not raw.endswith(b'\n'):
                raise ValueError('wire_limit')
            event = _json(raw)
            if (not isinstance(event, dict) or 'error' in event or event.get('model') != model
                    or type(event.get('done')) is not bool):
                raise ValueError('event')
            message = event.get('message')
            if (not isinstance(message, dict) or message.get('role') != 'assistant'
                    or not isinstance(message.get('content'), str)
                    or message.get('tool_calls') or message.get('images')):
                raise ValueError('message')
            thinking = message.get('thinking', '')
            if not isinstance(thinking, str):
                raise ValueError('thinking_shape')
            thinking_size += len(thinking.encode('utf-8'))
            if thinking_size > MAX_THINKING:
                raise ValueError('thinking_limit')
            # Thinking content is never returned, logged, or passed to another agent.
            text = message['content']
            size += len(text.encode('utf-8'))
            if size > MAX_TEXT:
                raise ValueError('output_limit')
            parts.append(text)
            if event['done']:
                if event.get('done_reason') != 'stop':
                    raise LiveUncertain('Yerel yanıt tamamlanmadı; otomatik tekrar yok.', reason='local_incomplete')
                answer = ''.join(parts)
                if not answer.strip():
                    raise ValueError('empty')
                reject_credentials(answer)
                usage = {}
                for source, dest in [('prompt_eval_count', 'input_tokens'), ('eval_count', 'output_tokens')]:
                    value = event.get(source)
                    if type(value) is int and 0 <= value <= MAX_COUNT:
                        usage[dest] = value
                if len(usage) == 2:
                    usage['total_tokens'] = usage['input_tokens'] + usage['output_tokens']
                # No cache/reasoning inference; no provider session ID is supplied.
                return Reply(answer, usage, 'local-turn:' + uuid4().hex, model,
                             {'usage_source': 'server_reported', 'id_source': 'local'})
    except LiveUncertain:
        raise
    except (ValueError, UnicodeError, OSError, http.client.HTTPException, RecursionError):
        raise LiveUncertain('Yerel akış doğrulanamadı; otomatik tekrar yok.', reason='local_stream_invalid') from None
    raise LiveUncertain('Yerel tamamlanma olayı alınmadı.', reason='local_missing_done')


class _LoopbackWire:
    """Private protocol test seam. Literal IPv4, no URL/proxy/redirect machinery."""
    def __init__(self, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('invalid_port')
        self.port = port

    @contextmanager
    def _connection(self, deadline):
        # Explicit connect retains the actual socket even if HTTPConnection
        # detaches it while reading a Connection: close response. A watchdog
        # shuts it down at the absolute deadline, including slow-drip reads.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('local_deadline')
        conn = http.client.HTTPConnection('127.0.0.1', self.port,
                                         timeout=min(CONNECT_SECONDS, remaining))
        timer = None
        try:
            conn.connect()
            sock = conn.sock
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('local_deadline')
            sock.settimeout(remaining)

            def interrupt():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = Timer(remaining, interrupt)
            timer.daemon = True
            timer.start()
            yield conn
            if time.monotonic() >= deadline:
                raise TimeoutError('local_deadline')
        finally:
            if timer is not None:
                timer.cancel()
                timer.join()
            conn.close()

    def catalog(self):
        deadline = time.monotonic() + CATALOG_SECONDS
        try:
            with self._connection(deadline) as conn:
                conn.request('GET', '/api/tags', headers={'Accept': 'application/json'})
                with conn.getresponse() as response:
                    if response.status != 200 or response.headers.get_content_type() != 'application/json':
                        raise LiveBlocked('Yerel katalog erişilemedi.', reason='local_catalog_http')
                    result = parse_catalog(response.read(MAX_CATALOG + 1))
            return result
        except (OSError, http.client.HTTPException):
            raise LiveBlocked('Yerel katalog erişilemedi.', reason='local_catalog_http') from None

    def chat(self, approved, effort, instruction, prompt, *, stop=lambda: False, profile=DEFAULT_PROFILE):
        if not isinstance(approved, LocalModel):
            raise LiveBlocked('Sabit model kimliği gerekli.')
        body = request_body(approved.name, effort, instruction, prompt, profile=profile)
        if stop() or self.catalog().get(approved.name) != approved or stop():
            raise LiveBlocked('Yerel model kimliği değişti veya işlem iptal edildi.', reason='local_model_changed')
        deadline = time.monotonic() + profile.seconds
        try:
            with self._connection(deadline) as conn:
                conn.request('POST', '/api/chat', json.dumps(body, ensure_ascii=False).encode('utf-8'),
                             {'Content-Type': 'application/json', 'Accept': 'application/x-ndjson'})
                with conn.getresponse() as response:
                    if response.status != 200 or response.headers.get_content_type() != 'application/x-ndjson':
                        raise LiveUncertain('Yerel yanıt türü veya durum kodu geçersiz.', reason='local_chat_http')
                    reply = collect_ndjson(response, approved.name, stop=stop, deadline=deadline)
        except (OSError, http.client.HTTPException):
            raise LiveUncertain('Yerel bağlantı kesildi; otomatik tekrar yok.', reason='local_chat_http') from None
        try:
            if stop() or self.catalog().get(approved.name) != approved or stop():
                raise LiveBlocked('Model değişti veya tur iptal edildi.')
        except LiveBlocked:
            raise LiveUncertain('Yerel model kimliği son kontrolde doğrulanamadı.', reason='local_postflight') from None
        return reply
