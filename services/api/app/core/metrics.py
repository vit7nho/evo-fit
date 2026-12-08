"""Métricas da API no formato do Prometheus (observabilidade, ADR-071).

O Prometheus lê `GET /metrics` a cada poucos segundos e o Grafana desenha o painel
(`infra/observability`). As métricas são agregadas: nenhum rótulo leva id de usuário,
e-mail, corpo da requisição ou o caminho cru com ids — a rota entra pelo modelo
(`/api/v1/goals/{goal_id}`), o que também mantém o número de séries pequeno.
"""

import hmac
import time

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.gc_collector import GCCollector
from prometheus_client.platform_collector import PlatformCollector
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__

# Registro próprio (não o global do prometheus_client): só o que é do EvoFit.
REGISTRY = CollectorRegistry()
PlatformCollector(registry=REGISTRY)
GCCollector(registry=REGISTRY)

UNMATCHED = "rota_inexistente"

APP_INFO = Gauge("evofit_app_info", "Versão da API em execução.", ["version"], registry=REGISTRY)
APP_INFO.labels(version=__version__).set(1)

HTTP_REQUESTS = Counter(
    "evofit_http_requests",
    "Requisições HTTP respondidas, por método, rota e status.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "evofit_http_request_duration_seconds",
    "Tempo de resposta das requisições HTTP.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=REGISTRY,
)
HTTP_IN_PROGRESS = Gauge(
    "evofit_http_requests_in_progress",
    "Requisições sendo atendidas agora.",
    registry=REGISTRY,
)

AI_ANSWERS = Counter(
    "evofit_ai_answers",
    "Respostas do assistente de IA, pelo resultado (ok ou erro).",
    ["outcome"],
    registry=REGISTRY,
)
AI_ANSWER_DURATION = Histogram(
    "evofit_ai_answer_duration_seconds",
    "Tempo do assistente para responder, com as consultas às ferramentas.",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60),
    registry=REGISTRY,
)
AI_TOOL_CALLS = Counter(
    "evofit_ai_tool_calls",
    "Consultas do assistente às ferramentas de dados, por ferramenta e resultado.",
    ["tool", "ok"],
    registry=REGISTRY,
)
AI_TOKENS = Counter(
    "evofit_ai_tokens",
    "Tokens gastos com o provedor de IA (entrada e saída).",
    ["direction"],
    registry=REGISTRY,
)
AI_UNVERIFIED_NUMBERS = Counter(
    "evofit_ai_unverified_numbers",
    "Números da resposta que não foram encontrados nos dados consultados (guardrail).",
    registry=REGISTRY,
)


def route_label(scope: Scope) -> str:
    """O modelo da rota que atendeu, nunca o caminho cru (que tem ids)."""
    route = scope.get("route")
    template = getattr(route, "path_format", None)
    if not template:
        # Montagens (as fotos do catálogo): o prefixo da montagem fica no root_path.
        root = scope.get("root_path", "")
        if root and scope.get("path", "").startswith(f"{root}/"):
            return f"{root}/{{path}}"
        # Rotas do Starlette (como a própria /metrics) não deixam `route` no escopo; sem
        # parâmetros no caminho, o caminho já é o modelo.
        if "endpoint" in scope and not scope.get("path_params"):
            return scope.get("path", UNMATCHED)
        return UNMATCHED
    # A rota de um sub-roteador guarda só o trecho dela (`/goals/{goal_id}`). O prefixo
    # (`/api/v1`) é o começo do caminho pedido antes desse trecho, já com os ids trocados.
    rendered = template
    for name, value in (scope.get("path_params") or {}).items():
        rendered = rendered.replace(f"{{{name}}}", str(value))
    path = scope.get("path", "")
    if rendered and path.endswith(rendered):
        return path[: len(path) - len(rendered)] + template
    return template


class MetricsMiddleware:
    """Conta cada requisição HTTP e mede o tempo, pela rota que respondeu."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        status = 500
        started = time.perf_counter()

        async def send_and_capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        HTTP_IN_PROGRESS.inc()
        try:
            await self.app(scope, receive, send_and_capture)
        finally:
            HTTP_IN_PROGRESS.dec()
            route = route_label(scope)
            method = scope.get("method", "GET")
            HTTP_REQUESTS.labels(method=method, route=route, status=str(status)).inc()
            HTTP_DURATION.labels(method=method, route=route).observe(time.perf_counter() - started)


def metrics_endpoint(token: str | None):
    """`GET /metrics`. Com `METRICS_TOKEN` definido, exige `Authorization: Bearer <token>`."""

    async def endpoint(request: Request) -> Response:
        if token:
            sent = request.headers.get("authorization", "")
            expected = f"Bearer {token}"
            if not hmac.compare_digest(sent.encode(), expected.encode()):
                return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    return endpoint
